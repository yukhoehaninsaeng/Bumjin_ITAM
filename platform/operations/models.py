import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


DEFAULT_COMPANIES = [
    ("BJE", "BJE"),
    ("BJC", "BJC"),
    ("BJM", "BJM"),
    ("BJIA", "BJIA"),
    ("BJV", "BJV"),
    ("BEI", "BEI"),
    ("BJAM", "BJAM"),
    ("HBJ", "HBJ"),
    ("기타", "기타 법인"),
]


class Company(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.code


class Organization(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    version = models.PositiveIntegerField(default=1)
    external_source = models.CharField(max_length=80, blank=True)
    external_code = models.CharField(max_length=120, blank=True)
    external_data = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["external_source", "external_code"],
                condition=~Q(external_code=""),
                name="org_external_identity",
            ),
            models.UniqueConstraint(
                fields=["company", "parent", "name"],
                condition=Q(parent__isnull=False),
                name="org_unique_child",
            ),
            models.UniqueConstraint(
                fields=["company", "name"], condition=Q(parent__isnull=True), name="org_unique_root"
            ),
        ]

    def __str__(self):
        return self.name


class Employee(models.Model):
    EMPLOYMENT_STATUSES = [
        ("ACTIVE", "재직"),
        ("LEAVE", "휴직"),
        ("RESIGNED", "퇴사"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employee",
    )
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    email = models.EmailField(blank=True)
    active = models.BooleanField(default=True)
    employment_status = models.CharField(
        max_length=16, choices=EMPLOYMENT_STATUSES, default="ACTIVE"
    )
    directory_source = models.CharField(max_length=80, blank=True)
    directory_id = models.CharField(max_length=255, blank=True)
    directory_uid = models.CharField(max_length=128, blank=True)
    groupware_uid = models.CharField(max_length=128, blank=True)
    groupware_data = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["directory_source", "directory_id"],
                condition=~Q(directory_id=""),
                name="employee_directory_identity",
            ),
            models.UniqueConstraint(
                fields=["groupware_uid"], condition=~Q(groupware_uid=""),
                name="employee_groupware_identity",
            )
        ]

    def __str__(self):
        return self.name


class RoleGrant(models.Model):
    ROLES = [
        (x, x) for x in ["support_agent", "asset_manager", "organization_manager", "system_admin"]
    ]
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="role_grants"
    )
    role = models.CharField(max_length=32, choices=ROLES)
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.PROTECT)
    scope_type = models.CharField(
        max_length=10, choices=[("COMPANY", "법인"), ("GLOBAL", "전체")], default="COMPANY"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(scope_type="COMPANY", company__isnull=False)
                    | Q(scope_type="GLOBAL", company__isnull=True)
                ),
                name="grant_explicit_scope",
            )
        ]


class SupportTeam(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80)
    active = models.BooleanField(default=True)
    companies = models.ManyToManyField(Company)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL)

    def __str__(self):
        return self.name


class Asset(models.Model):
    STATES = [
        ("IN_USE", "사용"),
        ("IN_STOCK", "보관"),
        ("REPAIR", "수리"),
        ("LOST", "분실"),
        ("DISPOSED", "폐기"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    number = models.CharField(max_length=80)
    category = models.CharField(max_length=32, default="PC")
    maker = models.CharField(max_length=80, blank=True)
    model = models.CharField(max_length=160)
    serial = models.CharField(max_length=160, blank=True)
    status = models.CharField(max_length=16, choices=STATES, default="IN_STOCK")
    version = models.PositiveIntegerField(default=1)
    legacy_data = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="asset_company_number")
        ]
        indexes = [models.Index(fields=["company", "status"])]


class AssetAssignment(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="assignments")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.PROTECT)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    assigned_at = models.DateTimeField(default=timezone.now)
    returned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["asset"],
                condition=Q(returned_at__isnull=True),
                name="asset_one_active_assignment",
            ),
            models.CheckConstraint(
                condition=Q(returned_at__isnull=True) | Q(returned_at__gte=models.F("assigned_at")),
                name="assignment_dates_ordered",
            ),
        ]


class MaintenanceContract(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="maintenance_contracts")
    organization = models.ForeignKey(
        Organization, null=True, blank=True, on_delete=models.PROTECT, related_name="maintenance_contracts"
    )
    vendor = models.CharField(max_length=160)
    service = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField(default=1)
    period = models.CharField(max_length=120, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    costs = models.JSONField(default=dict, blank=True)
    contact = models.CharField(max_length=200, blank=True)
    note = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["company", "ends_on"], name="maint_company_end"),
            models.Index(fields=["active", "ends_on"], name="maint_active_end"),
        ]


