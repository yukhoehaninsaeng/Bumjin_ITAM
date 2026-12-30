"""VPN group leases, LDAP account/group management, expiry checks, and NAS password notifications."""
import hashlib
import json
import os
import re
import secrets
import string
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.html import escape
from .models import AccessNotice, AuditEvent, Company, DirectoryLease, Employee, Organization, SystemConfiguration
from .runtime_settings import display_timezone, override
from .ldap_department import DepartmentSyncError, config as ldap_config, connection, lookup, values


def config(key, default=''):
    legacy = getattr(settings, 'ITAM_ACCESS', {}).get(key, os.environ.get('ITAM_ACCESS_' + key, default))
    return override('access', key, legacy)


def enabled(key, default='0'):
    return str(config(key, default)).lower() in ('1', 'true')


def groups():
    return [g.strip() for g in str(config('VPN_GROUPS', '00. VPN_User_Always|01. VPN_User_Period')).split('|') if g.strip()]


def period_groups():
    return [g.strip() for g in str(config('PERIOD_GROUPS', '01. VPN_User_Period')).split('|') if g.strip()]


def system_groups():
    raw = str(config('SYSTEM_GROUPS', 'users|groups|Directory Operators|Directory Clients|Directory Consumers|administrators'))
    return [g.strip() for g in raw.split('|') if g.strip()]


def is_always_group(group_name):
    return group_name not in period_groups()


def users_dn():
    return str(config('LDAP_USERS_DN')).strip() or ('cn=users,' + str(ldap_config('LDAP_BASE_DN')).strip())


def groups_dn():
    return str(config('LDAP_GROUPS_DN')).strip() or ('cn=groups,' + str(ldap_config('LDAP_BASE_DN')).strip())


def local_today():
    return timezone.now().astimezone(ZoneInfo(display_timezone())).date()


def _scalar(value):
    if isinstance(value, list):
        return str(value[0]).strip() if value else ''
    return str(value).strip() if value is not None else ''


def _is_protected_uid(uid):
    return str(uid or '').strip().casefold() in ('root', 'admin', 'administrator')


def _safe_url(value):
    from urllib.parse import urlsplit
    text = str(value or '').strip()
    if not text:
        return ''
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ''
    if parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password:
        return text
    return ''


def verified(conn, employee, identity=None, allow_inactive=False):
    if ((not allow_inactive and (not employee.active or not employee.company.active or (employee.user_id and not employee.user.is_active)))
            or not employee.directory_id or not employee.directory_uid
            or employee.directory_source != ldap_config('LDAP_DIRECTORY_SOURCE', 'synology')):
        raise ValueError('active_linked_ldap_user_required')
    if _is_protected_uid(employee.directory_uid) or (employee.user_id and employee.user.is_superuser):
        raise ValueError('protected_directory_account')
    attr = ldap_config('LDAP_ID_ATTRIBUTE', 'entryUUID')
    row = lookup(conn, employee.directory_uid, ['uid', attr])
    if values(row, attr) != [employee.directory_id] or values(row, 'uid') != [employee.directory_uid] or (identity and identity != employee.directory_id):
        raise ValueError('directory_identity_changed')
    if row['dn'].casefold() == str(ldap_config('LDAP_BIND_DN')).casefold():
        raise ValueError('protected_bind_account')
    return row


def group_entry(conn, group):
    from ldap3.utils.conv import escape_filter_chars
    if group.casefold() in {g.casefold() for g in system_groups()} or group not in groups():
        raise ValueError('group_not_allowed')
    base = groups_dn()
    attr = config('GROUP_MEMBER_ATTRIBUTE', 'member')
    if attr not in ('member', 'memberUid'):
        raise ValueError('unsupported_member_attribute')
    conn.search(base, '(cn=' + escape_filter_chars(group) + ')', attributes=['cn', attr], size_limit=2)
    rows = [r for r in conn.response if r.get('type') == 'searchResEntry']
    if conn.result.get('result') != 0 or len(rows) != 1:
        raise ValueError('group_not_unique_or_missing')
    return rows[0], attr


def membership(conn, employee, group, identity=None, desired=None):
    from ldap3 import MODIFY_ADD, MODIFY_DELETE
    user = verified(conn, employee, identity, allow_inactive=desired is False)
    entry, attr = group_entry(conn, group)
    value = user['dn'] if attr == 'member' else employee.directory_uid
    present = value.casefold() in [v.casefold() for v in values(entry, attr)]
    if desired is not None and present != desired:
        if not conn.modify(entry['dn'], {attr: [(MODIFY_ADD if desired else MODIFY_DELETE, [value])]}):
            raise ValueError('ldap_group_write_failed')
        entry, _ = group_entry(conn, group)
        present = value.casefold() in [v.casefold() for v in values(entry, attr)]
        if present != desired:
            raise ValueError('ldap_group_verification_failed')
    return present


def disable_ldap_account(conn, employee, today=None):
    """Mirror ldap_expiry_check.py disable_account(): mark LDAP user description as DISABLED-YYYY-MM-DD."""
    from ldap3 import MODIFY_REPLACE
    today = today or local_today()
    user = verified(conn, employee, allow_inactive=True)
    marker = f'DISABLED-{today.isoformat()}'
    if not conn.modify(user['dn'], {'description': [(MODIFY_REPLACE, [marker])]}):
        raise ValueError('ldap_disable_account_failed')
    return marker


