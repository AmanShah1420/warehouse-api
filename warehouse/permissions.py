from rest_framework.permissions import BasePermission

from .models import Role


def _has_role(request, *roles) -> bool:
    u = request.user
    return bool(u and u.is_authenticated and u.is_active and u.role in roles)


class IsAdmin(BasePermission):
    message = "Administrator access required."

    def has_permission(self, request, view):
        return _has_role(request, Role.ADMIN)


class CanViewDashboard(BasePermission):
    """Auditor dashboard: auditors and admins."""

    message = "Auditor or administrator access required."

    def has_permission(self, request, view):
        return _has_role(request, Role.AUDITOR, Role.ADMIN)


class CanOperateStock(BasePermission):
    """Load/unload: technicians and admins. Auditors are read-only."""

    message = "Technician or administrator access required to change stock."

    def has_permission(self, request, view):
        return _has_role(request, Role.TECHNICIAN, Role.ADMIN)
