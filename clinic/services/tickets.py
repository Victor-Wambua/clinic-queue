"""Everything that changes a ticket goes through this module.

Each public function runs in one transaction, validates the move against the state machine in
`clinic.domain`, and writes an audit event. Pass `now` explicitly to make behaviour deterministic.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from .. import clock
from ..conf import get_rules
from ..domain import (
    ACTIVE_IN_ROOM,
    InvalidTransition,
    Priority,
    QueueRules,
    Status,
    assert_transition,
    queue_sort_key,
)
from ..models import Room, ServiceLine, Ticket, TicketEvent
from . import estimator, notifications


class QueueError(Exception):
    """A request that is valid in shape but not allowed right now. Message is user-safe."""


class RoomClosed(QueueError):
    pass


class RoomBusy(QueueError):
    pass


class GraceExpired(QueueError):
    pass


def _log(ticket, action, actor, now, from_status="", to_status="", detail=""):
    TicketEvent.objects.create(
        ticket=ticket,
        action=action,
        from_status=from_status,
        to_status=to_status,
        actor=actor if getattr(actor, "pk", None) else None,
        detail=detail[:200],
        at=now,
    )


def _move(
    ticket_id: int, to: str, *, actor, now, action: str, detail: str = "", **fields
) -> Ticket:
    """Lock the ticket, check the transition is legal, apply `fields`, write the audit event."""
    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().select_related("service_line").get(pk=ticket_id)
        source = ticket.status
        assert_transition(source, to)
        ticket.status = to
        for name, value in fields.items():
            setattr(ticket, name, value)
        ticket.save()
        _log(ticket, action, actor, now, source, to, detail)
    return ticket


# --- check-in ----------------------------------------------------------------------------------


def _next_seq(line: ServiceLine, day) -> int:
    last = Ticket.objects.filter(service_line=line, visit_date=day).aggregate(m=Max("seq"))["m"]
    return (last or 0) + 1


def check_in(
    *,
    service_line: ServiceLine,
    patient_name: str,
    phone: str = "",
    priority: str = Priority.ROUTINE,
    is_return: bool = False,
    is_late: bool = False,
    actor=None,
    now: datetime | None = None,
    arrived_at: datetime | None = None,
    queue_since: datetime | None = None,
    transferred_from: Ticket | None = None,
    send_sms: bool = True,
    detail: str = "",
) -> Ticket:
    now = now or clock.now()
    if not service_line.is_active:
        raise QueueError(f"{service_line.name} is not accepting patients.")
    if not patient_name.strip():
        raise QueueError("A patient name is required.")
    phone = notifications.normalise_phone(phone)
    day = timezone.localtime(now).date()
    for _attempt in range(3):
        try:
            with transaction.atomic():
                ticket = Ticket.objects.create(
                    service_line=service_line,
                    visit_date=day,
                    seq=_next_seq(service_line, day),
                    priority=priority,
                    is_return=is_return,
                    is_late=is_late,
                    patient_name=patient_name.strip(),
                    phone=phone,
                    arrived_at=arrived_at or now,
                    queue_since=queue_since or now,
                    transferred_from=transferred_from,
                    created_by=actor if getattr(actor, "pk", None) else None,
                )
                _log(ticket, "check_in", actor, now, "", Status.WAITING, detail)
            break
        except IntegrityError:  # two check-ins raced for the same number; take the next one
            continue
    else:  # pragma: no cover - would need three consecutive races
        raise QueueError("Could not allocate a ticket number. Please try again.")
    if send_sms and ticket.phone:
        position = queue_position(ticket, now)
        wait = estimate_for_ticket(ticket, now)
        notifications.notify(
            ticket,
            "issued",
            notifications.issued_message(ticket, position, estimator.round_for_display(wait)),
            now,
        )
    return ticket


# --- queue reading -----------------------------------------------------------------------------


def waiting_tickets(
    service_line: ServiceLine, now: datetime, rules: QueueRules | None = None
) -> list[Ticket]:
    """The waiting list for a line in the order patients will be called."""
    rules = rules or get_rules()
    day = timezone.localtime(now).date()
    tickets = list(
        Ticket.objects.filter(service_line=service_line, visit_date=day, status=Status.WAITING)
    )
    tickets.sort(
        key=lambda t: queue_sort_key(
            priority=t.priority,
            arrived_at=t.arrived_at,
            queue_since=t.queue_since,
            now=now,
            starvation_minutes=rules.starvation_minutes,
            pk=t.pk,
        )
    )
    return tickets


def queue_position(ticket: Ticket, now: datetime, rules: QueueRules | None = None) -> int:
    """1-based position in the waiting list; 0 if the ticket is not waiting."""
    for index, waiting in enumerate(waiting_tickets(ticket.service_line, now, rules), start=1):
        if waiting.pk == ticket.pk:
            return index
    return 0


def skipped_tickets(service_line: ServiceLine, now: datetime) -> list[Ticket]:
    day = timezone.localtime(now).date()
    return list(
        Ticket.objects.filter(
            service_line=service_line, visit_date=day, status=Status.SKIPPED
        ).order_by("skipped_at")
    )


def grace_left(ticket: Ticket, now: datetime, rules: QueueRules | None = None) -> timedelta:
    rules = rules or get_rules()
    if ticket.skipped_at is None:
        return timedelta(0)
    return max(ticket.skipped_at + timedelta(minutes=rules.skip_grace_minutes) - now, timedelta(0))


def is_effectively_bumped(ticket: Ticket, now: datetime, rules: QueueRules | None = None) -> bool:
    rules = rules or get_rules()
    return ticket.priority == Priority.ROUTINE and now - ticket.arrived_at >= timedelta(
        minutes=rules.starvation_minutes
    )


# --- estimates ---------------------------------------------------------------------------------


def recent_service_minutes(
    service_line: ServiceLine, now: datetime, rules: QueueRules
) -> list[float]:
    since = now - timedelta(days=rules.estimator_window_days)
    rows = (
        Ticket.objects.filter(
            service_line=service_line,
            status=Status.COMPLETED,
            completed_at__gte=since,
            completed_at__lte=now,
            started_at__isnull=False,
        )
        .order_by("-completed_at")
        .values_list("started_at", "completed_at")[: rules.estimator_window_size]
    )
    return [(done - start).total_seconds() / 60 for start, done in rows]


def service_time_for(
    service_line: ServiceLine, now: datetime, rules: QueueRules | None = None
) -> estimator.ServiceTime:
    rules = rules or get_rules()
    return estimator.typical_service_time(
        recent_service_minutes(service_line, now, rules),
        service_line.default_service_minutes,
        rules.estimator_min_samples,
    )


def room_load(service_line: ServiceLine) -> tuple[int, int]:
    """(open rooms, busy rooms) for a line."""
    rooms = list(service_line.rooms.filter(is_open=True))
    busy = (
        Ticket.objects.filter(room__in=rooms, status__in=ACTIVE_IN_ROOM)
        .values("room")
        .distinct()
        .count()
    )
    return len(rooms), busy


def estimate_for_line(
    service_line: ServiceLine, now: datetime, rules: QueueRules | None = None
) -> float | None:
    """Expected wait for someone joining this line right now."""
    rules = rules or get_rules()
    open_rooms, busy = room_load(service_line)
    ahead = len(waiting_tickets(service_line, now, rules))
    service = service_time_for(service_line, now, rules).minutes
    return estimator.estimate_wait_minutes(ahead, open_rooms, busy, service)


def estimate_for_ticket(
    ticket: Ticket, now: datetime, rules: QueueRules | None = None
) -> float | None:
    rules = rules or get_rules()
    position = queue_position(ticket, now, rules)
    if not position:
        return None
    open_rooms, busy = room_load(ticket.service_line)
    service = service_time_for(ticket.service_line, now, rules).minutes
    return estimator.estimate_wait_minutes(position - 1, open_rooms, busy, service)


# --- clinician actions -------------------------------------------------------------------------


def expire_skipped(now: datetime | None = None, rules: QueueRules | None = None) -> int:
    """Turn skipped tickets whose grace period has run out into no-shows."""
    now = now or clock.now()
    rules = rules or get_rules()
    cutoff = now - timedelta(minutes=rules.skip_grace_minutes)
    expired = Ticket.objects.filter(status=Status.SKIPPED, skipped_at__lte=cutoff)
    count = 0
    for ticket_id in list(expired.values_list("pk", flat=True)):
        try:
            _move(
                ticket_id,
                Status.NO_SHOW,
                actor=None,
                now=now,
                action="auto_no_show",
                detail=f"No return within {rules.skip_grace_minutes} min",
            )
            count += 1
        except InvalidTransition:  # rejoined at the same moment
            continue
    return count


def call_next(
    room: Room, *, actor, now: datetime | None = None, rules: QueueRules | None = None
) -> Ticket | None:
    """Call the next patient into `room`. Returns None when nobody is waiting."""
    now = now or clock.now()
    rules = rules or get_rules()
    expire_skipped(now, rules)
    with transaction.atomic():
        room = Room.objects.select_related("service_line").get(pk=room.pk)
        if not room.is_open:
            raise RoomClosed(f"{room.name} is closed. Open it before calling patients.")
        if Ticket.objects.filter(room=room, status__in=ACTIVE_IN_ROOM).exists():
            raise RoomBusy(f"{room.name} already has a patient. Complete or skip them first.")
        queue = waiting_tickets(room.service_line, now, rules)
        if not queue:
            return None
        chosen = queue[0]
        detail = ""
        if is_effectively_bumped(chosen, now, rules):
            detail = f"Waited {rules.starvation_minutes}+ min: routine treated as urgent"
        ticket = _move(
            chosen.pk,
            Status.CALLED,
            actor=actor,
            now=now,
            action="call",
            detail=detail,
            room=room,
            called_at=now,
            last_called_at=now,
        )
    notifications.notify(ticket, "called", notifications.called_message(ticket, room.name), now)
    notify_position_milestone(room.service_line, now, rules)
    return ticket


def notify_position_milestone(
    service_line: ServiceLine, now: datetime, rules: QueueRules | None = None
) -> None:
    """Text the patient who has just reached the configured position (default: 3rd in line)."""
    rules = rules or get_rules()
    queue = waiting_tickets(service_line, now, rules)
    if len(queue) < rules.notify_position:
        return
    ticket = queue[rules.notify_position - 1]
    if ticket.near_notified or not ticket.phone:
        return
    Ticket.objects.filter(pk=ticket.pk).update(near_notified=True)
    notifications.notify(
        ticket,
        "position",
        notifications.position_message(ticket, rules.notify_position),
        now,
    )


def recall(ticket: Ticket, *, actor, now: datetime | None = None) -> Ticket:
    now = now or clock.now()
    with transaction.atomic():
        locked = Ticket.objects.select_for_update().select_related("room").get(pk=ticket.pk)
        if locked.status != Status.CALLED:
            raise InvalidTransition(locked.status, Status.CALLED)
        locked.recall_count += 1
        locked.last_called_at = now
        locked.save(update_fields=["recall_count", "last_called_at"])
        _log(
            locked,
            "recall",
            actor,
            now,
            Status.CALLED,
            Status.CALLED,
            f"Recall #{locked.recall_count}",
        )
    notifications.notify(
        locked, "recall", notifications.called_message(locked, locked.room.name), now
    )
    return locked


def start(ticket: Ticket, *, actor, now: datetime | None = None) -> Ticket:
    now = now or clock.now()
    return _move(ticket.pk, Status.IN_SERVICE, actor=actor, now=now, action="start", started_at=now)


def complete(ticket: Ticket, *, actor, now: datetime | None = None) -> Ticket:
    now = now or clock.now()
    return _move(
        ticket.pk, Status.COMPLETED, actor=actor, now=now, action="complete", completed_at=now
    )


def skip(ticket: Ticket, *, actor, now: datetime | None = None) -> Ticket:
    """Patient was called but did not come. They keep a grace period to rejoin."""
    now = now or clock.now()
    return _move(ticket.pk, Status.SKIPPED, actor=actor, now=now, action="skip", skipped_at=now)


def rejoin(
    ticket: Ticket, *, actor, now: datetime | None = None, rules: QueueRules | None = None
) -> Ticket:
    """A skipped patient arrives within the grace period and goes to the back of their level."""
    now = now or clock.now()
    rules = rules or get_rules()
    current = Ticket.objects.get(pk=ticket.pk)
    if current.status == Status.SKIPPED and grace_left(current, now, rules) <= timedelta(0):
        expire_skipped(now, rules)
        raise GraceExpired("The grace period has passed. Please register the patient again.")
    return _move(
        ticket.pk,
        Status.WAITING,
        actor=actor,
        now=now,
        action="rejoin",
        queue_since=now,
        room=None,
        skipped_at=None,
        near_notified=False,
    )


def cancel(ticket: Ticket, *, actor, now: datetime | None = None, reason: str = "") -> Ticket:
    now = now or clock.now()
    return _move(ticket.pk, Status.CANCELLED, actor=actor, now=now, action="cancel", detail=reason)


def change_priority(ticket: Ticket, priority: str, *, actor, now: datetime | None = None) -> Ticket:
    """Triage changed its mind. Only allowed while the patient is still waiting."""
    now = now or clock.now()
    priority = Priority(priority)
    with transaction.atomic():
        locked = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if locked.status != Status.WAITING:
            raise QueueError("Priority can only be changed while the patient is waiting.")
        previous, locked.priority = locked.priority, priority
        locked.save(update_fields=["priority"])
        _log(
            locked,
            "priority",
            actor,
            now,
            Status.WAITING,
            Status.WAITING,
            f"{previous} -> {priority}",
        )
    return locked


def transfer(
    ticket: Ticket, target_line: ServiceLine, *, actor, now: datetime | None = None
) -> Ticket:
    """Send the patient to another service line.

    The original ticket is closed as 'transferred' and a new ticket is issued in the target line.
    The new ticket keeps the original arrival time, so anti-starvation keeps counting.
    """
    now = now or clock.now()
    current = Ticket.objects.select_related("service_line").get(pk=ticket.pk)
    if current.service_line_id == target_line.pk:
        raise QueueError("The patient is already in that service line.")
    with transaction.atomic():
        moved = _move(
            current.pk,
            Status.TRANSFERRED,
            actor=actor,
            now=now,
            action="transfer",
            detail=f"To {target_line.name}",
        )
        new = check_in(
            service_line=target_line,
            patient_name=moved.patient_name,
            phone=moved.phone,
            priority=moved.priority,
            is_return=moved.is_return,
            actor=actor,
            now=now,
            arrived_at=moved.arrived_at,
            queue_since=now,
            transferred_from=moved,
            send_sms=False,
            detail=f"Transferred from {moved.code}",
        )
    return new
