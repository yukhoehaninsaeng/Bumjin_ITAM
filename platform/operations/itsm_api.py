from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import itsm_services, policies, services
from .api import DEFAULT_COMPANY_ORDER, _company_sort_key, ensure_default_companies, parse
from .models import (
    Asset,
    AssetAssignment,
    AuditEvent,
    CannedResponse,
    ChangeRequest,
    Company,
    Employee,
    Organization,
    Problem,
    RoleGrant,
    RoutingRule,
    ServiceCatalogItem,
    SupportTeam,
    Ticket,
)
from .serializers import StrictSerializer


def _company_list_for(user):
    grants = RoleGrant.objects.filter(user=user, role="support_agent")
    if grants.filter(scope_type="GLOBAL", company__isnull=True).exists():
        qs = Company.objects.filter(active=True)
    else:
        qs = Company.objects.filter(
            active=True,
            id__in=grants.filter(scope_type="COMPANY").values("company_id"),
        )
    return [{"id": str(c.id), "code": c.code, "name": c.name} for c in qs.order_by("code")]


def _require_support_agent(user):
    if not RoleGrant.objects.filter(user=user, role="support_agent").exists():
        raise PermissionDenied("IT 지원 담당자 권한이 필요합니다.")


def _require_system_or_support(user):
    if not RoleGrant.objects.filter(user=user, role__in=["support_agent", "system_admin"]).exists():
        raise PermissionDenied("운영 권한이 필요합니다.")


def _catalog_json(item):
    return {
        "id": str(item.id),
        "code": item.code,
        "name": item.name,
        "description": item.description,
        "category": item.category,
        "default_priority": item.default_priority,
        "team_id": str(item.team_id) if item.team_id else None,
        "team_name": item.team.name if item.team_id else None,
        "form_schema": item.form_schema or [],
        "approval_steps": item.approval_steps or [],
        "is_active": item.is_active,
        "sort_order": item.sort_order,
    }


def _problem_json(p, *, detail=False):
    out = {
        "id": str(p.id),
        "problem_number": p.problem_number,
        "company": p.company.code,
        "company_id": str(p.company_id),
        "title": p.title,
        "status": p.status,
        "status_label": p.get_status_display(),
        "priority": p.priority,
        "priority_label": p.get_priority_display(),
        "known_error": p.known_error,
        "owner": services.actor_name(p.owner) if p.owner_id else "미배정",
        "owner_id": p.owner_id,
        "ticket_count": getattr(p, "ticket_count", None)
        if hasattr(p, "ticket_count")
        else p.tickets.count(),
        "created_at": p.created_at.isoformat(),
        "updated_at": p.updated_at.isoformat(),
        "version": p.version,
    }
    if detail:
        out.update(
            description=p.description,
            root_cause=p.root_cause,
            workaround=p.workaround,
            resolved_at=p.resolved_at.isoformat() if p.resolved_at else None,
            tickets=[
                {
                    "id": str(t.id),
                    "number": t.number,
                    "title": t.title,
                    "status": t.status,
                    "status_label": t.get_status_display(),
                }
                for t in p.tickets.all()
            ],
            assets=[{"id": str(a.id), "number": a.number, "model": a.model} for a in p.assets.all()],
        )
    return out


def _change_json(c, *, detail=False):
    conflicts = itsm_services.find_schedule_conflicts(c) if c.scheduled_start and c.scheduled_end else []
    out = {
        "id": str(c.id),
        "change_number": c.change_number,
        "company": c.company.code,
        "company_id": str(c.company_id),
        "title": c.title,
        "change_type": c.change_type,
        "change_type_label": c.get_change_type_display(),
        "risk_level": c.risk_level,
        "risk_level_label": c.get_risk_level_display(),
        "status": c.status,
        "status_label": c.get_status_display(),
        "scheduled_start": c.scheduled_start.isoformat() if c.scheduled_start else None,
        "scheduled_end": c.scheduled_end.isoformat() if c.scheduled_end else None,
        "has_conflict": len(conflicts) > 0,
        "requester": services.actor_name(c.requester),
        "cab_approver": services.actor_name(c.cab_approver) if c.cab_approver_id else None,
        "created_at": c.created_at.isoformat(),
        "version": c.version,
    }
    if detail:
        out.update(
            description=c.description,
            implementation_plan=c.implementation_plan,
            rollback_plan=c.rollback_plan,
            impact_analysis=c.impact_analysis,
            cab_approved_at=c.cab_approved_at.isoformat() if c.cab_approved_at else None,
            cab_comment=c.cab_comment,
            conflicts=[
                {
                    "id": str(cf["id"]),
                    "change_number": cf["change_number"],
                    "title": cf["title"],
                    "scheduled_start": cf["scheduled_start"].isoformat(),
                    "scheduled_end": cf["scheduled_end"].isoformat(),
                }
                for cf in conflicts
            ],
            tickets=[
                {"id": str(t.id), "number": t.number, "title": t.title}
                for t in c.related_tickets.all()
            ],
            problems=[
                {"id": str(p.id), "problem_number": p.problem_number, "title": p.title}
                for p in c.related_problems.all()
            ],
            assets=[{"id": str(a.id), "number": a.number, "model": a.model} for a in c.assets.all()],
        )
    return out


