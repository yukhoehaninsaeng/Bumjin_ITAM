"""Groupware VPN approval sync matching gw_sync.py logic (auto-match, period fallback, immediate LDAP apply, notifications)."""
import json
import re
import ssl
from datetime import date, datetime, timedelta
from html import unescape
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from . import directory_access as access
from .ldap_department import config as ldap_config, connection as ldap_connection, values as ldap_values
from .models import AuditEvent, DirectoryLease, Employee, SystemConfiguration, VpnApproval
from .runtime_settings import cipher, decrypt, encryption_key


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('groupware_redirect_not_allowed')


def _validate_base_url():
    base = str(access.config('GW_URL')).rstrip('/')
    url = urlsplit(base)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
        raise ValueError('groupware_https_origin_required')
    return base


def _load_saved_session():
    configured = str(access.config('GW_COOKIE')).strip()
    if configured:
        return configured, True, None
    row = SystemConfiguration.objects.filter(pk='gw_session').first()
    if not row or not row.secrets or not encryption_key():
        return '', False, None
    try:
        data = decrypt(row.secrets)
        saved_at = datetime.fromisoformat(data.get('at', ''))
        if (timezone.now() - saved_at).total_seconds() > 21600:
            return '', False, saved_at.isoformat()
        cookie = str(data.get('cookie', '')).strip()
        return cookie, bool(cookie), saved_at.isoformat()
    except Exception:
        return '', False, None


def _save_session(cookie):
    if not cookie or not encryption_key():
        return
    try:
        now = timezone.localtime(timezone.now())
        item, _ = SystemConfiguration.objects.get_or_create(pk='gw_session')
        item.values = {'at': now.strftime('%Y-%m-%d %H:%M:%S')}
        item.secrets = cipher().encrypt(json.dumps({'cookie': cookie, 'at': timezone.now().isoformat()}).encode()).decode()
        item.version += 1
        item.save()
    except Exception:
        pass


def session_status():
    configured = bool(str(access.config('GW_COOKIE')).strip())
    if configured:
        return {'ok': True, 'saved_at': '설정 쿠키 사용'}
    row = SystemConfiguration.objects.filter(pk='gw_session').first()
    _, ok, _ = _load_saved_session()
    saved_at = (row.values or {}).get('at', '없음') if row else '없음'
    return {'ok': ok, 'saved_at': saved_at}


def login():
    base = _validate_base_url()
    if not access.config('GW_USERNAME') or not access.config('GW_PASSWORD'):
        raise ValueError('groupware_credentials_required')
    jar = CookieJar()
    opener = build_opener(
        NoRedirect(),
        HTTPSHandler(context=ssl.create_default_context(cafile=access.config('GW_CA_FILE') or None)),
        HTTPCookieProcessor(jar),
    )
    body = json.dumps({
        'username': access.config('GW_USERNAME'),
        'password': access.config('GW_PASSWORD'),
        'captcha': '',
    }).encode()
    req = Request(
        base + '/api/login',
        data=body,
        headers={'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0'},
    )
    with opener.open(req, timeout=15) as response:
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise ValueError('login_response_too_large')
        data = json.loads(raw)
    if str(data.get('code')) != '200':
        raise ValueError('groupware_login_failed')
    cookie = '; '.join(c.name + '=' + c.value for c in jar)
    if not cookie:
        raise ValueError('groupware_session_missing')
    _save_session(cookie)
    return cookie


def get_session():
    cookie, ok, _ = _load_saved_session()
    if ok and cookie:
        return cookie
    return login()


def api(path, cookie=None, retry=True):
    base = _validate_base_url()
    cookie = cookie or get_session()
    if not cookie or '\n' in cookie or '\r' in cookie:
        raise ValueError('groupware_session_required')
    context = ssl.create_default_context(cafile=access.config('GW_CA_FILE') or None)
    opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
    req = Request(base + path, headers={'Cookie': cookie, 'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0'})
    try:
        with opener.open(req, timeout=15) as response:
            raw = response.read(2097153)
            if len(raw) > 2097152:
                raise ValueError('groupware_response_too_large')
            result = json.loads(raw)
    except HTTPError as error:
        if error.code in (401, 403) and retry and access.config('GW_USERNAME') and access.config('GW_PASSWORD'):
            new_cookie = login()
            return api(path, new_cookie, retry=False)
        raise
    if str(result.get('code')) != '200':
        raise ValueError('groupware_api_error')
    return result.get('data')