class ServiceCatalogItem(models.Model):
    """Standardized service request catalog entry with dynamic form schema and approval steps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=40, default="SW")
    default_priority = models.CharField(
        max_length=10,
        choices=[("URGENT", "긴급"), ("HIGH", "높음"), ("NORMAL", "보통"), ("LOW", "낮음")],
        default="NORMAL",
    )
    team = models.ForeignKey(SupportTeam, null=True, blank=True, on_delete=models.SET_NULL)
    form_schema = models.JSONField(default=list, blank=True)
    approval_steps = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]


class TicketSequence(models.Model):
    """Database-generated ticket numbers; gaps are intentional and never reused."""

    pass


class Ticket(models.Model):
    STATES = [
        ("NEW", "접수"),
        ("IN_PROGRESS", "처리 중"),
        ("WAITING_REQUESTER", "요청자 답변 대기"),
        ("WAITING_VENDOR", "외부 업체 대기"),
        ("RESOLVED", "해결"),
        ("CLOSED", "종료"),
        ("CANCELLED", "취소"),
    ]
    PRIORITIES = [("URGENT", "긴급"), ("HIGH", "높음"), ("NORMAL", "보통"), ("LOW", "낮음")]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # A DB-generated identity, never MAX()+1. UUID is the stable API identifier.
    sequence = models.OneToOneField(TicketSequence, on_delete=models.PROTECT)
    ticket_number = models.CharField(max_length=40, blank=True, default="", db_index=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    requester = models.ForeignKey(
        Employee, on_delete=models.PROTECT, related_name="requested_tickets"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_tickets"
    )
    requester_snapshot = models.JSONField(default=dict)
    title = models.CharField(max_length=200)
    body = models.TextField()
    type = models.CharField(
        max_length=20,
        choices=[("INCIDENT", "장애"), ("REQUEST", "서비스 요청"), ("QUESTION", "문의")],
        default="INCIDENT",
    )
    category = models.CharField(
        max_length=40,
        default="SW",
    )
    status = models.CharField(max_length=24, choices=STATES, default="NEW")
    priority = models.CharField(max_length=10, choices=PRIORITIES, default="NORMAL")
    team = models.ForeignKey(SupportTeam, on_delete=models.PROTECT)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="assigned_tickets",
    )
    assets = models.ManyToManyField(Asset, blank=True)
    catalog_item = models.ForeignKey(
        ServiceCatalogItem,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tickets",
    )
    catalog_data = models.JSONField(default=dict, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["company", "status", "-created_at"]),
            models.Index(fields=["assignee", "status"]),
            models.Index(fields=["requester", "-created_at"]),
            models.Index(
                fields=["due_at"],
                condition=Q(
                    status__in=["NEW", "IN_PROGRESS", "WAITING_REQUESTER", "WAITING_VENDOR"]
                ),
                name="ticket_open_due",
            ),
        ]

    @property
    def number(self):
        return self.ticket_number or f"TK-{self.sequence_id:06d}"


class TicketMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.TextField()
    internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]


class UploadDraft(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    expires_at = models.DateTimeField()
    ticket = models.ForeignKey(
        Ticket, null=True, blank=True, on_delete=models.PROTECT, related_name="upload_drafts"
    )


def attachment_path(instance, filename):
    return f"attachments/{instance.id.hex[:2]}/{instance.id.hex}"


class Attachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(UploadDraft, on_delete=models.PROTECT, related_name="attachments")
    ticket = models.ForeignKey(
        Ticket, null=True, blank=True, on_delete=models.PROTECT, related_name="attachments"
    )
    message = models.ForeignKey(
        TicketMessage, null=True, blank=True, on_delete=models.PROTECT, related_name="attachments"
    )
    file = models.FileField(upload_to=attachment_path, max_length=200)
    name = models.CharField(max_length=255)
    media_type = models.CharField(max_length=120)
    size = models.PositiveIntegerField()
    checksum = models.CharField(max_length=64)
    is_image = models.BooleanField(default=False)


class AuditEvent(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    company = models.ForeignKey(Company, null=True, on_delete=models.PROTECT)
    ticket = models.ForeignKey(Ticket, null=True, on_delete=models.PROTECT, related_name="events")
    action = models.CharField(max_length=60)
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "id"]


class IdempotencyRecord(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    key = models.UUIDField()
    payload_hash = models.CharField(max_length=64)
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="ticket_idempotency_user_key")
        ]


class LoginAttempt(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()




class TicketMail(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT)
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    address = models.EmailField()
    portal = models.BooleanField(default=True)
    kind = models.CharField(max_length=24)
    state = models.CharField(max_length=16, default='pending')
    attempts = models.PositiveIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    message_id = models.CharField(max_length=255, unique=True)
    class Meta:
        indexes = [models.Index(fields=['state','available_at'], name='ticket_mail_pending')]


class InboundTicketMail(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    received_at = models.DateTimeField(default=timezone.now)
    outcome = models.CharField(max_length=32)
    message = models.OneToOneField(TicketMessage, null=True, blank=True, on_delete=models.PROTECT)


class SystemConfiguration(models.Model):
    key = models.CharField(max_length=20, primary_key=True)
    values = models.JSONField(default=dict, blank=True)
    secrets = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)



class DirectoryLease(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.PROTECT)
    uid = models.CharField(max_length=128)
    directory_id = models.CharField(max_length=255, blank=True)
    group = models.CharField(max_length=120)
    starts_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)
    permanent = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)
    description = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=30, default='manual')
    sync_state = models.CharField(max_length=16, default='pending')
    error_code = models.CharField(max_length=80, blank=True)
    last_checked = models.DateTimeField(null=True, blank=True)
    observed_member = models.BooleanField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['uid','group'], name='directory_lease_identity')]


class AccessNotice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    lease = models.ForeignKey(DirectoryLease, null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24)
    event_key = models.CharField(max_length=128, unique=True)
    payload = models.JSONField(default=dict)
    state = models.CharField(max_length=16, default='pending')
    attempts = models.PositiveIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(default=timezone.now)
    error_code = models.CharField(max_length=80, blank=True)


class VpnApproval(models.Model):
    document_id = models.CharField(max_length=120, primary_key=True)
    document_number = models.CharField(max_length=120, blank=True)
    drafter = models.CharField(max_length=128, blank=True)
    account_hint = models.CharField(max_length=128, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=24, default='review')
    reason = models.CharField(max_length=200, blank=True)
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.PROTECT)
    version = models.PositiveIntegerField(default=1)
    imported_at = models.DateTimeField(default=timezone.now)
    metadata = models.JSONField(default=dict)


class PasswordRecovery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT)
    token_hash = models.CharField(max_length=64, unique=True)
    address = models.EmailField()
    directory_id = models.CharField(max_length=255)
    uid = models.CharField(max_length=128)
    credential_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)



class PortalArticle(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=10, choices=[('NOTICE','공지'),('HELP','도움말')])
    title = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=[('DRAFT','초안'),('PUBLISHED','게시'),('ARCHIVED','보관')], default='DRAFT')
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.PROTECT)
    category = models.CharField(max_length=40, blank=True, default="")
    source_ticket = models.ForeignKey(
        Ticket, null=True, blank=True, on_delete=models.SET_NULL, related_name="kb_articles"
    )
    pinned = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)
    published_at = models.DateTimeField(null=True, blank=True)
    class Meta:
        indexes = [models.Index(fields=['status','kind','company'],name='portal_article_visible')]


class PortalArticleImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    article = models.ForeignKey(PortalArticle, on_delete=models.CASCADE, related_name='images')
    file = models.FileField(upload_to='portal-articles/%Y/%m/')
    caption = models.CharField(max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)


def portal_article_file_path(instance, filename):
    return f"portal-articles-files/{instance.id.hex[:2]}/{instance.id.hex}"


class PortalArticleAttachment(models.Model):
    """General file attachment (up to 100MB) for PortalArticle notices/help."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    article = models.ForeignKey(PortalArticle, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=portal_article_file_path, max_length=200)
    name = models.CharField(max_length=255)
    media_type = models.CharField(max_length=120, default="application/octet-stream")
    size = models.PositiveBigIntegerField(default=0)
    checksum = models.CharField(max_length=64, blank=True, default="")
    position = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)


