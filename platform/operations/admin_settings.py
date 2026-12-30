"""System-wide configuration and explicit scoped grants; only global system administrators."""
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from .models import SystemConfiguration, RoleGrant, Employee, Company, SupportTeam, AuditEvent
from .runtime_settings import cipher, decrypt, encryption_key, display_timezone

MAIL_FIELDS={
 'ENABLED':'bool','PUBLIC_BASE_URL':'text','FROM_EMAIL':'email','FROM_NAME':'text','REPLY_ADDRESS':'email','NOTIFY_EMAILS':'text',
 'SMTP_HOST':'host','SMTP_PORT':'port','SMTP_USER':'text','SMTP_PASSWORD':'secret','SMTP_USE_TLS':'bool','SMTP_USE_SSL':'bool',
 'INBOUND_ENABLED':'bool','IMAP_HOST':'host','IMAP_PORT':'port','IMAP_USER':'text','IMAP_PASSWORD':'secret',
 'IMAP_FOLDER':'text','IMAP_CA_FILE':'text','AUTH_SERV_ID':'text'}
LDAP_FIELDS={
 'LDAP_HOST':'host','LDAP_PORT':'port','LDAP_BASE_DN':'text','LDAP_BIND_DN':'text','LDAP_BIND_PASSWORD':'secret',
 'LDAP_CA_FILE':'text','LDAP_DIRECTORY_SOURCE':'text','LDAP_ID_ATTRIBUTE':'attribute','LDAP_USER_FILTER':'text',
 'LDAP_DEPARTMENT_ATTRIBUTE':'attribute','LDAP_DEPARTMENT_WRITE_ENABLED':'bool','LDAP_TLS_VERIFY':'bool'}
ACCESS_FIELDS={'VPN_WRITE_ENABLED':'bool','PASSWORD_WRITE_ENABLED':'bool','PASSWORD_RECOVERY_ENABLED':'bool','EXPIRY_DISABLE_ACCOUNT':'bool','LDAP_USERS_DN':'text','LDAP_GROUPS_DN':'text','GROUP_MEMBER_ATTRIBUTE':'attribute',
 'VPN_GROUPS':'text','PERIOD_GROUPS':'text','SYSTEM_GROUPS':'text','GW_VPN_GROUP':'text','DEFAULT_VPN_DAYS':'int','GW_URL':'text','GW_USERNAME':'text','GW_PASSWORD':'secret','GW_COOKIE':'secret','GW_CA_FILE':'text','ADMIN_NOTIFY_EMAIL':'email','VPN_INTERNAL_URL':'text','VPN_EXTERNAL_URL':'text'}
SCHEMAS={'mail':MAIL_FIELDS,'ldap':LDAP_FIELDS,'system':{'TIME_ZONE':'timezone'},'access':ACCESS_FIELDS}
DEFAULTS={'mail':{'ENABLED':'0','FROM_NAME':'BUMJIN IT 지원센터','NOTIFY_EMAILS':'','SMTP_PORT':'25','SMTP_USE_TLS':'0','SMTP_USE_SSL':'0','INBOUND_ENABLED':'0','IMAP_PORT':'993','IMAP_FOLDER':'INBOX'},
 'ldap':{'LDAP_PORT':'636','LDAP_DIRECTORY_SOURCE':'synology','LDAP_ID_ATTRIBUTE':'entryUUID','LDAP_USER_FILTER':'(objectClass=posixAccount)','LDAP_DEPARTMENT_WRITE_ENABLED':'0','LDAP_TLS_VERIFY':'1'},'system':{'TIME_ZONE':'Asia/Seoul'},'access':{'VPN_WRITE_ENABLED':'0','PASSWORD_WRITE_ENABLED':'0','PASSWORD_RECOVERY_ENABLED':'0','EXPIRY_DISABLE_ACCOUNT':'1','GROUP_MEMBER_ATTRIBUTE':'member','VPN_GROUPS':'00. VPN_User_Always|01. VPN_User_Period','PERIOD_GROUPS':'01. VPN_User_Period','SYSTEM_GROUPS':'users|groups|Directory Operators|Directory Clients|Directory Consumers|administrators','GW_VPN_GROUP':'01. VPN_User_Period','DEFAULT_VPN_DAYS':'30'}}


