import csv
import io
from datetime import date, timedelta
from uuid import UUID
from django.conf import settings
from django.contrib.auth import authenticate, update_session_auth_hash
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from . import directory_access as access
from .admin_settings import paginate, require_admin
from .models import AuditEvent, DirectoryLease, Employee, VpnApproval
from .policies import employee_for


def identifier(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError('ID를 확인하세요.')


def lease_json(item):
    today = access.local_today()
    days_left = None if (item.permanent or not item.expires_on) else (item.expires_on - today).days
    return {
        'id': str(item.pk),
        'employee_id': str(item.employee_id) if item.employee_id else None,
        'uid': item.uid,
        'name': item.employee.name if item.employee_id else '미연결',
        'group': item.group,
        'starts_on': str(item.starts_on),
        'expires_on': str(item.expires_on) if item.expires_on else '',
        'permanent': item.permanent,
        'enabled': item.enabled,
        'description': item.description,
        'status': access.state(item),
        'days_left': days_left,
        'sync_state': item.sync_state,
        'error_code': item.error_code,
        'version': item.version,
        'observed_member': item.observed_member,
        'last_checked': item.last_checked.isoformat() if item.last_checked else None,
    }


def _lease_stats():
    today = access.local_today()
    stats = {'total': 0, 'active': 0, 'soon': 0, 'expired': 0}
    for l in DirectoryLease.objects.filter(enabled=True).only('permanent', 'expires_on', 'starts_on'):
        stats['total'] += 1
        if l.permanent or not l.expires_on:
            stats['active'] += 1
            continue
        days = (l.expires_on - today).days
        if days < 0:
            stats['expired'] += 1
        elif days <= 1:
            stats['soon'] += 1
        else:
            stats['active'] += 1
    return stats


def _resolve_employee_from_payload(data):
    emp_id = data.get('employee_id')
    if emp_id:
        return Employee.objects.select_related('company').get(
            pk=identifier(emp_id), active=True, company__active=True
        )
    uid = str(data.get('uid', '')).strip()
    name = str(data.get('name', '')).strip()
    qs = Employee.objects.select_related('company').filter(active=True, company__active=True).exclude(directory_id='')
    if uid:
        emp = qs.filter(directory_uid=uid).first()
        if emp:
            return emp
    if name:
        matches = list(qs.filter(name=name)[:2])
        if len(matches) == 1:
            return matches[0]
    raise Employee.DoesNotExist()


@api_view(['GET', 'POST', 'DELETE'])
def accounts(request):
    require_admin(request.user)
    if request.method == 'POST':
        uid = str(request.data.get('uid', '')).strip()
        password = request.data.get('password', '')
        name = str(request.data.get('name', '') or request.data.get('cn', '')).strip()
        mail = str(request.data.get('mail', '') or request.data.get('email', '')).strip()
        send_mail = bool(request.data.get('send_mail'))
        try:
            result = access.create_ldap_user(uid, password, name, mail=mail, actor=request.user, send_mail=send_mail)
        except Exception as error:
            raise ValidationError(f'LDAP 계정 생성 실패: {error}')
        return Response({'data': result}, status=201)
    if request.method == 'DELETE':
        uid = str(request.data.get('uid', '')).strip()
        if not uid and request.data.get('employee_id'):
            emp = Employee.objects.filter(pk=identifier(request.data.get('employee_id'))).first()
            uid = emp.directory_uid if emp else ''
        try:
            result = access.delete_ldap_user(uid, actor=request.user)
        except Exception as error:
            raise ValidationError(f'LDAP 계정 삭제 실패: {error}')
        return Response({'data': result})

    q = str(request.query_params.get('q', ''))[:100]
    qs = (
        Employee.objects.filter(active=True, company__active=True)
        .exclude(directory_id='')
        .filter(directory_source=access.ldap_config('LDAP_DIRECTORY_SOURCE', 'synology'))
        .select_related('company')
    )
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(directory_uid__icontains=q))
    return paginate(
        request,
        qs.order_by('name', 'pk'),
        lambda e: {'id': str(e.pk), 'uid': e.directory_uid, 'name': e.name, 'email': e.email, 'company': e.company.code},
    )


