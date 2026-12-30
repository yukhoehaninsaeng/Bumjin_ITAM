from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from .models import (
    Asset,
    AuditEvent,
    CannedResponse,
    ChangeRequest,
    ChangeSequence,
    Company,
    PortalArticle,
    Problem,
    ProblemSequence,
    RoleGrant,
    RoutingRule,
    ServiceCatalogItem,
    SupportTeam,
    Ticket,
    TicketApproval,
    TicketMessage,
    TicketSubTask,
)
from .policies import company_scope, tickets_visible
from .services import Conflict, require_version


def _has_role(user, role, company_id=None):
    qs = RoleGrant.objects.filter(user=user, role=role)
    if company_id:
        qs = qs.filter(Q(scope_type="GLOBAL", company__isnull=True) | Q(company_id=company_id))
    return qs.exists()


def validate_catalog_payload(catalog_item, catalog_data):
    """Validate submitted catalog_data against ServiceCatalogItem.form_schema."""
    if catalog_data is None:
        catalog_data = {}
    if not isinstance(catalog_data, dict):
        raise ValidationError({"catalog_data": "카탈로그 입력값은 객체여야 합니다."})
    schema = catalog_item.form_schema or []
    cleaned = {}
    errors = {}
    for field in schema:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name", "")).strip()
        if not name:
            continue
        label = field.get("label") or name
        required = bool(field.get("required"))
        val = catalog_data.get(name, "")
        if isinstance(val, str):
            val = val.strip()
        if required and (val is None or val == "" or val == []):
            errors[name] = f"{label} 항목은 필수입니다."
            continue
        options = field.get("options")
        if options and val not in ("", None) and val not in options:
            errors[name] = f"{label} 값이 올바르지 않습니다."
            continue
        if val not in ("", None):
            cleaned[name] = val
    if errors:
        raise ValidationError({"catalog_data": errors})
    return cleaned


def create_ticket_approvals(ticket, catalog_item):
    """Create TicketApproval records from ServiceCatalogItem.approval_steps."""
    steps = catalog_item.approval_steps or []
    created = []
    User = get_user_model()
    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            continue
        step_name = str(step.get("name") or f"{idx}단계 승인").strip()[:120]
        approver_role = str(step.get("approver_role") or "").strip()[:40]
        approver = None
        approver_id = step.get("approver_user_id")
        if approver_id:
            approver = User.objects.filter(pk=approver_id, is_active=True).first()
        created.append(
            TicketApproval.objects.create(
                ticket=ticket,
                step_order=int(step.get("step_order") or idx),
                step_name=step_name,
                approver_role=approver_role,
                approver=approver,
            )
        )
    return created


def apply_routing_rules(ticket):
    """Evaluate active RoutingRule records and auto-assign team/assignee/priority."""
    rules = (
        RoutingRule.objects.filter(is_active=True)
        .filter(Q(company__isnull=True) | Q(company=ticket.company))
        .select_related("target_team", "target_assignee")
        .order_by("priority_order", "name")
    )
    haystack = f"{ticket.title}\n{ticket.body}".lower()
    for rule in rules:
        if rule.ticket_type and rule.ticket_type != ticket.type:
            continue
        if rule.category and rule.category != ticket.category:
            continue
        if rule.keyword and rule.keyword.lower() not in haystack:
            continue
        changed_fields = []
        if rule.target_team and rule.target_team.active:
            if rule.target_team.companies.filter(pk=ticket.company_id).exists():
                ticket.team = rule.target_team
                changed_fields.append("team")
        if rule.target_assignee and rule.target_assignee.is_active:
            if ticket.team.members.filter(pk=rule.target_assignee_id).exists():
                ticket.assignee = rule.target_assignee
                changed_fields.append("assignee")
        if rule.set_priority and rule.set_priority in dict(Ticket.PRIORITIES):
            ticket.priority = rule.set_priority
            changed_fields.append("priority")
        if changed_fields:
            ticket.save(update_fields=changed_fields)
        return rule
    return None