class CatalogItemSchema(StrictSerializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    category = serializers.CharField(max_length=40, required=False, default="SW")
    default_priority = serializers.ChoiceField(choices=Ticket.PRIORITIES, required=False, default="NORMAL")
    team_id = serializers.UUIDField(required=False, allow_null=True)
    form_schema = serializers.ListField(child=serializers.DictField(), required=False, default=list)
    approval_steps = serializers.ListField(child=serializers.DictField(), required=False, default=list)
    is_active = serializers.BooleanField(required=False, default=True)
    sort_order = serializers.IntegerField(min_value=0, required=False, default=0)


class ApprovalDecideSchema(StrictSerializer):
    status = serializers.ChoiceField(choices=[("APPROVED", "승인"), ("REJECTED", "반려")])
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class SubTaskSchema(StrictSerializer):
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    team_id = serializers.UUIDField(required=False, allow_null=True)
    assignee_id = serializers.IntegerField(required=False, allow_null=True)
    status = serializers.ChoiceField(
        choices=[("TODO", "할 일"), ("IN_PROGRESS", "진행 중"), ("DONE", "완료"), ("CANCELLED", "취소")],
        required=False,
    )
    sort_order = serializers.IntegerField(min_value=0, required=False)


class RoutingRuleSchema(StrictSerializer):
    name = serializers.CharField(max_length=120)
    company_id = serializers.UUIDField(required=False, allow_null=True)
    ticket_type = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    category = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    keyword = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    target_team_id = serializers.UUIDField(required=False, allow_null=True)
    target_assignee_id = serializers.IntegerField(required=False, allow_null=True)
    set_priority = serializers.CharField(max_length=10, required=False, allow_blank=True, default="")
    priority_order = serializers.IntegerField(min_value=0, required=False, default=100)
    is_active = serializers.BooleanField(required=False, default=True)


class CannedResponseSchema(StrictSerializer):
    title = serializers.CharField(max_length=120)
    category = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    body = serializers.CharField(max_length=20000)
    target_status = serializers.CharField(max_length=24, required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)


class ProblemCreateSchema(StrictSerializer):
    company_id = serializers.UUIDField()
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    priority = serializers.ChoiceField(choices=Ticket.PRIORITIES, required=False, default="NORMAL")
    root_cause = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    workaround = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    known_error = serializers.BooleanField(required=False, default=False)
    owner_id = serializers.IntegerField(required=False, allow_null=True)
    ticket_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    asset_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class ProblemUpdateSchema(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(max_length=20000, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=Problem.STATES, required=False)
    priority = serializers.ChoiceField(choices=Ticket.PRIORITIES, required=False)
    root_cause = serializers.CharField(max_length=20000, required=False, allow_blank=True)
    workaround = serializers.CharField(max_length=20000, required=False, allow_blank=True)
    known_error = serializers.BooleanField(required=False)
    owner_id = serializers.IntegerField(required=False, allow_null=True)
    ticket_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    asset_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class ChangeCreateSchema(StrictSerializer):
    company_id = serializers.UUIDField()
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    change_type = serializers.ChoiceField(choices=ChangeRequest.TYPES, required=False, default="NORMAL")
    risk_level = serializers.ChoiceField(choices=ChangeRequest.RISKS, required=False, default="LOW")
    implementation_plan = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    rollback_plan = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    impact_analysis = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    scheduled_start = serializers.DateTimeField(required=False, allow_null=True)
    scheduled_end = serializers.DateTimeField(required=False, allow_null=True)
    ticket_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    problem_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)
    asset_ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class ChangeTransitionSchema(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)
    status = serializers.ChoiceField(choices=ChangeRequest.STATES)
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    scheduled_start = serializers.DateTimeField(required=False, allow_null=True)
    scheduled_end = serializers.DateTimeField(required=False, allow_null=True)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def catalog(request, portal=False):
    if portal:
        if request.method != "GET":
            raise PermissionDenied()
        items = ServiceCatalogItem.objects.filter(is_active=True).select_related("team")
        return Response({"data": {"results": [_catalog_json(i) for i in items]}})
    _require_system_or_support(request.user)
    if request.method == "GET":
        items = ServiceCatalogItem.objects.all().select_related("team")
        return Response({"data": {"results": [_catalog_json(i) for i in items]}})
    data = parse(CatalogItemSchema, request.data)
    if ServiceCatalogItem.objects.filter(code=data["code"]).exists():
        raise ValidationError({"code": "이미 존재하는 카탈로그 코드입니다."})
    team = SupportTeam.objects.filter(pk=data.get("team_id")).first() if data.get("team_id") else None
    item = ServiceCatalogItem.objects.create(
        code=data["code"].strip(),
        name=data["name"].strip(),
        description=data["description"].strip(),
        category=data["category"].strip(),
        default_priority=data["default_priority"],
        team=team,
        form_schema=data["form_schema"],
        approval_steps=data["approval_steps"],
        is_active=data["is_active"],
        sort_order=data["sort_order"],
    )
    return Response({"data": _catalog_json(item)}, status=201)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def catalog_detail(request, item_id):
    _require_system_or_support(request.user)
    item = ServiceCatalogItem.objects.filter(pk=item_id).first()
    if not item:
        raise NotFound()
    if request.method == "DELETE":
        item.delete()
        return Response(status=204)
    if "code" in request.data:
        new_code = str(request.data["code"] or "").strip()
        if not new_code:
            raise ValidationError({"code": "카탈로그 코드를 입력하세요."})
        if ServiceCatalogItem.objects.filter(code=new_code).exclude(pk=item.pk).exists():
            raise ValidationError({"code": "이미 존재하는 카탈로그 코드입니다."})
        item.code = new_code
    for field in ("name", "description", "category", "default_priority", "form_schema", "approval_steps", "is_active", "sort_order"):
        if field in request.data:
            val = request.data[field]
            if field in ("name", "description", "category") and isinstance(val, str):
                val = val.strip()
            setattr(item, field, val)
    if "team_id" in request.data:
        item.team_id = request.data["team_id"] or None
    item.save()
    return Response({"data": _catalog_json(item)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def approval_decide(request, ticket_id, approval_id):
    _require_system_or_support(request.user)
    data = parse(ApprovalDecideSchema, request.data)
    ap = itsm_services.decide_approval(
        request.user, ticket_id, approval_id, data["status"], data["comment"]
    )
    return Response(
        {
            "data": {
                "id": str(ap.id),
                "status": ap.status,
                "status_label": ap.get_status_display(),
                "decided_by": services.actor_name(ap.decided_by) if ap.decided_by_id else None,
                "decided_at": ap.decided_at.isoformat() if ap.decided_at else None,
                "comment": ap.comment,
            }
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def subtasks(request, ticket_id):
    _require_support_agent(request.user)
    ticket = policies.tickets_visible(request.user).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    if request.method == "GET":
        return Response(
            {
                "data": {
                    "results": [
                        {
                            "id": str(st.id),
                            "title": st.title,
                            "description": st.description,
                            "status": st.status,
                            "status_label": st.get_status_display(),
                            "team": st.team.name if st.team_id else None,
                            "assignee": services.actor_name(st.assignee) if st.assignee_id else "미배정",
                            "sort_order": st.sort_order,
                        }
                        for st in ticket.subtasks.select_related("team", "assignee").all()
                    ]
                }
            }
        )
    data = parse(SubTaskSchema, request.data)
    st = itsm_services.create_subtask(request.user, ticket_id, data)
    return Response(
        {
            "data": {
                "id": str(st.id),
                "title": st.title,
                "description": st.description,
                "status": st.status,
                "status_label": st.get_status_display(),
                "team": st.team.name if st.team_id else None,
                "assignee": services.actor_name(st.assignee) if st.assignee_id else "미배정",
                "sort_order": st.sort_order,
            }
        },
        status=201,
    )


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def subtask_detail(request, ticket_id, subtask_id):
    _require_support_agent(request.user)
    if request.method == "DELETE":
        itsm_services.delete_subtask(request.user, ticket_id, subtask_id)
        return Response(status=204)
    st = itsm_services.update_subtask(request.user, ticket_id, subtask_id, request.data)
    return Response(
        {
            "data": {
                "id": str(st.id),
                "title": st.title,
                "status": st.status,
                "status_label": st.get_status_display(),
                "completed_at": st.completed_at.isoformat() if st.completed_at else None,
            }
        }
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def routing_rules(request):
    _require_system_or_support(request.user)
    if request.method == "GET":
        rules = RoutingRule.objects.select_related("company", "target_team", "target_assignee").all()
        return Response(
            {
                "data": {
                    "results": [
                        {
                            "id": str(r.id),
                            "name": r.name,
                            "company_id": str(r.company_id) if r.company_id else None,
                            "company": r.company.code if r.company_id else "전체",
                            "ticket_type": r.ticket_type,
                            "category": r.category,
                            "keyword": r.keyword,
                            "target_team_id": str(r.target_team_id) if r.target_team_id else None,
                            "target_team": r.target_team.name if r.target_team_id else None,
                            "target_assignee_id": r.target_assignee_id,
                            "target_assignee": services.actor_name(r.target_assignee) if r.target_assignee_id else None,
                            "set_priority": r.set_priority,
                            "priority_order": r.priority_order,
                            "is_active": r.is_active,
                        }
                        for r in rules
                    ]
                }
            }
        )
    data = parse(RoutingRuleSchema, request.data)
    rule = RoutingRule.objects.create(
        name=data["name"].strip(),
        company_id=data.get("company_id"),
        ticket_type=data["ticket_type"],
        category=data["category"],
        keyword=data["keyword"].strip(),
        target_team_id=data.get("target_team_id"),
        target_assignee_id=data.get("target_assignee_id"),
        set_priority=data["set_priority"],
        priority_order=data["priority_order"],
        is_active=data["is_active"],
    )
    return Response({"data": {"id": str(rule.id), "name": rule.name}}, status=201)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def routing_rule_detail(request, rule_id):
    _require_system_or_support(request.user)
    rule = RoutingRule.objects.filter(pk=rule_id).first()
    if not rule:
        raise NotFound()
    if request.method == "DELETE":
        rule.delete()
        return Response(status=204)
    for f in ("name", "ticket_type", "category", "keyword", "set_priority", "priority_order", "is_active"):
        if f in request.data:
            setattr(rule, f, request.data[f])
    for fk in ("company_id", "target_team_id", "target_assignee_id"):
        if fk in request.data:
            setattr(rule, fk, request.data[fk] or None)
    rule.save()
    return Response({"data": {"id": str(rule.id), "is_active": rule.is_active}})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def canned_responses(request):
    _require_support_agent(request.user)
    if request.method == "GET":
        qs = CannedResponse.objects.filter(is_active=True)
        return Response(
            {
                "data": {
                    "results": [
                        {
                            "id": str(m.id),
                            "title": m.title,
                            "category": m.category,
                            "body": m.body,
                            "target_status": m.target_status,
                        }
                        for m in qs
                    ]
                }
            }
        )
    data = parse(CannedResponseSchema, request.data)
    m = CannedResponse.objects.create(
        title=data["title"].strip(),
        category=data["category"].strip(),
        body=data["body"],
        target_status=data["target_status"],
        is_active=data["is_active"],
        created_by=request.user,
    )
    return Response({"data": {"id": str(m.id), "title": m.title}}, status=201)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def canned_response_detail(request, macro_id):
    _require_support_agent(request.user)
    m = CannedResponse.objects.filter(pk=macro_id).first()
    if not m:
        raise NotFound()
    if request.method == "DELETE":
        m.delete()
        return Response(status=204)
    for f in ("title", "category", "body", "target_status", "is_active"):
        if f in request.data:
            setattr(m, f, request.data[f])
    m.save()
    return Response({"data": {"id": str(m.id), "title": m.title}})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def problems(request):
    _require_support_agent(request.user)
    if request.method == "GET":
        qs = (
            Problem.objects.filter(policies.company_scope(request.user, "support_agent"))
            .select_related("company", "owner")
            .annotate(ticket_count=Count("tickets"))
        )
        status_f = request.GET.get("status", "").strip()
        if status_f:
            qs = qs.filter(status=status_f)
        return Response(
            {"data": {"results": [_problem_json(p) for p in qs[:100]], "companies": _company_list_for(request.user)}}
        )
    data = parse(ProblemCreateSchema, request.data)
    p = itsm_services.create_problem(request.user, data)
    return Response({"data": _problem_json(p, detail=True)}, status=201)


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
def problem_detail(request, problem_id):
    _require_support_agent(request.user)
    if request.method == "GET":
        p = (
            Problem.objects.filter(policies.company_scope(request.user, "support_agent"), pk=problem_id)
            .select_related("company", "owner")
            .first()
        )
        if not p:
            raise NotFound()
        return Response({"data": _problem_json(p, detail=True)})
    data = parse(ProblemUpdateSchema, request.data)
    p = itsm_services.update_problem(request.user, problem_id, data)
    return Response({"data": _problem_json(p, detail=True)})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def changes(request):
    _require_support_agent(request.user)
    if request.method == "GET":
        qs = ChangeRequest.objects.filter(
            policies.company_scope(request.user, "support_agent")
        ).select_related("company", "requester", "cab_approver")
        status_f = request.GET.get("status", "").strip()
        if status_f:
            qs = qs.filter(status=status_f)
        return Response(
            {"data": {"results": [_change_json(c) for c in qs[:100]], "companies": _company_list_for(request.user)}}
        )
    data = parse(ChangeCreateSchema, request.data)
    c = itsm_services.create_change(request.user, data)
    return Response({"data": _change_json(c, detail=True)}, status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def change_detail(request, change_id):
    _require_support_agent(request.user)
    c = (
        ChangeRequest.objects.filter(policies.company_scope(request.user, "support_agent"), pk=change_id)
        .select_related("company", "requester", "cab_approver")
        .first()
    )
    if not c:
        raise NotFound()
    return Response({"data": _change_json(c, detail=True)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def change_transition(request, change_id):
    _require_support_agent(request.user)
    data = parse(ChangeTransitionSchema, request.data)
    c = itsm_services.transition_change(request.user, change_id, data)
    return Response({"data": _change_json(c, detail=True)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def ticket_to_article(request, ticket_id):
    _require_support_agent(request.user)
    article = itsm_services.convert_ticket_to_article(request.user, ticket_id)
    return Response(
        {
            "data": {
                "id": str(article.id),
                "title": article.title,
                "status": article.status,
                "kind": article.kind,
            }
        },
        status=201,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def suggest_articles(request):
    employee = policies.employee_for(request.user)
    if not employee:
        return Response({"data": {"results": []}})
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    articles = itsm_services.suggest_kb_articles(employee.company, q, category)
    return Response(
        {
            "data": {
                "results": [
                    {
                        "id": str(a.id),
                        "title": a.title,
                        "excerpt": (a.body or "")[:180],
                        "category": a.category,
                    }
                    for a in articles
                ]
            }
        }
    )


def _require_org_or_sys_admin(user):
    if not RoleGrant.objects.filter(
        user=user, role__in=["organization_manager", "system_admin"]
    ).exists():
        raise PermissionDenied("조직·사용자 관리 권한이 필요합니다.")


class CompanySchema(StrictSerializer):
    code = serializers.CharField(max_length=20)
    name = serializers.CharField(max_length=80)
    active = serializers.BooleanField(required=False, default=True)


class OrgManageSchema(StrictSerializer):
    company_id = serializers.UUIDField()
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=80)


class OrgUpdateSchema(StrictSerializer):
    name = serializers.CharField(max_length=80, required=False)
    parent_id = serializers.UUIDField(required=False, allow_null=True)


class EmployeeEditSchema(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=80)
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    employment_status = serializers.ChoiceField(choices=Employee.EMPLOYMENT_STATUSES)
    organization_id = serializers.UUIDField()


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def companies(request):
    _require_org_or_sys_admin(request.user)
    if request.method == "GET":
        ensure_default_companies()
        qs = Company.objects.filter(active=True)
        rows = sorted(
            [{"id": str(c.id), "code": c.code, "name": c.name, "active": c.active} for c in qs],
            key=lambda c: _company_sort_key(c["code"]),
        )
        return Response({"data": rows})
    data = parse(CompanySchema, request.data)
    code = data["code"].strip()
    if Company.objects.filter(code__iexact=code).exists():
        raise ValidationError({"code": "이미 존재하는 법인 코드입니다."})
    with transaction.atomic():
        company = Company.objects.create(code=code, name=data["name"].strip(), active=data["active"])
        Organization.objects.get_or_create(company=company, parent=None, name=code)
        team, _ = SupportTeam.objects.get_or_create(name=f"{code} IT 지원팀")
        team.companies.add(company)
        AuditEvent.objects.create(
            actor=request.user,
            company=company,
            action="company.created",
            data={"code": company.code, "name": company.name},
        )
    return Response(
        {"data": {"id": str(company.id), "code": company.code, "name": company.name, "active": company.active}},
        status=201,
    )


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def company_detail(request, company_id):
    _require_org_or_sys_admin(request.user)
    company = get_object_or_404(Company, pk=company_id)
    if request.method == "DELETE":
        if (
            Employee.objects.filter(company=company).exists()
            or Asset.objects.filter(company=company).exists()
            or Ticket.objects.filter(company=company).exists()
        ):
            raise services.Conflict("소속 직원·자산·티켓이 있는 법인은 삭제할 수 없습니다.")
        Organization.objects.filter(company=company).delete()
        company.delete()
        return Response(status=204)
    if "code" in request.data:
        new_code = str(request.data["code"]).strip()[:20]
        if new_code and Company.objects.filter(code__iexact=new_code).exclude(pk=company.pk).exists():
            raise ValidationError({"code": "이미 존재하는 법인 코드입니다."})
        if new_code:
            company.code = new_code
    if "name" in request.data:
        company.name = str(request.data["name"]).strip()[:80] or company.name
    if "active" in request.data:
        company.active = bool(request.data["active"])
    company.save()
    AuditEvent.objects.create(
        actor=request.user,
        company=company,
        action="company.updated",
        data={"code": company.code, "name": company.name, "active": company.active},
    )
    return Response(
        {"data": {"id": str(company.id), "code": company.code, "name": company.name, "active": company.active}}
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def org_create(request):
    _require_org_or_sys_admin(request.user)
    data = parse(OrgManageSchema, request.data)
    if RoleGrant.objects.filter(
        user=request.user,
        role__in=["organization_manager", "system_admin"],
        scope_type="GLOBAL",
        company__isnull=True,
    ).exists():
        company_qs = Company.objects.filter(active=True)
    else:
        company_qs = Company.objects.filter(
            active=True,
            id__in=RoleGrant.objects.filter(
                user=request.user, role="organization_manager", scope_type="COMPANY"
            ).values("company_id"),
        )
    company = get_object_or_404(company_qs, pk=data["company_id"])
    parent = None
    if data.get("parent_id"):
        parent = get_object_or_404(Organization, pk=data["parent_id"], company=company)
    name = data["name"].strip()
    if Organization.objects.filter(company=company, parent=parent, name=name).exists():
        raise ValidationError({"name": "같은 위치에 동일한 부서명이 이미 있습니다."})
    org = Organization.objects.create(
        company=company, parent=parent, name=name, external_source="manual"
    )
    AuditEvent.objects.create(
        actor=request.user,
        company=company,
        action="organization.created",
        data={"organization_id": str(org.id), "name": org.name},
    )
    return Response(
        {
            "data": {
                "id": str(org.id),
                "name": org.name,
                "company": company.code,
                "company_id": str(company.id),
                "parent_id": str(org.parent_id) if org.parent_id else None,
            }
        },
        status=201,
    )


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAuthenticated])
def org_detail(request, org_id):
    _require_org_or_sys_admin(request.user)
    org = get_object_or_404(policies.organizations_visible(request.user), pk=org_id)
    if request.method == "DELETE":
        if (
            Organization.objects.filter(parent=org).exists()
            or Employee.objects.filter(organization=org).exists()
            or Asset.objects.filter(organization=org).exists()
        ):
            raise services.Conflict("하위 부서·소속 직원 또는 연결된 자산이 있어 삭제할 수 없습니다.")
        org.delete()
        AuditEvent.objects.create(
            actor=request.user,
            company=org.company,
            action="organization.deleted",
            data={"name": org.name},
        )
        return Response(status=204)
    data = parse(OrgUpdateSchema, request.data)
    if "name" in data:
        org.name = data["name"].strip()
    if "parent_id" in data:
        pid = data["parent_id"]
        if pid:
            if str(pid) == str(org.id):
                raise ValidationError({"parent_id": "자기 자신을 상위 부서로 지정할 수 없습니다."})
            parent = get_object_or_404(Organization, pk=pid, company=org.company)
            cursor = parent
            while cursor:
                if cursor.pk == org.pk:
                    raise ValidationError({"parent_id": "하위 부서를 상위 부서로 지정할 수 없습니다."})
                cursor = cursor.parent
            org.parent = parent
        else:
            org.parent = None
    org.version += 1
    org.save()
    AuditEvent.objects.create(
        actor=request.user,
        company=org.company,
        action="organization.updated",
        data={"organization_id": str(org.id), "name": org.name},
    )
    return Response(
        {
            "data": {
                "id": str(org.id),
                "name": org.name,
                "company": org.company.code,
                "company_id": str(org.company_id),
                "parent_id": str(org.parent_id) if org.parent_id else None,
            }
        }
    )


@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def employee_update(request, employee_id):
    from .ldap_department import sync_employee_profile_to_ldap

    _require_org_or_sys_admin(request.user)
    data = parse(EmployeeEditSchema, request.data)
    with transaction.atomic():
        employee = get_object_or_404(
            policies.employees_visible(request.user, role="organization_manager").select_for_update(of=("self",)),
            pk=employee_id,
        )
        services.require_version(employee, data["expected_version"])
        org = get_object_or_404(
            policies.organizations_visible(request.user), pk=data["organization_id"]
        )
        employee.name = data["name"].strip()
        employee.email = (data.get("email") or "").strip().lower()
        employee.employment_status = data["employment_status"]
        employee.active = data["employment_status"] == "ACTIVE"
        employee.company = org.company
        employee.organization = org
        employee.version += 1
        employee.save()
        if employee.user_id:
            user = employee.user
            user.is_active = employee.active
            if employee.email:
                user.email = employee.email
            user.save(update_fields=["is_active", "email"])
        AuditEvent.objects.create(
            actor=request.user,
            company=employee.company,
            action="employee.profile_updated",
            data={
                "employee_id": str(employee.id),
                "name": employee.name,
                "employment_status": employee.employment_status,
                "organization_id": str(org.id),
            },
        )
    ldap_sync = sync_employee_profile_to_ldap(employee, actor=request.user)
    return Response(
        {
            "data": {
                "id": str(employee.id),
                "name": employee.name,
                "email": employee.email,
                "active": employee.active,
                "employment_status": employee.employment_status,
                "employment_status_label": employee.get_employment_status_display(),
                "company": employee.company.code,
                "company_id": str(employee.company_id),
                "organization": employee.organization.name,
                "organization_id": str(employee.organization_id),
                "version": employee.version,
                "ldap_sync": ldap_sync,
            }
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def uncollected_assets(request):
    if not RoleGrant.objects.filter(
        user=request.user, role__in=["asset_manager", "support_agent"]
    ).exists():
        raise PermissionDenied("자산 점검 권한이 필요합니다.")
    qs = (
        AssetAssignment.objects.filter(returned_at__isnull=True)
        .filter(Q(employee__employment_status="RESIGNED") | Q(employee__active=False))
        .exclude(asset__status="IN_STOCK")
        .filter(
            asset__in=Asset.objects.filter(
                policies.company_scope(request.user, "asset_manager")
            )
        )
        .select_related("asset", "asset__company", "employee", "employee__organization")
        .order_by("asset__company__code", "asset__number")
    )
    return Response(
        {
            "data": [
                {
                    "assignment_id": str(item.id),
                    "asset_id": str(item.asset_id),
                    "number": item.asset.number,
                    "category": item.asset.category,
                    "model": item.asset.model,
                    "company": item.asset.company.code,
                    "status": item.asset.status,
                    "status_label": item.asset.get_status_display(),
                    "version": item.asset.version,
                    "employee_id": str(item.employee_id),
                    "employee_name": item.employee.name,
                    "employee_status": item.employee.get_employment_status_display(),
                    "organization": item.employee.organization.name,
                    "assigned_at": item.assigned_at.isoformat(),
                }
                for item in qs
            ]
        }
    )