def desired_membership(lease, today=None):
    today = today or local_today()
    return bool(
        lease.enabled and lease.employee_id and lease.employee.active and lease.employee.company.active
        and (not lease.employee.user_id or lease.employee.user.is_active)
        and lease.starts_on <= today and (lease.permanent or lease.expires_on and today <= lease.expires_on)
    )


def state(lease):
    today = local_today()
    if not lease.enabled:
        return '해제'
    if not lease.employee_id:
        return '계정 매핑 필요'
    if not lease.employee.active:
        return '퇴사/비활성'
    if today < lease.starts_on:
        return '시작 대기'
    if not lease.permanent and lease.expires_on and today > lease.expires_on:
        return '만료'
    return '상시' if lease.permanent else '사용 중'


@transaction.atomic
def apply_lease(pk, actor=None):
    lease = DirectoryLease.objects.select_for_update().select_related('employee__company', 'employee__user').get(pk=pk)
    desired = desired_membership(lease)
    # Retirement must still allow removal of previously linked VPN access. Never grant an inactive identity.
    try:
        if not enabled('VPN_WRITE_ENABLED'):
            raise ValueError('vpn_write_disabled')
        if not lease.employee_id:
            raise ValueError('employee_mapping_required')
        employee = lease.employee
        if lease.uid != employee.directory_uid:
            raise ValueError('directory_uid_changed')
        with connection() as conn:
            observed = membership(conn, employee, lease.group, lease.directory_id, desired=desired)
        lease.observed_member = observed
        lease.sync_state = 'synced'
        lease.error_code = ''
    except (ValueError, DepartmentSyncError, OSError) as error:
        lease.sync_state = 'failed'
        lease.error_code = str(error) if isinstance(error, ValueError) and str(error).replace('_', '').isalnum() else type(error).__name__
    except Exception as error:
        # LDAP server diagnostics may contain private attributes. Retain type only.
        lease.sync_state = 'failed'
        lease.error_code = type(error).__name__
    lease.last_checked = timezone.now()
    lease.version += 1
    lease.save()
    AuditEvent.objects.create(
        actor=actor,
        company=lease.employee.company if lease.employee_id else None,
        action='directory.vpn_sync',
        data={
            'lease_id': str(lease.pk),
            'uid': lease.uid,
            'group': lease.group,
            'desired': desired,
            'status': lease.sync_state,
            'code': lease.error_code,
        },
    )
    if lease.sync_state == 'synced' and desired:
        queue_notice(
            lease.employee,
            'vpn_updated',
            str(lease.pk) + ':' + str(lease.version),
            lease,
            {
                'group': lease.group,
                'starts_on': str(lease.starts_on),
                'expires_on': '상시' if lease.permanent or not lease.expires_on else str(lease.expires_on),
            },
        )
    return lease


def queue_notice(employee, kind, event, lease=None, payload=None):
    # Never persist a password or a password-reset capability in mail payloads.
    AccessNotice.objects.get_or_create(
        event_key=hashlib.sha256((kind + ':' + event).encode()).hexdigest(),
        defaults={'employee': employee, 'kind': kind, 'lease': lease, 'payload': payload or {}},
    )


def process_leases(apply=False, actor=None):
    today = local_today()
    report = {'checked': 0, 'changes_needed': 0, 'failed': 0, 'unmapped': 0, 'expired': 0, 'warning': 0}
    for lease in DirectoryLease.objects.select_related('employee__company', 'employee__user').all():
        report['checked'] += 1
        if not lease.employee_id:
            report['unmapped'] += 1
            continue
        desired = desired_membership(lease, today)
        is_expired = bool(lease.enabled and not lease.permanent and lease.expires_on and today > lease.expires_on)
        if lease.sync_state != 'synced' or lease.observed_member != desired:
            report['changes_needed'] += 1
            if apply:
                lease = apply_lease(lease.pk, actor=actor)
                if lease.sync_state == 'failed':
                    report['failed'] += 1
                elif is_expired and lease.sync_state == 'synced':
                    report['expired'] += 1
                    if enabled('EXPIRY_DISABLE_ACCOUNT', '1') and enabled('VPN_WRITE_ENABLED'):
                        try:
                            with connection() as conn:
                                marker = disable_ldap_account(conn, lease.employee, today=today)
                            AuditEvent.objects.create(
                                actor=actor,
                                company=lease.employee.company,
                                action='directory.vpn_expired',
                                data={
                                    'lease_id': str(lease.pk),
                                    'uid': lease.uid,
                                    'group': lease.group,
                                    'expires_on': str(lease.expires_on),
                                    'description': marker,
                                },
                            )
                        except Exception as error:
                            AuditEvent.objects.create(
                                actor=actor,
                                company=lease.employee.company,
                                action='directory.vpn_expired_disable_failed',
                                data={'lease_id': str(lease.pk), 'uid': lease.uid, 'code': type(error).__name__},
                            )
        if lease.enabled and desired and not lease.permanent and lease.expires_on:
            days = (lease.expires_on - today).days
            if days in (5, 1):
                report['warning'] += 1
                if apply and lease.sync_state == 'synced' and lease.observed_member:
                    queue_notice(
                        lease.employee,
                        'vpn_expiry',
                        f'{lease.pk}:{lease.expires_on}:{days}',
                        lease,
                        {'group': lease.group, 'expires_on': str(lease.expires_on), 'days': days},
                    )
    return report


def _portal_account_url():
    from .ticket_mail import config as mail_config
    base = _safe_url(mail_config('PUBLIC_BASE_URL'))
    return (base.rstrip('/') + '/portal/account') if base else ''