class TicketApproval(models.Model):
    """Multi-step approval workflow item attached to a service request ticket."""

    STATES = [
        ("PENDING", "승인 대기"),
        ("APPROVED", "승인"),
        ("REJECTED", "반려"),
        ("SKIPPED", "건너뜀"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="approvals")
    step_order = models.PositiveIntegerField(default=1)
    step_name = models.CharField(max_length=120)
    approver_role = models.CharField(max_length=40, blank=True, default="")
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="pending_approvals",
    )
    status = models.CharField(max_length=16, choices=STATES, default="PENDING")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decided_approvals",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["step_order", "created_at"]


class TicketSubTask(models.Model):
    """Checklist / sub-task inside a ticket for multi-team or multi-step execution."""

    STATES = [
        ("TODO", "할 일"),
        ("IN_PROGRESS", "진행 중"),
        ("DONE", "완료"),
        ("CANCELLED", "취소"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="subtasks")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    team = models.ForeignKey(SupportTeam, null=True, blank=True, on_delete=models.SET_NULL)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_subtasks",
    )
    status = models.CharField(max_length=16, choices=STATES, default="TODO")
    sort_order = models.PositiveIntegerField(default=0)
    due_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "created_at"]


class RoutingRule(models.Model):
    """Automatic ticket triage/routing rule evaluated on ticket creation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.CASCADE)
    ticket_type = models.CharField(max_length=20, blank=True, default="")
    category = models.CharField(max_length=40, blank=True, default="")
    keyword = models.CharField(max_length=120, blank=True, default="")
    target_team = models.ForeignKey(SupportTeam, null=True, blank=True, on_delete=models.SET_NULL)
    target_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    set_priority = models.CharField(max_length=10, blank=True, default="")
    priority_order = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["priority_order", "name"]


class CannedResponse(models.Model):
    """Reusable reply template / macro for support agents."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=120)
    category = models.CharField(max_length=40, blank=True, default="")
    body = models.TextField()
    target_status = models.CharField(max_length=24, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]