def require_admin(user):
    if not user.is_authenticated or not user.is_active or not RoleGrant.objects.filter(user=user,role='system_admin',scope_type='GLOBAL',company__isnull=True).exists():
        raise PermissionDenied('전체 범위의 시스템 관리자 권한이 필요합니다.')


def public_group(group):
    from .runtime_settings import row
    from .ticket_mail import config as mail_config
    from .ldap_department import config as ldap_config
    from .directory_access import config as access_config
    item=row(group);result={};configured={}
    for key,kind in SCHEMAS[group].items():
        if kind=='secret':
            # Presence only; no decryption and no plaintext in API responses.
            legacy=getattr(settings,{'mail':'ITAM_MAIL','ldap':'ITAM_LDAP','access':'ITAM_ACCESS'}[group],{})
            import os
            configured[key]=bool(item and key in item.values.get('_secret_keys',[])) or bool(legacy.get(key) or os.environ.get({'mail':'ITAM_MAIL_','ldap':'','access':'ITAM_ACCESS_'}[group]+key))
        elif group=='system':result[key]=display_timezone()
        else:result[key]={'mail':mail_config,'ldap':ldap_config,'access':access_config}[group](key,DEFAULTS[group].get(key,''))
    return {'values':result,'secret_configured':configured,'version':item.version if item else 0}


def validate(group,values):
    if not isinstance(values,dict) or set(values)-SCHEMAS[group].keys():raise ValidationError('설정 항목을 확인하세요.')
    cleaned={}
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError as DjangoValidationError
    for key,value in values.items():
        kind=SCHEMAS[group][key]
        if not isinstance(value,(str,int,bool)):raise ValidationError('설정값 형식을 확인하세요.')
        value=str(value).strip() if kind!='secret' else str(value)
        if len(value)>2048 or '\n' in value or '\r' in value:raise ValidationError('설정값 길이/줄바꿈을 확인하세요.')
        if kind=='bool':
            if value.lower() not in ('0','1','true','false'):raise ValidationError('켜짐/꺼짐 값을 확인하세요.')
            value='1' if value.lower() in ('1','true') else '0'
        if kind=='port':
            if not value.isdigit() or not 1<=int(value)<=65535:raise ValidationError('포트는 1~65535입니다.')
        if kind=='int':
            if not value.isdigit() or not 1<=int(value)<=365:raise ValidationError('숫자는 1~365 사이로 입력하세요.')
        if kind=='host' and value and not re.fullmatch(r'[A-Za-z0-9_.:\-]+',value):raise ValidationError('호스트명 또는 IP만 입력하세요.')
        if kind=='attribute' and value and not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]*',value):raise ValidationError('LDAP 속성명을 확인하세요.')
        if kind=='email' and value:
            try:validate_email(value)
            except DjangoValidationError:raise ValidationError('이메일 주소를 확인하세요.')
        if key=='NOTIFY_EMAILS' and value:
            for part in value.replace(';',',').split(','):
                part=part.strip()
                if not part:continue
                try:validate_email(part)
                except DjangoValidationError:raise ValidationError('공통 알람 수신 이메일 형식을 확인하세요.')
        if kind=='timezone':
            try:ZoneInfo(value)
            except (ZoneInfoNotFoundError,ValueError):raise ValidationError('IANA 시간대를 선택하세요.')
        if key in ('PUBLIC_BASE_URL','GW_URL','VPN_INTERNAL_URL','VPN_EXTERNAL_URL') and value:
            from urllib.parse import urlsplit
            try:url=urlsplit(value)
            except ValueError:raise ValidationError('프로그램 접속 주소를 확인하세요.')
            if url.scheme not in ('https','http') or not url.hostname or url.username or url.password or (url.path not in ('','/') if key in ('PUBLIC_BASE_URL','GW_URL') else False) or url.query or url.fragment:raise ValidationError('프로그램의 http/https 기본 주소를 입력하세요.')
            value=value.rstrip('/')
        cleaned[key]=value
    return cleaned