def _build_notice_email(item, target):
    from .ticket_mail import config as mail_config
    from django.core.mail import EmailMultiAlternatives

    uid = item.employee.directory_uid
    name = item.employee.name or uid
    sender = mail_config('FROM_EMAIL')
    admin_cc = str(config('ADMIN_NOTIFY_EMAIL')).strip()
    cc_list = [admin_cc] if admin_cc and admin_cc.lower() != target.lower() else []

    if item.kind == 'vpn_updated':
        subject = '[범진/정보그룹] 통합 계정[VPN] 권한 승인 안내'
        starts_on = str(item.payload.get('starts_on', ''))
        expires_on = str(item.payload.get('expires_on', ''))
        period_text = '상시' if expires_on in ('', '상시', '9999-12-31') else f'{starts_on} ~ {expires_on}'
        vpn_ext = _safe_url(config('VPN_EXTERNAL_URL'))
        vpn_int = _safe_url(config('VPN_INTERNAL_URL'))
        portal_url = _portal_account_url()
        vpn_link = vpn_ext or vpn_int
        lines = [
            f'{name}님의 VPN 권한 신청이 승인되어 계정이 활성화되었습니다.',
            f'아이디 (UID): {uid}',
            f'그룹: {item.payload.get("group", "")}',
            f'사용 기간: {period_text}',
        ]
        if vpn_link:
            lines.append(f'VPN 설치: {vpn_link}')
        if portal_url:
            lines.append(f'비밀번호 확인/변경: {portal_url}')
        text = '\n'.join(lines)
        extra_links = []
        if vpn_link:
            extra_links.append(f'※ 외부 NW에서 VPN 설치 : <a href="{escape(vpn_link)}">{escape(vpn_link)}</a>')
        if vpn_int and vpn_int != vpn_link:
            extra_links.append(f'※ 사내망 VPN 안내 : <a href="{escape(vpn_int)}">{escape(vpn_int)}</a>')
        if portal_url:
            extra_links.append(f'※ 비밀번호 확인/변경 : <a href="{escape(portal_url)}">{escape(portal_url)}</a>')
        extra_links.append('※ 문의: 정보그룹')
        html = f"""<html><body style="font-family:'Noto Sans KR',맑은 고딕,Arial,sans-serif;font-size:14px;color:#222;background:#f5f5f5;margin:0;padding:0;">
<div style="max-width:520px;margin:30px auto;background:#fff;border:1px solid #ddd;">
  <div style="background:#003478;padding:20px 28px;"><div style="color:#fff;font-size:18px;font-weight:bold;">&#9632; BUMJIN VPN 권한 승인 안내</div></div>
  <div style="padding:28px;">
    <p style="margin-bottom:16px;">안녕하세요, <b>{escape(name)}</b>님.<br>VPN 권한 신청이 승인되어 계정이 활성화되었습니다.</p>
    <table style="border-collapse:collapse;width:100%;margin-bottom:20px;">
      <tr style="background:#f0f4f8;"><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;width:35%;">아이디 (UID)</td><td style="padding:10px 16px;border:1px solid #ddd;"><b>{escape(uid)}</b></td></tr>
      <tr><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;">사용 기간</td><td style="padding:10px 16px;border:1px solid #ddd;"><b>{escape(period_text)}</b></td></tr>
    </table>
    <p style="margin-bottom:16px;">사전에 접속 및 연결 테스트 부탁드립니다.</p>
    <p style="color:#888;font-size:12px;border-top:1px solid #eee;padding-top:14px;margin-top:0;">{'<br>'.join(extra_links)}</p>
  </div>
</div></body></html>"""
        return subject, text, html, sender, cc_list

    if item.kind == 'vpn_expiry':
        days = int(item.payload.get('days', 1))
        expire_date = str(item.payload.get('expires_on', ''))
        subject = f'[범진/정보팀] 통합 계정[VPN 계정] 만료 안내 (D-{days})'
        if days == 1:
            badge_color = '#e67e22'
            badge_text = '내일 만료 (D-1)'
            notice_line = f'내일({expire_date}) 자정 이후 사내 시스템 접속이 제한됩니다.'
        else:
            badge_color = '#2980b9'
            badge_text = f'{days}일 후 만료 (D-{days})'
            notice_line = f'{days}일 후인 {expire_date} 자정 이후 사내 시스템 접속이 제한됩니다.'
        text = f'{name}님의 {subject}입니다.\n계정: {uid}\n만료일: {expire_date}\n{notice_line}'
        html = f"""<html><body style="font-family:'Noto Sans KR',맑은 고딕,Arial,sans-serif;font-size:14px;color:#222;background:#f5f5f5;margin:0;padding:0;">
<div style="max-width:520px;margin:30px auto;background:#fff;border:1px solid #ddd;">
  <div style="background:#003478;padding:20px 28px;"><div style="color:#fff;font-size:18px;font-weight:bold;">&#9632; BUMJIN 사내 시스템 통합계정 안내</div></div>
  <div style="padding:28px;">
    <p style="margin-bottom:16px;">안녕하세요, <b>{escape(name)}</b>님.<br>사내 시스템 통합계정 만료와 관련하여 안내드립니다.</p>
    <table style="border-collapse:collapse;width:100%;margin-bottom:20px;">
      <tr style="background:#f0f4f8;"><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;width:35%;">아이디 (UID)</td><td style="padding:10px 16px;border:1px solid #ddd;font-family:monospace;"><b>{escape(uid)}</b></td></tr>
      <tr><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;">만료일</td><td style="padding:10px 16px;border:1px solid #ddd;"><b>{escape(expire_date)}</b></td></tr>
      <tr style="background:#f0f4f8;"><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;">상태</td><td style="padding:10px 16px;border:1px solid #ddd;"><span style="background:{badge_color};color:#fff;padding:3px 12px;font-weight:bold;font-size:13px;">{escape(badge_text)}</span></td></tr>
    </table>
    <p style="margin-bottom:16px;">{escape(notice_line)}<br>연장이 필요한 경우 정보팀으로 문의해 주시기 바랍니다.</p>
    <p style="color:#888;font-size:12px;border-top:1px solid #eee;padding-top:14px;margin-top:0;">※ 문의: 정보팀</p>
  </div>
</div></body></html>"""
        return subject, text, html, sender, cc_list

    if item.kind == 'password_changed':
        subject = '[범진/정보팀] 통합 계정 비밀번호 변경 완료'
        now_str = timezone.localtime(item.created_at).strftime('%Y-%m-%d %H:%M:%S')
        text = f'{name}님의 비밀번호 변경이 완료되었습니다.\n계정: {uid}\n변경 일시: {now_str}\n본인이 변경하지 않은 경우 즉시 정보팀에 문의하세요. 비밀번호는 메일로 전송하지 않습니다.'
        html = f"""<html><body style="font-family:'맑은 고딕',Arial,sans-serif;font-size:14px;color:#222;background:#f5f5f5;margin:0;">
<div style="max-width:520px;margin:30px auto;background:#fff;border:1px solid #ddd;">
  <div style="background:#003478;padding:20px 28px;"><div style="color:#fff;font-size:17px;font-weight:bold;">&#9632; 비밀번호 변경 완료 안내</div></div>
  <div style="padding:28px;">
    <p>안녕하세요, <b>{escape(name)}</b>님.<br>아래와 같이 비밀번호가 변경되었습니다.</p>
    <table style="border-collapse:collapse;width:100%;margin:16px 0;">
      <tr style="background:#f0f4f8;"><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;width:35%;">아이디 (UID)</td><td style="padding:10px 16px;border:1px solid #ddd;font-family:monospace;"><b>{escape(uid)}</b></td></tr>
      <tr><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;">변경 일시</td><td style="padding:10px 16px;border:1px solid #ddd;">{escape(now_str)}</td></tr>
    </table>
    <p style="color:#c00;font-size:12px;">※ 본인이 변경하지 않은 경우 즉시 정보팀에 문의하시기 바랍니다.<br>※ 비밀번호는 메일로 전송하지 않습니다.</p>
  </div>
</div></body></html>"""
        return subject, text, html, sender, cc_list

    if item.kind == 'password_recovery':
        from .password_recovery import delivery
        subject = 'NAS 비밀번호 재설정 안내'
        try:
            link = delivery(item)
        except Exception:
            link = None
        if not link:
            return None
        text = f'{name}님의 {subject}입니다.\n계정: {uid}\n아래 일회용 링크에서 새 비밀번호를 설정하세요. 링크는 요청 후 30분 동안 유효합니다.\n{link}\n본인이 요청하지 않았다면 이 메일을 무시하세요.'
        html = '<p>NAS 계정 비밀번호 재설정 안내입니다. 요청 후 30분 동안 한 번만 사용할 수 있습니다.</p><p><a style="display:inline-block;padding:14px 20px;background:#dd254c;color:white;text-decoration:none" href="' + str(escape(link)) + '">비밀번호 재설정</a></p><p>본인이 요청하지 않았다면 이 메일을 무시하세요.</p>'
        return subject, text, html, sender, []

    subject = 'NAS 계정 비밀번호 초기화 알림'
    text = f'{name}님의 {subject}입니다.\n계정: {uid}\n비밀번호 변경이 완료되었습니다. 본인이 요청하지 않았다면 IT 관리자에게 문의하세요. 비밀번호는 메일로 전송하지 않습니다.'
    return subject, text, None, sender, cc_list


