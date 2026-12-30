import hashlib
import os
import ssl
from datetime import timedelta
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, SessionAuthentication
from rest_framework.exceptions import AuthenticationFailed
from . import policies
from .models import Employee, LoginAttempt
from .ldap_department import config


DESKTOP_NOTIFIER_SALT = "bumjin-desktop-notifier-v1"


def create_desktop_notifier_token(user, area):
    if area not in ("portal", "admin"):
        raise ValueError("Invalid area")
    return signing.dumps({"uid": user.pk, "area": area}, salt=DESKTOP_NOTIFIER_SALT)


class ApiSessionAuthentication(SessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class DesktopNotifierTokenAuthentication(BaseAuthentication):
    def authenticate(self, request):
        token = (request.META.get("HTTP_X_DESKTOP_TOKEN") or "").strip()
        if not token:
            return None
        try:
            payload = signing.loads(token, salt=DESKTOP_NOTIFIER_SALT)
        except signing.BadSignature:
            raise AuthenticationFailed("PC 알림 토큰이 유효하지 않습니다.")
        uid = payload.get("uid")
        area = payload.get("area")
        if not uid or area not in ("portal", "admin"):
            raise AuthenticationFailed("PC 알림 토큰 형식이 올바르지 않습니다.")
        if not request.path.startswith(f"/api/v1/{area}/"):
            raise AuthenticationFailed("해당 영역에 대한 PC 알림 권한이 없습니다.")
        user = get_user_model().objects.filter(pk=uid, is_active=True).first()
        if not user:
            raise AuthenticationFailed("비활성화되었거나 존재하지 않는 사용자입니다.")
        if area == "portal" and not policies.employee_for(user):
            raise AuthenticationFailed("비활성화된 임직원 계정입니다.")
        if area == "admin" and not policies.is_manager(user) and not user.is_superuser:
            raise AuthenticationFailed("운영자 권한이 없습니다.")
        return (user, token)

    def authenticate_header(self, request):
        return "X-Desktop-Token"


class LocalBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        # Directory identities cannot silently fall back to a local password.
        if Employee.objects.filter(user__username=username).exclude(directory_id="").exists():
            return None
        return super().authenticate(request, username=username, password=password, **kwargs)


class DirectoryBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password or len(username) > 128 or len(password) > 256:
            return None
        employee = (
            Employee.objects.filter(
                directory_source=config("LDAP_DIRECTORY_SOURCE", "synology"),
                directory_uid=username,
                active=True,
                company__active=True,
                user__is_active=True,
            )
            .exclude(directory_id="")
            .select_related("user")
            .first()
        )
        if not employee or not config("LDAP_HOST"):
            return None
        import ldap3
        from ldap3.utils.conv import escape_filter_chars

        connections = []
        try:
            port = int(config("LDAP_PORT", "636"))
            use_ssl = port != 389
            verify = config("LDAP_TLS_VERIFY", "1") != "0"
            tls = (
                ldap3.Tls(
                    validate=ssl.CERT_REQUIRED if verify else ssl.CERT_NONE,
                    ca_certs_file=config("LDAP_CA_FILE") or None,
                )
                if use_ssl
                else None
            )
            server = ldap3.Server(
                config("LDAP_HOST"),
                port=port,
                use_ssl=use_ssl,
                tls=tls,
                connect_timeout=10,
            )
            directory = ldap3.Connection(
                server,
                user=config("LDAP_BIND_DN"),
                password=config("LDAP_BIND_PASSWORD"),
                auto_bind=True,
                receive_timeout=10,
                raise_exceptions=True,
            )
            connections.append(directory)
            attr = config("LDAP_ID_ATTRIBUTE", "entryUUID")
            if not attr.replace("-", "").isalnum():
                return None
            directory.search(
                config("LDAP_BASE_DN"),
                f"({attr}={escape_filter_chars(employee.directory_id)})",
                attributes=["uid", attr],
            )
            rows = [r for r in directory.response if r["type"] == "searchResEntry"]
            if directory.result.get("result") != 0 or len(rows) != 1:
                return None
            row = rows[0]
            uid = row["attributes"].get("uid")
            if isinstance(uid, list):
                uid = uid[0] if len(uid) == 1 else None
            if uid != username:
                return None
            conn = ldap3.Connection(
                server,
                user=row["dn"],
                password=password,
                auto_bind=True,
                receive_timeout=10,
                raise_exceptions=True,
            )
            connections.append(conn)
            return employee.user if conn.bound else None
        except (ldap3.core.exceptions.LDAPException, KeyError, ValueError, OSError):
            return None
        finally:
            for connection in connections:
                connection.unbind()


def consume_login_attempt(request, username):
    """Reserve attempts before authentication, shared across workers; never log credentials."""
    now = timezone.now()
    keys = [
        hashlib.sha256(("ip:" + request.META.get("REMOTE_ADDR", "")).encode()).hexdigest(),
        hashlib.sha256(("user:" + username.casefold()).encode()).hexdigest(),
    ]
    with transaction.atomic():
        for key in sorted(keys):
            row, _ = LoginAttempt.objects.get_or_create(
                key=key, defaults={"expires_at": now + timedelta(minutes=5)}
            )
            row = LoginAttempt.objects.select_for_update().get(pk=row.pk)
            if row.expires_at <= now:
                row.count = 0
                row.expires_at = now + timedelta(minutes=5)
            if row.count >= 8:
                return False
            row.count += 1
            row.save(update_fields=["count", "expires_at"])
    return True

