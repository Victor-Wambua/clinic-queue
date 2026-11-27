"""The one function the page calls: `handle(request_json) -> response_json`.

The page keeps no queue logic of its own. Every click is sent here, runs through the engine and the
repository's real rules, and comes back as a full snapshot to draw.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from clinic.domain import InvalidTransition, Priority, Status
from clinic.services import estimator

from . import seed
from .engine import (
    EAT,
    BookingError,
    Clinic,
    QueueError,
    local_date,
)

PHONE_RE = re.compile(r"^(\+?254|0)[17]\d{8}$")
PHONE_MESSAGE = "Enter a Kenyan mobile number such as 0700 000 001 or +254700000001."
PRIORITIES = [(p.value, p.label) for p in Priority]

_state: dict = {"clinic": None, "now": seed.START_NOW, "walkins": 0}


def _clinic() -> Clinic:
    if _state["clinic"] is None:
        _reset()
    return _state["clinic"]


def _reset() -> None:
    _state["clinic"] = seed.seeded_clinic()
    _state["now"] = seed.START_NOW
    _state["walkins"] = 0


def wait_label(minutes: float | None) -> str:
    """Same wording as `clinic/views/helpers.py`: honest about precision, explicit when unknown."""
    if minutes is None:
        return "No room open"
    rounded = estimator.round_for_display(minutes)
    if rounded is None or rounded < 5:
        return "Under 5 min"
    if rounded >= 120:
        hours, rest = divmod(rounded, 60)
        return f"About {hours} h" + (f" {rest} min" if rest else "")
    return f"About {rounded} min"


def _minutes(delta: timedelta) -> int:
    return int(delta.total_seconds() // 60)


def _person(t, now, clinic: Clinic) -> dict:
    return {
        "pk": t.pk,
        "code": t.code(),
        "name": t.patient_name,
        "priority": t.priority,
        "is_return": t.is_return,
        "is_late": t.is_late,
        "waited": _minutes(t.waited(now)),
        "status": str(t.status),
        "room": t.room,
        "recalls": t.recall_count,
        "has_phone": bool(t.phone),
    }


def snapshot(message: str = "") -> dict:
    clinic = _clinic()
    now = _state["now"]
    clinic.refresh(now)
    day = local_date(now)
    lines, board_lines = [], []
    for line in clinic.active_lines():
        queue = clinic.waiting_tickets(line.prefix, now)
        typical = clinic.service_time_for(line.prefix, now)
        rows = []
        for position, t in enumerate(queue, start=1):
            row = _person(t, now, clinic)
            row.update(
                position=position,
                bumped=clinic.is_effectively_bumped(t, now),
                estimate=wait_label(clinic.estimate_for_ticket(t, now)),
            )
            rows.append(row)
        skipped = [
            {
                **_person(t, now, clinic),
                "grace_min": _minutes(clinic.grace_left(t, now)) + 1,
            }
            for t in clinic.skipped_tickets(line.prefix, now)
        ]
        estimate = clinic.estimate_for_line(line.prefix, now)
        lines.append(
            {
                "prefix": line.prefix,
                "name": line.name,
                "rows": rows,
                "skipped": skipped,
                "estimate": wait_label(estimate),
                "typical": {
                    "minutes": round(typical.minutes),
                    "samples": typical.samples,
                    "source": typical.source,
                    "default": line.default_minutes,
                },
            }
        )
        board_lines.append(
            {
                "name": line.name,
                "waiting": len(queue),
                "next_up": [t.code() for t in queue[:4]],
                "estimate": wait_label(estimate),
            }
        )

    rooms, serving = [], []
    for room in sorted(clinic.rooms.values(), key=lambda r: r.name):
        current = clinic.active_in_room(room.name)
        done_today = sum(
            1
            for t in clinic.tickets.values()
            if t.room == room.name and t.visit_date == day and t.status == Status.COMPLETED
        )
        rooms.append(
            {
                "name": room.name,
                "line": room.line,
                "line_name": clinic.lines[room.line].name,
                "is_open": room.is_open,
                "current": _person(current, now, clinic) if current else None,
                "done_today": done_today,
            }
        )
        serving.append(
            {
                "room": room.name,
                "is_open": room.is_open,
                "code": current.code() if current else None,
                "calling": bool(current and current.status == Status.CALLED),
            }
        )

    slots = {}
    for line in clinic.active_lines():
        slots[line.prefix] = [
            {
                "id": slot.pk,
                "time": f"{slot.start_time:%H:%M}",
                "free": free,
                "capacity": slot.capacity,
            }
            for slot, free in clinic.availability(line.prefix, day)
            if clinic.slot_end(slot, day) > now
        ]
    expected = []
    for b in sorted(
        clinic.bookings.values(), key=lambda b: (clinic.slots[b.slot].start_time, b.pk)
    ):
        if b.date != day or b.state != "booked":
            continue
        slot = clinic.slots[b.slot]
        start = clinic.slot_start(slot, day)
        expected.append(
            {
                "id": b.pk,
                "name": b.patient_name,
                "line": slot.line,
                "line_name": clinic.lines[slot.line].name,
                "time": f"{slot.start_time:%H:%M}",
                "late": now > start + timedelta(minutes=clinic.rules.late_grace_minutes),
                "minutes_to": _minutes(start - now),
            }
        )
    no_shows = sum(1 for b in clinic.bookings.values() if b.state == "no_show")

    codes = {t.pk: t.code() for t in clinic.tickets.values()}
    audit = [
        {
            "code": codes[e.ticket],
            "action": e.action,
            "from": e.from_status,
            "to": e.to_status,
            "detail": e.detail,
            "at": f"{e.at.astimezone(EAT):%H:%M}",
        }
        for e in clinic.events[-14:]
    ][::-1]
    outbox = [
        {
            "kind": m.kind,
            "to": m.to_masked,
            "message": m.message,
            "at": f"{m.at.astimezone(EAT):%H:%M}",
        }
        for m in clinic.outbox[-8:]
    ][::-1]

    return {
        "message": message,
        "clinic_name": "Demo Dispensary",
        "now": now.astimezone(EAT).isoformat(),
        "clock": f"{now.astimezone(EAT):%a %H:%M}",
        "clock_minutes_left": _minutes(seed.CLOSE_AT - now),
        "priorities": PRIORITIES,
        "starvation_minutes": clinic.rules.starvation_minutes,
        "grace_minutes": clinic.rules.skip_grace_minutes,
        "lines": lines,
        "rooms": rooms,
        "board": {
            "serving": serving,
            "lines": board_lines,
            "updated": f"{now.astimezone(EAT):%H:%M}",
        },
        "slots": slots,
        "expected": expected,
        "no_shows": no_shows,
        "audit": audit,
        "audit_total": len(clinic.events),
        "outbox": outbox,
        "outbox_total": len(clinic.outbox),
    }


# --- actions -----------------------------------------------------------------------------------


def _check_in_form(data: dict) -> tuple[dict, dict]:
    errors = {}
    name = (data.get("name") or "").strip()
    if not name:
        errors["name"] = "Enter the patient's name."
    elif len(name) > 120:
        errors["name"] = "Use 120 characters or fewer."
    phone = (data.get("phone") or "").replace(" ", "").replace("-", "")
    if phone and not PHONE_RE.match(phone):
        errors["phone"] = PHONE_MESSAGE
    if data.get("line") not in _clinic().lines:
        errors["line"] = "Choose a service."
    if data.get("priority") not in {p for p, _ in PRIORITIES}:
        errors["priority"] = "Choose a priority."
    return {"name": name, "phone": phone}, errors


def _do(name: str, data: dict) -> str:
    clinic, now = _clinic(), _state["now"]
    pk = int(data["ticket"]) if "ticket" in data else None
    if name == "check_in":
        t = clinic.check_in(
            line=data["line"],
            patient_name=data["name"],
            phone=data.get("phone", ""),
            priority=data["priority"],
            is_return=bool(data.get("is_return")),
            now=now,
        )
        position = clinic.queue_position(t, now)
        return f"Ticket {t.code()} issued. Position {position} in {clinic.lines[t.line].name}."
    if name == "set_priority":
        t = clinic.change_priority(pk, data["priority"], now=now)
        return f"{t.code()} is now {t.priority}."
    if name == "cancel":
        t = clinic.cancel(pk, now=now)
        return f"{t.code()} cancelled."
    if name == "call_next":
        t = clinic.call_next(data["room"], now=now)
        if t is None:
            return "Nobody is waiting for this service."
        bumped = clinic.events[-1].detail if clinic.events[-1].action == "call" else ""
        return f"{t.code()} called to {t.room}." + (f" {bumped}." if bumped else "")
    if name == "start":
        t = clinic.start(pk, now=now)
        return f"{t.code()} is in consultation."
    if name == "complete":
        t = clinic.complete(pk, now=now)
        return f"{t.code()} completed."
    if name == "recall":
        t = clinic.recall(pk, now=now)
        return f"{t.code()} recalled."
    if name == "skip":
        t = clinic.skip(pk, now=now)
        return f"{t.code()} skipped. They can rejoin within the grace period."
    if name == "rejoin":
        t = clinic.rejoin(pk, now=now)
        return f"{t.code()} is back in the queue."
    if name == "transfer":
        target = data["line"]
        if target not in clinic.lines:
            raise QueueError("Choose a service to transfer to.")
        t = clinic.transfer(pk, target, now=now)
        return f"Transferred. New ticket {t.code()} in {clinic.lines[target].name}."
    if name == "toggle_room":
        room = clinic.toggle_room(data["room"])
        return f"{room.name} is now {'open' if room.is_open else 'closed'}."
    if name == "book":
        slot = clinic.slots[int(data["slot"])]
        b = clinic.book(
            slot.pk,
            local_date(now),
            patient_name=data["name"],
            phone=data.get("phone", ""),
            now=now,
        )
        return f"Booked {b.patient_name} for {slot.start_time:%H:%M}."
    if name == "arrive":
        t = clinic.mark_arrived(
            int(data["booking"]), now=now, priority=data.get("priority", "routine")
        )
        late = " Arrived late, so they joined like a walk-in." if t.is_late else ""
        return f"Ticket {t.code()} issued from the booking.{late}"
    if name == "cancel_booking":
        clinic.cancel_booking(int(data["booking"]))
        return "Booking cancelled."
    raise ValueError(f"Unknown action {name!r}")


def handle(request_json: str) -> str:
    req = json.loads(request_json)
    name = req.get("action", "snapshot")
    data = req.get("data") or {}
    try:
        if name == "init":
            saved = req.get("saved")
            try:
                if saved:
                    _state["clinic"] = Clinic.from_dict(saved["clinic"])
                    _state["now"] = datetime.fromisoformat(saved["now"])
                    _state["walkins"] = int(saved.get("walkins", 0))
                else:
                    _reset()
            except Exception:  # an old or damaged saved state: start again from the seed
                _reset()
            return _reply(True, "")
        if name == "reset":
            _reset()
            return _reply(True, "Demo reset to the starting morning.")
        if name == "advance":
            minutes = max(0, min(int(data.get("minutes", 1)), 600))
            target = min(_state["now"] + timedelta(minutes=minutes), seed.CLOSE_AT)
            _state["now"] = target
            return _reply(True, f"Clinic time is now {target.astimezone(EAT):%H:%M}.")
        if name == "check_in":
            clean, errors = _check_in_form(data)
            if errors:
                return _reply(False, "Check the highlighted fields.", errors=errors)
            data = {**data, **clean}
        if name == "book":
            clean, errors = _check_in_form(
                {**data, "line": next(iter(_clinic().lines)), "priority": "routine"}
            )
            errors.pop("line", None)
            errors.pop("priority", None)
            if not data.get("slot"):
                errors["slot"] = "Choose a time."
            if errors:
                return _reply(False, "Check the highlighted fields.", errors=errors)
            data = {**data, **clean}
        if name == "walkins":
            for _ in range(5):
                n = _state["walkins"]
                names = seed.WALKIN_NAMES
                line = ("G", "G", "G", "P", "M")[n % 5]
                priority = "urgent" if n % 7 == 3 else "routine"
                _clinic().check_in(
                    line=line,
                    patient_name=names[n % len(names)],
                    priority=priority,
                    now=_state["now"],
                )
                _state["walkins"] = n + 1
            return _reply(True, "Five invented walk-ins checked in.")
        message = _do(name, data)
        return _reply(True, message)
    except (QueueError, BookingError, InvalidTransition) as exc:
        return _reply(False, str(exc))


def _reply(ok: bool, message: str, errors: dict | None = None) -> str:
    out = {"ok": ok, "message": message, "errors": errors or {}, "state": snapshot(message)}
    out["save"] = {
        "clinic": _clinic().to_dict(),
        "now": _state["now"].isoformat(),
        "walkins": _state["walkins"],
    }
    return json.dumps(out)