@api_view(['POST'])
def accounts_bulk(request):
    require_admin(request.user)
    raw = str(request.data.get('csv_data', '') or '')
    results = []
    ok_count = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in (line.split('\t') if '\t' in line else line.split(','))]
        if len(parts) < 3:
            results.append({'ok': False, 'uid': '', 'message': f'형식 오류 (건너뜀): {line}'})
            continue
        uid, password, name = parts[0], parts[1], parts[2]
        mail = parts[3] if len(parts) > 3 else ''
        try:
            res = access.create_ldap_user(uid, password, name, mail=mail, actor=request.user, send_mail=bool(mail))
            ok_count += 1
            msg = f'계정 생성 완료: {uid} ({name})'
            if res.get('mail_msg'):
                msg += f' | {res["mail_msg"]}'
            results.append({'ok': True, 'uid': uid, 'message': msg})
        except Exception as error:
            results.append({'ok': False, 'uid': uid, 'message': f'생성 실패 [{uid}]: {error}'})
    return Response({'data': {'ok_count': ok_count, 'total': len(results), 'results': results}})


@api_view(['GET', 'POST'])
def leases(request):
    require_admin(request.user)
    if request.method == 'POST':
        group = str(request.data.get('group', '')).strip()
        description = str(request.data.get('description', '')).strip()
        always_group = access.is_always_group(group)
        permanent = (request.data.get('permanent') is True) or always_group
        try:
            employee = _resolve_employee_from_payload(request.data)
            starts_raw = request.data.get('starts_on') or str(access.local_today())
            starts = date.fromisoformat(starts_raw)
            expires = None if permanent else date.fromisoformat(request.data.get('expires_on', ''))
        except (Employee.DoesNotExist, ValueError, TypeError):
            raise ValidationError('연결된 재직 사용자와 날짜를 확인하세요.')
        if not employee.directory_id or group not in access.groups() or len(description) > 500 or (expires and expires < starts):
            raise ValidationError('LDAP 계정·허용 그룹·기간을 확인하세요.')
        with transaction.atomic():
            # Serialize upserts per employee; imported uid/group rows retain their stable record.
            Employee.objects.select_for_update().get(pk=employee.pk)
            item = DirectoryLease.objects.select_for_update().filter(uid=employee.directory_uid, group=group).first()
            if item and request.data.get('expected_version') != item.version:
                raise ValidationError('동일 사용자/그룹의 기존 권한을 선택해 최신 버전으로 수정하세요.')
            if item is None:
                item = DirectoryLease(uid=employee.directory_uid, group=group, starts_on=starts)
            elif item.directory_id and item.directory_id != employee.directory_id:
                raise ValidationError('기존 LDAP 고유 ID가 변경되었습니다. 수동 확인이 필요합니다.')
            item.employee = employee
            item.directory_id = employee.directory_id
            item.starts_on = starts
            item.expires_on = expires
            item.permanent = permanent
            item.enabled = True
            item.description = description
            item.sync_state = 'pending'
            item.version += 1
            item.save()
            AuditEvent.objects.create(
                actor=request.user,
                company=employee.company,
                action='directory.vpn_saved',
                data={
                    'lease_id': str(item.pk),
                    'uid': item.uid,
                    'group': group,
                    'starts_on': str(starts),
                    'expires_on': str(expires) if expires else '9999-12-31',
                    'permanent': permanent,
                },
            )
        if access.enabled('VPN_WRITE_ENABLED'):
            item = access.apply_lease(item.pk, request.user)
        return Response({'data': lease_json(item)}, status=201)

    q = str(request.query_params.get('q', ''))[:100]
    status_filter = str(request.query_params.get('status', '')).strip()
    qs = DirectoryLease.objects.select_related('employee__company')
    if q:
        qs = qs.filter(Q(uid__icontains=q) | Q(employee__name__icontains=q) | Q(group__icontains=q) | Q(description__icontains=q))
    if status_filter == 'active':
        today = access.local_today()
        qs = qs.filter(enabled=True).filter(Q(permanent=True) | Q(expires_on__gte=today))
    elif status_filter == 'expired':
        today = access.local_today()
        qs = qs.filter(enabled=True, permanent=False, expires_on__lt=today)
    result = paginate(request, qs.order_by('uid', 'group'), lease_json)
    result.data['groups'] = access.groups()
    result.data['period_groups'] = access.period_groups()
    result.data['write_enabled'] = access.enabled('VPN_WRITE_ENABLED')
    result.data['stats'] = _lease_stats()
    return result


