from django.contrib.auth import logout
from django.db.models import Q
from .models import Employee


class ActiveEmployeeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            emp = (
                Employee.objects.filter(user=request.user)
                .select_related("company", "organization")
                .first()
            )
            if emp is not None and (not emp.active or not emp.company.active):
                logout(request)
                emp = None
            else:
                request.user._employee_cache = emp
        from zoneinfo import ZoneInfo
        from django.utils import timezone
        from .runtime_settings import display_timezone
        with timezone.override(ZoneInfo(display_timezone())):
            response = self.get_response(request)
        if request.path.startswith(("/api/", "/admin", "/portal")):
            response["Cache-Control"] = "private, no-store"
        return response

