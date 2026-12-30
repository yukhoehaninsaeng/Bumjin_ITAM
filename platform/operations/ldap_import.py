from django.contrib.auth import get_user_model
from django.db import transaction

from .ldap_department import config, connection
from .models import AuditEvent, Company, Employee, Organization


def _scalar(value):
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    return str(value).strip() if value is not None else ""


def _resolve_company_and_org(ou_value, default_company, company_by_code, org_cache):
    parts = [p.strip() for p in (ou_value or "").replace("\\", "/").split("/") if p.strip()]
    company = default_company
    if parts:
        matched = company_by_code.get(parts[0].lower())
        if matched:
            company = matched
            parts = parts[1:]
    if not parts:
        parts = ["미배정"]
    parent = None
    for part in parts:
        name = part[:80]
        key = (company.id, parent.id if parent else None, name)
        org = org_cache.get(key)
        if not org:
            org, _ = Organization.objects.get_or_create(
                company=company, parent=parent, name=name
            )
            org_cache[key] = org
        parent = org
    return company, parent


def _fetch_ldap_entries(base_dn, user_filter, id_attr, dept_attr):
    attrs = list({"uid", id_attr, "cn", "gecos", "description", "mail", "uidNumber", dept_attr})
    entries = []
    with connection() as conn:
        for row in conn.extend.standard.paged_search(
            base_dn,
            user_filter,
            attributes=attrs,
            paged_size=200,
            generator=True,
        ):
            if row.get("type") != "searchResEntry":
                continue
            raw = row.get("attributes") or {}
            uid = _scalar(raw.get("uid"))
            entry_id = _scalar(raw.get(id_attr))
            uid_num = _scalar(raw.get("uidNumber"))
            if not uid or not entry_id:
                continue
            if uid.lower() in ("root", "guest", "nobody", "daemon", "lp", "sync"):
                continue
            if uid_num.isdigit() and int(uid_num) < 1000:
                continue
            name = (
                _scalar(raw.get("gecos"))
                or _scalar(raw.get("description"))
                or _scalar(raw.get("cn"))
                or uid
            )
            entries.append(
                {
                    "uid": uid[:128],
                    "entry_id": entry_id[:255],
                    "name": name[:80],
                    "email": _scalar(raw.get("mail"))[:254],
                    "ou": _scalar(raw.get(dept_attr)),
                }
            )
    return entries


def import_ldap_directory(actor=None, default_company_code=""):
    """Fetch posixAccount users and ou organizations from LDAP and bulk-upsert into DB."""
    id_attr = config("LDAP_ID_ATTRIBUTE", "entryUUID") or "entryUUID"
    dept_attr = config("LDAP_DEPARTMENT_ATTRIBUTE", "ou") or "ou"
    source = config("LDAP_DIRECTORY_SOURCE", "synology") or "synology"
    base_dn = config("LDAP_BASE_DN")
    user_filter = (
        config("LDAP_USER_FILTER", "(objectClass=posixAccount)") or "(objectClass=posixAccount)"
    )

    # Fetch from LDAP outside DB transaction so no DB locks are held during network I/O.
    entries = _fetch_ldap_entries(base_dn, user_filter, id_attr, dept_attr)

    User = get_user_model()
    with transaction.atomic():
        companies = list(Company.objects.filter(active=True).order_by("code"))
        company_by_code = {c.code.lower(): c for c in companies}
        default_company = (
            company_by_code.get(default_company_code.lower()) if default_company_code else None
        ) or (companies[0] if companies else None)
        if not default_company:
            default_company, _ = Company.objects.get_or_create(
                code="BJC", defaults={"name": "범진"}
            )
            company_by_code[default_company.code.lower()] = default_company

        org_cache = {
            (o.company_id, o.parent_id, o.name): o for o in Organization.objects.all()
        }
        emp_by_dir_id = {}
        emp_by_uid = {}
        emp_by_username = {}
        used_user_ids = set()
        for e in Employee.objects.select_related("user").all():
            if e.directory_id:
                emp_by_dir_id[e.directory_id] = e
            if e.directory_uid:
                emp_by_uid[e.directory_uid] = e
            if e.user_id and e.user:
                emp_by_username[e.user.username] = e
                used_user_ids.add(e.user_id)

        existing_users = {u.username: u for u in User.objects.all()}

        # First pass: determine any new User accounts needed and bulk-create them.
        pending_new_usernames = []
        seen_new = set()
        for item in entries:
            uid = item["uid"]
            emp = (
                emp_by_dir_id.get(item["entry_id"])
                or emp_by_uid.get(uid)
                or emp_by_username.get(uid)
            )
            needs_user = (not emp or not emp.user_id) and uid not in existing_users
            if needs_user and uid not in seen_new:
                u = User(username=uid, is_active=True)
                u.set_unusable_password()
                pending_new_usernames.append(u)
                seen_new.add(uid)

        if pending_new_usernames:
            User.objects.bulk_create(pending_new_usernames)
            for u in User.objects.filter(username__in=seen_new):
                existing_users[u.username] = u

        to_create_emps = []
        to_update_emps = []
        seen_emp_ids = set()

        for item in entries:
            uid = item["uid"]
            company, org = _resolve_company_and_org(
                item["ou"], default_company, company_by_code, org_cache
            )
            emp = (
                emp_by_dir_id.get(item["entry_id"])
                or emp_by_uid.get(uid)
                or emp_by_username.get(uid)
            )
            if emp:
                if emp.pk in seen_emp_ids:
                    continue
                seen_emp_ids.add(emp.pk)
                if not emp.user_id:
                    candidate = existing_users.get(uid)
                    if candidate and candidate.id not in used_user_ids:
                        emp.user = candidate
                        used_user_ids.add(candidate.id)
                emp.directory_source = source
                emp.directory_uid = uid
                emp.directory_id = item["entry_id"]
                emp.name = item["name"] or emp.name
                if item["email"]:
                    emp.email = item["email"]
                if item["ou"]:
                    emp.company = company
                    emp.organization = org
                emp.active = True
                to_update_emps.append(emp)
            else:
                candidate = existing_users.get(uid)
                if candidate and candidate.id in used_user_ids:
                    continue
                if candidate:
                    used_user_ids.add(candidate.id)
                new_emp = Employee(
                    user=candidate,
                    company=company,
                    organization=org,
                    name=item["name"],
                    email=item["email"],
                    directory_source=source,
                    directory_uid=uid,
                    directory_id=item["entry_id"],
                    active=True,
                )
                emp_by_dir_id[item["entry_id"]] = new_emp
                emp_by_uid[uid] = new_emp
                to_create_emps.append(new_emp)

        if to_update_emps:
            Employee.objects.bulk_update(
                to_update_emps,
                [
                    "user",
                    "directory_source",
                    "directory_uid",
                    "directory_id",
                    "name",
                    "email",
                    "company",
                    "organization",
                    "active",
                ],
            )
        if to_create_emps:
            Employee.objects.bulk_create(to_create_emps)

        if actor:
            AuditEvent.objects.create(
                actor=actor,
                company=default_company,
                action="ldap.directory.imported",
                data={
                    "created_users": len(to_create_emps),
                    "updated_users": len(to_update_emps),
                    "total": len(entries),
                },
            )

        return {
            "total_scanned": len(entries),
            "created_users": len(to_create_emps),
            "updated_users": len(to_update_emps),
        }