def notify(limit=50):
    from .ticket_mail import address, enabled as mail_enabled, smtp
    from django.core.mail import EmailMultiAlternatives

    if not mail_enabled():
        return {'disabled': True}
    report = {'sent': 0, 'failed': 0, 'skipped': 0}
    ids = list(AccessNotice.objects.filter(state='pending', available_at__lte=timezone.now()).values_list('pk', flat=True)[:limit])
    for pk in ids:
        with transaction.atomic():
            item = AccessNotice.objects.select_for_update().select_related('employee__user', 'employee__company', 'lease').get(pk=pk)
            if item.state != 'pending' or item.available_at > timezone.now():
                continue
            target = address(item.employee.user) if item.employee.user_id else item.employee.email
            if not target or not item.employee.active or not item.employee.company.active:
                item.state = 'skipped'
                report['skipped'] += 1
            elif item.kind == 'vpn_expiry' and (not item.lease.enabled or str(item.lease.expires_on) != item.payload.get('expires_on') or not desired_membership(item.lease)):
                item.state = 'skipped'
                report['skipped'] += 1
            else:
                built = _build_notice_email(item, target)
                if built is None:
                    item.state = 'skipped'
                    item.payload.pop('encrypted_token', None)
                    item.save()
                    report['skipped'] += 1
                    continue
                subject, text, html, sender, cc_list = built
                item.attempts += 1
                try:
                    with smtp() as conn:
                        message = EmailMultiAlternatives(
                            subject,
                            text,
                            sender,
                            [target],
                            cc=cc_list,
                            connection=conn,
                            headers={'Auto-Submitted': 'auto-generated'},
                        )
                        if html:
                            message.attach_alternative(html, 'text/html')
                        if message.send() != 1:
                            raise OSError()
                    item.state = 'sent'
                    item.error_code = ''
                    report['sent'] += 1
                    if item.kind == 'password_recovery':
                        item.payload.pop('encrypted_token', None)
                except Exception as error:
                    item.error_code = type(error).__name__
                    item.state = 'failed' if item.attempts >= 5 else 'pending'
                    item.available_at = timezone.now() + timedelta(minutes=2 ** item.attempts)
                    report['failed'] += 1
            item.save()
    return report