@api_view(['POST'])
def leases_bulk(request):
    require_admin(request.user)
    rows = request.data.get('rows')
    if not isinstance(rows, list) or not rows:
        raise ValidationError('일괄 등록할 항목을 입력하세요.')
    today = access.local_today()
    results = []
    ok_count = 0
    for raw in rows[:200]:
        if not isinstance(raw, dict):
            continue
        group = str(raw.get('group', '')).strip()
        description = str(raw.get('description', '')).strip()[:500]
        if group not in access.groups():
            results.append({'ok': False, 'message': f'허용되지 않은 그룹: {group}'})
            continue
        always_group = access.is_always_group(group)
        permanent = bool(raw.get('permanent')) or always_group
        try:
            employee = _resolve_employee_from_payload(raw)
        except Employee.DoesNotExist:
            ident = raw.get('uid') or raw.get('name') or '?'
            results.append({'ok': False, 'message': f'LDAP 사용자 조회 실패: {ident}'})
            continue
        try:
            starts = date.fromisoformat(str(raw.get('starts_on') or today))
            expires = None if permanent else date.fromisoformat(str(raw.get('expires_on', '')))
        except ValueError:
            results.append({'ok': False, 'message': f'날짜 오류 ({employee.directory_uid})'})
            continue
        if expires and expires < starts:
            results.append({'ok': False, 'message': f'종료일이 시작일보다 앞섬 ({employee.directory_uid})'})
            continue
        if DirectoryLease.objects.filter(uid=employee.directory_uid, group=group, enabled=True).exists():
            results.append({'ok': False, 'message': f'이미 등록됨: {employee.directory_uid}/{group}'})
            continue
        with transaction.atomic():
            item = DirectoryLease.objects.filter(uid=employee.directory_uid, group=group).first()
            if item is None:
                item = DirectoryLease(uid=employee.directory_uid, group=group, starts_on=starts)
            item.employee = employee
            item.directory_id = employee.directory_id
            item.starts_on = starts
            item.expires_on = expires
            item.permanent = permanent
            item.enabled = True
            item.description = description
            item.sync_state = 'pending'
            item.version += 1
            item.save()
            AuditEvent.objects.create(
                actor=request.user,
                company=employee.company,
                action='directory.vpn_saved',
                data={'lease_id': str(item.pk), 'uid': item.uid, 'group': group, 'bulk': True},
            )
        if access.enabled('VPN_WRITE_ENABLED'):
            item = access.apply_lease(item.pk, request.user)
        ok_count += 1
        label = 'Always' if permanent else f'만료:{expires}'
        results.append({'ok': True, 'message': f'등록완료: {item.uid} -> {group} ({label})'})
    return Response({'data': {'ok_count': ok_count, 'total': len(results), 'results': results}})


@api_view(['POST'])
def process_expired(request):
    require_admin(request.user)
    report = access.process_leases(apply=True, actor=request.user)
    mail = access.notify()
    return Response({'data': {'leases': report, 'mail': mail}})


