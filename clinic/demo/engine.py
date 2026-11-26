"""A small discrete-event simulation of a clinic day, driven through the real service layer.

It is used by `seed_demo` (run a whole day instantly) and `simulate` (run it against a
time-compressed clock). Because every action goes through `clinic.services`, the audit trail,
estimates and statistics it produces are the same ones the live screens would have produced.
"""

from __future__ import annotations

import contextlib
import heapq
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.utils import timezone

from ..conf import get_rules
from ..domain import ACTIVE_IN_ROOM, InvalidTransition, QueueRules, Status
from ..models import Appointment, Room, ServiceLine, Ticket
from ..services import appointments, tickets
from . import data


@dataclass(frozen=True)
class Arrival:
    at: datetime
    prefix: str
    name: str
    phone: str
    priority: str
    is_return: bool
    appointment_id: int | None = None


def fake_name(rng: random.Random) -> str:
    return f"{rng.choice(data.FIRST_NAMES)} {rng.choice(data.LAST_NAMES)}"


def fake_phone(rng: random.Random) -> str:
    return f"+254700000{rng.randint(1, 999):03d}"


def _weighted(rng: random.Random, options: list[tuple[str, float]]) -> str:
    return rng.choices([o[0] for o in options], weights=[o[1] for o in options])[0]


def walkin_plan(
    rng: random.Random,
    start: datetime,
    end: datetime,
    *,
    rate_scale: float = 1.0,
    rates: dict[int, float] | None = None,
) -> list[Arrival]:
    """Random walk-in arrivals between `start` and `end`, following the hourly rate table."""
    rates = rates or data.HOURLY_RATES
    arrivals: list[Arrival] = []
    hour_start = start.replace(minute=0, second=0, microsecond=0)
    while hour_start < end:
        rate = rates.get(timezone.localtime(hour_start).hour, 4) * rate_scale
        count = max(0, round(rate * rng.uniform(0.85, 1.15)))
        for _ in range(count):
            at = hour_start + timedelta(seconds=rng.randint(0, 3599))
            if not (start <= at < end):
                continue
            arrivals.append(
                Arrival(
                    at=at,
                    prefix=_weighted(rng, data.LINE_MIX),
                    name=fake_name(rng),
                    phone=fake_phone(rng) if rng.random() < 0.55 else "",
                    priority=_weighted(rng, data.PRIORITY_MIX),
                    is_return=rng.random() < 0.18,
                )
            )
        hour_start += timedelta(hours=1)
    return sorted(arrivals, key=lambda a: a.at)


def appointment_plan(rng: random.Random, day_appointments, *, stop_at: datetime | None = None):
    """Turn booked appointments into arrivals: mostly on time, some late, a few never turn up."""
    arrivals = []
    for appt in day_appointments:
        start = appointments.slot_start(appt.slot, appt.date)
        roll = rng.random()
        if roll < 0.07:
            continue  # never arrives: the no-show sweep will catch it
        offset = rng.randint(25, 50) if roll < 0.15 else rng.randint(-12, 8)
        at = start + timedelta(minutes=offset)
        if stop_at and at >= stop_at:
            continue
        arrivals.append(
            Arrival(
                at=at,
                prefix=appt.slot.service_line.prefix,
                name=appt.patient_name,
                phone=appt.phone,
                priority="routine",
                is_return=False,
                appointment_id=appt.pk,
            )
        )
    return arrivals