def send_direct_account_email(to_mail, to_name, uid, password, action='create'):
    """Send immediate HTML email matching ldap_manager.py on account creation/reset when explicitly requested."""
    from .ticket_mail import config as mail_config, enabled as mail_enabled, smtp
    from django.core.mail import EmailMultiAlternatives

    if not mail_enabled() or not to_mail:
        return False, '메일 비활성 또는 주소 없음'
    vpn_url = _safe_url(config('VPN_EXTERNAL_URL')) or _safe_url(config('VPN_INTERNAL_URL')) or 'https://bit.ly/4AGntfh'
    portal_url = _portal_account_url()
    if action == 'reset':
        subject = f'[범진/정보팀] 통합 계정 비밀번호 초기화 [설치 : {vpn_url}]'
        title = 'BUMJIN 통합 계정 비밀번호 초기화'
        intro = '아래와 같이 비밀번호가 초기화되었습니다.'
        note = f'※ 최초 로그인 후 반드시 비밀번호를 변경하시기 바랍니다.<br>※ VPN 설치: <a href="{escape(vpn_url)}">{escape(vpn_url)}</a>'
    else:
        subject = '[범진/정보팀] 통합 시스템 계정 생성 안내'
        title = 'BUMJIN 통합 시스템 계정 생성 안내'
        intro = '아래 계정 정보로 시스템에 접속하시기 바랍니다.'
        note = '※ 최초 로그인 후 반드시 비밀번호를 변경하시기 바랍니다.'
    if portal_url:
        note += f'<br>※ 비밀번호 변경 포털: <a href="{escape(portal_url)}">{escape(portal_url)}</a>'
    note += '<br>※ 문의: 정보팀'
    text = f'{to_name or uid}님, {intro}\n아이디 (UID): {uid}\n비밀번호: {password}'
    html = f"""<html><body style="font-family:'Noto Sans KR',맑은 고딕,Arial,sans-serif;font-size:14px;color:#222;background:#f5f5f5;margin:0;padding:0;">
<div style="max-width:520px;margin:30px auto;background:#fff;border:1px solid #ddd;">
  <div style="background:#003478;padding:20px 28px;"><div style="color:#fff;font-size:18px;font-weight:bold;">&#9632; {title}</div></div>
  <div style="padding:28px;">
    <p style="margin-bottom:16px;">안녕하세요, <b>{escape(to_name or uid)}</b>님.<br>{intro}</p>
    <table style="border-collapse:collapse;width:100%;margin-bottom:20px;">
      <tr style="background:#f0f4f8;"><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;width:35%;">아이디 (UID)</td><td style="padding:10px 16px;border:1px solid #ddd;font-family:monospace;font-size:15px;"><b>{escape(uid)}</b></td></tr>
      <tr><td style="padding:10px 16px;border:1px solid #ddd;font-weight:bold;">비밀번호</td><td style="padding:10px 16px;border:1px solid #ddd;font-family:monospace;font-size:15px;"><b>{escape(password)}</b></td></tr>
    </table>
    <p style="color:#888;font-size:12px;border-top:1px solid #eee;padding-top:14px;margin-top:0;">{note}</p>
  </div>
</div></body></html>"""
    sender = mail_config('FROM_EMAIL')
    admin_cc = str(config('ADMIN_NOTIFY_EMAIL')).strip()
    cc_list = [admin_cc] if admin_cc and admin_cc.lower() != to_mail.lower() else []
    try:
        with smtp() as conn:
            msg = EmailMultiAlternatives(subject, text, sender, [to_mail], cc=cc_list, connection=conn)
            msg.attach_alternative(html, 'text/html')
            if msg.send() != 1:
                raise OSError('send_failed')
        return True, f'메일 발송 완료: {to_mail}'
    except Exception as error:
        return False, f'메일 발송 실패: {type(error).__name__}'


