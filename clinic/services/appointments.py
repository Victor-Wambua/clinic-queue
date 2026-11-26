"""Appointment slots, booking and arrival handling."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from .. import clock
from ..conf import get_rules
from ..domain import Priority, QueueRules
from ..models import Appointment, AppointmentSlot, ServiceLine, Ticket
from . import notifications, tickets


class BookingError(Exception):
    """Booking refused. The message is safe to show to reception."""


class SlotFull(BookingError):
    pass


@dataclass(frozen=True)
class SlotAvailability:
    slot: AppointmentSlot
    taken: int

    @property
    def free(self) -> int:
        return max(self.slot.capacity - self.taken, 0)


def slot_start(slot: AppointmentSlot, day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, slot.start_time))


def slot_end(slot: AppointmentSlot, day: date) -> datetime:
    return slot_start(slot, day) + timedelta(minutes=slot.duration_minutes)


def availability(service_line: ServiceLine, day: date) -> list[SlotAvailability]:
    slots = (
        AppointmentSlot.objects.filter(service_line=service_line, weekday=day.weekday())
        .annotate(
            taken=Count("bookings", filter=Q(bookings__date=day) & ~Q(bookings__state="cancelled"))
        )
        .order_by("start_time")
    )
    return [SlotAvailability(slot=s, taken=s.taken) for s in slots]


def book(
    slot: AppointmentSlot,
    day: date,
    *,
    patient_name: str,
    phone: str = "",
    actor=None,
    now: datetime | None = None,
) -> Appointment:
    """Reserve one place in `slot` on `day`. Never lets a slot exceed its capacity."""
    now = now or clock.now()
    if not patient_name.strip():
        raise BookingError("A patient name is required.")
    if day.weekday() != slot.weekday:
        raise BookingError("That slot does not run on the chosen date.")
    if slot_end(slot, day) <= now:
        raise BookingError("That slot has already passed.")
    phone = notifications.normalise_phone(phone)
    with transaction.atomic():
        taken = set(
            Appointment.objects.filter(slot=slot, date=day)
            .exclude(state=Appointment.State.CANCELLED)
            .values_list("slot_index", flat=True)
        )
        free = [i for i in range(slot.capacity) if i not in taken]
        if not free:
            raise SlotFull("That slot is full. Please choose another time.")
        try:
            with transaction.atomic():
                return Appointment.objects.create(
                    slot=slot,
                    date=day,
                    slot_index=free[0],
                    patient_name=patient_name.strip(),
                    phone=phone,
                    created_by=actor if getattr(actor, "pk", None) else None,
                )
        except IntegrityError as exc:  # the database-level guard caught a racing booking
            raise SlotFull("That slot was just taken. Please choose another time.") from exc


def cancel_booking(appointment: Appointment) -> Appointment:
    if appointment.state != Appointment.State.BOOKED:
        raise BookingError("Only a booked appointment can be cancelled.")
    appointment.state = Appointment.State.CANCELLED
    appointment.save(update_fields=["state"])
    return appointment


def mark_arrived(
    appointment: Appointment,
    *,
    actor,
    priority: str = Priority.ROUTINE,
    now: datetime | None = None,
    rules: QueueRules | None = None,
) -> Ticket:
    """A booked patient turned up. On time (or early): they hold their slot time in the queue.

    More than `late_grace_minutes` after slot start: they join like a walk-in and the ticket is
    flagged late, so a missed booking never jumps people who arrived on time.
    """
    now = now or clock.now()
    rules = rules or get_rules()
    with transaction.atomic():
        current = (
            Appointment.objects.select_for_update()
            .select_related("slot__service_line")
            .get(pk=appointment.pk)
        )
        if current.state != Appointment.State.BOOKED:
            raise BookingError("This appointment is not waiting to be checked in.")
        if current.date != timezone.localtime(now).date():
            raise BookingError("This appointment is not for today.")
        start = slot_start(current.slot, current.date)
        late = now > start + timedelta(minutes=rules.late_grace_minutes)
        ticket = tickets.check_in(
            service_line=current.slot.service_line,
            patient_name=current.patient_name,
            phone=current.phone,
            priority=priority,
            is_late=late,
            actor=actor,
            now=now,
            queue_since=now if late else start,
            detail=f"Booked {start:%H:%M}" + (", arrived late" if late else ""),
        )
        current.state = Appointment.State.ARRIVED
        current.ticket = ticket
        current.save(update_fields=["state", "ticket"])
    return ticket


def sweep_no_shows(now: datetime | None = None, rules: QueueRules | None = None) -> int:
    """Mark today's booked appointments as no-shows once they are far enough past their slot."""
    now = now or clock.now()
    rules = rules or get_rules()
    day = timezone.localtime(now).date()
    count = 0
    stale = Appointment.objects.filter(
        date__lte=day, state=Appointment.State.BOOKED
    ).select_related("slot")
    for appt in stale:
        if now >= slot_start(appt.slot, appt.date) + timedelta(
            minutes=rules.appointment_no_show_minutes
        ):
            appt.state = Appointment.State.NO_SHOW
            appt.save(update_fields=["state"])
            count += 1
    return count
