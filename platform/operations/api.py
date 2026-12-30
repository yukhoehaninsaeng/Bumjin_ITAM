from datetime import timedelta
import io
import json
from pathlib import Path
import zipfile
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler
from . import policies, serializers, services
from .auth import (
    ApiSessionAuthentication,
    DesktopNotifierTokenAuthentication,
    create_desktop_notifier_token,
)
from .models import (
    Asset,
    AssetAssignment,
    Attachment,
    AuditEvent,
    Employee,
    MaintenanceContract,
    Organization,
    Ticket,
    TicketMessage,
    UploadDraft,
)
from .uploads import MAX_FILES, validate_upload
from .transactions import read_snapshot
from .runtime_settings import (
    display_timezone,
    resolve_ticket_category,
    resolve_ticket_priority,
    resolve_ticket_type,
    ticket_categories,
    ticket_numbering,
    ticket_priorities,
    ticket_types,
)
from .ldap_department import sync_state


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is not None:
        details = response.data
        response.data = {
            "error": {
                "code": getattr(exc, "default_code", "error"),
                "message": (
                    str(details.get("detail", "입력 내용을 확인하세요."))
                    if isinstance(details, dict)
                    else str(details)
                ),
                "fields": details if isinstance(details, dict) and "detail" not in details else {},
            }
        }
    return response


def parse(schema, data):
    result = schema(data=data)
    result.is_valid(raise_exception=True)
    return result.validated_data


def file_json(file):
    return {
        "id": str(file.id),
        "name": file.name,
        "size": file.size,
        "media_type": file.media_type,
        "is_image": file.is_image,
        "url": f"/api/v1/files/{file.id}/download",
    }


def ticket_notice_text(action, data, actor):
    if action == "ticket.claimed":
        return f"담당자가 {actor or '담당자'}님으로 배정되어 처리를 시작합니다."
    after = (data or {}).get("after")
    before = (data or {}).get("before")
    if after == "RESOLVED":
        return "해당 문의가 처리 완료(해결)되었습니다. 해결 내용을 확인하신 뒤 해결 확인을 진행하면 티켓이 종료됩니다."
    if after == "CLOSED":
        return "해당 문의가 해결되어 티켓이 종료됩니다."
    if after == "WAITING_REQUESTER":
        return "담당자가 요청자에게 추가 확인을 요청했습니다. 아래 채팅창에 답변이나 화면 캡처를 남겨주세요."
    if after == "WAITING_VENDOR":
        return "외부 업체 확인 대기 상태로 변경되었습니다."
    if after == "CANCELLED":
        return "해당 문의가 취소되어 티켓이 종료됩니다."
    if after == "IN_PROGRESS":
        return (
            "문의 처리가 다시 재개되었습니다."
            if before in ("RESOLVED", "CLOSED")
            else "담당자가 문의 처리를 진행하고 있습니다."
        )
    return "문의 처리 상태가 변경되었습니다."


def ticket_json(ticket, *, detail=False, portal=False, as_of=None, viewer=None):
    cat_info = resolve_ticket_category(ticket.category) or {
        "code": ticket.category,
        "name": ticket.category,
    }
    type_info = resolve_ticket_type(ticket.type) or {
        "code": ticket.type,
        "name": ticket.type,
    }
    priority_info = resolve_ticket_priority(ticket.priority) or {
        "code": ticket.priority,
        "name": ticket.priority,
    }
    result = {
        "id": str(ticket.id),
        "number": ticket.number,
        "title": ticket.title,
        "category": ticket.category,
        "category_code": cat_info["code"],
        "category_label": cat_info["name"],
        "type": ticket.type,
        "type_label": type_info["name"],
        "status": ticket.status,
        "status_label": ticket.get_status_display(),
        "priority": ticket.priority,
        "priority_label": priority_info["name"],
        "requester": ticket.requester_snapshot,
        "team": ticket.team.name,
        "assignee": services.actor_name(ticket.assignee) if ticket.assignee_id else "미배정",
        "created_at": ticket.created_at.isoformat(),
        "due_at": ticket.due_at.isoformat() if ticket.due_at else None,
        "overdue": ticket.status in policies.OPEN_STATES
        and ticket.due_at is not None
        and ticket.due_at < (as_of or timezone.now()),
        "version": ticket.version,
    }
    if detail:
        messages = ticket.messages.select_related("author").prefetch_related("attachments")
        if portal:
            messages = messages.filter(internal=False)
        requester_user_id = ticket.requester.user_id
        notices = []
        for e in ticket.events.select_related("actor"):
            if e.action in ("ticket.claimed", "ticket.transitioned"):
                actor = services.actor_name(e.actor) if e.actor_id else "시스템"
                notices.append(
                    {
                        "id": f"notice-{e.id}",
                        "kind": "claimed" if e.action == "ticket.claimed" else "transition",
                        "status": (
                            "IN_PROGRESS"
                            if e.action == "ticket.claimed"
                            else (e.data or {}).get("after", "")
                        ),
                        "actor": actor,
                        "text": ticket_notice_text(e.action, e.data, actor),
                        "created_at": e.created_at.isoformat(),
                    }
                )
        result.update(
            body=ticket.body,
            type=ticket.type,
            category=ticket.category,
            messages=[
                {
                    "id": str(m.id),
                    "body": m.body,
                    "author": services.actor_name(m.author),
                    "author_role": (
                        "requester"
                        if requester_user_id and m.author_id == requester_user_id
                        else "agent"
                    ),
                    "author_role_label": (
                        "문의자"
                        if requester_user_id and m.author_id == requester_user_id
                        else "IT 담당자"
                    ),
                    "is_mine": bool(viewer and m.author_id == viewer.pk),
                    "created_at": m.created_at.isoformat(),
                    "attachments": [file_json(f) for f in m.attachments.all()],
                    **({} if portal else {"internal": m.internal}),
                }
                for m in messages
            ],
            notices=notices,
            attachments=[
                file_json(f) for f in ticket.attachments.filter(message__isnull=True)
            ],
        )
        assets = (
            policies.assets_visible(ticket.requester.user, portal=True)
            if portal and ticket.requester.user_id
            else ticket.assets.all()
        )
        result["assets"] = [
            {"id": str(a.id), "number": a.number, "model": a.model}
            for a in ticket.assets.filter(pk__in=assets.values("pk"))
        ]
        if not portal:
            result["events"] = [
                {"action": e.action, "created_at": e.created_at.isoformat(), "data": e.data}
                for e in ticket.events.all()
            ]
            result["subtasks"] = [
                {
                    "id": str(st.id),
                    "title": st.title,
                    "description": st.description,
                    "status": st.status,
                    "status_label": st.get_status_display(),
                    "team": st.team.name if st.team_id else None,
                    "team_id": str(st.team_id) if st.team_id else None,
                    "assignee": services.actor_name(st.assignee) if st.assignee_id else "미배정",
                    "assignee_id": st.assignee_id,
                    "sort_order": st.sort_order,
                    "completed_at": st.completed_at.isoformat() if st.completed_at else None,
                }
                for st in ticket.subtasks.select_related("team", "assignee").all()
            ]
            result["linked_problems"] = [
                {
                    "id": str(p.id),
                    "problem_number": p.problem_number,
                    "title": p.title,
                    "status": p.status,
                    "status_label": p.get_status_display(),
                }
                for p in ticket.problems.all()
            ]
            result["linked_changes"] = [
                {
                    "id": str(c.id),
                    "change_number": c.change_number,
                    "title": c.title,
                    "status": c.status,
                    "status_label": c.get_status_display(),
                }
                for c in ticket.change_requests.all()
            ]
            result["kb_articles"] = [
                {
                    "id": str(a.id),
                    "title": a.title,
                    "status": a.status,
                    "status_label": a.get_status_display(),
                }
                for a in ticket.kb_articles.all()
            ]
        result["catalog_item"] = (
            {
                "id": str(ticket.catalog_item.id),
                "code": ticket.catalog_item.code,
                "name": ticket.catalog_item.name,
                "form_schema": ticket.catalog_item.form_schema,
            }
            if ticket.catalog_item_id
            else None
        )
        result["catalog_data"] = ticket.catalog_data or {}
        result["approvals"] = [
            {
                "id": str(ap.id),
                "step_order": ap.step_order,
                "step_name": ap.step_name,
                "approver_role": ap.approver_role,
                "status": ap.status,
                "status_label": ap.get_status_display(),
                "decided_by": services.actor_name(ap.decided_by) if ap.decided_by_id else None,
                "decided_at": ap.decided_at.isoformat() if ap.decided_at else None,
                "comment": ap.comment,
            }
            for ap in ticket.approvals.select_related("decided_by").all()
        ]
    return result