class DaySimulator:
    def __init__(
        self,
        *,
        rng: random.Random,
        arrivals: list[Arrival],
        reception,
        clinician,
        rules: QueueRules | None = None,
        no_show_rate: float = 0.07,
        transfer_rate: float = 0.04,
    ):
        self.rng, self.reception, self.clinician = rng, reception, clinician
        self.rules = rules or get_rules()
        self.no_show_rate, self.transfer_rate = no_show_rate, transfer_rate
        self.lines = {line.prefix: line for line in ServiceLine.objects.all()}
        self.rooms = list(Room.objects.select_related("service_line").order_by("name"))
        self._heap: list[tuple[datetime, int, str, object]] = []
        self._counter = 0
        self.busy: set[int] = set()
        for arrival in arrivals:
            self._push(arrival.at, "arrival", arrival)

    # -- scheduling ---------------------------------------------------------------------------

    def _push(self, at: datetime, kind: str, payload) -> None:
        self._counter += 1
        heapq.heappush(self._heap, (at, self._counter, kind, payload))

    def add_arrivals(self, arrivals: list[Arrival]) -> None:
        for arrival in arrivals:
            self._push(arrival.at, "arrival", arrival)

    @property
    def next_event_time(self) -> datetime | None:
        return self._heap[0][0] if self._heap else None

    def adopt_existing(self, now: datetime) -> None:
        """Pick up patients already in rooms (e.g. from seed data) so rooms are not double-booked."""
        day = timezone.localtime(now).date()
        for ticket in Ticket.objects.filter(
            visit_date=day, status__in=ACTIVE_IN_ROOM
        ).select_related("room", "service_line"):
            if ticket.room_id is None:
                continue
            self.busy.add(ticket.room_id)
            if ticket.status == Status.CALLED:
                self._push(now + timedelta(seconds=self.rng.randint(15, 60)), "start", ticket.pk)
            else:
                remaining = max(
                    self._duration(ticket) - (now - ticket.started_at), timedelta(seconds=30)
                )
                self._push(now + remaining, "finish", ticket.pk)

    def _duration(self, ticket: Ticket) -> timedelta:
        mean = data.MEAN_SERVICE_MINUTES.get(ticket.service_line.prefix, 10.0)
        if ticket.priority != "routine":
            mean *= 1.25
        if ticket.is_return:
            mean *= 0.8
        sigma = 0.45
        mu = math.log(mean) - sigma**2 / 2
        minutes = min(max(self.rng.lognormvariate(mu, sigma), 3.0), 45.0)
        return timedelta(minutes=minutes)

    # -- running ------------------------------------------------------------------------------

    def advance_to(self, until: datetime | None) -> None:
        """Process every event due at or before `until` (None = run until nothing is left)."""
        while self._heap and (until is None or self._heap[0][0] <= until):
            at, _, kind, payload = heapq.heappop(self._heap)
            getattr(self, f"_on_{kind}")(at, payload)
            self._dispatch(at)

    def _on_arrival(self, at: datetime, arrival: Arrival) -> None:
        if arrival.appointment_id:
            appt = Appointment.objects.select_related("slot__service_line").get(
                pk=arrival.appointment_id
            )
            if appt.state == Appointment.State.BOOKED:
                appointments.mark_arrived(appt, actor=self.reception, now=at, rules=self.rules)
            return
        tickets.check_in(
            service_line=self.lines[arrival.prefix],
            patient_name=arrival.name,
            phone=arrival.phone,
            priority=arrival.priority,
            is_return=arrival.is_return,
            actor=self.reception,
            now=at,
        )

    def _dispatch(self, at: datetime) -> None:
        for room in self.rooms:
            if room.pk in self.busy or not room.is_open:
                continue
            ticket = tickets.call_next(room, actor=self.clinician, now=at, rules=self.rules)
            if ticket is None:
                continue
            self.busy.add(room.pk)
            if self.rng.random() < self.no_show_rate:
                self._push(at + timedelta(seconds=self.rng.randint(90, 180)), "skip", ticket.pk)
            else:
                self._push(at + timedelta(seconds=self.rng.randint(20, 75)), "start", ticket.pk)

    def _on_start(self, at: datetime, ticket_id: int) -> None:
        ticket = tickets.start(Ticket.objects.get(pk=ticket_id), actor=self.clinician, now=at)
        self._push(at + self._duration(ticket), "finish", ticket.pk)

    def _on_finish(self, at: datetime, ticket_id: int) -> None:
        ticket = Ticket.objects.select_related("service_line", "room").get(pk=ticket_id)
        others = [ln for ln in self.lines.values() if ln.pk != ticket.service_line_id]
        self.busy.discard(ticket.room_id)
        if others and self.rng.random() < self.transfer_rate:
            tickets.transfer(ticket, self.rng.choice(others), actor=self.clinician, now=at)
        else:
            tickets.complete(ticket, actor=self.clinician, now=at)

    def _on_skip(self, at: datetime, ticket_id: int) -> None:
        ticket = Ticket.objects.get(pk=ticket_id)
        self.busy.discard(ticket.room_id)
        tickets.skip(ticket, actor=self.clinician, now=at)
        if self.rng.random() < 0.5:
            self._push(at + timedelta(minutes=self.rng.randint(2, 8)), "rejoin", ticket.pk)

    def _on_rejoin(self, at: datetime, ticket_id: int) -> None:
        # If the grace period ran out in the meantime the ticket is simply a no-show.
        with contextlib.suppress(tickets.QueueError, InvalidTransition):
            tickets.rejoin(
                Ticket.objects.get(pk=ticket_id), actor=self.reception, now=at, rules=self.rules
            )