def period(detail, completed_date=None):
    """Parse VPN request period matching gw_sync.py (with single-date, document fallback, and default 30-day fallback)."""
    completed_date = completed_date or access.local_today()
    try:
        default_days = int(access.config('DEFAULT_VPN_DAYS', '30') or 30)
    except (TypeError, ValueError):
        default_days = 30
    default_days = max(1, min(365, default_days))

    doc_data = detail.get('document', {}) if isinstance(detail, dict) else {}
    raw_html = str(doc_data.get('docBodyContent', '') or '')
    text = unescape(re.sub(r'<[^>]*>', ' ', raw_html))
    text = re.sub(r'\s+', ' ', text).strip()

    start = completed_date
    expire = completed_date + timedelta(days=default_days)
    note = ''

    try:
        if not raw_html:
            raise ValueError('docBodyContent 없음')
        section = re.search(r'요청\s*기간(.{0,120})', text)
        if section:
            dates = re.findall(r'\d{4}-\d{2}-\d{2}', section.group(1))
            if len(dates) >= 2:
                start, expire = map(date.fromisoformat, dates[:2])
            elif len(dates) == 1:
                start = completed_date
                expire = date.fromisoformat(dates[0])
                note = '부분 파싱(완료일~종료일)'
            else:
                raise ValueError('요청 기간 내 날짜 없음')
        else:
            all_dates = re.findall(r'\d{4}-\d{2}-\d{2}', text)
            drafted = str(doc_data.get('draftedAt', ''))[:10]
            vpn_dates = [d for d in all_dates if d != drafted]
            if len(vpn_dates) >= 2:
                start, expire = map(date.fromisoformat, vpn_dates[:2])
                note = '본문 날짜 fallback'
            else:
                raise ValueError('날짜 패턴 없음')
    except ValueError as err:
        start = completed_date
        expire = completed_date + timedelta(days=default_days)
        note = f'기본기간 적용({default_days}일): {err}'

    if expire < start or (expire - start).days > 90:
        start = completed_date
        expire = completed_date + timedelta(days=default_days)
        note = f'기간 범위 이상 → 기본기간 적용({default_days}일)'

    return start, expire, note


def _ldap_uid_by_name(name):
    """Fallback LDAP gecos search matching gw_sync.py:ldap_search_uid_by_name."""
    if not name or not ldap_config('LDAP_HOST'):
        return ''
    try:
        from ldap3.utils.conv import escape_filter_chars
        with ldap_connection() as conn:
            conn.search(access.users_dn(), f'(gecos={escape_filter_chars(name)})', attributes=['uid', 'gecos'], size_limit=3)
            matches = []
            for r in conn.response:
                if r.get('type') != 'searchResEntry':
                    continue
                for u in ldap_values(r, 'uid'):
                    if not access._is_protected_uid(u):
                        matches.append(u)
            if len(set(matches)) == 1:
                return matches[0]
    except Exception:
        pass
    return ''


def match_employee(document):
    """Match groupware drafter to an active LDAP-linked Employee (ID hint first, then unique name/gecos)."""
    source = ldap_config('LDAP_DIRECTORY_SOURCE', 'synology')
    base_qs = Employee.objects.filter(active=True, company__active=True, directory_source=source).exclude(directory_id='').select_related('company', 'user')

    drafter_id = str(document.get('drafterId', '') or '').strip()
    if drafter_id:
        matches = list(base_qs.filter(Q(directory_uid=drafter_id) | Q(groupware_uid=drafter_id))[:2])
        if len(matches) == 1:
            return matches[0]

    drafter_name = str(document.get('drafterName', '') or '').strip()
    if drafter_name:
        matches = list(base_qs.filter(name=drafter_name)[:2])
        if len(matches) == 1:
            return matches[0]
        uid = _ldap_uid_by_name(drafter_name)
        if uid:
            emp = base_qs.filter(directory_uid=uid).first()
            if emp:
                return emp
    return None


def fetch_document_detail(doc_id):
    cookie = get_session()
    key = str(doc_id or '').strip()
    if not key or len(key) > 120:
        raise ValueError('invalid_document_id')
    return api('/api/approval/document/' + quote(key, safe=''), cookie)