def asset_grade(asset):
    from datetime import date
    meta = asset.legacy_data or {}
    raw = meta.get("purchase_date") or meta.get("manufacture_date") or ""
    try:
        acquired = date.fromisoformat(str(raw)[:10])
        years = (date.today() - acquired).days / 365.25
        return "C" if years >= 5 else "B" if years >= 3 else "A"
    except (ValueError, TypeError):
        return meta.get("grade") or "미확인"


def asset_json(asset):
    if hasattr(asset, "active_assignments"):
        assignment = asset.active_assignments[0] if asset.active_assignments else None
    else:
        assignment = (
            asset.assignments.filter(returned_at__isnull=True).select_related("employee").first()
        )
    return {
        "id": str(asset.id),
        "number": asset.number,
        "category": asset.category,
        "grade": asset_grade(asset),
        "specification": " · ".join(filter(None, [(asset.legacy_data or {}).get("ram"), (asset.legacy_data or {}).get("ssd")])) if asset.category == "PC" else (asset.legacy_data or {}).get("size", ""),
        "maker": asset.maker,
        "model": asset.model,
        "serial": asset.serial,
        "status": asset.status,
        "status_label": asset.get_status_display(),
        "company": asset.company.code,
        "organization": asset.organization.name,
        "organization_id": str(asset.organization_id),
        "version": asset.version,
        "user": assignment.employee.name if assignment and assignment.employee else "미배정 / 공용",
    }


def maintenance_json(contract):
    remaining = (contract.ends_on - timezone.localdate()).days if contract.ends_on else None
    return {
        "id": str(contract.id),
        "company": contract.company.code,
        "organization": contract.organization.name if contract.organization else "",
        "organization_id": str(contract.organization_id) if contract.organization_id else "",
        "vendor": contract.vendor,
        "service": contract.service,
        "quantity": contract.quantity,
        "period": contract.period,
        "starts_on": contract.starts_on.isoformat() if contract.starts_on else "",
        "ends_on": contract.ends_on.isoformat() if contract.ends_on else "",
        "remaining": remaining,
        "costs": contract.costs or {},
        "contact": contract.contact,
        "note": contract.note,
        "active": contract.active,
        "version": contract.version,
    }


def paginate(request, qs, render):
    try:
        page = max(1, int(request.query_params.get("page", "1")))
        size = min(100, max(1, int(request.query_params.get("page_size", "30"))))
    except (TypeError, ValueError):
        raise ValidationError("페이지 값이 올바르지 않습니다.")
    total = qs.count()
    return Response(
        {
            "data": [render(o) for o in qs[(page - 1) * size : page * size]],
            "meta": {"page": page, "page_size": size, "total": total},
        }
    )


DEFAULT_COMPANY_ORDER = ["BJE", "BJC", "BJM", "BJIA", "BJV", "BEI", "BJAM", "HBJ", "기타"]


def ensure_default_companies():
    from .models import Company, DEFAULT_COMPANIES

    existing = set(Company.objects.values_list("code", flat=True))
    missing = [
        Company(code=code, name=name, active=True)
        for code, name in DEFAULT_COMPANIES
        if code not in existing
    ]
    if missing:
        Company.objects.bulk_create(missing, ignore_conflicts=True)


def _company_sort_key(code):
    try:
        return (0, DEFAULT_COMPANY_ORDER.index(code), code)
    except ValueError:
        return (1, 999, code)


@api_view(["GET"])
def me(request):
    from .models import Company

    ensure_default_companies()
    employee = policies.employee_for(request.user)
    all_companies = sorted(
        Company.objects.filter(active=True).values("id", "code", "name"),
        key=lambda c: _company_sort_key(c["code"]),
    )
    return Response(
        {
            "data": {
                "username": request.user.username,
                "time_zone": display_timezone(),
                "name": services.actor_name(request.user),
                "manager": policies.is_manager(request.user),
                "employee_id": str(employee.id) if employee else None,
                "roles": list(request.user.role_grants.values_list("role", flat=True).distinct()),
                "companies": [{"id": str(c["id"]), "code": c["code"], "name": c["name"]} for c in all_companies],
                "default_companies": DEFAULT_COMPANY_ORDER,
                "ticket_categories": ticket_categories(active_only=True),
                "ticket_types": ticket_types(active_only=True),
                "ticket_priorities": ticket_priorities(active_only=True),
                "ticket_numbering": ticket_numbering(),
            }
        }
    )


