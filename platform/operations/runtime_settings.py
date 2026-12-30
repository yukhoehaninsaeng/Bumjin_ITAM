"""DB overrides with encrypted secrets; absence preserves existing deployment settings."""
import json
import os
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.db.models.signals import post_delete, post_save
from .models import SystemConfiguration

_CONFIG_CACHE = {}
_CONFIG_LOCK = threading.Lock()
_CONFIG_TTL_SECONDS = 15.0


def invalidate_config_cache(group=None):
    with _CONFIG_LOCK:
        if group is None:
            _CONFIG_CACHE.clear()
        else:
            _CONFIG_CACHE.pop(group, None)


def _on_config_change(sender, instance, **kwargs):
    invalidate_config_cache(instance.pk)


post_save.connect(_on_config_change, sender=SystemConfiguration, weak=False)
post_delete.connect(_on_config_change, sender=SystemConfiguration, weak=False)


def encryption_key():
    return getattr(settings,'ITAM_SETTINGS_KEY','') or os.environ.get('ITAM_SETTINGS_KEY','')


def cipher():
    from cryptography.fernet import Fernet
    key=encryption_key()
    if not key:raise ValueError('서버에 ITAM_SETTINGS_KEY를 먼저 설정하세요.')
    try:return Fernet(key.encode() if isinstance(key,str) else key)
    except (ValueError,TypeError):raise ValueError('ITAM_SETTINGS_KEY 형식을 확인하세요.')


def decrypt(value):
    if not value:return {}
    from cryptography.fernet import InvalidToken
    try:return json.loads(cipher().decrypt(value.encode()).decode())
    except (InvalidToken,ValueError,TypeError):raise ValueError('저장한 연결 비밀번호를 복호화할 수 없습니다. 서버 암호화 키를 확인하세요.')


def row(group):
    # Before initial migration, retain deployment defaults. Do not create rows while reading.
    now = time.monotonic()
    with _CONFIG_LOCK:
        cached = _CONFIG_CACHE.get(group)
        if cached and now - cached[0] < _CONFIG_TTL_SECONDS:
            return cached[1]
    try:
        obj = SystemConfiguration.objects.filter(pk=group).first()
    except (OperationalError, ProgrammingError):
        return None
    with _CONFIG_LOCK:
        _CONFIG_CACHE[group] = (now, obj)
    return obj


def override(group,key,default):
    item=row(group)
    if not item:return default
    if key in item.values:return item.values[key]
    if key.endswith('PASSWORD') or key in item.values.get('_secret_keys',[]):return decrypt(item.secrets).get(key,default)
    return default


def display_timezone():
    name=str(override('system','TIME_ZONE',settings.TIME_ZONE))
    try:ZoneInfo(name)
    except (ZoneInfoNotFoundError,ValueError):return 'Asia/Seoul'
    return name


DEFAULT_TICKET_CATEGORIES = [
    {"code": "SW", "name": "소프트웨어", "default_type": "INCIDENT", "default_priority": "NORMAL", "active": True},
    {"code": "HW", "name": "하드웨어", "default_type": "INCIDENT", "default_priority": "NORMAL", "active": True},
    {"code": "NW", "name": "네트워크", "default_type": "INCIDENT", "default_priority": "HIGH", "active": True},
    {"code": "GW", "name": "그룹웨어", "default_type": "REQUEST", "default_priority": "NORMAL", "active": True},
    {"code": "SAP", "name": "SAP", "default_type": "INCIDENT", "default_priority": "NORMAL", "active": True},
    {"code": "DOC", "name": "문서중앙화", "default_type": "REQUEST", "default_priority": "NORMAL", "active": True},
    {"code": "VPN", "name": "VPN", "default_type": "REQUEST", "default_priority": "NORMAL", "active": True},
    {"code": "ETC", "name": "그 외 기타 문의", "default_type": "QUESTION", "default_priority": "NORMAL", "active": True},
]

DEFAULT_TICKET_TYPES = [
    {"code": "INCIDENT", "name": "장애", "active": True},
    {"code": "REQUEST", "name": "서비스 요청", "active": True},
    {"code": "QUESTION", "name": "문의", "active": True},
]

