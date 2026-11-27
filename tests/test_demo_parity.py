"""Record and check the behaviour shared with the browser demo.

`demo/tests/scenarios.json` lists scenarios (steps plus the result after each step). This test runs
every step through the real Django services and compares the result with the recorded one. The
browser demo's engine runs the same file in `demo/tests/test_engine_parity.py`, so the two cannot
drift apart without a test failing.

To re-record after a deliberate change to the queue rules:

    UPDATE_DEMO_SCENARIOS=1 uv run pytest tests/test_demo_parity.py
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time
from pathlib import Path

import pytest
from django.utils import timezone

from clinic.conf import get_rules
from clinic.domain import ACTIVE_IN_ROOM, Priority, QueueRules
from clinic.models import (
    Appointment,
    AppointmentSlot,
    Notification,
    Room,
    ServiceLine,
    Ticket,
    TicketEvent,
)
from clinic.services import appointments, tickets

SCENARIO_FILE = Path(__file__).resolve().parents[1] / "demo" / "tests" / "scenarios.json"
SCENARIOS = json.loads(SCENARIO_FILE.read_text())["scenarios"]
DAY = date(2026, 3, 2)
LINES = [("G", "General", 9, 0), ("M", "Maternal", 12, 1), ("P", "Paediatric", 9, 2)]
ROOMS = [("Room 1", "G"), ("Room 2", "G"), ("Room 3", "M"), ("Room 4", "P")]
SLOT_CAPACITY = {"G": 2, "M": 1, "P": 1}


def at(hms: str) -> datetime:
    parts = [int(p) for p in hms.split(":")] + [0]
    return timezone.make_aware(datetime.combine(DAY, time(parts[0], parts[1], parts[2])))


def r6(x):
    return None if x is None else round(x, 6)


@pytest.fixture
def lines(db):
    made = {}
    for prefix, name, minutes, order in LINES:
        made[prefix] = ServiceLine.objects.create(
            name=name, prefix=prefix, default_service_minutes=minutes, sort_order=order
        )
    for name, prefix in ROOMS:
        Room.objects.create(name=name, service_line=made[prefix])
    for prefix, line in made.items():
        minute = 8 * 60 + 30
        while minute <= 15 * 60 + 30:
            AppointmentSlot.objects.create(
                service_line=line,
                weekday=DAY.weekday(),
                start_time=time(minute // 60, minute % 60),
                duration_minutes=30,
                capacity=SLOT_CAPACITY[prefix],
            )
            minute += 30
    return made


def ticket_by_code(code):
    return next(t for t in Ticket.objects.select_related("service_line") if t.code == code)


def find_booking(name):
    rows = list(Appointment.objects.filter(patient_name=name).order_by("id"))
    live = [b for b in rows if b.state == Appointment.State.BOOKED]
    return (live or rows)[0]


def observe(lines, now, result, error):
    rules = get_rules()
    waiting, estimate, typical, ticket_estimate, bumped = {}, {}, {}, {}, []
    for prefix, line in lines.items():
        queue = tickets.waiting_tickets(line, now, rules)
        waiting[prefix] = [t.code for t in queue]
        estimate[prefix] = r6(tickets.estimate_for_line(line, now, rules))
        st = tickets.service_time_for(line, now, rules)
        typical[prefix] = [r6(st.minutes), st.samples, st.source]
        for t in queue:
            ticket_estimate[t.code] = r6(tickets.estimate_for_ticket(t, now, rules))
            if tickets.is_effectively_bumped(t, now, rules):
                bumped.append(t.code)
    rooms = {}
    for room in Room.objects.order_by("name"):
        cur = Ticket.objects.filter(room=room, status__in=ACTIVE_IN_ROOM).first()
        rooms[room.name] = [cur.code if cur else None, room.is_open]
    free = {
        f"{a.slot.start_time:%H:%M}": a.free for a in appointments.availability(lines["G"], DAY)
    }
    return {
        "result": result,
        "error": error,
        "waiting": waiting,
        "estimate": estimate,
        "typical": typical,
        "ticket_estimate": dict(sorted(ticket_estimate.items())),
        "bumped": sorted(bumped),
        "status": {
            t.code: str(t.status)
            for t in Ticket.objects.select_related("service_line").order_by("pk")
        },
        "rooms": rooms,
        "messages": [
            [n.kind, n.to_masked, n.message]
            for n in Notification.objects.order_by("created_at", "id")
        ],
        "bookings": [[b.patient_name, b.state] for b in Appointment.objects.order_by("id")],
        "free_general": free,
    }


def toggle_room(name):
    """The same rule the clinician view applies (clinic/views/clinician.py)."""
    room = Room.objects.get(name=name)
    if room.is_open and Ticket.objects.filter(room=room, status__in=ACTIVE_IN_ROOM).exists():
        raise tickets.QueueError("Finish with the current patient before closing the room.")
    room.is_open = not room.is_open
    room.save(update_fields=["is_open"])


def step_once(lines, step, now):
    """Run one step. Returns the ticket code it produced, if any."""
    kind = step["op"]
    if kind == "check_in":
        return tickets.check_in(
            service_line=lines[step["line"]],
            patient_name=step["name"],
            phone=step["phone"],
            priority=step["priority"],
            is_return=step["return"],
            now=now,
        ).code
    if kind == "call_next":
        t = tickets.call_next(Room.objects.get(name=step["room"]), actor=None, now=now)
        return t.code if t else None
    if kind in ("start", "complete", "skip", "rejoin", "recall", "cancel"):
        getattr(tickets, kind)(ticket_by_code(step["ticket"]), actor=None, now=now)
    elif kind == "set_priority":
        tickets.change_priority(
            ticket_by_code(step["ticket"]), step["priority"], actor=None, now=now
        )
    elif kind == "transfer":
        return tickets.transfer(
            ticket_by_code(step["ticket"]), lines[step["line"]], actor=None, now=now
        ).code
    elif kind == "toggle_room":
        toggle_room(step["room"])
    elif kind == "book":
        slot = AppointmentSlot.objects.get(
            service_line=lines[step["line"]],
            weekday=DAY.weekday(),
            start_time=time(*[int(p) for p in step["slot"].split(":")]),
        )
        appointments.book(
            slot, DAY, patient_name=step["name"], phone=step.get("phone", ""), now=now
        )
    elif kind == "cancel_booking":
        appointments.cancel_booking(find_booking(step["appt"]))
    elif kind == "arrive":
        return appointments.mark_arrived(
            find_booking(step["appt"]),
            actor=None,
            priority=step.get("priority", Priority.ROUTINE.value),
            now=now,
        ).code
    elif kind == "refresh":
        tickets.expire_skipped(now)
        appointments.sweep_no_shows(now)
    elif kind != "observe":  # pragma: no cover
        raise ValueError(kind)
    return None


def run(lines, scenario):
    out = []
    for step in scenario["steps"]:
        now = at(step["t"])
        result, error = None, None
        try:
            result = step_once(lines, step, now)
        except Exception as exc:  # the error class name is part of the recorded behaviour
            error = type(exc).__name__
        out.append(observe(lines, now, result, error))
    events = [
        [e.ticket.code, e.action, e.from_status, e.to_status, e.detail]
        for e in TicketEvent.objects.select_related("ticket__service_line").order_by("at", "id")
    ]
    return {"steps": out, "events": events}


def test_demo_uses_the_projects_default_rules():
    """The browser engine builds `QueueRules()` with no arguments; settings must agree."""
    assert get_rules() == QueueRules()


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["name"] for s in SCENARIOS])
def test_scenario_matches_recorded_result(lines, scenario):
    got = run(lines, scenario)
    if os.environ.get("UPDATE_DEMO_SCENARIOS") == "1":
        data = json.loads(SCENARIO_FILE.read_text())
        for s in data["scenarios"]:
            if s["name"] == scenario["name"]:
                s["expect"] = got
        SCENARIO_FILE.write_text(json.dumps(data, indent=1) + "\n")
        return
    want = scenario["expect"]
    assert len(got["steps"]) == len(want["steps"])
    for i, (g, w) in enumerate(zip(got["steps"], want["steps"], strict=True)):
        assert g == w, f"step {i}: {scenario['steps'][i]}"
    assert got["events"] == want["events"], "audit trail"