@api_view(["GET"])
@read_snapshot()
def dashboard(request):
    now = timezone.now()
    tickets = policies.tickets_visible(request.user)
    counts = tickets.aggregate(
        total=Count("pk"),
        open=Count("pk", filter=Q(status__in=policies.OPEN_STATES)),
        unassigned=Count("pk", filter=Q(status__in=policies.OPEN_STATES, assignee__isnull=True)),
        overdue=Count("pk", filter=Q(status__in=policies.OPEN_STATES, due_at__lt=now)),
        waiting=Count("pk", filter=Q(status="WAITING_REQUESTER")),
    )
    assets = policies.assets_visible(request.user)
    return Response(
        {
            "data": {
                "counts": counts,
                "recent": [ticket_json(t, as_of=now) for t in tickets[:6]],
                "assets": assets.aggregate(
                    total=Count("pk"),
                    using=Count("pk", filter=Q(status="IN_USE")),
                    stock=Count("pk", filter=Q(status="IN_STOCK")),
                    repair=Count("pk", filter=Q(status="REPAIR")),
                ),
                "people": policies.employees_visible(request.user).filter(active=True).count(),
                "organizations": policies.organizations_visible(request.user).count(),
                "as_of": now.isoformat(),
            }
        }
    )


@api_view(["GET", "POST"])
def tickets(request, portal=False):
    if request.method == "POST":
        payload = parse(
            serializers.TicketCreate if portal else serializers.AdminTicketCreate, request.data
        )
        # UUID values are serialized identically for the idempotency hash.
        import json

        payload = json.loads(json.dumps(payload, default=str))
        ticket, created = services.create_ticket(
            request.user, payload, request.headers.get("Idempotency-Key"), portal=portal
        )
        return Response(
            {"data": ticket_json(ticket, detail=True, portal=portal, viewer=request.user)},
            status=201 if created else 200,
        )
    qs = policies.tickets_visible(request.user, portal=portal)
    queue = request.query_params.get("queue", "all")
    if queue not in ["all", "open", "mine", "unassigned", "overdue", "waiting", "progress", "done"]:
        raise ValidationError("큐를 확인하세요.")
    qs = policies.filter_queue(qs, queue, request.user, timezone.now())
    query = request.query_params.get("q", "").strip()[:200]
    if query:
        condition = (
            Q(title__icontains=query)
            | Q(ticket_number__icontains=query)
            | Q(requester_snapshot__name__icontains=query)
            | Q(requester_snapshot__organization__icontains=query)
        )
        digits = query.removeprefix("TK-")
        if digits.isdigit():
            condition |= Q(sequence_id=int(digits))
        qs = qs.filter(condition)
    category = request.query_params.get("category", "").strip().upper()
    if category:
        qs = qs.filter(category=category[:40])
    state = request.query_params.get("status")
    if state:
        if state not in dict(Ticket.STATES):
            raise ValidationError("상태를 확인하세요.")
        qs = qs.filter(status=state)
    return paginate(request, qs, ticket_json)


def _ticket_report_scope(request):
    from datetime import date, datetime, time, timedelta
    from zoneinfo import ZoneInfo

    if not request.user.role_grants.filter(role="support_agent").exists():
        raise PermissionDenied("티켓 처리 현황 조회 권한이 없습니다.")

    tz = ZoneInfo(display_timezone())
    today = timezone.now().astimezone(tz).date()
    default_start = today - timedelta(days=29)
    raw_start = (request.query_params.get("start_date") or "").strip()
    raw_end = (request.query_params.get("end_date") or "").strip()
    try:
        start_date = date.fromisoformat(raw_start) if raw_start else default_start
        end_date = date.fromisoformat(raw_end) if raw_end else today
    except ValueError:
        raise ValidationError("조회 기간 날짜 형식을 확인하세요. (YYYY-MM-DD)")
    if end_date < start_date:
        raise ValidationError("종료일은 시작일보다 빠를 수 없습니다.")
    if (end_date - start_date).days > 366:
        raise ValidationError("조회 기간은 최대 1년(366일)까지 지정할 수 있습니다.")

    basis = (request.query_params.get("basis") or "created").strip()
    if basis not in ("created", "resolved"):
        basis = "created"
    company = (request.query_params.get("company") or "").strip()[:20]
    category = (request.query_params.get("category") or "").strip().upper()[:40]

    start_dt = datetime.combine(start_date, time.min, tzinfo=tz)
    end_dt = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)

    base_qs = policies.tickets_visible(request.user)
    available_companies = sorted(
        set(base_qs.values_list("company__code", flat=True))
    )
    qs = base_qs
    if basis == "resolved":
        qs = qs.filter(
            status__in=["RESOLVED", "CLOSED"]
        ).filter(
            Q(resolved_at__gte=start_dt, resolved_at__lt=end_dt)
            | Q(resolved_at__isnull=True, closed_at__gte=start_dt, closed_at__lt=end_dt)
        )
    else:
        qs = qs.filter(created_at__gte=start_dt, created_at__lt=end_dt)
    if company:
        qs = qs.filter(company__code=company)
    if category:
        qs = qs.filter(category=category)
    return qs, start_date, end_date, basis, company, category, available_companies, tz


