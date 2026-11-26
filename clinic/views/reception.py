from __future__ import annotations

from datetime import date, timedelta

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .. import clock
from ..conf import get_rules
from ..domain import InvalidTransition, Priority, Status
from ..forms import BookingForm, CheckInForm, PriorityForm
from ..models import Appointment, AppointmentSlot, ServiceLine, Ticket
from ..permissions import roles_required
from ..services import appointments, tickets
from .helpers import flash_error, respond, wait_label

reception_only = roles_required("reception")


def queue_context() -> dict:
    now = clock.now()
    rules = get_rules()
    day = timezone.localtime(now).date()
    tickets.expire_skipped(now, rules)
    appointments.sweep_no_shows(now, rules)
    lines = []
    for line in ServiceLine.objects.filter(is_active=True):
        rows = []
        for position, t in enumerate(tickets.waiting_tickets(line, now, rules), start=1):
            rows.append(
                {
                    "ticket": t,
                    "position": position,
                    "waited": int(t.waited(now).total_seconds() // 60),
                    "bumped": tickets.is_effectively_bumped(t, now, rules),
                    "estimate": wait_label(tickets.estimate_for_ticket(t, now, rules)),
                }
            )
        skipped = [
            {
                "ticket": t,
                "grace_min": int(tickets.grace_left(t, now, rules).total_seconds() // 60) + 1,
            }
            for t in tickets.skipped_tickets(line, now)
        ]
        in_room = list(
            Ticket.objects.filter(
                service_line=line, visit_date=day, status__in=[Status.CALLED, Status.IN_SERVICE]
            ).select_related("room")
        )
        lines.append(
            {
                "line": line,
                "rows": rows,
                "skipped": skipped,
                "in_room": in_room,
                "estimate": wait_label(tickets.estimate_for_line(line, now, rules)),
            }
        )
    expected = (
        Appointment.objects.filter(date=day, state=Appointment.State.BOOKED)
        .select_related("slot__service_line")
        .order_by("slot__start_time", "slot_index")
    )
    horizon = now + timedelta(minutes=90)
    upcoming = [
        {
            "appt": a,
            "start": appointments.slot_start(a.slot, a.date),
            "late": now
            > appointments.slot_start(a.slot, a.date) + timedelta(minutes=rules.late_grace_minutes),
        }
        for a in expected
    ]
    soon = [e for e in upcoming if e["start"] <= horizon]
    return {
        "lines": lines,
        "expected": soon,
        "expected_later": len(upcoming) - len(soon),
        "now": timezone.localtime(now),
        "priorities": Priority.choices,
    }


@reception_only
def index(request):
    form = CheckInForm(initial={"priority": Priority.ROUTINE})
    return render(request, "clinic/reception.html", {"form": form, **queue_context()})


@reception_only
def queue_partial(request):
    return render(request, "clinic/partials/reception_queue.html", queue_context())


@reception_only
@require_POST
def check_in(request):
    form = CheckInForm(request.POST)
    if not form.is_valid():
        return render(
            request, "clinic/reception.html", {"form": form, **queue_context()}, status=400
        )
    data = form.cleaned_data
    ticket = tickets.check_in(
        service_line=data["service_line"],
        patient_name=data["patient_name"],
        phone=data["phone"],
        priority=data["priority"],
        is_return=data["is_return"],
        actor=request.user,
    )
    return redirect("ticket_slip", pk=ticket.pk)


@reception_only
def ticket_slip(request, pk):
    now = clock.now()
    ticket = get_object_or_404(Ticket.objects.select_related("service_line"), pk=pk)
    position = tickets.queue_position(ticket, now)
    estimate = tickets.estimate_for_ticket(ticket, now)
    return render(
        request,
        "clinic/ticket_slip.html",
        {
            "ticket": ticket,
            "position": position,
            "estimate": wait_label(estimate) if position else "",
            "sms_sent": bool(ticket.phone),
        },
    )


def _ticket_action(request, pk, fn, *, ok_message: str | None = None, **kwargs):
    ticket = get_object_or_404(Ticket, pk=pk)
    try:
        fn(ticket, actor=request.user, **kwargs)
        if ok_message:
            messages.success(request, ok_message.format(code=ticket.code))
    except (InvalidTransition, tickets.QueueError) as exc:
        flash_error(request, exc)
    return respond(request, "reception", "clinic/partials/reception_queue.html", queue_context())


@reception_only
@require_POST
def cancel_ticket(request, pk):
    return _ticket_action(request, pk, tickets.cancel, ok_message="{code} cancelled.")


@reception_only
@require_POST
def rejoin_ticket(request, pk):
    return _ticket_action(request, pk, tickets.rejoin, ok_message="{code} is back in the queue.")


@reception_only
@require_POST
def priority_ticket(request, pk):
    form = PriorityForm(request.POST)
    if not form.is_valid():
        raise Http404
    return _ticket_action(
        request,
        pk,
        lambda t, actor: tickets.change_priority(t, form.cleaned_data["priority"], actor=actor),
        ok_message="{code} priority updated.",
    )


# --- appointments ------------------------------------------------------------------------------


def _parse_day(raw: str | None) -> date:
    try:
        return date.fromisoformat(raw) if raw else clock.today()
    except ValueError:
        return clock.today()


def _appointment_context(request, form=None, day: date | None = None) -> dict:
    day = day or _parse_day(request.GET.get("date"))
    line_id = request.GET.get("service_line")
    line = (
        ServiceLine.objects.filter(pk=line_id, is_active=True).first()
        if str(line_id or "").isdigit()
        else None
    )
    line = line or ServiceLine.objects.filter(is_active=True).first()
    availability = appointments.availability(line, day) if line else []
    now = clock.now()
    day_appointments = (
        Appointment.objects.filter(date=day)
        .exclude(state=Appointment.State.CANCELLED)
        .select_related("slot__service_line")
        .order_by("slot__start_time", "slot__service_line__sort_order", "slot_index")
    )
    return {
        "form": form or BookingForm(initial={"service_line": line, "date": day}),
        "day": day,
        "line": line,
        "lines": ServiceLine.objects.filter(is_active=True),
        "availability": [
            {
                "slot": a.slot,
                "free": a.free,
                "taken": a.taken,
                "past": appointments.slot_end(a.slot, day) <= now,
            }
            for a in availability
        ],
        "appointments": day_appointments,
        "is_today": day == clock.today(),
    }


def _back_to_appointments(line_id, day):
    return redirect(f"{reverse('appointments')}?service_line={line_id}&date={day}")


@reception_only
def appointment_list(request):
    return render(request, "clinic/appointments.html", _appointment_context(request))


@reception_only
@require_GET
def slot_picker(request):
    return render(request, "clinic/partials/slot_picker.html", _appointment_context(request))


@reception_only
@require_POST
def book_appointment(request):
    form = BookingForm(request.POST)
    if not form.is_valid():
        ctx = _appointment_context(request, form=form, day=_parse_day(request.POST.get("date")))
        return render(request, "clinic/appointments.html", ctx, status=400)
    data = form.cleaned_data
    slot = get_object_or_404(AppointmentSlot, pk=data["slot"], service_line=data["service_line"])
    try:
        appt = appointments.book(
            slot, data["date"], patient_name=data["patient_name"], phone=data["phone"],
            actor=request.user,
        )  # fmt: skip
    except appointments.BookingError as exc:
        flash_error(request, exc)
        return _back_to_appointments(slot.service_line_id, data["date"])
    messages.success(
        request, f"Booked {appt.patient_name} for {slot.start_time:%H:%M} on {appt.date:%a %d %b}."
    )
    return _back_to_appointments(slot.service_line_id, data["date"])


@reception_only
@require_POST
def appointment_arrived(request, pk):
    appt = get_object_or_404(Appointment, pk=pk)
    try:
        priority = request.POST.get("priority", Priority.ROUTINE)
        if priority not in Priority.values:
            priority = Priority.ROUTINE
        ticket = appointments.mark_arrived(appt, actor=request.user, priority=priority)
    except appointments.BookingError as exc:
        flash_error(request, exc)
        return redirect("reception")
    return redirect("ticket_slip", pk=ticket.pk)


@reception_only
@require_POST
def appointment_cancel(request, pk):
    appt = get_object_or_404(Appointment, pk=pk)
    try:
        appointments.cancel_booking(appt)
        messages.success(request, "Appointment cancelled.")
    except appointments.BookingError as exc:
        flash_error(request, exc)
    return _back_to_appointments(appt.slot.service_line_id, appt.date)
