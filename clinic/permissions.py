"""Role checks. Roles are Django groups: reception, clinician, admin (superusers count as admin)."""

from __future__ import annotations

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.shortcuts import render

ROLES = ("reception", "clinician", "admin")


def user_roles(user) -> set[str]:
    if not user.is_authenticated:
        return set()
    if user.is_superuser:
        return set(ROLES)
    cached = getattr(user, "_clinic_roles", None)
    if cached is None:
        cached = set(user.groups.filter(name__in=ROLES).values_list("name", flat=True))
        user._clinic_roles = cached
    return cached


def has_role(user, *roles: str) -> bool:
    held = user_roles(user)
    return "admin" in held or bool(held & set(roles))


def roles_required(*roles: str):
    """Staff screens need a login and one of `roles` (admins may use everything)."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not has_role(request.user, *roles):
                return render(request, "clinic/forbidden.html", {"needed": roles}, status=403)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def home_for(user) -> str:
    """Name of the landing URL for this user's primary role."""
    held = user_roles(user)
    if "reception" in held and "admin" not in held:
        return "reception"
    if "clinician" in held and "admin" not in held:
        return "clinician"
    if "admin" in held:
        return "dashboard"
    return "board"