def fetch_all_documents(cookie=None, max_pages=10):
    cookie = cookie or get_session()
    all_docs = []
    for page in range(max_pages):
        docs = api(
            f'/api/approval/todoviewer/all?page={page}&offset=100&property=document.draftedAt&direction=desc&searchtype=formName&keyword=VPN',
            cookie,
        )
        if not isinstance(docs, list):
            raise ValueError('unexpected_groupware_list')
        all_docs.extend(d for d in docs if 'VPN' in d.get('formName', ''))
        if len(docs) < 100:
            break
    return all_docs


def sync_approvals(actor=None, dry_run=False):
    """Run gw_sync.py-style sync: fetch completed VPN approvals, parse period, auto-match, upsert lease, apply LDAP, and notify."""
    today = access.local_today()
    group = str(access.config('GW_VPN_GROUP', '01. VPN_User_Period')).strip()
    if group not in access.groups():
        raise ValueError('gw_vpn_group_not_allowed')

    cookie = get_session()
    documents = fetch_all_documents(cookie=cookie)
    existing_approvals = {
        a.pk: a for a in VpnApproval.objects.all()
    }
    report = {
        'mode': 'dry_run' if dry_run else 'apply',
        'fetched': 0,
        'processed': 0,
        'created': 0,
        'extended': 0,
        'skipped': 0,
        'failed': 0,
        'review': 0,
        'items': [],
    }
    notify_results = []

    for document in documents:
        if document.get('apprStatus') != 'APPROVAL' or document.get('docStatus') != 'COMPLETE':
            continue
        key = str(document.get('id', '')).strip()
        if not key or len(key) > 120:
            continue
        report['fetched'] += 1

        prev = existing_approvals.get(key)
        if prev and prev.status in ('applied', 'excluded', 'legacy_processed'):
            continue

        doc_num = str(document.get('docNum', '') or '')[:120]
        drafter = str(document.get('drafterName', '') or '')[:128]
        drafter_id = str(document.get('drafterId', '') or '')[:128]
        completed_raw = str(document.get('completedAt', '') or '')
        try:
            completed_date = date.fromisoformat(completed_raw[:10]) if completed_raw else today
        except ValueError:
            completed_date = today

        detail = api('/api/approval/document/' + quote(key, safe=''), cookie)
        starts, expires, period_note = period(detail if isinstance(detail, dict) else {}, completed_date=completed_date)
        employee = match_employee(document)

        if not employee:
            report['review'] += 1
            report['failed'] += 1
            if not dry_run:
                VpnApproval.objects.update_or_create(
                    pk=key,
                    defaults={
                        'document_number': doc_num,
                        'drafter': drafter,
                        'account_hint': drafter_id,
                        'starts_on': starts,
                        'expires_on': expires,
                        'status': 'review',
                        'reason': 'LDAP 계정 없음' + (f' ({period_note})' if period_note else ''),
                        'metadata': {'completed_at': completed_raw[:40]},
                    },
                )
            item_result = {
                'ok': False,
                'action': 'unmapped',
                'doc_id': key,
                'doc_num': doc_num,
                'name': drafter,
                'uid': '미확인',
                'start': str(starts),
                'expire': str(expires),
                'note': 'LDAP 계정 없음',
            }
            report['items'].append(item_result)
            notify_results.append(item_result)
            continue

        uid = employee.directory_uid
        existing_lease = DirectoryLease.objects.filter(uid=uid, group=group).first()
        is_active_existing = bool(
            existing_lease
            and existing_lease.enabled
            and (existing_lease.permanent or (existing_lease.expires_on and existing_lease.expires_on >= today))
        )

        if is_active_existing:
            if existing_lease.permanent:
                new_start = min(existing_lease.starts_on, starts)
                new_expire = None
                unchanged = (existing_lease.starts_on == new_start and existing_lease.observed_member is True)
            else:
                new_start = min(existing_lease.starts_on, starts)
                new_expire = max(existing_lease.expires_on, expires)
                unchanged = (
                    existing_lease.starts_on == new_start
                    and existing_lease.expires_on == new_expire
                    and existing_lease.sync_state == 'synced'
                )
            if unchanged:
                report['skipped'] += 1
                if not dry_run:
                    VpnApproval.objects.update_or_create(
                        pk=key,
                        defaults={
                            'document_number': doc_num,
                            'drafter': drafter,
                            'account_hint': drafter_id,
                            'starts_on': starts,
                            'expires_on': expires,
                            'employee': employee,
                            'status': 'applied',
                            'reason': '기간동일스킵',
                            'metadata': {'completed_at': completed_raw[:40]},
                        },
                    )
                report['items'].append({
                    'ok': True,
                    'action': 'skip',
                    'doc_id': key,
                    'doc_num': doc_num,
                    'name': drafter or employee.name,
                    'uid': uid,
                    'start': str(new_start),
                    'expire': '상시' if not new_expire else str(new_expire),
                    'note': '기간 동일(스킵)',
                })
                continue

            action_note = f'기간연장({existing_lease.expires_on or "상시"}→{new_expire or "상시"})'
            if dry_run:
                report['extended'] += 1
                report['items'].append({
                    'ok': True,
                    'action': 'dry_run_extend',
                    'doc_id': key,
                    'doc_num': doc_num,
                    'name': drafter or employee.name,
                    'uid': uid,
                    'start': str(new_start),
                    'expire': '상시' if not new_expire else str(new_expire),
                    'note': f'DRY-RUN {action_note}',
                })
                continue

            with transaction.atomic():
                Employee.objects.select_for_update().get(pk=employee.pk)
                lease = DirectoryLease.objects.select_for_update().get(pk=existing_lease.pk)
                lease.employee = employee
                lease.directory_id = employee.directory_id
                lease.starts_on = new_start
                lease.expires_on = new_expire
                lease.enabled = True
                lease.description = f'그룹웨어 자동등록({doc_num})'[:500]
                lease.source = 'groupware'
                lease.sync_state = 'pending'
                lease.version += 1
                lease.save()
                VpnApproval.objects.update_or_create(
                    pk=key,
                    defaults={
                        'document_number': doc_num,
                        'drafter': drafter,
                        'account_hint': drafter_id,
                        'starts_on': starts,
                        'expires_on': expires,
                        'employee': employee,
                        'status': 'applied',
                        'reason': period_note,
                        'metadata': {'completed_at': completed_raw[:40]},
                    },
                )
            lease = access.apply_lease(lease.pk, actor=actor)
            ok = lease.sync_state == 'synced'
            if ok:
                report['extended'] += 1
                report['processed'] += 1
            else:
                report['failed'] += 1
            item_result = {
                'ok': ok,
                'action': 'extend',
                'doc_id': key,
                'doc_num': doc_num,
                'name': drafter or employee.name,
                'uid': uid,
                'start': str(lease.starts_on),
                'expire': '상시' if lease.permanent or not lease.expires_on else str(lease.expires_on),
                'note': action_note if ok else f'LDAP 반영 실패({lease.error_code})',
            }
            report['items'].append(item_result)
            notify_results.append(item_result)
        else:
            if dry_run:
                report['created'] += 1
                report['items'].append({
                    'ok': True,
                    'action': 'dry_run_create',
                    'doc_id': key,
                    'doc_num': doc_num,
                    'name': drafter or employee.name,
                    'uid': uid,
                    'start': str(starts),
                    'expire': str(expires),
                    'note': 'DRY-RUN 신규등록 예정' + (f' ({period_note})' if period_note else ''),
                })
                continue

            with transaction.atomic():
                Employee.objects.select_for_update().get(pk=employee.pk)
                lease = DirectoryLease.objects.select_for_update().filter(uid=uid, group=group).first()
                if lease is None:
                    lease = DirectoryLease(uid=uid, group=group, starts_on=starts)
                lease.employee = employee
                lease.directory_id = employee.directory_id
                lease.starts_on = starts
                lease.expires_on = expires
                lease.permanent = False
                lease.enabled = True
                lease.description = f'그룹웨어 자동등록({doc_num})'[:500]
                lease.source = 'groupware'
                lease.sync_state = 'pending'
                lease.version += 1
                lease.save()
                VpnApproval.objects.update_or_create(
                    pk=key,
                    defaults={
                        'document_number': doc_num,
                        'drafter': drafter,
                        'account_hint': drafter_id,
                        'starts_on': starts,
                        'expires_on': expires,
                        'employee': employee,
                        'status': 'applied',
                        'reason': period_note,
                        'metadata': {'completed_at': completed_raw[:40]},
                    },
                )
            lease = access.apply_lease(lease.pk, actor=actor)
            ok = lease.sync_state == 'synced'
            if ok:
                report['created'] += 1
                report['processed'] += 1
            else:
                report['failed'] += 1
            item_result = {
                'ok': ok,
                'action': 'create',
                'doc_id': key,
                'doc_num': doc_num,
                'name': drafter or employee.name,
                'uid': uid,
                'start': str(lease.starts_on),
                'expire': str(lease.expires_on),
                'note': ('정상' + (f' ({period_note})' if period_note else '')) if ok else f'LDAP 추가 실패({lease.error_code})',
            }
            report['items'].append(item_result)
            notify_results.append(item_result)

    if not dry_run and notify_results:
        access.send_gw_sync_summary(notify_results)
        access.notify()

    AuditEvent.objects.create(
        actor=actor,
        action='directory.gw_dryrun' if dry_run else 'directory.gw_synced',
        data={k: v for k, v in report.items() if k != 'items'} | {'item_count': len(report['items'])},
    )
    return report


