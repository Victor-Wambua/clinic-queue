from __future__ import annotations

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.template.loader import render_to_string

from ..services.estimator import round_for_display


def is_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def respond(request: HttpRequest, fallback: str, partial: str, context: dict, **kwargs):
    """HTMX callers get just the fragment; plain form posts get a redirect (works without JS)."""
    if is_htmx(request):
        return HttpResponse(render_to_string(partial, context, request=request))
    return redirect(fallback, **kwargs)


def flash_error(request: HttpRequest, exc: Exception) -> None:
    messages.error(request, str(exc))


def wait_label(minutes: float | None) -> str:
    """Human wording for an estimate: honest about precision, explicit when unknown."""
    if minutes is None:
        return "No room open"
    rounded = round_for_display(minutes)
    if rounded is None or rounded < 5:
        return "Under 5 min"
    if rounded >= 120:
        hours, rest = divmod(rounded, 60)
        return f"About {hours} h" + (f" {rest} min" if rest else "")
    return f"About {rounded} min"