def send_gw_sync_summary(results):
    """Send HTML summary email to ADMIN_NOTIFY_EMAIL matching gw_sync.py:send_notify."""
    from .ticket_mail import config as mail_config, enabled as mail_enabled, smtp
    from django.core.mail import EmailMultiAlternatives

    to_addr = str(config('ADMIN_NOTIFY_EMAIL')).strip()
    if not results or not mail_enabled() or not to_addr:
        return False
    rows_html = ''
    text_lines = ['전자결재 결재완료 건에 대해 VPN LDAP 그룹이 자동 등록되었습니다.']
    for r in results:
        status_color = '#005a20' if r.get('ok') else '#800000'
        status_text = '등록완료' if r.get('ok') else '실패'
        rows_html += (
            f'<tr>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;">{escape(str(r.get("name", "")))}</td>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;font-family:monospace;">{escape(str(r.get("uid", "")))}</td>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;">{escape(str(r.get("start", "")))} ~ {escape(str(r.get("expire", "")))}</td>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;">{escape(str(r.get("doc_num", "")))}</td>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;color:{status_color};font-weight:bold;">{status_text}</td>'
            f'<td style="padding:7px 10px;border:1px solid #ddd;font-size:11px;color:#888;">{escape(str(r.get("note", "")))}</td>'
            f'</tr>'
        )
        text_lines.append(f"- {r.get('name')} ({r.get('uid')}): {r.get('start')} ~ {r.get('expire')} | {r.get('doc_num')} | {status_text} {r.get('note', '')}")
    now_str = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M:%S')
    subject = f'[범진/정보팀] VPN 자동 LDAP 등록 완료 ({len(results)}건)'
    html = f"""<html><body style="font-family:'맑은 고딕',Arial,sans-serif;font-size:13px;color:#222;background:#f5f5f5;margin:0;">
<div style="max-width:700px;margin:20px auto;background:#fff;border:1px solid #ddd;">
  <div style="background:#003478;padding:16px 20px;color:#fff;font-size:15px;font-weight:bold;">&#9632; VPN 권한 자동 LDAP 등록 결과</div>
  <div style="padding:20px;">
    <p style="margin-bottom:14px;">전자결재 결재완료 건에 대해 VPN LDAP 그룹이 자동 등록되었습니다.</p>
    <table style="border-collapse:collapse;width:100%;font-size:12px;">
      <thead><tr style="background:#003478;color:#fff;">
        <th style="padding:8px 10px;text-align:left;">이름</th>
        <th style="padding:8px 10px;text-align:left;">UID</th>
        <th style="padding:8px 10px;text-align:left;">VPN 기간</th>
        <th style="padding:8px 10px;text-align:left;">문서번호</th>
        <th style="padding:8px 10px;text-align:left;">상태</th>
        <th style="padding:8px 10px;text-align:left;">비고</th>
      </tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
    <p style="margin-top:16px;font-size:11px;color:#888;border-top:1px solid #eee;padding-top:12px;">※ 처리시각: {escape(now_str)}</p>
  </div>
</div></body></html>"""
    try:
        with smtp() as conn:
            msg = EmailMultiAlternatives(subject, '\n'.join(text_lines), mail_config('FROM_EMAIL'), [to_addr], connection=conn)
            msg.attach_alternative(html, 'text/html')
            return msg.send() == 1
    except Exception:
        return False


def generated_password():
    alphabet = string.ascii_letters + string.digits + '!@#%+-_'
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(20))
        if all(any(c in chars for c in password) for chars in (string.ascii_lowercase, string.ascii_uppercase, string.digits, '!@#%+-_')):
            return password


def password_operation(employee, actor, password, current=None):
    if not enabled('PASSWORD_WRITE_ENABLED'):
        raise ValueError('password_write_disabled')
    if not 12 <= len(password) <= 128:
        raise ValueError('password_length_12_to_128_required')
    try:
        validate_password(password, employee.user if employee.user_id else None)
    except DjangoValidationError:
        raise ValueError('password_policy_rejected')
    with connection() as conn:
        entry = verified(conn, employee)
        if current is not None:
            import ldap3
            check = None
            try:
                check = ldap3.Connection(conn.server, user=entry['dn'], password=current, auto_bind=True, raise_exceptions=True, receive_timeout=10)
                if not check.bound:
                    raise ValueError('current_password_invalid')
            finally:
                if check:
                    check.unbind()
        from ldap3 import MODIFY_REPLACE
        if not conn.modify(entry['dn'], {'userPassword': [(MODIFY_REPLACE, [password])]}):
            raise ValueError('password_modify_failed')
    # Change Django's session auth hash: other web sessions are invalidated on their next request.
    if employee.user_id:
        user = get_user_model().objects.get(pk=employee.user_id)
        user.set_unusable_password()
        user.save(update_fields=['password'])
    AuditEvent.objects.create(
        actor=actor,
        company=employee.company,
        action='directory.password_changed' if current is not None else 'directory.password_reset',
        data={'employee_id': str(employee.pk), 'uid': employee.directory_uid},
    )
    queue_notice(employee, 'password_changed' if current is not None else 'password_reset', secrets.token_hex(16))


# ============================================================
# LDAP Group & Account CRUD (matching ldap_manager.py / ldap_portal.py)
# ============================================================

def list_ldap_groups():
    """Return non-system posixGroup names from LDAP, falling back to configured VPN_GROUPS."""
    sys_set = {g.casefold() for g in system_groups()}
    try:
        with connection() as conn:
            conn.search(groups_dn(), '(objectClass=posixGroup)', attributes=['cn'])
            found = []
            for r in conn.response:
                if r.get('type') != 'searchResEntry':
                    continue
                for cn in values(r, 'cn'):
                    if cn and cn.casefold() not in sys_set:
                        found.append(cn)
            if found:
                return sorted(set(found))
    except Exception:
        pass
    return groups()


def user_ldap_groups(uid):
    """Query live LDAP groups a user belongs to (matching ldap_portal.py:ldap_get_groups)."""
    from ldap3.utils.conv import escape_filter_chars
    if not uid or not ldap_config('LDAP_HOST'):
        return []
    attr = config('GROUP_MEMBER_ATTRIBUTE', 'member')
    if attr not in ('member', 'memberUid'):
        return []
    try:
        with connection() as conn:
            if attr == 'member':
                row = lookup(conn, uid, ['uid'])
                filt = f'(member={escape_filter_chars(row["dn"])})'
            else:
                filt = f'(memberUid={escape_filter_chars(uid)})'
            conn.search(groups_dn(), filt, attributes=['cn'])
            result = []
            for entry in conn.response:
                if entry.get('type') == 'searchResEntry':
                    result.extend(values(entry, 'cn'))
            return sorted(set(result))
    except Exception:
        return []