@api_view(["GET"])
@read_snapshot()
def ticket_report(request):
    from datetime import timedelta

    qs, start_date, end_date, basis, company, category, available_companies, tz = _ticket_report_scope(request)
    rows = list(
        qs.select_related("company", "assignee", "assignee__employee", "team").order_by("-created_at")
    )
    completed_states = {"RESOLVED", "CLOSED"}
    open_states = set(policies.OPEN_STATES)

    total = len(rows)
    completed = 0
    open_count = 0
    cancelled = 0
    durations_hours = []
    by_company = {}
    by_category = {}
    by_assignee = {}
    day_buckets = {}

    cur = start_date
    while cur <= end_date:
        day_buckets[cur.isoformat()] = {"date": cur.isoformat(), "created": 0, "completed": 0}
        cur += timedelta(days=1)

    items = []
    for t in rows:
        is_completed = t.status in completed_states
        is_open = t.status in open_states
        is_cancelled = t.status == "CANCELLED"
        if is_completed:
            completed += 1
        elif is_open:
            open_count += 1
        elif is_cancelled:
            cancelled += 1

        done_dt = t.resolved_at or t.closed_at
        if is_completed and done_dt and t.created_at and done_dt >= t.created_at:
            durations_hours.append((done_dt - t.created_at).total_seconds() / 3600.0)

        comp_code = t.company.code
        comp_bucket = by_company.setdefault(
            comp_code,
            {"code": comp_code, "name": t.company.name, "total": 0, "completed": 0, "open": 0, "cancelled": 0},
        )
        comp_bucket["total"] += 1
        if is_completed:
            comp_bucket["completed"] += 1
        elif is_open:
            comp_bucket["open"] += 1
        elif is_cancelled:
            comp_bucket["cancelled"] += 1

        cat_info = resolve_ticket_category(t.category) or {"code": t.category, "name": t.category}
        cat_code = cat_info["code"]
        cat_bucket = by_category.setdefault(
            cat_code,
            {"code": cat_code, "name": cat_info["name"], "total": 0, "completed": 0, "open": 0},
        )
        cat_bucket["total"] += 1
        if is_completed:
            cat_bucket["completed"] += 1
        elif is_open:
            cat_bucket["open"] += 1

        assignee_name = services.actor_name(t.assignee) if t.assignee_id else "미배정"
        ass_bucket = by_assignee.setdefault(
            assignee_name,
            {"name": assignee_name, "total": 0, "completed": 0, "open": 0},
        )
        ass_bucket["total"] += 1
        if is_completed:
            ass_bucket["completed"] += 1
        elif is_open:
            ass_bucket["open"] += 1

        c_day = t.created_at.astimezone(tz).date().isoformat()
        if c_day in day_buckets:
            day_buckets[c_day]["created"] += 1
        if is_completed and done_dt:
            d_day = done_dt.astimezone(tz).date().isoformat()
            if d_day in day_buckets:
                day_buckets[d_day]["completed"] += 1

        if len(items) < 200:
            type_info = resolve_ticket_type(t.type) or {"code": t.type, "name": t.type}
            pri_info = resolve_ticket_priority(t.priority) or {"code": t.priority, "name": t.priority}
            items.append({
                "id": str(t.id),
                "number": t.number,
                "title": t.title,
                "company": comp_code,
                "category_code": cat_code,
                "category_label": cat_info["name"],
                "type_label": type_info["name"],
                "priority_label": pri_info["name"],
                "status": t.status,
                "status_label": t.get_status_display(),
                "requester": (t.requester_snapshot or {}).get("name", ""),
                "organization": (t.requester_snapshot or {}).get("organization", ""),
                "assignee": assignee_name,
                "created_at": t.created_at.isoformat(),
                "completed_at": done_dt.isoformat() if done_dt else None,
            })

    avg_hours = round(sum(durations_hours) / len(durations_hours), 1) if durations_hours else None
    return Response({
        "data": {
            "filters": {
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "basis": basis,
                "company": company,
                "category": category,
            },
            "companies": available_companies,
            "summary": {
                "total": total,
                "completed": completed,
                "open": open_count,
                "cancelled": cancelled,
                "completion_rate": round((completed / total) * 100, 1) if total else 0.0,
                "avg_hours": avg_hours,
            },
            "by_company": sorted(by_company.values(), key=lambda x: (-x["total"], x["code"])),
            "by_category": sorted(by_category.values(), key=lambda x: (-x["total"], x["code"])),
            "by_assignee": sorted(by_assignee.values(), key=lambda x: (-x["completed"], -x["total"], x["name"])),
            "timeline": [day_buckets[k] for k in sorted(day_buckets.keys())],
            "items": items,
            "items_truncated": total > 200,
        }
    })


@api_view(["GET"])
def ticket_report_export(request):
    from io import BytesIO
    from openpyxl import Workbook

    qs, start_date, end_date, basis, company, category, _, tz = _ticket_report_scope(request)
    rows = qs.select_related("company", "assignee", "assignee__employee", "team").order_by("-created_at")

    wb = Workbook()
    ws = wb.active
    ws.title = "티켓 처리 현황"
    ws.append([
        "티켓 번호", "법인", "문의 종류", "요청 유형", "제목", "요청자", "소속 부서",
        "담당자", "상태", "우선순위", "접수일시", "처리완료/종료일시",
    ])
    for t in rows:
        cat_info = resolve_ticket_category(t.category) or {"name": t.category}
        type_info = resolve_ticket_type(t.type) or {"name": t.type}
        pri_info = resolve_ticket_priority(t.priority) or {"name": t.priority}
        done_dt = t.resolved_at or t.closed_at
        ws.append([
            t.number,
            t.company.code,
            cat_info["name"],
            type_info["name"],
            t.title,
            (t.requester_snapshot or {}).get("name", ""),
            (t.requester_snapshot or {}).get("organization", ""),
            services.actor_name(t.assignee) if t.assignee_id else "미배정",
            t.get_status_display(),
            pri_info["name"],
            t.created_at.astimezone(tz).strftime("%Y-%m-%d %H:%M"),
            done_dt.astimezone(tz).strftime("%Y-%m-%d %H:%M") if done_dt else "",
        ])
    output = BytesIO()
    wb.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="Bumjin_ticket_report_{start_date}_{end_date}.xlsx"'
    )
    return response


@api_view(["GET", "PATCH"])
def ticket_detail(request, ticket_id, portal=False):
    if request.method == "PATCH":
        if portal:
            raise PermissionDenied("직원은 처리 설정을 변경할 수 없습니다.")
        payload = parse(serializers.TicketMetadata, request.data)
        ticket = services.update_ticket(request.user, ticket_id, payload)
        return Response({"data": ticket_json(ticket, detail=True, viewer=request.user)})
    ticket = get_object_or_404(policies.tickets_visible(request.user, portal=portal), pk=ticket_id)
    return Response(
        {"data": ticket_json(ticket, detail=True, portal=portal, viewer=request.user)}
    )


@api_view(["POST"])
def claim(request, ticket_id):
    payload = parse(serializers.Claim, request.data)
    ticket = services.claim_ticket(request.user, ticket_id, payload["expected_version"])
    return Response({"data": ticket_json(ticket, detail=True, viewer=request.user)})


@api_view(["POST"])
def transition(request, ticket_id, portal=False):
    payload = parse(serializers.Transition, request.data)
    ticket = services.transition_ticket(
        request.user,
        ticket_id,
        payload["expected_version"],
        payload["status"],
        payload["reason"],
        portal=portal,
    )
    return Response(
        {"data": ticket_json(ticket, detail=True, portal=portal, viewer=request.user)}
    )


