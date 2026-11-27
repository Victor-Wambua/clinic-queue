"""In-memory counterpart of the Django services, for the browser demo.

What is real here: the rules. `clinic.domain` (state table, priority ordering, anti-starvation) and
`clinic.services.estimator` (rolling median, rooms model, display rounding) are the repository's own
files, copied unmodified at build time.

What is re-written: the orchestration that the Django project does with the ORM in
`clinic/services/tickets.py` and `clinic/services/appointments.py`. Here it works on plain Python
objects. The function names, order of checks, audit text and error classes follow the originals, and
`demo/tests/scenarios.json` holds scenarios whose expected results were recorded from the real
Django services. The same scenarios must pass on both sides.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import date, datetime, time, timedelta, timezone

from clinic.domain import (
    ACTIVE_IN_ROOM,
    InvalidTransition,
    Priority,
    QueueRules,
    Status,
    assert_transition,
    ordinal,
    queue_sort_key,
)
from clinic.services import estimator

EAT = timezone(timedelta(hours=3), "EAT")
CLINIC_NAME = "Demo Dispensary"


class QueueError(Exception):
    """A request that is valid in shape but not allowed right now. Message is user-safe."""


class RoomClosed(QueueError):
    pass


class RoomBusy(QueueError):
    pass


class GraceExpired(QueueError):
    pass


class BookingError(Exception):
    pass


class SlotFull(BookingError):
    pass


def local_date(now: datetime) -> date:
    return now.astimezone(EAT).date()


def normalise_phone(raw: str) -> str:
    """'0700 000 001' / '+254 700 000 001' / '254700000001' -> '+254700000001'. '' if blank."""
    import re

    digits = re.sub(r"[^\d+]", "", raw or "")
    if not digits:
        return ""
    if digits.startswith("+254"):
        return digits
    if digits.startswith("254"):
        return "+" + digits
    if digits.startswith("0"):
        return "+254" + digits[1:]
    return digits


def mask_phone(phone: str) -> str:
    return f"{phone[:7]}***{phone[-2:]}" if len(phone) >= 10 else "***"


# --- records -----------------------------------------------------------------------------------

_DT_FIELDS = {
    "arrived_at",
    "queue_since",
    "called_at",
    "started_at",
    "completed_at",
    "skipped_at",
    "last_called_at",
    "at",
}


@dataclass
class Line:
    prefix: str
    name: str
    default_minutes: int
    sort_order: int = 0
    is_active: bool = True


@dataclass
class Room:
    name: str
    line: str  # prefix
    is_open: bool = True


@dataclass
class Ticket:
    pk: int
    line: str
    visit_date: date
    seq: int
    priority: str
    patient_name: str
    arrived_at: datetime
    queue_since: datetime
    phone: str = ""
    is_return: bool = False
    is_late: bool = False
    status: str = Status.WAITING.value
    room: str | None = None
    called_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    skipped_at: datetime | None = None
    recall_count: int = 0
    last_called_at: datetime | None = None
    near_notified: bool = False
    transferred_from: int | None = None

    def code(self) -> str:
        return f"{self.line}-{self.seq:03d}"

    def waited(self, now: datetime) -> timedelta:
        end = self.started_at or now
        return max(end - self.arrived_at, timedelta(0))


@dataclass
class Event:
    pk: int
    ticket: int
    action: str
    from_status: str
    to_status: str
    detail: str
    at: datetime


@dataclass
class Slot:
    pk: int
    line: str
    weekday: int
    start_time: time
    duration: int = 30
    capacity: int = 1


@dataclass
class Booking:
    pk: int
    slot: int
    date: date
    slot_index: int
    patient_name: str
    phone: str = ""
    state: str = "booked"  # booked | arrived | no_show | cancelled
    ticket: int | None = None


@dataclass
class Message:
    kind: str
    to_masked: str
    message: str
    at: datetime
    ticket: int


@dataclass
class Clinic:
    rules: QueueRules = field(default_factory=QueueRules)
    lines: dict[str, Line] = field(default_factory=dict)
    rooms: dict[str, Room] = field(default_factory=dict)
    tickets: dict[int, Ticket] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    slots: dict[int, Slot] = field(default_factory=dict)
    bookings: dict[int, Booking] = field(default_factory=dict)
    outbox: list[Message] = field(default_factory=list)
    _ids: dict[str, int] = field(default_factory=dict)

    def _next(self, kind: str) -> int:
        self._ids[kind] = self._ids.get(kind, 0) + 1
        return self._ids[kind]

    # --- structure -----------------------------------------------------------------------------

    def add_line(self, prefix, name, default_minutes, sort_order=0):
        self.lines[prefix] = Line(prefix, name, default_minutes, sort_order)

    def add_room(self, name, line):
        self.rooms[name] = Room(name, line)

    def add_slot(self, line, weekday, start, duration=30, capacity=1):
        slot = Slot(self._next("slot"), line, weekday, start, duration, capacity)
        self.slots[slot.pk] = slot
        return slot

    def active_lines(self) -> list[Line]:
        return sorted(
            (ln for ln in self.lines.values() if ln.is_active), key=lambda x: (x.sort_order, x.name)
        )

    def ticket_by_code(self, code: str) -> Ticket | None:
        for t in self.tickets.values():
            if t.code() == code:
                return t
        return None

    # --- audit and notifications ---------------------------------------------------------------

    def _log(self, ticket, action, now, from_status="", to_status="", detail=""):
        self.events.append(
            Event(
                self._next("event"),
                ticket.pk,
                action,
                str(from_status),
                str(to_status),
                detail[:200],
                now,
            )
        )

    def _notify(self, ticket: Ticket, kind: str, message: str, now: datetime) -> None:
        if not ticket.phone:
            return
        self.outbox.append(Message(kind, mask_phone(ticket.phone), message, now, ticket.pk))

    def _move(self, ticket_id, to, *, now, action, detail="", **changes) -> Ticket:
        ticket = self.tickets[ticket_id]
        source = ticket.status
        assert_transition(source, to)
        ticket.status = str(to)
        for name, value in changes.items():
            setattr(ticket, name, value)
        self._log(ticket, action, now, source, to, detail)
        return ticket

    # --- check-in ------------------------------------------------------------------------------

    def check_in(
        self,
        *,
        line: str,
        patient_name: str,
        now: datetime,
        phone: str = "",
        priority: str = Priority.ROUTINE.value,
        is_return: bool = False,
        is_late: bool = False,
        arrived_at: datetime | None = None,
        queue_since: datetime | None = None,
        transferred_from: int | None = None,
        send_sms: bool = True,
        detail: str = "",
    ) -> Ticket:
        service_line = self.lines[line]
        if not service_line.is_active:
            raise QueueError(f"{service_line.name} is not accepting patients.")
        if not patient_name.strip():
            raise QueueError("A patient name is required.")
        phone = normalise_phone(phone)
        day = local_date(now)
        last = max(
            (t.seq for t in self.tickets.values() if t.line == line and t.visit_date == day),
            default=0,
        )
        ticket = Ticket(
            pk=self._next("ticket"),
            line=line,
            visit_date=day,
            seq=last + 1,
            priority=str(Priority(priority)),
            is_return=is_return,
            is_late=is_late,
            patient_name=patient_name.strip(),
            phone=phone,
            arrived_at=arrived_at or now,
            queue_since=queue_since or now,
            transferred_from=transferred_from,
        )
        self.tickets[ticket.pk] = ticket
        self._log(ticket, "check_in", now, "", Status.WAITING, detail)
        if send_sms and ticket.phone:
            position = self.queue_position(ticket, now)
            wait = self.estimate_for_ticket(ticket, now)
            self._notify(
                ticket,
                "issued",
                self.issued_message(ticket, position, estimator.round_for_display(wait)),
                now,
            )
        return ticket

    # --- message text (no names, only ticket numbers) ------------------------------------------

    def issued_message(self, ticket: Ticket, position: int, wait_minutes: int | None) -> str:
        wait = f" Estimated wait about {wait_minutes} min." if wait_minutes else ""
        return (
            f"{CLINIC_NAME}: your ticket is {ticket.code()}. "
            f"You are {ordinal(position)} in line.{wait} Please stay nearby."
        )

    def position_message(self, ticket: Ticket, position: int) -> str:
        return (
            f"{CLINIC_NAME}: ticket {ticket.code()}, you are now {ordinal(position)} in line. "
            "Please come back to the waiting area."
        )

    def called_message(self, ticket: Ticket, room_name: str) -> str:
        return f"{CLINIC_NAME}: ticket {ticket.code()}, please proceed to {room_name}."

    # --- queue reading -------------------------------------------------------------------------

    def waiting_tickets(self, line: str, now: datetime) -> list[Ticket]:
        day = local_date(now)
        waiting = [
            t
            for t in self.tickets.values()
            if t.line == line and t.visit_date == day and t.status == Status.WAITING
        ]
        waiting.sort(
            key=lambda t: queue_sort_key(
                priority=t.priority,
                arrived_at=t.arrived_at,
                queue_since=t.queue_since,
                now=now,
                starvation_minutes=self.rules.starvation_minutes,
                pk=t.pk,
            )
        )
        return waiting

    def queue_position(self, ticket: Ticket, now: datetime) -> int:
        for index, waiting in enumerate(self.waiting_tickets(ticket.line, now), start=1):
            if waiting.pk == ticket.pk:
                return index
        return 0

    def skipped_tickets(self, line: str, now: datetime) -> list[Ticket]:
        day = local_date(now)
        rows = [
            t
            for t in self.tickets.values()
            if t.line == line and t.visit_date == day and t.status == Status.SKIPPED
        ]
        return sorted(rows, key=lambda t: t.skipped_at)

    def grace_left(self, ticket: Ticket, now: datetime) -> timedelta:
        if ticket.skipped_at is None:
            return timedelta(0)
        grace = timedelta(minutes=self.rules.skip_grace_minutes)
        return max(ticket.skipped_at + grace - now, timedelta(0))

    def is_effectively_bumped(self, ticket: Ticket, now: datetime) -> bool:
        return ticket.priority == Priority.ROUTINE and now - ticket.arrived_at >= timedelta(
            minutes=self.rules.starvation_minutes
        )

    # --- estimates -----------------------------------------------------------------------------

    def recent_service_minutes(self, line: str, now: datetime) -> list[float]:
        since = now - timedelta(days=self.rules.estimator_window_days)
        done = [
            t
            for t in self.tickets.values()
            if t.line == line
            and t.status == Status.COMPLETED
            and t.completed_at is not None
            and since <= t.completed_at <= now
            and t.started_at is not None
        ]
        done.sort(key=lambda t: t.completed_at, reverse=True)
        done = done[: self.rules.estimator_window_size]
        return [(t.completed_at - t.started_at).total_seconds() / 60 for t in done]

    def service_time_for(self, line: str, now: datetime) -> estimator.ServiceTime:
        return estimator.typical_service_time(
            self.recent_service_minutes(line, now),
            self.lines[line].default_minutes,
            self.rules.estimator_min_samples,
        )

    def room_load(self, line: str) -> tuple[int, int]:
        rooms = [r for r in self.rooms.values() if r.line == line and r.is_open]
        names = {r.name for r in rooms}
        busy = {
            t.room for t in self.tickets.values() if t.room in names and t.status in ACTIVE_IN_ROOM
        }
        return len(rooms), len(busy)

    def estimate_for_line(self, line: str, now: datetime) -> float | None:
        open_rooms, busy = self.room_load(line)
        ahead = len(self.waiting_tickets(line, now))
        service = self.service_time_for(line, now).minutes
        return estimator.estimate_wait_minutes(ahead, open_rooms, busy, service)

    def estimate_for_ticket(self, ticket: Ticket, now: datetime) -> float | None:
        position = self.queue_position(ticket, now)
        if not position:
            return None
        open_rooms, busy = self.room_load(ticket.line)
        service = self.service_time_for(ticket.line, now).minutes
        return estimator.estimate_wait_minutes(position - 1, open_rooms, busy, service)

    # --- clinician actions ---------------------------------------------------------------------

    def expire_skipped(self, now: datetime) -> int:
        cutoff = now - timedelta(minutes=self.rules.skip_grace_minutes)
        expired = [
            t.pk
            for t in self.tickets.values()
            if t.status == Status.SKIPPED and t.skipped_at <= cutoff
        ]
        count = 0
        for ticket_id in expired:
            try:
                self._move(
                    ticket_id,
                    Status.NO_SHOW,
                    now=now,
                    action="auto_no_show",
                    detail=f"No return within {self.rules.skip_grace_minutes} min",
                )
                count += 1
            except InvalidTransition:
                continue
        return count

    def active_in_room(self, room: str) -> Ticket | None:
        for t in self.tickets.values():
            if t.room == room and t.status in ACTIVE_IN_ROOM:
                return t
        return None

    def call_next(self, room_name: str, *, now: datetime) -> Ticket | None:
        self.expire_skipped(now)
        room = self.rooms[room_name]
        if not room.is_open:
            raise RoomClosed(f"{room.name} is closed. Open it before calling patients.")
        if self.active_in_room(room.name):
            raise RoomBusy(f"{room.name} already has a patient. Complete or skip them first.")
        queue = self.waiting_tickets(room.line, now)
        if not queue:
            return None
        chosen = queue[0]
        detail = ""
        if self.is_effectively_bumped(chosen, now):
            detail = f"Waited {self.rules.starvation_minutes}+ min: routine treated as urgent"
        ticket = self._move(
            chosen.pk,
            Status.CALLED,
            now=now,
            action="call",
            detail=detail,
            room=room.name,
            called_at=now,
            last_called_at=now,
        )
        self._notify(ticket, "called", self.called_message(ticket, room.name), now)
        self.notify_position_milestone(room.line, now)
        return ticket

    def notify_position_milestone(self, line: str, now: datetime) -> None:
        queue = self.waiting_tickets(line, now)
        if len(queue) < self.rules.notify_position:
            return
        ticket = queue[self.rules.notify_position - 1]
        if ticket.near_notified or not ticket.phone:
            return
        ticket.near_notified = True
        self._notify(
            ticket, "position", self.position_message(ticket, self.rules.notify_position), now
        )

    def recall(self, ticket_id: int, *, now: datetime) -> Ticket:
        ticket = self.tickets[ticket_id]
        if ticket.status != Status.CALLED:
            raise InvalidTransition(ticket.status, Status.CALLED)
        ticket.recall_count += 1
        ticket.last_called_at = now
        self._log(
            ticket, "recall", now, Status.CALLED, Status.CALLED, f"Recall #{ticket.recall_count}"
        )
        self._notify(ticket, "recall", self.called_message(ticket, ticket.room), now)
        return ticket

    def start(self, ticket_id: int, *, now: datetime) -> Ticket:
        return self._move(ticket_id, Status.IN_SERVICE, now=now, action="start", started_at=now)

    def complete(self, ticket_id: int, *, now: datetime) -> Ticket:
        return self._move(ticket_id, Status.COMPLETED, now=now, action="complete", completed_at=now)

    def skip(self, ticket_id: int, *, now: datetime) -> Ticket:
        return self._move(ticket_id, Status.SKIPPED, now=now, action="skip", skipped_at=now)

    def rejoin(self, ticket_id: int, *, now: datetime) -> Ticket:
        current = self.tickets[ticket_id]
        if current.status == Status.SKIPPED and self.grace_left(current, now) <= timedelta(0):
            self.expire_skipped(now)
            raise GraceExpired("The grace period has passed. Please register the patient again.")
        return self._move(
            ticket_id,
            Status.WAITING,
            now=now,
            action="rejoin",
            queue_since=now,
            room=None,
            skipped_at=None,
            near_notified=False,
        )

    def cancel(self, ticket_id: int, *, now: datetime, reason: str = "") -> Ticket:
        return self._move(ticket_id, Status.CANCELLED, now=now, action="cancel", detail=reason)

    def change_priority(self, ticket_id: int, priority: str, *, now: datetime) -> Ticket:
        priority = str(Priority(priority))
        ticket = self.tickets[ticket_id]
        if ticket.status != Status.WAITING:
            raise QueueError("Priority can only be changed while the patient is waiting.")
        previous, ticket.priority = ticket.priority, priority
        self._log(
            ticket, "priority", now, Status.WAITING, Status.WAITING, f"{previous} -> {priority}"
        )
        return ticket

    def transfer(self, ticket_id: int, target_line: str, *, now: datetime) -> Ticket:
        current = self.tickets[ticket_id]
        target = self.lines[target_line]
        if current.line == target_line:
            raise QueueError("The patient is already in that service line.")
        moved = self._move(
            ticket_id, Status.TRANSFERRED, now=now, action="transfer", detail=f"To {target.name}"
        )
        return self.check_in(
            line=target_line,
            patient_name=moved.patient_name,
            phone=moved.phone,
            priority=moved.priority,
            is_return=moved.is_return,
            now=now,
            arrived_at=moved.arrived_at,
            queue_since=now,
            transferred_from=moved.pk,
            send_sms=False,
            detail=f"Transferred from {moved.code()}",
        )

    def toggle_room(self, room_name: str) -> Room:
        """Same rule as the clinician view: a room with a patient cannot be closed."""
        room = self.rooms[room_name]
        if room.is_open and self.active_in_room(room.name):
            raise QueueError("Finish with the current patient before closing the room.")
        room.is_open = not room.is_open
        return room

    # --- appointments --------------------------------------------------------------------------

    @staticmethod
    def slot_start(slot: Slot, day: date) -> datetime:
        return datetime.combine(day, slot.start_time, tzinfo=EAT)

    def slot_end(self, slot: Slot, day: date) -> datetime:
        return self.slot_start(slot, day) + timedelta(minutes=slot.duration)

    def availability(self, line: str, day: date) -> list[tuple[Slot, int]]:
        out = []
        for slot in sorted(self.slots.values(), key=lambda s: s.start_time):
            if slot.line != line or slot.weekday != day.weekday():
                continue
            taken = sum(
                1
                for b in self.bookings.values()
                if b.slot == slot.pk and b.date == day and b.state != "cancelled"
            )
            out.append((slot, max(slot.capacity - taken, 0)))
        return out

    def book(self, slot_id: int, day: date, *, patient_name: str, now: datetime, phone: str = ""):
        slot = self.slots[slot_id]
        if not patient_name.strip():
            raise BookingError("A patient name is required.")
        if day.weekday() != slot.weekday:
            raise BookingError("That slot does not run on the chosen date.")
        if self.slot_end(slot, day) <= now:
            raise BookingError("That slot has already passed.")
        phone = normalise_phone(phone)
        taken = {
            b.slot_index
            for b in self.bookings.values()
            if b.slot == slot.pk and b.date == day and b.state != "cancelled"
        }
        free = [i for i in range(slot.capacity) if i not in taken]
        if not free:
            raise SlotFull("That slot is full. Please choose another time.")
        booking = Booking(self._next("booking"), slot.pk, day, free[0], patient_name.strip(), phone)
        self.bookings[booking.pk] = booking
        return booking

    def cancel_booking(self, booking_id: int) -> Booking:
        booking = self.bookings[booking_id]
        if booking.state != "booked":
            raise BookingError("Only a booked appointment can be cancelled.")
        booking.state = "cancelled"
        return booking

    def mark_arrived(
        self, booking_id: int, *, now: datetime, priority: str = Priority.ROUTINE.value
    ) -> Ticket:
        current = self.bookings[booking_id]
        if current.state != "booked":
            raise BookingError("This appointment is not waiting to be checked in.")
        if current.date != local_date(now):
            raise BookingError("This appointment is not for today.")
        slot = self.slots[current.slot]
        start = self.slot_start(slot, current.date)
        late = now > start + timedelta(minutes=self.rules.late_grace_minutes)
        ticket = self.check_in(
            line=slot.line,
            patient_name=current.patient_name,
            phone=current.phone,
            priority=priority,
            is_late=late,
            now=now,
            queue_since=now if late else start,
            detail=f"Booked {start:%H:%M}" + (", arrived late" if late else ""),
        )
        current.state = "arrived"
        current.ticket = ticket.pk
        return ticket

    def sweep_no_shows(self, now: datetime) -> int:
        day = local_date(now)
        count = 0
        for b in self.bookings.values():
            if b.date <= day and b.state == "booked":
                slot = self.slots[b.slot]
                if now >= self.slot_start(slot, b.date) + timedelta(
                    minutes=self.rules.appointment_no_show_minutes
                ):
                    b.state = "no_show"
                    count += 1
        return count

    def refresh(self, now: datetime) -> None:
        """What the real reception and clinician screens do each time they are drawn."""
        self.expire_skipped(now)
        self.sweep_no_shows(now)

    # --- persistence ---------------------------------------------------------------------------

    def to_dict(self) -> dict:
        def enc(obj):
            data = {}
            for f in fields(obj):
                v = getattr(obj, f.name)
                if isinstance(v, (datetime, date, time)):
                    v = v.isoformat()
                data[f.name] = v
            return data

        return {
            "lines": [enc(x) for x in self.lines.values()],
            "rooms": [enc(x) for x in self.rooms.values()],
            "tickets": [enc(x) for x in self.tickets.values()],
            "events": [enc(x) for x in self.events],
            "slots": [enc(x) for x in self.slots.values()],
            "bookings": [enc(x) for x in self.bookings.values()],
            "outbox": [enc(x) for x in self.outbox],
            "ids": dict(self._ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> Clinic:
        def dec(klass, row):
            kwargs = {}
            for f in fields(klass):
                v = row.get(f.name)
                if v is not None and f.name in _DT_FIELDS:
                    v = datetime.fromisoformat(v)
                elif v is not None and f.name in ("visit_date", "date"):
                    v = date.fromisoformat(v)
                elif v is not None and f.name == "start_time":
                    v = time.fromisoformat(v)
                if f.name in row:
                    kwargs[f.name] = v
            return klass(**kwargs)

        clinic = cls()
        clinic.lines = {r["prefix"]: dec(Line, r) for r in data["lines"]}
        clinic.rooms = {r["name"]: dec(Room, r) for r in data["rooms"]}
        clinic.tickets = {r["pk"]: dec(Ticket, r) for r in data["tickets"]}
        clinic.events = [dec(Event, r) for r in data["events"]]
        clinic.slots = {r["pk"]: dec(Slot, r) for r in data["slots"]}
        clinic.bookings = {r["pk"]: dec(Booking, r) for r in data["bookings"]}
        clinic.outbox = [dec(Message, r) for r in data["outbox"]]
        clinic._ids = {k: int(v) for k, v in data["ids"].items()}
        return clinic