def fetch_approvals(actor=None):
    """Fetch and store groupware approvals for review without applying LDAP (also returns period & match hints)."""
    today = access.local_today()
    report = {'fetched': 0, 'new': 0, 'review': 0}
    cookie = get_session()
    documents = fetch_all_documents(cookie=cookie)
    for document in documents:
        if document.get('apprStatus') != 'APPROVAL' or document.get('docStatus') != 'COMPLETE':
            continue
        key = str(document.get('id', '')).strip()
        if not key or len(key) > 120:
            continue
        report['fetched'] += 1
        if VpnApproval.objects.filter(pk=key).exists():
            continue
        completed_raw = str(document.get('completedAt', '') or '')
        try:
            completed_date = date.fromisoformat(completed_raw[:10]) if completed_raw else today
        except ValueError:
            completed_date = today
        detail = api('/api/approval/document/' + quote(key, safe=''), cookie)
        starts, expires, reason = period(detail if isinstance(detail, dict) else {}, completed_date=completed_date)
        employee = match_employee(document)
        VpnApproval.objects.get_or_create(
            pk=key,
            defaults={
                'document_number': str(document.get('docNum', ''))[:120],
                'drafter': str(document.get('drafterName', ''))[:128],
                'account_hint': str(document.get('drafterId', ''))[:128],
                'starts_on': starts,
                'expires_on': expires,
                'employee': employee,
                'reason': reason,
                'metadata': {'completed_at': completed_raw[:40]},
            },
        )
        report['new'] += 1
        report['review'] += 1
    AuditEvent.objects.create(actor=actor, action='directory.gw_fetched', data=report)
    return report