class ProblemSequence(models.Model):
    pass


class Problem(models.Model):
    """ITIL Problem Management record linking recurring incidents with RCA & workaround."""

    STATES = [
        ("OPEN", "등록"),
        ("INVESTIGATING", "원인 조사 중"),
        ("KNOWN_ERROR", "알려진 오류(KEDB)"),
        ("RESOLVED", "해결"),
        ("CLOSED", "종료"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sequence = models.OneToOneField(ProblemSequence, on_delete=models.PROTECT)
    problem_number = models.CharField(max_length=40, unique=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATES, default="OPEN")
    priority = models.CharField(max_length=10, choices=Ticket.PRIORITIES, default="NORMAL")
    root_cause = models.TextField(blank=True)
    workaround = models.TextField(blank=True)
    known_error = models.BooleanField(default=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_problems",
    )
    tickets = models.ManyToManyField(Ticket, blank=True, related_name="problems")
    assets = models.ManyToManyField(Asset, blank=True, related_name="problems")
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created_at", "-id"]


class ChangeSequence(models.Model):
    pass


class ChangeRequest(models.Model):
    """ITIL Change Management (RFC / CAB) record with implementation & rollback plans."""

    TYPES = [("STANDARD", "표준 변경"), ("NORMAL", "일반 변경"), ("EMERGENCY", "긴급 변경")]
    RISKS = [("LOW", "낮음"), ("MEDIUM", "중간"), ("HIGH", "높음")]
    STATES = [
        ("DRAFT", "초안"),
        ("PENDING_CAB", "CAB 승인 대기"),
        ("APPROVED", "승인됨"),
        ("SCHEDULED", "일정 확정"),
        ("IMPLEMENTING", "작업 중"),
        ("COMPLETED", "완료"),
        ("FAILED", "실패"),
        ("ROLLED_BACK", "원복 완료"),
        ("CANCELLED", "취소"),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sequence = models.OneToOneField(ChangeSequence, on_delete=models.PROTECT)
    change_number = models.CharField(max_length=40, unique=True)
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    change_type = models.CharField(max_length=16, choices=TYPES, default="NORMAL")
    risk_level = models.CharField(max_length=10, choices=RISKS, default="LOW")
    status = models.CharField(max_length=20, choices=STATES, default="DRAFT")
    implementation_plan = models.TextField(blank=True)
    rollback_plan = models.TextField(blank=True)
    impact_analysis = models.TextField(blank=True)
    scheduled_start = models.DateTimeField(null=True, blank=True)
    scheduled_end = models.DateTimeField(null=True, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="requested_changes"
    )
    cab_approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_changes",
    )
    cab_approved_at = models.DateTimeField(null=True, blank=True)
    cab_comment = models.TextField(blank=True)
    related_tickets = models.ManyToManyField(Ticket, blank=True, related_name="change_requests")
    related_problems = models.ManyToManyField(Problem, blank=True, related_name="change_requests")
    assets = models.ManyToManyField(Asset, blank=True, related_name="change_requests")
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created_at", "-id"]
