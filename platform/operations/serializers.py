from rest_framework import serializers
from .models import Asset, Ticket
from .runtime_settings import (
    resolve_ticket_category,
    resolve_ticket_priority,
    resolve_ticket_type,
)


class StrictSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        unknown = set(data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError({k: "허용되지 않은 필드입니다." for k in unknown})
        return super().to_internal_value(data)


class TicketCreate(StrictSerializer):
    title = serializers.CharField(max_length=200, allow_blank=False)
    body = serializers.CharField(max_length=20000, allow_blank=False)
    type = serializers.CharField(max_length=20, default="INCIDENT")
    category = serializers.CharField(max_length=40, default="SW")
    asset_ids = serializers.ListField(child=serializers.UUIDField(), max_length=20, default=list)
    attachment_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=5, default=list
    )
    draft_id = serializers.UUIDField(required=False)
    catalog_item_id = serializers.UUIDField(required=False, allow_null=True)
    catalog_data = serializers.DictField(required=False, default=dict)

    def validate_type(self, value):
        resolved = resolve_ticket_type(value, active_only=True)
        if not resolved:
            raise serializers.ValidationError("유효한 요청 유형을 선택하세요.")
        return resolved["code"]

    def validate_category(self, value):
        resolved = resolve_ticket_category(value, active_only=True)
        if not resolved:
            raise serializers.ValidationError("유효한 문의 종류를 선택하세요.")
        return resolved["code"]


class AdminTicketCreate(TicketCreate):
    requester_id = serializers.UUIDField()


class Claim(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)


class Transition(Claim):
    status = serializers.ChoiceField(choices=Ticket.STATES)
    reason = serializers.CharField(max_length=20000, allow_blank=False)


class MessageCreate(StrictSerializer):
    body = serializers.CharField(max_length=20000, required=False, allow_blank=True, default="")
    attachment_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=5, required=False, default=list
    )
    draft_id = serializers.UUIDField(required=False)
    catalog_item_id = serializers.UUIDField(required=False, allow_null=True)
    catalog_data = serializers.DictField(required=False, default=dict)

    def validate(self, attrs):
        if not str(attrs.get("body", "")).strip() and not attrs.get("attachment_ids"):
            raise serializers.ValidationError({"body": "답변 내용이나 첨부파일을 입력하세요."})
        return attrs


class AdminMessageCreate(MessageCreate):
    internal = serializers.BooleanField(default=False)


class Assign(Claim):
    employee_id = serializers.UUIDField()


class TicketMetadata(Claim):
    priority = serializers.CharField(max_length=10, required=False)
    due_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_priority(self, value):
        resolved = resolve_ticket_priority(value, active_only=True)
        if not resolved:
            raise serializers.ValidationError("유효한 우선순위를 선택하세요.")
        return resolved["code"]


class AssetSoftwareData(StrictSerializer):
    office = serializers.CharField(max_length=120, required=False, allow_blank=True)
    hangul = serializers.CharField(max_length=120, required=False, allow_blank=True)
    sap = serializers.CharField(max_length=120, required=False, allow_blank=True)
    antivirus = serializers.CharField(max_length=120, required=False, allow_blank=True)
    docuone = serializers.CharField(max_length=120, required=False, allow_blank=True)
    officekeeper = serializers.CharField(max_length=120, required=False, allow_blank=True)
    other = serializers.CharField(max_length=500, required=False, allow_blank=True)


class AssetLegacyData(StrictSerializer):
    device_type = serializers.ChoiceField(choices=["NOTEBOOK", "DESKTOP"], required=False)
    cpu = serializers.CharField(max_length=160, required=False, allow_blank=True)
    bits = serializers.CharField(max_length=40, required=False, allow_blank=True)
    ram = serializers.CharField(max_length=80, required=False, allow_blank=True)
    ssd = serializers.CharField(max_length=80, required=False, allow_blank=True)
    hdd = serializers.CharField(max_length=80, required=False, allow_blank=True)
    gpu = serializers.CharField(max_length=160, required=False, allow_blank=True)
    os = serializers.CharField(max_length=120, required=False, allow_blank=True)
    os_edition = serializers.CharField(max_length=120, required=False, allow_blank=True)
    size = serializers.CharField(max_length=40, required=False, allow_blank=True)
    purchase_date = serializers.CharField(max_length=10, required=False, allow_blank=True)
    manufacture_date = serializers.CharField(max_length=20, required=False, allow_blank=True)
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    software = AssetSoftwareData(required=False)


class AssetCreate(StrictSerializer):
    organization_id = serializers.UUIDField()
    number = serializers.CharField(max_length=80, required=False, allow_blank=True)
    category = serializers.ChoiceField(choices=["PC", "모니터"], default="PC")
    device_type = serializers.ChoiceField(choices=["NOTEBOOK", "DESKTOP"], default="NOTEBOOK")
    model = serializers.CharField(max_length=160)
    maker = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    serial = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    legacy_data = AssetLegacyData(required=False, default=dict)


class AssetUpdate(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)
    organization_id = serializers.UUIDField(required=False)
    number = serializers.CharField(max_length=80, required=False, allow_blank=False)
    category = serializers.ChoiceField(choices=["PC", "모니터"], required=False)
    maker = serializers.CharField(max_length=80, required=False, allow_blank=True)
    model = serializers.CharField(max_length=160, required=False)
    serial = serializers.CharField(max_length=160, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=Asset._meta.get_field("status").choices, required=False)
    legacy_data = AssetLegacyData(required=False)

class MaintenanceContractCreate(StrictSerializer):
    organization_id = serializers.UUIDField()
    vendor = serializers.CharField(max_length=160)
    service = serializers.CharField(max_length=200)
    quantity = serializers.IntegerField(min_value=1, max_value=100000, default=1)
    period = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField(required=False, allow_null=True)
    costs = serializers.DictField(
        child=serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0),
        required=False,
        default=dict,
    )
    contact = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    note = serializers.CharField(max_length=5000, required=False, allow_blank=True, default="")


class MaintenanceContractUpdate(StrictSerializer):
    expected_version = serializers.IntegerField(min_value=1)
    organization_id = serializers.UUIDField(required=False)
    vendor = serializers.CharField(max_length=160, required=False)
    service = serializers.CharField(max_length=200, required=False)
    quantity = serializers.IntegerField(min_value=1, max_value=100000, required=False)
    period = serializers.CharField(max_length=120, required=False, allow_blank=True)
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField(required=False, allow_null=True)
    costs = serializers.DictField(
        child=serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0),
        required=False,
    )
    contact = serializers.CharField(max_length=200, required=False, allow_blank=True)
    note = serializers.CharField(max_length=5000, required=False, allow_blank=True)
    active = serializers.BooleanField(required=False)