def validate_ticket_categories(raw, *, valid_types=None, valid_priorities=None):
    if not isinstance(raw, list) or not (1 <= len(raw) <= 30):
        raise ValidationError("문의 종류를 1~30개 사이로 설정하세요.")
    cleaned = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationError("문의 종류 형식을 확인하세요.")
        code = str(item.get("code", "")).strip().upper()
        name = str(item.get("name", "")).strip()
        active = bool(item.get("active", True))
        default_type = str(item.get("default_type") or "").strip().upper()
        default_priority = str(item.get("default_priority") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,10}", code):
            raise ValidationError("앞자리 코드는 영문 대문자·숫자 2~10자로 입력하세요. (예: SW, HW, SAP)")
        if not (1 <= len(name) <= 40) or "\n" in name or "\r" in name:
            raise ValidationError("문의 종류 이름은 1~40자로 입력하세요.")
        if code in seen:
            raise ValidationError(f"중복된 앞자리 코드({code})가 있습니다.")
        if default_type and valid_types is not None and default_type not in valid_types:
            default_type = ""
        if default_priority and valid_priorities is not None and default_priority not in valid_priorities:
            default_priority = ""
        seen.add(code)
        cleaned.append({
            "code": code,
            "name": name,
            "default_type": default_type,
            "default_priority": default_priority,
            "active": active,
        })
    if not any(c["active"] for c in cleaned):
        raise ValidationError("최소 1개 이상의 문의 종류를 사용으로 설정하세요.")
    return cleaned


def validate_ticket_options(raw, label, *, max_code_len=20):
    if not isinstance(raw, list) or not (1 <= len(raw) <= 20):
        raise ValidationError(f"{label} 항목을 1~20개 사이로 설정하세요.")
    cleaned = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationError(f"{label} 형식을 확인하세요.")
        code = str(item.get("code", "")).strip().upper()
        name = str(item.get("name", "")).strip()
        active = bool(item.get("active", True))
        if not re.fullmatch(rf"[A-Z0-9_]{{2,{max_code_len}}}", code):
            raise ValidationError(f"{label} 코드는 영문 대문자·숫자·밑줄(_) 2~{max_code_len}자로 입력하세요.")
        if not (1 <= len(name) <= 40) or "\n" in name or "\r" in name:
            raise ValidationError(f"{label} 이름은 1~40자로 입력하세요.")
        if code in seen:
            raise ValidationError(f"중복된 {label} 코드({code})가 있습니다.")
        seen.add(code)
        cleaned.append({"code": code, "name": name, "active": active})
    if not any(c["active"] for c in cleaned):
        raise ValidationError(f"최소 1개 이상의 {label}을(를) 사용으로 설정하세요.")
    return cleaned


def validate_ticket_numbering(raw):
    if not isinstance(raw, dict):
        raise ValidationError("채번 규칙 형식을 확인하세요.")
    sep = str(raw.get("separator", "-"))
    if sep not in ("-", "_", "/"):
        raise ValidationError("구분자는 -, _, / 중 하나를 선택하세요.")
    df = str(raw.get("date_format", "YYYYMMDD"))
    if df not in ("YYYYMMDD", "YYMMDD", "YYYYMM", "NONE"):
        raise ValidationError("날짜 형식을 확인하세요.")
    try:
        digits = int(raw.get("seq_digits", 3))
    except (TypeError, ValueError):
        raise ValidationError("순번 자리수는 2~5 사이 숫자로 입력하세요.")
    if digits not in (2, 3, 4, 5):
        raise ValidationError("순번 자리수는 2~5 사이로 선택하세요.")
    return {"separator": sep, "date_format": df, "seq_digits": digits}


