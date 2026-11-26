from __future__ import annotations

from django.contrib import messages
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .. import clock
from ..conf import get_rules
from ..domain import ACTIVE_IN_ROOM, InvalidTransition, Status
from ..forms import TransferForm
from ..models import Room, ServiceLine, Ticket
from ..permissions import roles_required
from ..services import tickets
from .helpers import flash_error, respond, wait_label

clinician_only = roles_required("clinician")


def _selected_room(request) -> Room | None:
    rooms = Room.objects.select_related("service_line")
    wanted = request.GET.get("room") or request.POST.get("room") or request.session.get("room_id")
    room = rooms.filter(pk=wanted).first() if str(wanted or "").isdigit() else None
    room = room or rooms.order_by("name").first()
    if room:
        request.session["room_id"] = room.pk
    return room


def console_context(request) -> dict:
    now = clock.now()
    rules = get_rules()
    day = timezone.localtime(now).date()
    tickets.expire_skipped(now, rules)
    room = _selected_room(request)
    ctx = {"rooms": Room.objects.select_related("service_line").order_by("name"), "room": room}
    if room is None:
        return ctx
    current = (
        Ticket.objects.filter(room=room, visit_date=day, status__in=ACTIVE_IN_ROOM)
        .select_related("service_line")
        .first()
    )
    queue = tickets.waiting_tickets(room.service_line, now, rules)
    rows = [
        {
            "ticket": t,
            "position": i,
            "waited": int(t.waited(now).total_seconds() // 60),
            "bumped": tickets.is_effectively_bumped(t, now, rules),
        }
        for i, t in enumerate(queue, start=1)
    ]
    skipped = [
        {"ticket": t, "grace_min": int(tickets.grace_left(t, now, rules).total_seconds() // 60) + 1}
        for t in tickets.skipped_tickets(room.service_line, now)
    ]
    done_today = Ticket.objects.filter(room=room, visit_date=day, status=Status.COMPLETED).count()
    typical = tickets.service_time_for(room.service_line, now, rules)
    ctx.update(
        {
            "current": current,
            "current_waited": int(current.waited(now).total_seconds() // 60) if current else 0,
            "rows": rows,
            "next_row": rows[0] if rows else None,
            "skipped": skipped,
            "done_today": done_today,
            "typical_minutes": round(typical.minutes),
            "typical_source": typical.source,
            "samples": typical.samples,
            "estimate": wait_label(tickets.estimate_for_line(room.service_line, now, rules)),
            "other_lines": ServiceLine.objects.filter(is_active=True).exclude(
                pk=room.service_line_id
            ),
            "now": timezone.localtime(now),
            "starvation_minutes": rules.starvation_minutes,
        }
    )
    return ctx


def _panel(request):
    return respond(
        request, "clinician", "clinic/partials/clinician_panel.html", console_context(request)
    )


@clinician_only
def console(request):
    return render(request, "clinic/clinician.html", console_context(request))


@clinician_only
def queue_partial(request):
    return render(request, "clinic/partials/clinician_queue.html", console_context(request))


@clinician_only
def panel_partial(request):
    return render(request, "clinic/partials/clinician_panel.html", console_context(request))


@clinician_only
@require_POST
def call_next(request, room_id):
    room = get_object_or_404(Room, pk=room_id)
    request.session["room_id"] = room.pk
    try:
        ticket = tickets.call_next(room, actor=request.user)
        if ticket is None:
            messages.info(request, "Nobody is waiting for this service.")
    except tickets.QueueError as exc:
        flash_error(request, exc)
    return _panel(request)


@clinician_only
@require_POST
def toggle_room(request, room_id):
    room = get_object_or_404(Room, pk=room_id)
    request.session["room_id"] = room.pk
    if room.is_open and Ticket.objects.filter(room=room, status__in=ACTIVE_IN_ROOM).exists():
        messages.error(request, "Finish with the current patient before closing the room.")
    else:
        room.is_open = not room.is_open
        room.save(update_fields=["is_open"])
        messages.success(request, f"{room.name} is now {'open' if room.is_open else 'closed'}.")
    return _panel(request)


def _act(request, pk, fn, success: str | None = None, **kwargs):
    ticket = get_object_or_404(Ticket, pk=pk)
    if ticket.room_id:
        request.session["room_id"] = ticket.room_id
    try:
        fn(ticket, actor=request.user, **kwargs)
        if success:
            messages.success(request, success.format(code=ticket.code))
    except (InvalidTransition, tickets.QueueError) as exc:
        flash_error(request, exc)
    return _panel(request)


@clinician_only
@require_POST
def start_ticket(request, pk):
    return _act(request, pk, tickets.start)


@clinician_only
@require_POST
def complete_ticket(request, pk):
    return _act(request, pk, tickets.complete, "{code} completed.")


@clinician_only
@require_POST
def recall_ticket(request, pk):
    return _act(request, pk, tickets.recall, "{code} recalled.")


@clinician_only
@require_POST
def skip_ticket(request, pk):
    return _act(
        request, pk, tickets.skip, "{code} skipped. They can rejoin within the grace period."
    )


@clinician_only
@require_POST
def rejoin_ticket(request, pk):
    return _act(request, pk, tickets.rejoin, "{code} is back in the queue.")


@clinician_only
@require_POST
def transfer_ticket(request, pk):
    form = TransferForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a service to transfer to.")
        return _panel(request)
    target = form.cleaned_data["service_line"]
    return _act(
        request, pk, tickets.transfer, f"{{code}} transferred to {target.name}.", target_line=target
    )