@api_view(['POST'])
def lease_action(request, lease_id, action):
    require_admin(request.user)
    if action == 'delete':
        remove_now = request.data.get('remove_now', True) is not False
        with transaction.atomic():
            item = DirectoryLease.objects.select_for_update().select_related('employee__company').filter(pk=lease_id).first()
            if not item:
                raise NotFound()
            if 'expected_version' in request.data and request.data.get('expected_version') != item.version:
                raise ValidationError('권한 정보가 변경되었습니다. 새로고침 후 다시 시도하세요.')
            if remove_now:
                item.enabled = False
                item.sync_state = 'pending'
                item.version += 1
                item.save()
        if remove_now and access.enabled('VPN_WRITE_ENABLED'):
            item = access.apply_lease(item.pk, request.user)
        with transaction.atomic():
            item = DirectoryLease.objects.select_for_update().select_related('employee__company').filter(pk=lease_id).first()
            if item:
                data = {'lease_id': str(item.pk), 'uid': item.uid, 'group': item.group, 'remove_now': remove_now}
                company = item.employee.company if item.employee_id else None
                item.delete()
                AuditEvent.objects.create(actor=request.user, company=company, action='directory.vpn_deleted', data=data)
        return Response({'data': {'ok': True, 'deleted': True}})

    with transaction.atomic():
        item = DirectoryLease.objects.select_for_update().select_related('employee__company').filter(pk=lease_id).first()
        if not item:
            raise NotFound()
        if request.data.get('expected_version') != item.version:
            raise ValidationError('권한 정보가 변경되었습니다. 새로고침 후 다시 시도하세요.')
        if action == 'revoke':
            item.enabled = False
            item.sync_state = 'pending'
            item.version += 1
            item.save()
            AuditEvent.objects.create(
                actor=request.user,
                company=item.employee.company if item.employee_id else None,
                action='directory.vpn_revoked',
                data={'lease_id': str(item.pk), 'uid': item.uid, 'group': item.group},
            )
        elif action != 'apply':
            raise ValidationError('작업을 확인하세요.')
    # Intent persists even if NAS is unavailable. Explicit retry/worker reconciles.
    item = access.apply_lease(item.pk, request.user)
    return Response({'data': lease_json(item)})


@api_view(['GET', 'POST', 'DELETE'])
def groups_view(request):
    require_admin(request.user)
    if request.method == 'POST':
        group_name = request.data.get('group_name', '')
        group_type = request.data.get('group_type', 'always')
        if group_type not in ('always', 'period'):
            raise ValidationError('그룹 유형은 always 또는 period만 가능합니다.')
        try:
            result = access.create_ldap_group(group_name, group_type=group_type, actor=request.user)
        except Exception as error:
            raise ValidationError(f'그룹 생성 실패: {error}')
        return Response({'data': result}, status=201)
    if request.method == 'DELETE':
        group_name = request.data.get('group_name', '')
        try:
            result = access.delete_ldap_group(group_name, actor=request.user)
        except Exception as error:
            raise ValidationError(f'그룹 삭제 실패: {error}')
        return Response({'data': result})

    with_members = request.query_params.get('with_members') == '1'
    target_group = str(request.query_params.get('group', '')).strip()
    group_names = [target_group] if target_group else access.list_ldap_groups()
    period_set = set(access.period_groups())
    data = []
    for name in group_names:
        entry = {'name': name, 'is_period': name in period_set}
        if with_members or target_group:
            try:
                entry['members'] = access.get_group_members(name)
                entry['error'] = ''
            except Exception as error:
                entry['members'] = []
                entry['error'] = str(error)
        data.append(entry)
    return Response({'data': data, 'period_groups': list(period_set)})


@api_view(['POST'])
def groups_remove_member(request):
    require_admin(request.user)
    uid = str(request.data.get('uid', '')).strip()
    group_name = str(request.data.get('group_name', '')).strip()
    if not uid or not group_name:
        raise ValidationError('UID와 그룹명을 입력하세요.')
    try:
        result = access.remove_member_from_group(uid, group_name, actor=request.user)
    except Exception as error:
        raise ValidationError(f'그룹 제외 실패: {error}')
    return Response({'data': result})


def confirm_operator(request):
    from .auth import consume_login_attempt
    password = request.data.get('operator_password', '')
    if not isinstance(password, str) or not password or len(password) > 256 or not consume_login_attempt(request, request.user.username):
        raise ValidationError('관리자 비밀번호를 확인하세요.')
    if not authenticate(request, username=request.user.username, password=password):
        raise ValidationError('관리자 비밀번호가 올바르지 않습니다.')