def get_group_members(group_name):
    """Query live members of an LDAP group with uid, name, and mail (matching ldap_manager.py:get_group_members)."""
    from ldap3.utils.conv import escape_filter_chars
    if group_name.casefold() in {g.casefold() for g in system_groups()}:
        raise ValueError('group_not_allowed')
    attr = config('GROUP_MEMBER_ATTRIBUTE', 'member')
    if attr not in ('member', 'memberUid'):
        raise ValueError('unsupported_member_attribute')
    with connection() as conn:
        conn.search(groups_dn(), '(cn=' + escape_filter_chars(group_name) + ')', attributes=['cn', attr], size_limit=2)
        rows = [r for r in conn.response if r.get('type') == 'searchResEntry']
        if conn.result.get('result') != 0 or len(rows) != 1:
            raise ValueError('group_not_unique_or_missing')
        raw_members = values(rows[0], attr)
        members = []
        for raw_val in raw_members:
            if attr == 'member':
                uid = ''
                for part in raw_val.split(','):
                    p = part.strip()
                    if p.lower().startswith('uid='):
                        uid = p[4:]
                        break
            else:
                uid = raw_val.strip()
            if not uid:
                continue
            info = {'uid': uid, 'name': '', 'mail': ''}
            try:
                u_row = lookup(conn, uid, ['uid', 'gecos', 'cn', 'mail'])
                info['name'] = _scalar(values(u_row, 'gecos')) or _scalar(values(u_row, 'cn'))
                info['mail'] = _scalar(values(u_row, 'mail'))
            except Exception:
                pass
            members.append(info)
        return members


def _update_access_group_lists(add_group=None, add_period=False, remove_group=None):
    with transaction.atomic():
        item, _ = SystemConfiguration.objects.get_or_create(pk='access')
        item = SystemConfiguration.objects.select_for_update().get(pk='access')
        current_vpn = [g.strip() for g in str(item.values.get('VPN_GROUPS', config('VPN_GROUPS', '00. VPN_User_Always|01. VPN_User_Period'))).split('|') if g.strip()]
        current_period = [g.strip() for g in str(item.values.get('PERIOD_GROUPS', config('PERIOD_GROUPS', '01. VPN_User_Period'))).split('|') if g.strip()]
        if add_group:
            if add_group not in current_vpn:
                current_vpn.append(add_group)
            if add_period and add_group not in current_period:
                current_period.append(add_group)
        if remove_group:
            current_vpn = [g for g in current_vpn if g != remove_group]
            current_period = [g for g in current_period if g != remove_group]
        item.values['VPN_GROUPS'] = '|'.join(current_vpn)
        item.values['PERIOD_GROUPS'] = '|'.join(current_period)
        item.version += 1
        item.save()


def create_ldap_group(group_name, group_type='always', actor=None):
    name = str(group_name or '').strip()
    if not name or len(name) > 120 or '\n' in name or '\r' in name:
        raise ValueError('invalid_group_name')
    if name.casefold() in {g.casefold() for g in system_groups()}:
        raise ValueError('group_not_allowed')
    with connection() as conn:
        conn.search(groups_dn(), '(objectClass=posixGroup)', attributes=['cn', 'gidNumber'])
        nums = []
        for r in conn.response:
            if r.get('type') != 'searchResEntry':
                continue
            if any(c.casefold() == name.casefold() for c in values(r, 'cn')):
                raise ValueError('group_already_exists')
            for g in values(r, 'gidNumber'):
                if g.isdigit():
                    nums.append(int(g))
        gid_number = max(nums) + 1 if nums else 1001000
        group_dn = f'cn={name},{groups_dn()}'
        ok = conn.add(
            group_dn,
            attributes={
                'objectClass': ['top', 'posixGroup', 'extensibleObject'],
                'cn': [name],
                'gidNumber': [str(gid_number)],
            },
        )
        if not ok:
            raise ValueError('ldap_group_create_failed')
    _update_access_group_lists(add_group=name, add_period=(group_type == 'period'))
    AuditEvent.objects.create(
        actor=actor,
        action='directory.group_created',
        data={'group': name, 'group_type': group_type, 'gid_number': gid_number},
    )
    return {'group': name, 'gid_number': gid_number, 'group_type': group_type}


def delete_ldap_group(group_name, actor=None):
    name = str(group_name or '').strip()
    if not name or name.casefold() in {g.casefold() for g in system_groups()}:
        raise ValueError('group_not_allowed')
    with connection() as conn:
        entry, _ = group_entry(conn, name)
        if not conn.delete(entry['dn']):
            raise ValueError('ldap_group_delete_failed')
    _update_access_group_lists(remove_group=name)
    deleted_count, _ = DirectoryLease.objects.filter(group=name).delete()
    AuditEvent.objects.create(
        actor=actor,
        action='directory.group_deleted',
        data={'group': name, 'leases_deleted': deleted_count},
    )
    return {'group': name, 'leases_deleted': deleted_count}


def remove_member_from_group(uid, group_name, actor=None):
    from ldap3 import MODIFY_DELETE
    uid = str(uid or '').strip()
    group_name = str(group_name or '').strip()
    if not uid or _is_protected_uid(uid):
        raise ValueError('protected_directory_account')
    with connection() as conn:
        entry, attr = group_entry(conn, group_name)
        if attr == 'member':
            row = lookup(conn, uid, ['uid'])
            value = row['dn']
        else:
            value = uid
        present = value.casefold() in [v.casefold() for v in values(entry, attr)]
        if present:
            if not conn.modify(entry['dn'], {attr: [(MODIFY_DELETE, [value])]}):
                raise ValueError('ldap_group_write_failed')
    DirectoryLease.objects.filter(uid=uid, group=group_name).delete()
    AuditEvent.objects.create(
        actor=actor,
        action='directory.vpn_removed',
        data={'uid': uid, 'group': group_name},
    )
    return {'uid': uid, 'group': group_name}