@api_view(['GET','PATCH'])
def configuration(request,group):
    require_admin(request.user)
    if group=='ticket':
        from .runtime_settings import (
            row,
            ticket_categories,
            ticket_numbering,
            ticket_priorities,
            ticket_types,
        )
        if request.method=='PATCH':
            if not isinstance(request.data,dict):raise ValidationError('JSON 객체를 입력하세요.')
            if not isinstance(request.data.get('version'),int):raise ValidationError('현재 설정 버전이 필요합니다.')
            types_val = (
                validate_ticket_options(request.data['types'], '요청 유형', max_code_len=20)
                if 'types' in request.data
                else ticket_types(active_only=False)
            )
            priorities_val = (
                validate_ticket_options(request.data['priorities'], '우선순위', max_code_len=10)
                if 'priorities' in request.data
                else ticket_priorities(active_only=False)
            )
            numbering_val = (
                validate_ticket_numbering(request.data['numbering'])
                if 'numbering' in request.data
                else ticket_numbering()
            )
            categories_val = validate_ticket_categories(
                request.data.get('categories'),
                valid_types={t['code'] for t in types_val},
                valid_priorities={p['code'] for p in priorities_val},
            )
            with transaction.atomic():
                item,created=SystemConfiguration.objects.get_or_create(pk='ticket')
                item=SystemConfiguration.objects.select_for_update().get(pk='ticket')
                expected=0 if created else item.version
                if request.data['version']!=expected:raise ValidationError('설정이 변경되었습니다. 새로고침 후 다시 저장하세요.')
                item.values={
                    'categories': categories_val,
                    'types': types_val,
                    'priorities': priorities_val,
                    'numbering': numbering_val,
                }
                item.version=1 if created else item.version+1;item.save()
                AuditEvent.objects.create(
                    actor=request.user,
                    action='settings.updated',
                    data={
                        'group': 'ticket',
                        'categories': [c['code'] for c in categories_val],
                        'types': [t['code'] for t in types_val],
                        'priorities': [p['code'] for p in priorities_val],
                        'numbering': numbering_val,
                        'version': item.version,
                    },
                )
        item=row('ticket')
        return Response({
            'data': {
                'categories': ticket_categories(active_only=False),
                'types': ticket_types(active_only=False),
                'priorities': ticket_priorities(active_only=False),
                'numbering': ticket_numbering(),
                'version': item.version if item else 0,
                'encryption_ready': bool(encryption_key()),
            }
        })
    if group not in SCHEMAS:raise ValidationError('설정 그룹을 확인하세요.')
    if request.method=='PATCH':
        if not isinstance(request.data,dict):raise ValidationError('JSON 객체를 입력하세요.')
        values=validate(group,request.data.get('values',{}))
        if not isinstance(request.data.get('version'),int):raise ValidationError('현재 설정 버전이 필요합니다.')
        with transaction.atomic():
            item,created=SystemConfiguration.objects.get_or_create(pk=group)
            item=SystemConfiguration.objects.select_for_update().get(pk=group)
            expected=0 if created else item.version
            if request.data['version']!=expected:raise ValidationError('설정이 변경되었습니다. 새로고침 후 다시 저장하세요.')
            secrets=None;changed=[]
            for key,value in values.items():
                if SCHEMAS[group][key]=='secret':
                    if not value:continue # Blank preserves saved or deployment password.
                    if secrets is None:
                        try:secrets=decrypt(item.secrets)
                        except ValueError as error:raise ValidationError(str(error))
                    secrets[key]=value;changed.append(key)
                else:item.values[key]=value;changed.append(key)
            if secrets is not None:
                try:item.secrets=cipher().encrypt(json.dumps(secrets).encode()).decode()
                except ValueError as error:raise ValidationError(str(error))
                item.values['_secret_keys']=list(secrets)
            item.version=1 if created else item.version+1;item.save()
            AuditEvent.objects.create(actor=request.user,action='settings.updated',data={'group':group,'fields':changed,'version':item.version})
    result=public_group(group)
    if group=='system':result['timezones']=sorted(available_timezones())
    result['encryption_ready']=bool(encryption_key())
    return Response({'data':result})