@api_view(["POST"])
def message(request, ticket_id, portal=False):
    payload = parse(
        serializers.MessageCreate if portal else serializers.AdminMessageCreate, request.data
    )
    item = services.add_ticket_message(
        request.user,
        ticket_id,
        payload.get("body", ""),
        portal=portal,
        internal=payload.get("internal", False),
        draft_id=payload.get("draft_id"),
        attachment_ids=payload.get("attachment_ids"),
    )
    ticket = item.ticket
    return Response(
        {"data": ticket_json(ticket, detail=True, portal=portal, viewer=request.user)},
        status=201,
    )


@api_view(["GET", "POST"])
def assets(request, portal=False):
    if request.method == "POST":
        if portal:
            raise PermissionDenied("직원은 자산을 등록할 수 없습니다.")
        asset = services.register_asset(request.user, parse(serializers.AssetCreate, request.data))
        return Response({"data": asset_json(asset)}, status=201)
    qs = policies.assets_visible(request.user, portal=portal)
    query = request.query_params.get("q", "").strip()[:200]
    if query:
        qs = qs.filter(
            Q(number__icontains=query)
            | Q(maker__icontains=query)
            | Q(model__icontains=query)
            | Q(serial__icontains=query)
            | Q(company__code__icontains=query)
            | Q(organization__name__icontains=query)
            | Q(assignments__employee__name__icontains=query)
        ).distinct()
    category = request.query_params.get("category", "").strip()
    status = request.query_params.get("status", "").strip()
    company = request.query_params.get("company", "").strip()
    if category in {"PC", "모니터"}:
        qs = qs.filter(category=category)
    if status in {"IN_USE", "IN_STOCK", "REPAIR", "LOST", "DISPOSED"}:
        qs = qs.filter(status=status)
    if company:
        qs = qs.filter(company__code=company[:20])
    inspection = request.query_params.get("inspection", "")
    if inspection == "missing":
        qs = qs.filter(Q(serial="") | Q(model=""))
    elif inspection == "aged":
        qs = qs.filter(pk__in=[a.pk for a in qs if asset_grade(a) == "C"])
    qs = qs.prefetch_related(
        Prefetch(
            "assignments",
            queryset=AssetAssignment.objects.filter(returned_at__isnull=True).select_related("employee"),
            to_attr="active_assignments",
        )
    )
    response = paginate(request, qs.order_by("number", "id"), asset_json)
    base = policies.assets_visible(request.user, portal=portal)
    counts = base.aggregate(
        all=Count("pk"),
        PC=Count("pk", filter=Q(category="PC")),
        monitor=Count("pk", filter=Q(category="모니터")),
    )
    response.data["meta"]["categories"] = {
        "all": counts["all"],
        "PC": counts["PC"],
        "모니터": counts["monitor"],
    }
    return response


@api_view(["GET", "PATCH"])
def asset_detail(request, asset_id, portal=False):
    if request.method == "PATCH":
        if portal:
            raise PermissionDenied("직원은 자산 정보를 수정할 수 없습니다.")
        payload = parse(serializers.AssetUpdate, request.data)
        asset = services.update_asset(request.user, asset_id, payload)
    else:
        asset = get_object_or_404(policies.assets_visible(request.user, portal=portal), pk=asset_id)
    result = asset_json(asset)
    if not portal:
        result["legacy_data"] = asset.legacy_data
        result["tickets"] = [
            ticket_json(t) for t in policies.tickets_visible(request.user).filter(assets=asset)
        ]
        recent = AuditEvent.objects.filter(
            company=asset.company, action__startswith="asset."
        ).order_by("-created_at")[:100]
        result["history"] = [
            {"action": event.action, "created_at": event.created_at.isoformat(), "data": event.data}
            for event in recent
            if (event.data or {}).get("asset_id") == str(asset.id)
        ][:10]
    return Response({"data": result})


@api_view(["POST"])
def asset_assign(request, asset_id, returning=False):
    payload = parse(serializers.Claim if returning else serializers.Assign, request.data)
    asset = services.assign_asset(
        request.user,
        asset_id,
        payload.get("employee_id"),
        payload["expected_version"],
        returning=returning,
    )
    return Response({"data": asset_json(asset)})


@api_view(["GET"])
def asset_export(request):
    if not request.user.role_grants.filter(role="asset_manager").exists():
        raise PermissionDenied("자산 Excel 다운로드 권한이 없습니다.")
    from io import BytesIO
    from openpyxl import Workbook

    assets = Asset.objects.filter(
        policies.company_scope(request.user, "asset_manager")
    ).select_related("company", "organization").prefetch_related("assignments__employee").order_by("company__code", "number")
    columns = [
        "관리번호", "법인", "관리조직", "장비구분", "장비유형", "제조사", "모델", "일련번호",
        "상태", "사용자", "CPU", "비트", "RAM", "SSD", "HDD", "그래픽", "운영체제", "OS 에디션",
        "화면크기", "구입일/제조일", "Office", "한글", "SAP", "백신", "Docuone", "OfficeKeeper", "기타SW", "비고",
    ]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "자산 목록"
    sheet.append(columns)
    for asset in assets:
        meta = asset.legacy_data or {}
        software = meta.get("software") or {}
        assignment = asset.assignments.filter(returned_at__isnull=True).select_related("employee").first()
        sheet.append([
            asset.number, asset.company.code, asset.organization.name, asset.category,
            {"NOTEBOOK": "노트북", "DESKTOP": "데스크톱"}.get(meta.get("device_type"), ""),
            asset.maker, asset.model, asset.serial, asset.get_status_display(),
            assignment.employee.name if assignment and assignment.employee else "",
            meta.get("cpu", ""), meta.get("bits", ""), meta.get("ram", ""), meta.get("ssd", ""), meta.get("hdd", ""),
            meta.get("gpu", ""), meta.get("os", ""), meta.get("os_edition", ""), meta.get("size", ""),
            meta.get("purchase_date", "") or meta.get("manufacture_date", ""), software.get("office", ""), software.get("hangul", ""),
            software.get("sap", ""), software.get("antivirus", ""), software.get("docuone", ""),
            software.get("officekeeper", ""), software.get("other", ""), meta.get("note", ""),
        ])
    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="Bumjin_IT_assets.xlsx"'
    return response