def create_ldap_user(uid, password, name, mail='', actor=None, send_mail=False):
    uid = str(uid or '').strip()
    name = str(name or '').strip()
    mail = str(mail or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9._-]{2,128}', uid) or _is_protected_uid(uid):
        raise ValueError('invalid_uid')
    if not name or len(name) > 80:
        raise ValueError('invalid_name')
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise ValueError('password_length_8_to_128_required')

    id_attr = ldap_config('LDAP_ID_ATTRIBUTE', 'entryUUID') or 'entryUUID'
    source = ldap_config('LDAP_DIRECTORY_SOURCE', 'synology') or 'synology'
    with connection() as conn:
        conn.search(users_dn(), '(objectClass=posixAccount)', attributes=['uid', 'uidNumber'])
        nums = []
        for r in conn.response:
            if r.get('type') != 'searchResEntry':
                continue
            if any(u.casefold() == uid.casefold() for u in values(r, 'uid')):
                raise ValueError('uid_already_exists')
            for n in values(r, 'uidNumber'):
                if n.isdigit():
                    nums.append(int(n))
        uid_number = max(nums) + 1 if nums else 1001000
        user_dn = f'uid={uid},{users_dn()}'
        attrs = {
            'objectClass': ['top', 'posixAccount', 'shadowAccount', 'person', 'organizationalPerson', 'inetOrgPerson', 'extensibleObject'],
            'uid': [uid],
            'cn': [uid],
            'sn': [uid],
            'gecos': [name],
            'displayName': [name],
            'userPassword': [password],
            'uidNumber': [str(uid_number)],
            'gidNumber': ['1000001'],
            'homeDirectory': [f'/home/{uid}'],
            'loginShell': ['/bin/sh'],
            'shadowLastChange': ['20000'],
            'shadowMin': ['0'],
            'shadowMax': ['99999'],
            'shadowWarning': ['7'],
            'shadowExpire': ['-1'],
            'shadowInactive': ['0'],
            'shadowFlag': ['0'],
        }
        if mail:
            attrs['mail'] = [mail]
        if not conn.add(user_dn, attributes=attrs):
            raise ValueError('ldap_user_create_failed')
        created_row = lookup(conn, uid, ['uid', id_attr])
        entry_id = _scalar(values(created_row, id_attr)) or uid

    User = get_user_model()
    with transaction.atomic():
        company = Company.objects.filter(active=True).order_by('code').first()
        if not company:
            company, _ = Company.objects.get_or_create(code='BJC', defaults={'name': '범진'})
        org, _ = Organization.objects.get_or_create(company=company, parent=None, name='미배정')
        user, _ = User.objects.get_or_create(username=uid, defaults={'is_active': True})
        user.is_active = True
        user.set_unusable_password()
        user.save(update_fields=['is_active', 'password'])
        emp = Employee.objects.filter(directory_uid=uid).first() or Employee.objects.filter(user=user).first()
        if emp:
            emp.user = user
            emp.name = name
            if mail:
                emp.email = mail
            emp.directory_source = source
            emp.directory_uid = uid
            emp.directory_id = entry_id[:255]
            emp.active = True
            emp.save()
        else:
            emp = Employee.objects.create(
                user=user,
                company=company,
                organization=org,
                name=name,
                email=mail,
                directory_source=source,
                directory_uid=uid,
                directory_id=entry_id[:255],
                active=True,
            )
    AuditEvent.objects.create(
        actor=actor,
        company=emp.company,
        action='directory.account_created',
        data={'employee_id': str(emp.pk), 'uid': uid, 'name': name, 'uid_number': uid_number},
    )
    mail_msg = ''
    if send_mail and mail:
        _, mail_msg = send_direct_account_email(mail, name, uid, password, action='create')
    return {'employee_id': str(emp.pk), 'uid': uid, 'name': name, 'mail': mail, 'mail_msg': mail_msg}


def delete_ldap_user(uid, actor=None):
    uid = str(uid or '').strip()
    if not uid or _is_protected_uid(uid) or (actor and actor.username.casefold() == uid.casefold()):
        raise ValueError('protected_directory_account')
    with connection() as conn:
        row = lookup(conn, uid, ['uid'])
        if row['dn'].casefold() == str(ldap_config('LDAP_BIND_DN')).casefold():
            raise ValueError('protected_bind_account')
        if not conn.delete(row['dn']):
            raise ValueError('ldap_user_delete_failed')
    with transaction.atomic():
        emps = list(Employee.objects.filter(directory_uid=uid).select_related('user', 'company'))
        for emp in emps:
            if emp.user_id and emp.user.is_superuser:
                continue
            emp.active = False
            emp.directory_id = ''
            emp.save(update_fields=['active', 'directory_id'])
            if emp.user_id:
                emp.user.is_active = False
                emp.user.save(update_fields=['is_active'])
        DirectoryLease.objects.filter(uid=uid).delete()
    AuditEvent.objects.create(
        actor=actor,
        company=emps[0].company if emps else None,
        action='directory.account_deleted',
        data={'uid': uid},
    )
    return {'uid': uid}