@transaction.atomic
def decide_approval(user, ticket_id, approval_id, decision, comment=""):
    ticket = tickets_visible(user).select_for_update(of=("self",)).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    approval = (
        TicketApproval.objects.select_for_update()
        .filter(pk=approval_id, ticket=ticket)
        .first()
    )
    if not approval:
        raise NotFound()
    if approval.status != "PENDING":
        raise Conflict("이미 처리된 승인 단계입니다.")
    # Enforce sequential step order: previous steps must be APPROVED or SKIPPED
    prior_pending = ticket.approvals.filter(
        step_order__lt=approval.step_order, status="PENDING"
    ).exists()
    if prior_pending:
        raise Conflict("이전 승인 단계가 아직 완료되지 않았습니다.")
    if approval.approver_id and approval.approver_id != user.pk and not _has_role(user, "system_admin", ticket.company_id):
        raise PermissionDenied("지정된 승인자가 아닙니다.")
    if approval.approver_role and not (
        _has_role(user, approval.approver_role, ticket.company_id)
        or _has_role(user, "system_admin", ticket.company_id)
    ):
        raise PermissionDenied("승인 권한이 없습니다.")
    if decision not in ("APPROVED", "REJECTED"):
        raise ValidationError({"status": "APPROVED 또는 REJECTED만 가능합니다."})
    approval.status = decision
    approval.decided_by = user
    approval.decided_at = timezone.now()
    approval.comment = (comment or "").strip()
    approval.save()

    AuditEvent.objects.create(
        actor=user,
        company=ticket.company,
        ticket=ticket,
        action=f"ticket.approval.{decision.lower()}",
        data={
            "approval_id": str(approval.id),
            "step_name": approval.step_name,
            "comment": approval.comment,
        },
    )
    TicketMessage.objects.create(
        ticket=ticket,
        author=user,
        internal=True,
        body=f"[승인 {approval.get_status_display()}] {approval.step_name}"
        + (f" — {approval.comment}" if approval.comment else ""),
    )
    if decision == "REJECTED":
        ticket.approvals.filter(step_order__gt=approval.step_order, status="PENDING").update(
            status="SKIPPED"
        )
    ticket.version += 1
    ticket.save(update_fields=["version", "updated_at"])
    return approval


@transaction.atomic
def create_subtask(user, ticket_id, data):
    ticket = tickets_visible(user).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    team = None
    if data.get("team_id"):
        team = SupportTeam.objects.filter(
            pk=data["team_id"], companies=ticket.company, active=True
        ).first()
        if not team:
            raise ValidationError({"team_id": "유효한 지원팀을 선택하세요."})
    assignee = None
    if data.get("assignee_id"):
        assignee = get_user_model().objects.filter(pk=data["assignee_id"], is_active=True).first()
        if not assignee:
            raise ValidationError({"assignee_id": "유효한 담당자를 선택하세요."})
    max_order = ticket.subtasks.count()
    subtask = TicketSubTask.objects.create(
        ticket=ticket,
        title=data["title"].strip(),
        description=(data.get("description") or "").strip(),
        team=team,
        assignee=assignee,
        sort_order=data.get("sort_order", max_order + 1),
        due_at=data.get("due_at"),
        created_by=user,
    )
    AuditEvent.objects.create(
        actor=user,
        company=ticket.company,
        ticket=ticket,
        action="ticket.subtask.created",
        data={"subtask_id": str(subtask.id), "title": subtask.title},
    )
    return subtask


@transaction.atomic
def update_subtask(user, ticket_id, subtask_id, data):
    ticket = tickets_visible(user).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    subtask = TicketSubTask.objects.select_for_update().filter(pk=subtask_id, ticket=ticket).first()
    if not subtask:
        raise NotFound()
    if "title" in data:
        subtask.title = data["title"].strip()
    if "description" in data:
        subtask.description = (data["description"] or "").strip()
    if "status" in data:
        new_status = data["status"]
        if new_status not in dict(TicketSubTask.STATES):
            raise ValidationError({"status": "유효하지 않은 상태입니다."})
        subtask.status = new_status
        subtask.completed_at = timezone.now() if new_status == "DONE" else None
    if "team_id" in data:
        subtask.team_id = data["team_id"]
    if "assignee_id" in data:
        subtask.assignee_id = data["assignee_id"]
    subtask.save()
    AuditEvent.objects.create(
        actor=user,
        company=ticket.company,
        ticket=ticket,
        action="ticket.subtask.updated",
        data={"subtask_id": str(subtask.id), "status": subtask.status},
    )
    return subtask


@transaction.atomic
def delete_subtask(user, ticket_id, subtask_id):
    ticket = tickets_visible(user).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    subtask = TicketSubTask.objects.filter(pk=subtask_id, ticket=ticket).first()
    if not subtask:
        raise NotFound()
    title = subtask.title
    subtask.delete()
    AuditEvent.objects.create(
        actor=user,
        company=ticket.company,
        ticket=ticket,
        action="ticket.subtask.deleted",
        data={"title": title},
    )