def test_connection():
    """Step-by-step test matching gw_sync.py --test: login, fetch documents, and check LDAP UID mapping."""
    steps = []
    cookie = login()
    steps.append({'step': 'login', 'ok': True, 'message': '그룹웨어 로그인 성공'})
    docs = fetch_all_documents(cookie=cookie, max_pages=1)
    steps.append({'step': 'fetch', 'ok': True, 'message': f'VPN 신청 문서 {len(docs)}건 조회'})
    group = str(access.config('GW_VPN_GROUP', '01. VPN_User_Period')).strip()
    mapped = []
    for d in docs[:30]:
        doc_id = str(d.get('id', ''))
        emp = match_employee(d)
        existing_app = VpnApproval.objects.filter(pk=doc_id).first()
        in_lease = DirectoryLease.objects.filter(uid=emp.directory_uid, group=group, enabled=True).exists() if emp else False
        status = (
            '처리됨' if existing_app and existing_app.status in ('applied', 'excluded', 'legacy_processed')
            else 'UID없음' if not emp
            else '이미등록' if in_lease
            else '등록예정'
        )
        mapped.append({
            'doc_id': doc_id,
            'doc_num': d.get('docNum', ''),
            'drafter': d.get('drafterName', ''),
            'uid': emp.directory_uid if emp else '',
            'status': status,
            'appr_status': d.get('apprStatus', ''),
            'doc_status': d.get('docStatus', ''),
        })
    steps.append({
        'step': 'mapping',
        'ok': True,
        'message': f'신규 등록 예정 {sum(1 for m in mapped if m["status"] == "등록예정")}건',
        'items': mapped,
    })
    return {'ok': True, 'steps': steps}