@api_view(['POST'])
def connection_test(request,group):
    require_admin(request.user)
    # Test saved settings only; never send a message or modify LDAP.
    ok=False;code='unsupported'
    try:
        if group=='mail':
            from .ticket_mail import smtp
            with smtp() as conn:conn.open()
        elif group=='ldap':
            from .ldap_department import connection,config
            with connection() as conn:
                conn.search(config('LDAP_BASE_DN'),'(objectClass=*)',search_scope='BASE',attributes=['objectClass'],size_limit=1)
                if conn.result.get('result')!=0:raise ValueError('search_failed')
        else:raise ValidationError('SMTP 또는 LDAP 테스트만 지원합니다.')
        ok=True;code='connected'
    except ValidationError:raise
    except Exception as error:code=type(error).__name__
    AuditEvent.objects.create(actor=request.user,action='settings.connection_test',data={'group':group,'ok':ok,'code':code})
    return Response({'data':{'ok':ok,'message':'연결 성공' if ok else '연결 실패: 저장한 설정·인증서·접속 권한을 확인하세요.','code':code}})


@api_view(['POST'])
def ldap_import(request):
    require_admin(request.user)
    from .ldap_import import import_ldap_directory
    company_code=(request.data.get('company_code') or '').strip() if isinstance(request.data,dict) else ''
    result=import_ldap_directory(actor=request.user,default_company_code=company_code)
    return Response({'data':result})


@api_view(['GET'])
def directory_accounts(request):
    require_admin(request.user)
    query=str(request.query_params.get('q','')).strip()[:100]
    qs=Employee.objects.filter(active=True,company__active=True,user__is_active=True).exclude(directory_id='').select_related('user','company').prefetch_related('user__role_grants')
    if query:qs=qs.filter(Q(name__icontains=query)|Q(directory_uid__icontains=query))
    else:qs=qs.filter(user__role_grants__isnull=False).distinct()
    return paginate(request,qs.order_by('name','pk'),lambda e:{'id':str(e.id),'name':e.name,'uid':e.directory_uid,'company':e.company.code,
        'grants':[{'id':g.id,'role':g.role,'scope_type':g.scope_type,'company_id':str(g.company_id) if g.company_id else None} for g in e.user.role_grants.all()]})