DEFAULT_TICKET_PRIORITIES = [
    {"code": "URGENT", "name": "긴급", "active": True},
    {"code": "HIGH", "name": "높음", "active": True},
    {"code": "NORMAL", "name": "보통", "active": True},
    {"code": "LOW", "name": "낮음", "active": True},
]

DEFAULT_TICKET_NUMBERING = {
    "separator": "-",
    "date_format": "YYYYMMDD",
    "seq_digits": 3,
}

LEGACY_CATEGORY_MAP = {
    "SOFTWARE": {"code": "SW", "name": "소프트웨어"},
    "DEVICE": {"code": "HW", "name": "하드웨어"},
    "NETWORK": {"code": "NW", "name": "네트워크"},
    "ACCOUNT": {"code": "GW", "name": "계정·권한"},
    "OTHER": {"code": "ETC", "name": "그 외 기타 문의"},
}


def ticket_categories(active_only=False):
    item = row("ticket")
    raw = item.values.get("categories") if item and isinstance(item.values, dict) else None
    categories = (
        [
            {
                "code": str(c["code"]).upper(),
                "name": str(c["name"]),
                "default_type": str(c.get("default_type") or "").upper(),
                "default_priority": str(c.get("default_priority") or "").upper(),
                "active": bool(c.get("active", True)),
            }
            for c in raw
            if isinstance(c, dict) and c.get("code") and c.get("name")
        ]
        if isinstance(raw, list) and raw
        else [dict(c) for c in DEFAULT_TICKET_CATEGORIES]
    )
    if active_only:
        categories = [c for c in categories if c.get("active", True)]
    return categories


def resolve_ticket_category(code, *, active_only=False):
    key = str(code or "").strip().upper()
    for cat in ticket_categories(active_only=active_only):
        if str(cat.get("code", "")).upper() == key:
            return dict(cat)
    if key in LEGACY_CATEGORY_MAP:
        mapped = LEGACY_CATEGORY_MAP[key]
        for cat in ticket_categories(active_only=False):
            if str(cat.get("code", "")).upper() == mapped["code"]:
                return dict(cat)
        return dict(mapped)
    if not active_only and key:
        return {"code": key[:10], "name": key, "default_type": "", "default_priority": ""}
    return None


def _ticket_option_list(field_name, defaults, active_only=False):
    item = row("ticket")
    raw = item.values.get(field_name) if item and isinstance(item.values, dict) else None
    options = (
        [
            {"code": str(x["code"]).upper(), "name": str(x["name"]), "active": bool(x.get("active", True))}
            for x in raw
            if isinstance(x, dict) and x.get("code") and x.get("name")
        ]
        if isinstance(raw, list) and raw
        else [dict(x) for x in defaults]
    )
    if active_only:
        options = [x for x in options if x.get("active", True)]
    return options


def ticket_types(active_only=False):
    return _ticket_option_list("types", DEFAULT_TICKET_TYPES, active_only=active_only)


def resolve_ticket_type(code, *, active_only=False):
    key = str(code or "").strip().upper()
    for item in ticket_types(active_only=active_only):
        if item["code"] == key:
            return dict(item)
    if not active_only and key:
        return {"code": key[:20], "name": key}
    return None


def ticket_priorities(active_only=False):
    return _ticket_option_list("priorities", DEFAULT_TICKET_PRIORITIES, active_only=active_only)


def resolve_ticket_priority(code, *, active_only=False):
    key = str(code or "").strip().upper()
    for item in ticket_priorities(active_only=active_only):
        if item["code"] == key:
            return dict(item)
    if not active_only and key:
        return {"code": key[:10], "name": key}
    return None


def ticket_numbering():
    item = row("ticket")
    raw = item.values.get("numbering") if item and isinstance(item.values, dict) else None
    if not isinstance(raw, dict):
        return dict(DEFAULT_TICKET_NUMBERING)
    sep = raw.get("separator", "-")
    if sep not in ("-", "_", "/"):
        sep = "-"
    df = raw.get("date_format", "YYYYMMDD")
    if df not in ("YYYYMMDD", "YYMMDD", "YYYYMM", "NONE"):
        df = "YYYYMMDD"
    try:
        digits = int(raw.get("seq_digits", 3))
    except (TypeError, ValueError):
        digits = 3
    if digits not in (2, 3, 4, 5):
        digits = 3
    return {"separator": sep, "date_format": df, "seq_digits": digits}