@api_view(['POST'])
def reset_password(request, employee_id):
    require_admin(request.user)
    if not settings.DEBUG and not request.is_secure():
        raise PermissionDenied('HTTPS 연결이 필요합니다.')
    confirm_operator(request)
    reason = str(request.data.get('reason', '')).strip()
    if not reason or len(reason) > 500:
        raise ValidationError('초기화 사유를 500자 이내로 입력하세요.')
    employee = Employee.objects.select_related('company', 'user').filter(pk=employee_id, active=True).first()
    if not employee:
        raise NotFound()
    temporary = access.generated_password()
    try:
        access.password_operation(employee, request.user, temporary)
    except Exception as error:
        AuditEvent.objects.create(
            actor=request.user,
            company=employee.company,
            action='directory.password_failed',
            data={'employee_id': str(employee.pk), 'code': type(error).__name__},
        )
        return Response({'error': {'message': '초기화 실패. LDAP 쓰기 설정·계정 연결·비밀번호 정책을 확인하세요.'}}, status=400)
    AuditEvent.objects.create(
        actor=request.user,
        company=employee.company,
        action='directory.password_reason',
        data={'employee_id': str(employee.pk), 'reason': reason},
    )
    mail_msg = ''
    if request.data.get('send_mail') and employee.email:
        _, mail_msg = access.send_direct_account_email(
            employee.email, employee.name, employee.directory_uid, temporary, action='reset'
        )
    response = Response({
        'data': {
            'uid': employee.directory_uid,
            'temporary_password': temporary,
            'mail_msg': mail_msg,
            'message': '한 번만 표시합니다. 사용자에게 안전하게 전달하고 본인 비밀번호로 변경하도록 안내하세요.',
        }
    })
    response['Cache-Control'] = 'no-store'
    return response


@api_view(['GET', 'POST'])
def my_account(request):
    employee = employee_for(request.user)
    if not employee:
        raise PermissionDenied('연결된 재직 사용자 계정이 필요합니다.')
    if request.method == 'GET':
        ldap_groups = access.user_ldap_groups(employee.directory_uid) if employee.directory_id else []
        return Response({
            'data': {
                'uid': employee.directory_uid,
                'name': employee.name,
                'email': employee.email,
                'linked': bool(employee.directory_id),
                'vpn_links': safe_vpn_links(),
                'password_enabled': access.enabled('PASSWORD_WRITE_ENABLED'),
                'ldap_groups': ldap_groups,
                'leases': [lease_json(x) for x in DirectoryLease.objects.filter(employee=employee).select_related('employee__company')],
            }
        })
    if not settings.DEBUG and not request.is_secure():
        raise PermissionDenied('HTTPS 연결이 필요합니다.')
    current = request.data.get('current_password', '')
    password = request.data.get('new_password', '')
    if (
        not isinstance(current, str)
        or not isinstance(password, str)
        or not current
        or len(current) > 256
        or current == password
        or password != request.data.get('confirm_password')
    ):
        raise ValidationError('현재 비밀번호와 서로 일치하는 새 비밀번호를 확인하세요.')
    from .auth import consume_login_attempt
    if not consume_login_attempt(request, request.user.username):
        raise ValidationError('시도가 많습니다. 잠시 후 다시 시도하세요.')
    try:
        access.password_operation(employee, request.user, password, current=current)
    except Exception as error:
        AuditEvent.objects.create(
            actor=request.user,
            company=employee.company,
            action='directory.password_failed',
            data={'employee_id': str(employee.pk), 'code': type(error).__name__},
        )
        return Response({'error': {'message': '변경 실패. 현재 비밀번호·새 비밀번호 정책·LDAP 설정을 확인하세요.'}}, status=400)
    access.notify()
    request.user.refresh_from_db()
    update_session_auth_hash(request, request.user)
    return Response({'data': {'ok': True, 'message': '비밀번호를 변경했습니다. 다른 웹 세션은 다음 접속 시 해제됩니다.'}})


@api_view(['GET'])
def audit(request):
    require_admin(request.user)
    qs = AuditEvent.objects.filter(action__startswith='directory.').order_by('-created_at', '-id')
    return paginate(
        request,
        qs,
        lambda e: {'id': e.id, 'actor': e.actor_id, 'action': e.action, 'data': e.data, 'created_at': e.created_at.isoformat()},
    )


