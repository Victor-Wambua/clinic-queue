"""The public waiting-room display. No login, no names: ticket numbers only."""

from __future__ import annotations

from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .. import clock
from ..conf import get_rules
from ..domain import Status
from ..models import Room, ServiceLine, Ticket
from ..services import tickets
from .helpers import wait_label

NEXT_UP = 4


def board_context() -> dict:
    now = clock.now()
    rules = get_rules()
    day = timezone.localtime(now).date()
    serving = []
    for room in Room.objects.select_related("service_line").order_by("name"):
        current = (
            Ticket.objects.filter(
                room=room, visit_date=day, status__in=[Status.CALLED, Status.IN_SERVICE]
            )
            .select_related("service_line")
            .first()
        )
        serving.append(
            {
                "room": room,
                "ticket": current,
                "calling": bool(current and current.status == Status.CALLED),
            }
        )
    lines = []
    for line in ServiceLine.objects.filter(is_active=True):
        queue = tickets.waiting_tickets(line, now, rules)
        lines.append(
            {
                "line": line,
                "waiting": len(queue),
                "next_up": [t.code for t in queue[:NEXT_UP]],
                "estimate": wait_label(tickets.estimate_for_line(line, now, rules)),
            }
        )
    return {"serving": serving, "lines": lines, "now": timezone.localtime(now)}


@never_cache
def board(request):
    return render(request, "clinic/board.html", board_context())


@never_cache
def board_panel(request):
    return render(request, "clinic/partials/board_panel.html", board_context())
