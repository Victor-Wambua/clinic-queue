from django.conf import settings

from .permissions import has_role

NAV = {
    "reception": "reception", "check_in": "reception", "ticket_slip": "reception",
    "appointments": "appointments", "appointment_book": "appointments",
    "clinician": "clinician",
    "dashboard": "dashboard", "ticket_audit": "dashboard",
}  # fmt: skip


def clinic(request):
    user = getattr(request, "user", None)
    match = getattr(request, "resolver_match", None)
    return {
        "nav": NAV.get(match.url_name) if match else None,
        "clinic_name": settings.CLINIC_NAME,
        "can_reception": bool(user and has_role(user, "reception")),
        "can_clinician": bool(user and has_role(user, "clinician")),
        "can_admin": bool(user and has_role(user, "admin")),
        "demo_mode": settings.DEBUG,
    }