@api_view(['GET'])
def audit_export(request):
    require_admin(request.user)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['action_date', 'actor_id', 'action', 'uid', 'group', 'status', 'detail'])
    for e in AuditEvent.objects.filter(action__startswith='directory.').order_by('-created_at', '-id')[:2000]:
        d = e.data if isinstance(e.data, dict) else {}
        writer.writerow([
            timezone.localtime(e.created_at).strftime('%Y-%m-%d %H:%M:%S'),
            e.actor_id or '',
            e.action,
            d.get('uid', ''),
            d.get('group', ''),
            d.get('status', ''),
            str(d),
        ])
    content = '\ufeff' + buf.getvalue()
    resp = HttpResponse(content, content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="ldap_history_{access.local_today().isoformat()}.csv"'
    return resp


@api_view(['GET', 'POST'])
def approvals(request):
    require_admin(request.user)
    if request.method == 'POST':
        action = request.data.get('action')
        if action in ('sync', 'dry_run'):
            from .vpn_groupware import sync_approvals
            try:
                report = sync_approvals(actor=request.user, dry_run=(action == 'dry_run'))
            except Exception as error:
                AuditEvent.objects.create(actor=request.user, action='directory.gw_failed', data={'code': type(error).__name__})
                raise ValidationError('그룹웨어 동기화 실패. 연결 설정·세션·API 응답을 확인하세요.')
            return Response({'data': report})
        if action == 'test':
            from .vpn_groupware import test_connection
            try:
                report = test_connection()
            except Exception as error:
                AuditEvent.objects.create(actor=request.user, action='directory.gw_failed', data={'code': type(error).__name__})
                raise ValidationError('그룹웨어 연결 테스트 실패. URL·계정·인증서를 확인하세요.')
            return Response({'data': report})
        if action == 'fetch':
            from .vpn_groupware import fetch_approvals
            try:
                report = fetch_approvals(request.user)
            except Exception as error:
                AuditEvent.objects.create(actor=request.user, action='directory.gw_failed', data={'code': type(error).__name__})
                raise ValidationError('그룹웨어 조회 실패. 연결 설정·세션·API 응답을 확인하세요.')
            return Response({'data': report})

        with transaction.atomic():
            item = VpnApproval.objects.select_for_update().filter(pk=str(request.data.get('document_id', ''))).first()
            if not item:
                raise NotFound()
            if item.status in ('applied', 'legacy_processed'):
                raise ValidationError('이미 처리된 문서입니다.')
            if request.data.get('expected_version') != item.version:
                raise ValidationError('문서 상태가 변경되었습니다.')
            lease_pk = None
            if action == 'exclude':
                item.status = 'excluded'
            elif action == 'approve':
                employee = (
                    Employee.objects.select_related('company')
                    .filter(pk=identifier(request.data.get('employee_id')), active=True, company__active=True)
                    .exclude(directory_id='')
                    .first()
                )
                if not employee or not item.starts_on or not item.expires_on or item.expires_on < item.starts_on:
                    raise ValidationError('사용자와 요청 기간을 확인하세요. 기간이 없는 문서는 수동 권한 등록 후 제외 처리하세요.')
                group = access.config('GW_VPN_GROUP', '01. VPN_User_Period')
                if group not in access.groups():
                    raise ValidationError('그룹웨어 VPN 대상 그룹이 허용 목록에 없습니다.')
                Employee.objects.select_for_update().get(pk=employee.pk)
                lease = DirectoryLease.objects.select_for_update().filter(uid=employee.directory_uid, group=group).first()
                if lease and lease.directory_id and lease.directory_id != employee.directory_id:
                    raise ValidationError('LDAP 고유 ID 변경을 확인하세요.')
                today = access.local_today()
                is_active_existing = bool(
                    lease and lease.enabled and (lease.permanent or (lease.expires_on and lease.expires_on >= today))
                )
                if not lease:
                    lease = DirectoryLease(
                        uid=employee.directory_uid,
                        group=group,
                        starts_on=item.starts_on,
                        expires_on=item.expires_on,
                    )
                elif is_active_existing:
                    lease.starts_on = min(lease.starts_on, item.starts_on)
                    if not lease.permanent:
                        lease.expires_on = max(lease.expires_on, item.expires_on)
                else:
                    lease.starts_on = item.starts_on
                    lease.expires_on = item.expires_on
                    lease.permanent = False
                lease.employee = employee
                lease.directory_id = employee.directory_id
                lease.enabled = True
                lease.description = (f'그룹웨어 자동등록({item.document_number})' if item.document_number else lease.description)[:500]
                lease.source = 'groupware'
                lease.sync_state = 'pending'
                lease.version += 1
                lease.save()
                lease_pk = lease.pk
                item.employee = employee
                item.status = 'applied'
            else:
                raise ValidationError('작업을 확인하세요.')
            item.version += 1
            item.save()
            AuditEvent.objects.create(
                actor=request.user,
                action='directory.gw_reviewed',
                data={'document_id': item.pk, 'status': item.status, 'employee_id': str(item.employee_id) if item.employee_id else None},
            )
        if lease_pk and access.enabled('VPN_WRITE_ENABLED'):
            access.apply_lease(lease_pk, request.user)
            access.notify()
        return Response({'data': {'ok': True, 'message': '검토 결과를 저장하고 LDAP 반영을 실행했습니다.' if lease_pk else '제외 처리했습니다.'}})

    from .vpn_groupware import session_status
    result = paginate(
        request,
        VpnApproval.objects.select_related('employee').order_by('-imported_at', 'document_id'),
        lambda a: {
            'id': a.pk,
            'number': a.document_number,
            'drafter': a.drafter,
            'account_hint': a.account_hint,
            'starts_on': str(a.starts_on) if a.starts_on else '',
            'expires_on': str(a.expires_on) if a.expires_on else '',
            'status': a.status,
            'reason': a.reason,
            'employee_id': str(a.employee_id) if a.employee_id else None,
            'employee_uid': a.employee.directory_uid if a.employee_id else '',
            'version': a.version,
        },
    )
    last_sync_event = AuditEvent.objects.filter(action__in=('directory.gw_synced', 'directory.gw_fetched')).order_by('-created_at').first()
    result.data['session'] = session_status()
    result.data['last_sync'] = timezone.localtime(last_sync_event.created_at).strftime('%Y-%m-%d %H:%M:%S') if last_sync_event else '기록 없음'
    result.data['counts'] = {
        'total': VpnApproval.objects.count(),
        'applied': VpnApproval.objects.filter(status='applied').count(),
        'review': VpnApproval.objects.filter(status='review').count(),
        'excluded': VpnApproval.objects.filter(status='excluded').count(),
    }
    return result


@api_view(['GET'])
def approval_detail(request):
    require_admin(request.user)
    doc_id = str(request.query_params.get('document_id', '')).strip()
    if not doc_id:
        raise ValidationError('문서 ID가 필요합니다.')
    from .vpn_groupware import fetch_document_detail
    try:
        data = fetch_document_detail(doc_id)
    except Exception as error:
        raise ValidationError(f'문서 상세 조회 실패: {error}')
    doc = data.get('document', {}) if isinstance(data, dict) else {}
    return Response({
        'data': {
            'id': doc_id,
            'title': doc.get('title', ''),
            'docNum': doc.get('docNum', ''),
            'drafterName': doc.get('drafterName', ''),
            'drafterDeptName': doc.get('drafterDeptName', ''),
            'draftedAt': doc.get('draftedAt', ''),
            'completedAt': doc.get('completedAt', ''),
            'docBodyContent': doc.get('docBodyContent', ''),
        }
    })


def safe_vpn_links():
    from urllib.parse import urlsplit
    links = []
    for key, label in [('VPN_INTERNAL_URL', 'VPN 내부 안내'), ('VPN_EXTERNAL_URL', 'VPN 외부 안내')]:
        value = str(access.config(key))
        try:
            url = urlsplit(value)
        except ValueError:
            continue
        if url.scheme in ('http', 'https') and url.hostname and not url.username and not url.password:
            links.append({'label': label, 'url': value})
    return links