@api_view(["GET"])
def asset_qr(request, asset_id):
    asset = get_object_or_404(policies.assets_visible(request.user), pk=asset_id)
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics import renderSVG

    url = request.build_absolute_uri(f"/a/{asset.id}")
    qr = QrCodeWidget(url, barLevel="H", barBorder=4)
    x0, y0, x1, y1 = qr.getBounds()
    drawing = Drawing(240, 240, transform=[240 / (x1 - x0), 0, 0, 240 / (y1 - y0), 0, 0])
    drawing.add(qr)
    return HttpResponse(renderSVG.drawToString(drawing), content_type="image/svg+xml")


@api_view(["POST"])
def asset_labels(request):
    if not request.user.role_grants.filter(role="asset_manager").exists():
        raise PermissionDenied("라벨 출력 권한이 없습니다.")
    ids = request.data.get("asset_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 500:
        raise ValidationError({"asset_ids": "자산 1~500개를 선택하세요."})
    if len(set(map(str, ids))) != len(ids):
        raise ValidationError({"asset_ids": "중복 자산이 포함되어 있습니다."})
    qs = Asset.objects.filter(
        policies.company_scope(request.user, "asset_manager"), pk__in=ids
    ).select_related("company", "organization")
    assets_by_id = {str(asset.id): asset for asset in qs}
    if len(assets_by_id) != len(ids):
        raise NotFound("선택한 자산을 찾을 수 없거나 출력 권한이 없습니다.")
    ordered = [{"id": str(asset.id), "number": asset.number} for asset in (assets_by_id[str(i)] for i in ids)]
    from .label_pdf import make_pdf

    root = Path(__file__).resolve().parents[2]
    logo = root / "public" / "qr-label-logo.svg"
    try:
        pdf = make_pdf(ordered, request.build_absolute_uri("/"), logo, request.data)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="Bumjin_QR_labels.pdf"'
    return response


@api_view(["GET", "POST"])
def maintenance_contracts(request):
    if not request.user.role_grants.filter(role="asset_manager").exists():
        raise PermissionDenied("유지보수 관리 권한이 없습니다.")
    if request.method == "POST":
        payload = parse(serializers.MaintenanceContractCreate, request.data)
        contract = services.create_maintenance_contract(request.user, payload)
        return Response({"data": maintenance_json(contract)}, status=201)
    qs = MaintenanceContract.objects.filter(
        policies.company_scope(request.user, "asset_manager")
    ).select_related("company", "organization").order_by("ends_on", "vendor", "service")
    query = request.query_params.get("q", "").strip()[:200]
    if query:
        qs = qs.filter(Q(vendor__icontains=query) | Q(service__icontains=query) | Q(contact__icontains=query))
    active = request.query_params.get("active", "")
    if active in {"true", "false"}:
        qs = qs.filter(active=(active == "true"))
    data = [maintenance_json(contract) for contract in qs]
    return Response({"data": data, "meta": {"total": len(data)}})


@api_view(["PATCH"])
def maintenance_contract_detail(request, contract_id):
    if not request.user.role_grants.filter(role="asset_manager").exists():
        raise PermissionDenied("유지보수 관리 권한이 없습니다.")
    payload = parse(serializers.MaintenanceContractUpdate, request.data)
    contract = services.update_maintenance_contract(request.user, contract_id, payload)
    return Response({"data": maintenance_json(contract)})


@api_view(["GET"])
def organizations(request):
    if request.query_params.get("purpose") == "asset":
        qs = Organization.objects.filter(policies.company_scope(request.user, "asset_manager"))
    else:
        qs = policies.organizations_visible(request.user)
    if request.query_params.get("directory") == "1":
        imported_companies = qs.filter(external_source="groupware").values_list("company_id", flat=True)
        people = policies.employees_visible(request.user, role="organization_manager")
        employment = request.query_params.get("employment", "active")
        if employment == "retired":
            people = people.filter(Q(employment_status="RESIGNED") | Q(active=False))
        elif employment == "leave":
            people = people.filter(employment_status="LEAVE")
        elif employment != "all":
            people = people.filter(employment_status="ACTIVE", active=True)
        qs = qs.filter(
            Q(external_source="groupware")
            | Q(external_source="")
            | Q(external_source="manual")
            | ~Q(company_id__in=imported_companies)
            | Q(pk__in=people.values_list("organization_id", flat=True))
        )
    rows = [
        {
            "id": str(o.id), "name": o.name, "company": o.company.code, "company_id": str(o.company_id),
            "parent_id": str(o.parent_id) if o.parent_id else None,
            "department_code": o.external_code,
            "source": o.external_source,
            "sort_order": (o.external_data or {}).get("source_row", 0),
        }
        for o in qs.select_related("company", "parent").order_by("company__code", "name")
    ]
    rows.sort(key=lambda r: (_company_sort_key(r["company"]), r["sort_order"], r["name"]))
    return Response({"data": rows})


@api_view(["GET"])
def employees(request):
    role = {"request": "support_agent", "assignment": "asset_manager"}.get(
        request.query_params.get("purpose"), "organization_manager"
    )
    qs = policies.employees_visible(request.user, role=role)
    if request.query_params.get("directory") == "1":
        employment = request.query_params.get("employment", "active")
        if employment == "retired":
            qs = qs.filter(Q(employment_status="RESIGNED") | Q(active=False))
        elif employment == "leave":
            qs = qs.filter(employment_status="LEAVE")
        elif employment != "all":
            qs = qs.filter(employment_status="ACTIVE", active=True)
        def directory_employee(employee):
            return {
                "id": str(employee.id),
                "active": employee.active,
                "employment_status": employee.employment_status,
                "employment_status_label": employee.get_employment_status_display(),
                "groupware_uid": employee.groupware_uid,
                "version": employee.version,
                "ldap_department": sync_state(employee),
                "company_label": "미확인" if (employee.groupware_data or {}).get("company_unconfirmed") else employee.company.code,
                "directory_uid": employee.directory_uid,
                "name": employee.name,
                "email": employee.email,
                "organization": employee.organization.name,
                "organization_id": str(employee.organization_id),
                "company": employee.company.code,
                "company_id": str(employee.company_id),
            }
        return paginate(request, qs.select_related("company", "organization").order_by("name", "id"), directory_employee)
    qs = qs.filter(active=True)
    return Response(
        {
            "data": [
                {
                    "id": str(e.id),
                    "name": e.name,
                    "email": e.email,
                    "organization": e.organization.name,
                    "organization_id": str(e.organization_id),
                    "company": e.company.code,
                }
                for e in qs.order_by("name")[:500]
            ]
        }
    )


@api_view(["GET"])
def requester_assets(request, employee_id):
    employee = get_object_or_404(
        policies.employees_visible(request.user, role="support_agent").filter(active=True),
        pk=employee_id,
    )
    from .models import Asset

    qs = (
        Asset.objects.filter(
            company=employee.company,
            assignments__employee=employee,
            assignments__returned_at__isnull=True,
        )
        .select_related("company", "organization")
        .distinct()
    )
    return Response({"data": [asset_json(a) for a in qs.order_by("number")[:100]]})


@api_view(["POST"])
def draft_create(request):
    if request.data:
        raise ValidationError("초안 생성에는 추가 필드가 필요하지 않습니다.")
    if not policies.employee_for(request.user) and not policies.is_manager(request.user):
        raise PermissionDenied()
    # Bound unused drafts per account to prevent unbounded staging storage.
    if (
        UploadDraft.objects.filter(
            owner=request.user, ticket__isnull=True, expires_at__gt=timezone.now()
        ).count()
        >= 20
    ):
        raise ValidationError(
            "미완료 첨부가 많습니다. 기존 요청을 완료하거나 잠시 후 다시 시도하세요."
        )
    draft = UploadDraft.objects.create(
        owner=request.user, expires_at=timezone.now() + timedelta(hours=24)
    )
    return Response(
        {"data": {"id": str(draft.id), "expires_at": draft.expires_at.isoformat()}}, status=201
    )


@api_view(["POST"])
def draft_upload(request, draft_id):
    if set(request.data) - {"file"} or len(request.FILES.getlist("file")) != 1:
        raise ValidationError("파일을 하나씩 업로드하세요.")
    upload = request.FILES.get("file")
    if upload is None:
        raise ValidationError("파일을 선택하세요.")
    metadata = validate_upload(upload)
    saved = None
    try:
        with transaction.atomic():
            draft = get_object_or_404(
                UploadDraft.objects.select_for_update(),
                pk=draft_id,
                owner=request.user,
                ticket__isnull=True,
                expires_at__gt=timezone.now(),
            )
            if draft.attachments.count() >= MAX_FILES:
                raise ValidationError("최대 5개까지 첨부할 수 있습니다.")
            saved = Attachment(draft=draft, **metadata)
            saved.file.save("upload", upload, save=False)
            saved.save()
    except Exception:
        if saved and saved.file.name:
            saved.file.storage.delete(saved.file.name)
        raise
    return Response({"data": file_json(saved)}, status=201)


@api_view(["DELETE"])
def draft_remove(request, draft_id, file_id):
    with transaction.atomic():
        draft = get_object_or_404(
            UploadDraft.objects.select_for_update(),
            pk=draft_id,
            owner=request.user,
            ticket__isnull=True,
        )
        file = get_object_or_404(Attachment, pk=file_id, draft=draft, ticket__isnull=True)
        storage, name = file.file.storage, file.file.name
        file.delete()
        transaction.on_commit(lambda: storage.delete(name))
    return Response(status=204)


@api_view(["GET"])
def download(request, file_id):
    file = get_object_or_404(
        Attachment.objects.select_related("draft", "message"), pk=file_id
    )
    if file.ticket_id:
        if file.message_id and file.message.internal:
            allowed = policies.tickets_visible(request.user).filter(pk=file.ticket_id).exists()
        else:
            allowed = (
                policies.tickets_visible(request.user).filter(pk=file.ticket_id).exists()
                or policies.tickets_visible(request.user, portal=True)
                .filter(pk=file.ticket_id)
                .exists()
            )
    else:
        allowed = (
            file.draft.owner_id == request.user.pk
            and file.draft.ticket_id is None
            and file.draft.expires_at > timezone.now()
        )
    if not allowed:
        raise NotFound()
    try:
        handle = file.file.open("rb")
    except FileNotFoundError:
        raise NotFound("파일을 찾을 수 없습니다. 관리자에게 문의하세요.")
    response = FileResponse(
        handle, as_attachment=True, filename=file.name, content_type=file.media_type
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response



@api_view(["POST"])
def employee_department(request, employee_id):
    from uuid import UUID
    from .ldap_department import save_department, sync_employee, DepartmentSyncError
    try:
        org_id = UUID(str(request.data.get("organization_id", "")))
        version = request.data.get("expected_version")
        if type(version) is not int or version < 1:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValidationError("부서와 사용자 버전을 확인하세요.")
    # Commit the intended department before LDAP I/O, so failures remain retryable.
    with transaction.atomic():
        employee = get_object_or_404(
            policies.employees_visible(request.user).select_for_update(of=("self",)), pk=employee_id)
        org = get_object_or_404(policies.organizations_visible(request.user), pk=org_id)
        if (org.external_data or {}).get("display_only") or (org.external_data or {}).get("retired_placeholder"):
            raise ValidationError("사용자를 배정할 수 없는 조직입니다.")
        try:
            save_department(employee, org, request.user, version)
        except DepartmentSyncError as error:
            raise ValidationError(str(error))
    employee, state = sync_employee(employee.id, request.user)
    return Response({"data": {"id": str(employee.id), "version": employee.version,
                             "ldap_department": state}}, status=200)


@api_view(["GET"])
@authentication_classes([ApiSessionAuthentication, DesktopNotifierTokenAuthentication])
@read_snapshot()
def ticket_events(request, portal=False):
    visible = policies.tickets_visible(request.user, portal=portal)
    actions = (
        ("ticket.claimed", "ticket.transitioned", "ticket.message_added")
        if portal
        else ("ticket.created", "ticket.claimed", "ticket.transitioned", "ticket.message_added")
    )
    ticket_q = Q(ticket__in=visible, action__in=actions)
    emp = policies.employee_for(request.user)
    if portal:
        notice_q = (
            Q(action="content.notice_published") & (Q(company__isnull=True) | Q(company=emp.company))
            if emp
            else Q(pk__isnull=True)
        )
    elif request.user.is_superuser:
        notice_q = Q(action="content.notice_published")
    else:
        notice_q = Q(action="content.notice_published") & (
            Q(company__isnull=True) | policies.company_scope(request.user, "support_agent")
        )
    qs = (
        AuditEvent.objects.filter(ticket_q | notice_q)
        .select_related("ticket", "actor")
        .order_by("id")
    )
    if portal:
        qs = qs.exclude(action="ticket.message_added", data__internal=True)
    since_raw = request.query_params.get("since_id")
    if since_raw is None or since_raw == "":
        latest = qs.order_by("-id").values_list("id", flat=True).first() or 0
        return Response({"data": {"cursor": latest, "events": []}})
    try:
        since_id = int(since_raw)
        if since_id < 0:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValidationError("since_id 값을 확인하세요.")

    rows = list(
        qs.filter(id__gt=since_id)
        .exclude(Q(action__startswith="ticket.", actor=request.user))[:20]
    )
    latest_any = qs.order_by("-id").values_list("id", flat=True).first() or 0
    cursor = rows[-1].id if rows else max(since_id, latest_any)
    base_path = "/portal/requests" if portal else "/admin/tickets"
    status_titles = {
        "RESOLVED": "처리 완료(해결)",
        "CLOSED": "티켓 종료",
        "WAITING_REQUESTER": "추가 확인 요청",
        "WAITING_VENDOR": "외부 업체 대기",
        "IN_PROGRESS": "처리 진행",
        "CANCELLED": "티켓 취소",
    }
    events = []
    for e in rows:
        actor = services.actor_name(e.actor) if e.actor_id else "시스템"
        if e.action == "content.notice_published":
            data = e.data or {}
            article_id = data.get("article_id", "")
            notice_title = (data.get("title") or "새 공지사항").strip()
            notice_summary = (data.get("summary") or "").strip()
            notice_url = (
                f"/portal/knowledge?article={article_id}"
                if (portal or emp)
                else "/admin/settings"
            )
            events.append(
                {
                    "id": e.id,
                    "ticket_id": "",
                    "ticket_number": "NOTICE",
                    "action": e.action,
                    "title": f"[공지사항] {notice_title}",
                    "body": (notice_summary or f"{actor}님이 새 공지사항을 등록했습니다.")[:180],
                    "url": notice_url,
                    "created_at": e.created_at.isoformat(),
                }
            )
            continue
        t = e.ticket
        if not t:
            continue
        if e.action == "ticket.created":
            title = f"[{t.number}] 새 지원 요청 접수"
            body = f"{actor}: {t.title}"
        elif e.action == "ticket.message_added":
            is_internal = bool((e.data or {}).get("internal"))
            title = f"[{t.number}] {'새 내부 메모' if is_internal else '새 답변 등록'}"
            body = f"{actor}님이 {'내부 메모' if is_internal else '답변'}를 남겼습니다: {t.title}"
        elif e.action == "ticket.claimed":
            title = f"[{t.number}] 담당자 배정"
            body = f"{t.title} — {ticket_notice_text(e.action, e.data, actor)}"
        else:
            after = (e.data or {}).get("after")
            title = f"[{t.number}] {status_titles.get(after, '상태 변경')}"
            body = f"{t.title} — {ticket_notice_text(e.action, e.data, actor)}"
        events.append(
            {
                "id": e.id,
                "ticket_id": str(t.id),
                "ticket_number": t.number,
                "action": e.action,
                "title": title,
                "body": body[:180],
                "url": f"{base_path}?ticket={t.id}",
                "created_at": e.created_at.isoformat(),
            }
        )
    return Response({"data": {"cursor": cursor, "events": events}})


@api_view(["GET"])
def desktop_notifier_download(request, portal=False):
    if portal:
        if not policies.employee_for(request.user):
            raise PermissionDenied("임직원 계정만 PC 알림 앱을 받을 수 있습니다.")
    elif not policies.is_manager(request.user) and not request.user.is_superuser:
        raise PermissionDenied("운영자 권한이 필요합니다.")

    area = "portal" if portal else "admin"
    token = create_desktop_notifier_token(request.user, area)
    server_url = request.build_absolute_uri("/").rstrip("/")
    user_name = services.actor_name(request.user)
    notifier_dir = Path(__file__).resolve().parent / "desktop_notifier"

    config_payload = {
        "server_url": server_url,
        "area": area,
        "username": request.user.username,
        "user_name": user_name,
        "token": token,
        "poll_interval_sec": 10,
    }
    guide_text = "\r\n".join(
        [
            "=== 범진 IT 데스크톱(PC) 알림 앱 설치 안내 ===",
            f"접속 서버: {server_url}",
            f"계정: {user_name} ({request.user.username}) / {'직원 포털' if portal else '운영자'}",
            "",
            "[설치 방법]",
            "1. 내려받은 bumjin-it-notifier.zip 파일의 압축을 아무 폴더에나 풀어주세요.",
            "2. 압축을 푼 폴더 안의 'install.bat' 파일을 더블클릭하여 실행하세요.",
            "   (Windows PC 보호 화면이 뜨면 '추가 정보' -> '실행'을 클릭하세요.)",
            "3. 설치가 완료되면 우측 하단에 카카오톡처럼 테스트 알림이 뜨며,",
            "   Windows 시작 시 자동으로 백그라운드 실행됩니다.",
            "",
            "[기능 안내]",
            "- 브라우저를 완전히 닫아 놓아도 10초마다 새 문의/답변/상태 변경 알림이 뜹니다.",
            "- 알림 창을 클릭하면 기본 브라우저에서 해당 티켓 화면이 바로 열립니다.",
            "- 트레이(시계 옆 ^)의 'IT' 아이콘을 우클릭하면 소리 끄기, 1시간 방해 금지,",
            "  자동 실행 해제, 종료 등을 설정할 수 있습니다.",
            "- 삭제하려면 'uninstall.bat'을 실행하세요.",
        ]
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in ("install.bat", "uninstall.bat"):
            raw = (notifier_dir / fname).read_text(encoding="utf-8")
            zf.writestr(fname, raw.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))
        for fname in ("install.ps1", "uninstall.ps1", "notifier.ps1"):
            raw = (notifier_dir / fname).read_text(encoding="utf-8-sig")
            zf.writestr(fname, raw.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8-sig"))
        icon_path = Path(__file__).resolve().parent / "static" / "operations" / "bumjinicon.png"
        if icon_path.exists():
            zf.writestr("bumjinicon.png", icon_path.read_bytes())
        zf.writestr("config.json", json.dumps(config_payload, ensure_ascii=False, indent=2).encode("utf-8"))
        zf.writestr("사용방법.txt", guide_text.encode("utf-8-sig"))

    response = HttpResponse(buf.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = 'attachment; filename="bumjin-it-notifier.zip"'
    response["Cache-Control"] = "no-store"
    return response