@transaction.atomic
def create_problem(user, data):
    company = Company.objects.filter(pk=data["company_id"], active=True).filter(
        Q(pk__in=Company.objects.filter(
            id__in=RoleGrant.objects.filter(user=user, role="support_agent", scope_type="COMPANY").values("company_id")
        ))
        | Q(pk__in=Company.objects.all() if _has_role(user, "support_agent") and RoleGrant.objects.filter(user=user, role="support_agent", scope_type="GLOBAL").exists() else [])
    ).first()
    if not company:
        raise PermissionDenied("해당 법인에 문제를 등록할 권한이 없습니다.")
    seq = ProblemSequence.objects.create()
    problem_number = f"PRB-{seq.id:06d}"
    owner = None
    if data.get("owner_id"):
        owner = get_user_model().objects.filter(pk=data["owner_id"], is_active=True).first()
    problem = Problem.objects.create(
        sequence=seq,
        problem_number=problem_number,
        company=company,
        title=data["title"].strip(),
        description=(data.get("description") or "").strip(),
        priority=data.get("priority", "NORMAL"),
        root_cause=(data.get("root_cause") or "").strip(),
        workaround=(data.get("workaround") or "").strip(),
        known_error=bool(data.get("known_error", False)),
        owner=owner or user,
        created_by=user,
    )
    if data.get("ticket_ids"):
        linked_tickets = tickets_visible(user).filter(pk__in=data["ticket_ids"], company=company)
        problem.tickets.set(linked_tickets)
    if data.get("asset_ids"):
        linked_assets = Asset.objects.filter(pk__in=data["asset_ids"], company=company)
        problem.assets.set(linked_assets)
    AuditEvent.objects.create(
        actor=user,
        company=company,
        action="problem.created",
        data={"problem_id": str(problem.id), "problem_number": problem.problem_number},
    )
    return problem


@transaction.atomic
def update_problem(user, problem_id, data):
    problem = (
        Problem.objects.select_for_update()
        .filter(company_scope(user, "support_agent"), pk=problem_id)
        .first()
    )
    if not problem:
        raise NotFound()
    require_version(problem, data.get("expected_version"))
    for field in ("title", "description", "root_cause", "workaround"):
        if field in data:
            setattr(problem, field, (data[field] or "").strip())
    if "priority" in data:
        problem.priority = data["priority"]
    if "known_error" in data:
        problem.known_error = bool(data["known_error"])
    if "status" in data:
        problem.status = data["status"]
        if data["status"] == "KNOWN_ERROR":
            problem.known_error = True
        if data["status"] in ("RESOLVED", "CLOSED") and not problem.resolved_at:
            problem.resolved_at = timezone.now()
    if "owner_id" in data:
        problem.owner_id = data["owner_id"]
    if "ticket_ids" in data:
        linked = tickets_visible(user).filter(pk__in=data["ticket_ids"], company=problem.company)
        problem.tickets.set(linked)
    if "asset_ids" in data:
        linked_assets = Asset.objects.filter(pk__in=data["asset_ids"], company=problem.company)
        problem.assets.set(linked_assets)
    problem.version += 1
    problem.save()
    AuditEvent.objects.create(
        actor=user,
        company=problem.company,
        action="problem.updated",
        data={"problem_id": str(problem.id), "status": problem.status},
    )
    return problem


@transaction.atomic
def create_change(user, data):
    company = Company.objects.filter(pk=data["company_id"], active=True).filter(
        Q(pk__in=Company.objects.filter(
            id__in=RoleGrant.objects.filter(user=user, role="support_agent", scope_type="COMPANY").values("company_id")
        ))
        | Q(pk__in=Company.objects.all() if RoleGrant.objects.filter(user=user, role="support_agent", scope_type="GLOBAL").exists() else [])
    ).first()
    if not company:
        raise PermissionDenied("해당 법인에 변경 요청을 등록할 권한이 없습니다.")
    seq = ChangeSequence.objects.create()
    change_number = f"CHG-{seq.id:06d}"
    change = ChangeRequest.objects.create(
        sequence=seq,
        change_number=change_number,
        company=company,
        title=data["title"].strip(),
        description=(data.get("description") or "").strip(),
        change_type=data.get("change_type", "NORMAL"),
        risk_level=data.get("risk_level", "LOW"),
        implementation_plan=(data.get("implementation_plan") or "").strip(),
        rollback_plan=(data.get("rollback_plan") or "").strip(),
        impact_analysis=(data.get("impact_analysis") or "").strip(),
        scheduled_start=data.get("scheduled_start"),
        scheduled_end=data.get("scheduled_end"),
        requester=user,
    )
    if data.get("ticket_ids"):
        change.related_tickets.set(tickets_visible(user).filter(pk__in=data["ticket_ids"], company=company))
    if data.get("problem_ids"):
        change.related_problems.set(Problem.objects.filter(pk__in=data["problem_ids"], company=company))
    if data.get("asset_ids"):
        change.assets.set(Asset.objects.filter(pk__in=data["asset_ids"], company=company))
    AuditEvent.objects.create(
        actor=user,
        company=company,
        action="change.created",
        data={"change_id": str(change.id), "change_number": change.change_number},
    )
    return change


