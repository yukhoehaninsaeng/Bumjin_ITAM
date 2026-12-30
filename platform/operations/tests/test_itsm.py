from unittest.mock import patch
import uuid
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from operations.models import (
    Company,
    Employee,
    Organization,
    PortalArticle,
    RoleGrant,
    SupportTeam,
)


class ItsmModulesTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.company = Company.objects.create(code="BJC", name="범진정공", active=True)
        self.org = Organization.objects.create(company=self.company, name="IT팀")
        self.agent_user = User.objects.create_user(username="agent1", password="Password123!")
        self.emp_user = User.objects.create_user(username="emp1", password="Password123!")
        self.agent_emp = Employee.objects.create(
            user=self.agent_user,
            company=self.company,
            organization=self.org,
            name="김담당",
            email="agent1@example.com",
        )
        self.emp = Employee.objects.create(
            user=self.emp_user,
            company=self.company,
            organization=self.org,
            name="이직원",
            email="emp1@example.com",
        )
        RoleGrant.objects.create(
            user=self.agent_user, role="support_agent", scope_type="COMPANY", company=self.company
        )
        RoleGrant.objects.create(
            user=self.agent_user, role="system_admin", scope_type="COMPANY", company=self.company
        )
        self.team = SupportTeam.objects.create(name="인프라지원팀", active=True)
        self.team.companies.add(self.company)
        self.team.members.add(self.agent_user)

        self.agent_client = APIClient()
        self.agent_client.force_authenticate(user=self.agent_user)
        self.emp_client = APIClient()
        self.emp_client.force_authenticate(user=self.emp_user)

    def test_service_catalog_and_sequential_approvals(self):
        res = self.agent_client.post(
            "/api/v1/admin/catalog",
            {
                "code": "NEW_LAPTOP",
                "name": "노트북 신규 지급",
                "category": "HW",
                "default_priority": "HIGH",
                "team_id": str(self.team.id),
                "form_schema": [
                    {"name": "reason", "label": "지급 사유", "required": True},
                    {"name": "spec", "label": "사양", "options": ["기본", "개발자용"], "required": True},
                ],
                "approval_steps": [
                    {"step_order": 1, "name": "1차 팀장 승인", "approver_role": "support_agent"},
                    {"step_order": 2, "name": "2차 보안 승인", "approver_role": "system_admin"},
                ],
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        cat_id = res.json()["data"]["id"]

        # Portal sees active catalog
        p_res = self.emp_client.get("/api/v1/portal/catalog")
        self.assertEqual(p_res.status_code, 200)
        self.assertEqual(len(p_res.json()["data"]["results"]), 1)

        # Missing required catalog_data fails validation
        bad = self.emp_client.post(
            "/api/v1/portal/tickets",
            {
                "title": "노트북 신청",
                "body": "입사자 지급",
                "type": "REQUEST",
                "category": "HW",
                "catalog_item_id": cat_id,
                "catalog_data": {"reason": "신규 입사"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        self.assertEqual(bad.status_code, 400)

        # Valid submission creates ticket + 2 sequential approvals
        ok = self.emp_client.post(
            "/api/v1/portal/tickets",
            {
                "title": "노트북 신청",
                "body": "신규 입사자 지급 요청",
                "type": "REQUEST",
                "category": "HW",
                "catalog_item_id": cat_id,
                "catalog_data": {"reason": "신규 입사", "spec": "개발자용"},
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        self.assertEqual(ok.status_code, 201, ok.content)
        ticket_id = ok.json()["data"]["id"]

        detail = self.agent_client.get(f"/api/v1/admin/tickets/{ticket_id}").json()["data"]
        self.assertEqual(len(detail["approvals"]), 2)
        ap1, ap2 = detail["approvals"][0]["id"], detail["approvals"][1]["id"]

        # Out-of-order approval blocked
        oob = self.agent_client.post(
            f"/api/v1/admin/tickets/{ticket_id}/approvals/{ap2}/decide",
            {"status": "APPROVED", "comment": "선승인 시도"},
            format="json",
        )
        self.assertEqual(oob.status_code, 409)

        # Approve step 1 then step 2
        r1 = self.agent_client.post(
            f"/api/v1/admin/tickets/{ticket_id}/approvals/{ap1}/decide",
            {"status": "APPROVED", "comment": "확인"},
            format="json",
        )
        self.assertEqual(r1.status_code, 200)
        r2 = self.agent_client.post(
            f"/api/v1/admin/tickets/{ticket_id}/approvals/{ap2}/decide",
            {"status": "APPROVED", "comment": "최종 승인"},
            format="json",
        )
        self.assertEqual(r2.status_code, 200)

        # Edit and permanently delete catalog item (ticket preserved with catalog_item=None)
        upd = self.agent_client.patch(
            f"/api/v1/admin/catalog/{cat_id}",
            {"code": "NEW_LAPTOP_V2", "name": "노트북 신규 지급(개정)"},
            format="json",
        )
        self.assertEqual(upd.status_code, 200, upd.content)
        self.assertEqual(upd.json()["data"]["code"], "NEW_LAPTOP_V2")
        self.assertEqual(upd.json()["data"]["name"], "노트북 신규 지급(개정)")

        deleted = self.agent_client.delete(f"/api/v1/admin/catalog/{cat_id}")
        self.assertEqual(deleted.status_code, 204)
        after_list = self.agent_client.get("/api/v1/admin/catalog").json()["data"]["results"]
        self.assertEqual(len(after_list), 0)
        # Ticket still exists cleanly
        self.assertEqual(self.agent_client.get(f"/api/v1/admin/tickets/{ticket_id}").status_code, 200)

    def test_routing_rules_subtasks_and_canned_responses(self):
        rule_res = self.agent_client.post(
            "/api/v1/admin/routing-rules",
            {
                "name": "VPN 긴급 라우팅",
                "category": "NW",
                "keyword": "VPN",
                "target_team_id": str(self.team.id),
                "target_assignee_id": self.agent_user.id,
                "set_priority": "HIGH",
                "priority_order": 10,
            },
            format="json",
        )
        self.assertEqual(rule_res.status_code, 201)

        t_res = self.emp_client.post(
            "/api/v1/portal/tickets",
            {
                "title": "사외 VPN 접속 불가",
                "body": "인증서 오류가 발생합니다.",
                "type": "INCIDENT",
                "category": "NW",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        self.assertEqual(t_res.status_code, 201)
        t_data = t_res.json()["data"]
        self.assertEqual(t_data["priority"], "HIGH")
        self.assertEqual(t_data["assignee"], "김담당")

        ticket_id = t_data["id"]
        st_res = self.agent_client.post(
            f"/api/v1/admin/tickets/{ticket_id}/subtasks",
            {"title": "방화벽 로그 확인"},
            format="json",
        )
        self.assertEqual(st_res.status_code, 201)
        st_id = st_res.json()["data"]["id"]

        upd = self.agent_client.patch(
            f"/api/v1/admin/tickets/{ticket_id}/subtasks/{st_id}",
            {"status": "DONE"},
            format="json",
        )
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["data"]["status"], "DONE")

        macro_res = self.agent_client.post(
            "/api/v1/admin/canned-responses",
            {"title": "VPN 재설정 안내", "category": "NW", "body": "VPN 클라이언트를 재시작하세요."},
            format="json",
        )
        self.assertEqual(macro_res.status_code, 201)
        list_macros = self.agent_client.get("/api/v1/admin/canned-responses")
        self.assertEqual(len(list_macros.json()["data"]["results"]), 1)

    def test_problem_and_change_management_with_conflict(self):
        t_res = self.emp_client.post(
            "/api/v1/portal/tickets",
            {"title": "NAS 드라이브 끊김", "body": "오전마다 끊김", "type": "INCIDENT", "category": "NW"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        ticket_id = t_res.json()["data"]["id"]

        prb_res = self.agent_client.post(
            "/api/v1/admin/problems",
            {
                "company_id": str(self.company.id),
                "title": "NAS SMB 세션 타임아웃 반복",
                "ticket_ids": [ticket_id],
            },
            format="json",
        )
        self.assertEqual(prb_res.status_code, 201)
        prb = prb_res.json()["data"]
        self.assertEqual(len(prb["tickets"]), 1)

        prb_upd = self.agent_client.patch(
            f"/api/v1/admin/problems/{prb['id']}",
            {
                "expected_version": prb["version"],
                "status": "KNOWN_ERROR",
                "root_cause": "펌웨어 버그",
                "workaround": "네트워크 드라이브 재연결",
            },
            format="json",
        )
        self.assertEqual(prb_upd.status_code, 200)
        self.assertTrue(prb_upd.json()["data"]["known_error"])

        # Change 1 scheduled
        chg1 = self.agent_client.post(
            "/api/v1/admin/changes",
            {
                "company_id": str(self.company.id),
                "title": "NAS 펌웨어 패치",
                "change_type": "NORMAL",
                "risk_level": "HIGH",
                "implementation_plan": "패치 적용",
                "rollback_plan": "이전 버전 복구",
                "problem_ids": [prb["id"]],
            },
            format="json",
        ).json()["data"]
        for st in ("PENDING_CAB", "APPROVED"):
            chg1 = self.agent_client.post(
                f"/api/v1/admin/changes/{chg1['id']}/transition",
                {"expected_version": chg1["version"], "status": st, "comment": "승인"},
                format="json",
            ).json()["data"]
        start = (timezone.now() + timezone.timedelta(days=1)).replace(microsecond=0)
        end = start + timezone.timedelta(hours=2)
        chg1 = self.agent_client.post(
            f"/api/v1/admin/changes/{chg1['id']}/transition",
            {
                "expected_version": chg1["version"],
                "status": "SCHEDULED",
                "scheduled_start": start.isoformat(),
                "scheduled_end": end.isoformat(),
            },
            format="json",
        ).json()["data"]
        self.assertEqual(chg1["status"], "SCHEDULED")

        # Change 2 overlapping schedule -> has_conflict=True
        chg2 = self.agent_client.post(
            "/api/v1/admin/changes",
            {
                "company_id": str(self.company.id),
                "title": "스위치 점검",
                "scheduled_start": (start + timezone.timedelta(minutes=30)).isoformat(),
                "scheduled_end": (end + timezone.timedelta(minutes=30)).isoformat(),
            },
            format="json",
        ).json()["data"]
        self.assertTrue(chg2["has_conflict"])
        self.assertEqual(len(chg2["conflicts"]), 1)

    def test_kb_deflection_and_ticket_to_article(self):
        PortalArticle.objects.create(
            kind="HELP",
            title="프린터 드라이버 설치 방법",
            body="제어판에서 프린터를 추가하세요.",
            status="PUBLISHED",
            company=self.company,
            category="HW",
            created_by=self.agent_user,
            updated_by=self.agent_user,
        )
        sug = self.emp_client.get("/api/v1/portal/content/suggest?q=프린터&category=HW")
        self.assertEqual(sug.status_code, 200)
        self.assertEqual(len(sug.json()["data"]["results"]), 1)

        t_res = self.emp_client.post(
            "/api/v1/portal/tickets",
            {"title": "사내 프린터 오류", "body": "출력 안됨", "type": "INCIDENT", "category": "HW"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        ticket_id = t_res.json()["data"]["id"]
        kb_res = self.agent_client.post(f"/api/v1/admin/tickets/{ticket_id}/to-article", {}, format="json")
        self.assertEqual(kb_res.status_code, 201)
        self.assertEqual(kb_res.json()["data"]["status"], "DRAFT")

    def test_ldap_bulk_import_creates_and_links_existing_employees(self):
        from operations.ldap_import import import_ldap_directory
        from operations.models import Employee

        legacy_emp = Employee.objects.create(
            user=None,
            company=self.company,
            organization=self.org,
            name="기존직원",
            email="legacy@example.com",
            directory_source="legacy-excel",
            directory_uid="legacy1",
            directory_id="uuid-legacy-1",
            active=True,
        )
        fake_entries = [
            {
                "uid": "legacy1",
                "entry_id": "uuid-legacy-1",
                "name": "기존직원",
                "email": "legacy@example.com",
                "ou": "BJC/정보팀",
            },
            {
                "uid": "newldap1",
                "entry_id": "uuid-new-1",
                "name": "신규직원",
                "email": "new1@example.com",
                "ou": "BJC/신규팀",
            },
        ]
        with patch("operations.ldap_import._fetch_ldap_entries", return_value=fake_entries):
            result = import_ldap_directory(actor=self.agent_user)
        self.assertEqual(result["total_scanned"], 2)
        self.assertEqual(result["updated_users"], 1)
        self.assertEqual(result["created_users"], 1)
        legacy_emp.refresh_from_db()
        self.assertIsNotNone(legacy_emp.user_id)
        self.assertEqual(legacy_emp.directory_source, "synology")
        new_emp = Employee.objects.get(directory_uid="newldap1")
        self.assertIsNotNone(new_emp.user_id)
        self.assertEqual(new_emp.organization.name, "신규팀")

    def test_default_companies_org_crud_employee_resign_and_uncollected_assets(self):
        from operations.models import Asset, AssetAssignment, Company, Organization

        RoleGrant.objects.create(
            user=self.agent_user, role="organization_manager", scope_type="GLOBAL", company=None
        )
        RoleGrant.objects.create(
            user=self.agent_user, role="asset_manager", scope_type="GLOBAL", company=None
        )
        RoleGrant.objects.filter(user=self.agent_user, role="system_admin").delete()
        RoleGrant.objects.create(
            user=self.agent_user, role="system_admin", scope_type="GLOBAL", company=None
        )

        # Default companies seeded by migration 0012
        me_res = self.agent_client.get("/api/v1/auth/me").json()["data"]
        codes = [c["code"] for c in me_res["companies"]]
        for expected in ["BJE", "BJC", "BJM", "BJIA", "BJV", "BEI", "BJAM", "HBJ", "기타"]:
            self.assertIn(expected, codes)

        # Create, rename, and delete a test organization
        org_res = self.agent_client.post(
            "/api/v1/admin/organizations/manage",
            {"company_id": str(self.company.id), "name": "임시부서"},
            format="json",
        )
        self.assertEqual(org_res.status_code, 201)
        org_id = org_res.json()["data"]["id"]
        upd_org = self.agent_client.patch(
            f"/api/v1/admin/organizations/{org_id}",
            {"name": "변경된부서"},
            format="json",
        )
        self.assertEqual(upd_org.status_code, 200)
        self.assertEqual(upd_org.json()["data"]["name"], "변경된부서")

        # Assign an asset to emp, then mark emp RESIGNED -> appears in uncollected assets
        asset = Asset.objects.create(
            company=self.company,
            organization=self.org,
            number="BJC-N-099",
            category="PC",
            maker="LG",
            model="Gram 16",
            serial="SN099",
            status="IN_USE",
        )
        AssetAssignment.objects.create(asset=asset, employee=self.emp, organization=self.org)
        with patch(
            "operations.ldap_department.sync_employee_profile_to_ldap",
            return_value={"status": "synced", "message": "퇴사 처리 및 LDAP 계정 비활성화 완료"},
        ):
            emp_upd = self.agent_client.patch(
                f"/api/v1/admin/employees/{self.emp.id}",
                {
                    "expected_version": self.emp.version,
                    "name": "이직원",
                    "email": "emp1@example.com",
                    "employment_status": "RESIGNED",
                    "organization_id": org_id,
                },
                format="json",
            )
        self.assertEqual(emp_upd.status_code, 200, emp_upd.content)
        self.assertEqual(emp_upd.json()["data"]["employment_status"], "RESIGNED")
        self.emp_user.refresh_from_db()
        self.assertFalse(self.emp_user.is_active)

        uncol = self.agent_client.get("/api/v1/admin/assets/uncollected")
        self.assertEqual(uncol.status_code, 200)
        self.assertEqual(len(uncol.json()["data"]), 1)
        self.assertEqual(uncol.json()["data"][0]["number"], "BJC-N-099")

        # Return asset -> IN_STOCK -> disappears from uncollected list
        ret = self.agent_client.post(
            f"/api/v1/admin/assets/{asset.id}/return",
            {"expected_version": asset.version},
            format="json",
        )
        self.assertEqual(ret.status_code, 200)
        uncol_after = self.agent_client.get("/api/v1/admin/assets/uncollected")
        self.assertEqual(len(uncol_after.json()["data"]), 0)

    def test_portal_article_file_attachment_and_mail_sender_fields(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from operations.models import SystemConfiguration
        from operations.ticket_mail import build, enqueue

        RoleGrant.objects.filter(user=self.agent_user, role="system_admin").delete()
        RoleGrant.objects.create(
            user=self.agent_user, role="system_admin", scope_type="GLOBAL", company=None
        )
        art = PortalArticle.objects.create(
            kind="NOTICE",
            title="안내문",
            body="첨부 참고",
            status="DRAFT",
            company=self.company,
            created_by=self.agent_user,
            updated_by=self.agent_user,
        )
        up = self.agent_client.post(
            f"/api/v1/admin/content/articles/{art.id}/files",
            {
                "expected_version": art.version,
                "file": SimpleUploadedFile("manual.pdf", b"%PDF-1.4\nhello", content_type="application/pdf"),
            },
        )
        self.assertEqual(up.status_code, 201, up.content)
        file_id = up.json()["data"]["id"]
        pub = self.agent_client.patch(
            f"/api/v1/admin/content/articles/{art.id}",
            {"expected_version": art.version, "status": "PUBLISHED", "files": [{"id": file_id}]},
            format="json",
        )
        self.assertEqual(pub.status_code, 200)
        dl = self.emp_client.get(f"/api/v1/portal/content/files/{file_id}")
        self.assertEqual(dl.status_code, 200)

        # Mail FROM_NAME and NOTIFY_EMAILS config
        from operations.runtime_settings import invalidate_config_cache

        self.addCleanup(invalidate_config_cache)
        SystemConfiguration.objects.update_or_create(
            pk="mail",
            defaults={
                "values": {
                    "ENABLED": "1",
                    "FROM_EMAIL": "helpdesk@example.com",
                    "FROM_NAME": "범진 IT 지원센터",
                    "NOTIFY_EMAILS": "it-all@example.com",
                    "SMTP_HOST": "localhost",
                    "SMTP_PORT": "25",
                    "SMTP_USE_TLS": "0",
                    "SMTP_USE_SSL": "0",
                }
            },
        )
        t_res = self.emp_client.post(
            "/api/v1/portal/tickets",
            {"title": "메일 테스트", "body": "본문", "type": "INCIDENT", "category": "SW"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        )
        self.assertEqual(t_res.status_code, 201)
        from operations.models import Ticket, TicketMail
        ticket = Ticket.objects.get(pk=t_res.json()["data"]["id"])
        mails = TicketMail.objects.filter(ticket=ticket)
        self.assertTrue(mails.filter(address="it-all@example.com").exists())
        msg = build(mails.first())
        self.assertIn("helpdesk@example.com", msg.from_email)

    def test_help_article_publish_archive_and_permanent_delete(self):
        RoleGrant.objects.filter(user=self.agent_user, role="system_admin").delete()
        RoleGrant.objects.create(
            user=self.agent_user, role="system_admin", scope_type="GLOBAL", company=None
        )
        created = self.agent_client.post(
            "/api/v1/admin/content/articles", {"kind": "HELP"}, format="json"
        )
        self.assertEqual(created.status_code, 201)
        art = created.json()["data"]
        pub = self.agent_client.patch(
            f"/api/v1/admin/content/articles/{art['id']}",
            {
                "kind": "HELP",
                "title": "VPN 연결 도움말",
                "body": "클라이언트 설치 방법",
                "status": "PUBLISHED",
                "expected_version": art["version"],
            },
            format="json",
        )
        self.assertEqual(pub.status_code, 200)
        art = pub.json()["data"]

        # Visible to portal employee under kind=HELP
        portal_help = self.emp_client.get("/api/v1/portal/content/articles?kind=HELP")
        self.assertEqual(portal_help.status_code, 200)
        self.assertEqual(len(portal_help.json()["data"]), 1)

        # Archive separates into ARCHIVED, excluded from ACTIVE
        arch = self.agent_client.delete(
            f"/api/v1/admin/content/articles/{art['id']}",
            {"expected_version": art["version"]},
            format="json",
        )
        self.assertEqual(arch.status_code, 200)
        art = arch.json()["data"]
        self.assertEqual(art["status"], "ARCHIVED")
        active_list = self.agent_client.get("/api/v1/admin/content/articles?status=ACTIVE").json()["data"]
        archived_list = self.agent_client.get("/api/v1/admin/content/articles?status=ARCHIVED").json()["data"]
        self.assertEqual(len(active_list), 0)
        self.assertEqual(len(archived_list), 1)

        # Permanent delete removes record completely
        perm = self.agent_client.delete(
            f"/api/v1/admin/content/articles/{art['id']}",
            {"expected_version": art["version"], "permanent": True},
            format="json",
        )
        self.assertEqual(perm.status_code, 200)
        self.assertTrue(perm.json()["data"]["deleted"])
        self.assertFalse(PortalArticle.objects.filter(pk=art["id"]).exists())

    def test_notice_publish_emits_realtime_notification_event(self):
        RoleGrant.objects.filter(user=self.agent_user, role="system_admin").delete()
        RoleGrant.objects.create(
            user=self.agent_user, role="system_admin", scope_type="GLOBAL", company=None
        )
        # Baseline cursor for portal employee
        init = self.emp_client.get("/api/v1/portal/ticket-events").json()["data"]
        cursor = init["cursor"]

        # Create draft notice -> no notification yet
        draft = self.agent_client.post(
            "/api/v1/admin/content/articles", {"kind": "NOTICE"}, format="json"
        ).json()["data"]
        poll1 = self.emp_client.get(f"/api/v1/portal/ticket-events?since_id={cursor}").json()["data"]
        self.assertEqual(len(poll1["events"]), 0)

        # Publish notice -> notification arrives for scoped employee
        pub = self.agent_client.patch(
            f"/api/v1/admin/content/articles/{draft['id']}",
            {
                "kind": "NOTICE",
                "title": "전사 보안 점검 공지",
                "body": "금요일 오후 6시 서버 점검 예정입니다.",
                "status": "PUBLISHED",
                "expected_version": draft["version"],
            },
            format="json",
        )
        self.assertEqual(pub.status_code, 200)
        art = pub.json()["data"]

        poll2 = self.emp_client.get(f"/api/v1/portal/ticket-events?since_id={cursor}").json()["data"]
        self.assertEqual(len(poll2["events"]), 1)
        ev = poll2["events"][0]
        self.assertEqual(ev["action"], "content.notice_published")
        self.assertIn("전사 보안 점검 공지", ev["title"])
        self.assertEqual(ev["url"], f"/portal/knowledge?article={art['id']}")

        # Editing already-published notice does NOT duplicate notification
        cursor2 = poll2["cursor"]
        self.agent_client.patch(
            f"/api/v1/admin/content/articles/{art['id']}",
            {
                "kind": "NOTICE",
                "title": "전사 보안 점검 공지 (수정)",
                "body": "오후 7시로 변경되었습니다.",
                "status": "PUBLISHED",
                "expected_version": art["version"],
            },
            format="json",
        )
        poll3 = self.emp_client.get(f"/api/v1/portal/ticket-events?since_id={cursor2}").json()["data"]
        self.assertEqual(len(poll3["events"]), 0)