@api_view(['GET','POST','DELETE'])
def grants(request):
    require_admin(request.user)
    if request.method=='GET':
        from .api import _company_sort_key, ensure_default_companies
        ensure_default_companies()
        sorted_companies = sorted(Company.objects.filter(active=True), key=lambda c: _company_sort_key(c.code))
        return Response({'data':{'companies':[{'id':str(c.id),'code':c.code} for c in sorted_companies],
            'teams':[{'id':str(t.id),'name':t.name,'companies':[str(c) for c in t.companies.values_list('id',flat=True)]} for t in SupportTeam.objects.filter(active=True)],
            'roles':[r[0] for r in RoleGrant.ROLES]}})
    if not isinstance(request.data,dict):raise ValidationError('JSON 객체를 입력하세요.')
    from uuid import UUID
    try:
        if request.method=='DELETE':
            if type(request.data.get('grant_id')) is not int:raise ValueError()
        else:
            UUID(str(request.data.get('employee_id','')))
            if request.data.get('company_id'):UUID(str(request.data['company_id']))
            if request.data.get('team_id'):UUID(str(request.data['team_id']))
    except (ValueError,TypeError):raise ValidationError('사용자·권한·법인·지원팀 ID를 확인하세요.')
    with transaction.atomic():
        SystemConfiguration.objects.get_or_create(pk='roles')
        SystemConfiguration.objects.select_for_update().get(pk='roles') # Serialize all privilege writes.
        require_admin(request.user)
        if request.method=='DELETE':
            grant=RoleGrant.objects.filter(pk=request.data.get('grant_id')).select_related('user').first()
            if not grant:raise ValidationError('권한을 찾을 수 없습니다.')
            if grant.role=='system_admin' and grant.scope_type=='GLOBAL':
                if grant.user_id==request.user.id:raise ValidationError('본인의 전체 시스템 관리자 권한은 여기서 해제할 수 없습니다.')
                if RoleGrant.objects.filter(role='system_admin',scope_type='GLOBAL',user__is_active=True).exclude(pk=grant.pk).count()<1:raise ValidationError('마지막 시스템 관리자는 해제할 수 없습니다.')
            data={'user_id':grant.user_id,'role':grant.role,'scope':grant.scope_type,'company_id':str(grant.company_id) if grant.company_id else None}
            grant.delete();action='permissions.revoked'
        else:
            employee=Employee.objects.filter(pk=request.data.get('employee_id'),active=True,company__active=True,user__is_active=True).exclude(directory_id='').select_related('user').first()
            if not employee:raise ValidationError('연결된 재직 LDAP 사용자를 선택하세요.')
            raw_roles=request.data.get('roles') if 'roles' in request.data else [request.data.get('role')]
            if not isinstance(raw_roles,list) or not raw_roles:raise ValidationError('부여할 권한을 하나 이상 선택하세요.')
            roles=list(dict.fromkeys(str(r) for r in raw_roles))
            scope=request.data.get('scope_type')
            if any(r not in dict(RoleGrant.ROLES) for r in roles) or scope not in ('COMPANY','GLOBAL'):raise ValidationError('역할과 범위를 확인하세요.')
            company=None
            if scope=='COMPANY':
                company=Company.objects.filter(pk=request.data.get('company_id'),active=True).first()
                if not company:raise ValidationError('법인을 선택하세요.')
            if 'system_admin' in roles and scope!='GLOBAL':raise ValidationError('이 설정 화면의 시스템 관리자는 전체 범위를 사용합니다.')
            team=None
            if 'support_agent' in roles:
                team=SupportTeam.objects.filter(pk=request.data.get('team_id'),active=True).first()
                if not team or (company and not team.companies.filter(pk=company.pk).exists()):raise ValidationError('법인에 맞는 지원팀을 선택하세요.')
            for r in roles:
                RoleGrant.objects.get_or_create(user=employee.user,role=r,scope_type=scope,company=company)
            if team:team.members.add(employee.user)
            data={'user_id':employee.user_id,'role':roles[0] if len(roles)==1 else roles,'roles':roles,'scope':scope,'company_id':str(company.pk) if company else None,'team_id':str(team.pk) if team else None};action='permissions.granted'
        AuditEvent.objects.create(actor=request.user,action=action,data=data)
    return Response({'data':{'ok':True}})


@api_view(['GET'])
def history(request):
    require_admin(request.user)
    qs=AuditEvent.objects.filter(Q(action__startswith='settings.')|Q(action__startswith='permissions.')|Q(action__startswith='content.')).order_by('-created_at','-id')
    return paginate(request,qs,lambda e:{'id':e.id,'actor':e.actor_id,'action':e.action,'data':e.data,'created_at':e.created_at.isoformat()})


def paginate(request,qs,render):
    try:
        page=max(1,int(request.query_params.get('page',1)))
        size=min(100,max(1,int(request.query_params.get('page_size',30))))
    except (ValueError,TypeError):raise ValidationError('페이지 값을 확인하세요.')
    return Response({'data':[render(e) for e in qs[(page-1)*size:page*size]],'meta':{'page':page,'page_size':size,'total':qs.count()}})