CHANGE_TRANSITIONS = {
    "DRAFT": {"PENDING_CAB", "CANCELLED"},
    "PENDING_CAB": {"APPROVED", "DRAFT", "CANCELLED"},
    "APPROVED": {"SCHEDULED", "IMPLEMENTING", "CANCELLED"},
    "SCHEDULED": {"IMPLEMENTING", "CANCELLED"},
    "IMPLEMENTING": {"COMPLETED", "FAILED", "ROLLED_BACK"},
    "FAILED": {"ROLLED_BACK", "IMPLEMENTING"},
}


def find_schedule_conflicts(change):
    if not change.scheduled_start or not change.scheduled_end:
        return []
    overlapping = (
        ChangeRequest.objects.filter(
            company=change.company,
            status__in=["SCHEDULED", "IMPLEMENTING"],
            scheduled_start__lt=change.scheduled_end,
            scheduled_end__gt=change.scheduled_start,
        )
        .exclude(pk=change.pk)
        .values("id", "change_number", "title", "scheduled_start", "scheduled_end")
    )
    return list(overlapping)


@transaction.atomic
def transition_change(user, change_id, data):
    change = (
        ChangeRequest.objects.select_for_update()
        .filter(company_scope(user, "support_agent"), pk=change_id)
        .first()
    )
    if not change:
        raise NotFound()
    require_version(change, data.get("expected_version"))
    target = data["status"]
    allowed = CHANGE_TRANSITIONS.get(change.status, set())
    if target not in allowed:
        raise Conflict(f"현재 상태({change.get_status_display()})에서 {target}(으)로 전환할 수 없습니다.")
    if target == "APPROVED":
        if not (_has_role(user, "system_admin", change.company_id) or _has_role(user, "support_agent", change.company_id)):
            raise PermissionDenied("CAB 승인 권한이 없습니다.")
        change.cab_approver = user
        change.cab_approved_at = timezone.now()
        change.cab_comment = (data.get("comment") or "").strip()
    if target == "SCHEDULED":
        if data.get("scheduled_start"):
            change.scheduled_start = data["scheduled_start"]
        if data.get("scheduled_end"):
            change.scheduled_end = data["scheduled_end"]
        if not change.scheduled_start or not change.scheduled_end:
            raise ValidationError({"scheduled_start": "작업 시작/종료 일시를 입력하세요."})
        if change.scheduled_end <= change.scheduled_start:
            raise ValidationError({"scheduled_end": "종료 일시는 시작 일시 이후여야 합니다."})
    change.status = target
    change.version += 1
    change.save()
    AuditEvent.objects.create(
        actor=user,
        company=change.company,
        action=f"change.transition.{target.lower()}",
        data={"change_id": str(change.id), "comment": (data.get("comment") or "").strip()},
    )
    return change


@transaction.atomic
def convert_ticket_to_article(user, ticket_id):
    ticket = tickets_visible(user).filter(pk=ticket_id).first()
    if not ticket:
        raise NotFound()
    public_replies = list(
        ticket.messages.filter(internal=False).order_by("created_at").values_list("body", flat=True)
    )
    body_parts = [f"## 문의 / 증상\n{ticket.body}"]
    if public_replies:
        body_parts.append("## 해결 / 안내 내용\n" + "\n\n---\n\n".join(public_replies))
    article = PortalArticle.objects.create(
        kind="HELP",
        title=f"[FAQ] {ticket.title}"[:200],
        body="\n\n".join(body_parts),
        status="DRAFT",
        company=ticket.company,
        category=ticket.category,
        source_ticket=ticket,
        created_by=user,
        updated_by=user,
    )
    AuditEvent.objects.create(
        actor=user,
        company=ticket.company,
        ticket=ticket,
        action="ticket.converted_to_kb",
        data={"article_id": str(article.id)},
    )
    return article


def suggest_kb_articles(company, query_text, category=""):
    """Return top matching PUBLISHED HELP articles for ticket deflection."""
    qs = PortalArticle.objects.filter(kind="HELP", status="PUBLISHED").filter(
        Q(company__isnull=True) | Q(company=company)
    )
    if category:
        qs = qs.filter(Q(category="") | Q(category=category))
    terms = [t.strip() for t in (query_text or "").split() if len(t.strip()) >= 2][:6]
    if not terms:
        return []
    q_filter = Q()
    for term in terms:
        q_filter |= Q(title__icontains=term) | Q(body__icontains=term)
    return list(qs.filter(q_filter).order_by("-pinned", "sort_order", "-published_at")[:5])
