"""Run the shared scenarios on the in-browser engine and compare with the recorded results.

`scenarios.json` holds each step and the result recorded from the real Django services
(`tests/test_demo_parity.py`). This test needs only the standard library: it uses the repository's
own `clinic/domain.py` and `clinic/services/estimator.py`, with the small Django shim.

    python3 demo/tests/test_engine_parity.py
"""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "demo" / "py" / "shim"), str(ROOT / "demo" / "py"), str(ROOT)]

from clinicdemo import seed  # noqa: E402
from clinicdemo.engine import EAT  # noqa: E402

from clinic.domain import Priority  # noqa: E402

SCENARIOS = json.loads((ROOT / "demo" / "tests" / "scenarios.json").read_text())["scenarios"]
DAY = date(2026, 3, 2)


def at(hms: str) -> datetime:
    parts = [int(p) for p in hms.split(":")] + [0]
    return datetime.combine(DAY, time(parts[0], parts[1], parts[2]), tzinfo=EAT)


def r6(x):
    return None if x is None else round(x, 6)


def find_booking(clinic, name):
    rows = [b for b in clinic.bookings.values() if b.patient_name == name]
    live = [b for b in rows if b.state == "booked"]
    return (live or rows)[0]


def observe(clinic, now, result, error):
    waiting, estimate, typical, ticket_estimate, bumped = {}, {}, {}, {}, []
    for prefix in clinic.lines:
        queue = clinic.waiting_tickets(prefix, now)
        waiting[prefix] = [t.code() for t in queue]
        estimate[prefix] = r6(clinic.estimate_for_line(prefix, now))
        st = clinic.service_time_for(prefix, now)
        typical[prefix] = [r6(st.minutes), st.samples, st.source]
        for t in queue:
            ticket_estimate[t.code()] = r6(clinic.estimate_for_ticket(t, now))
            if clinic.is_effectively_bumped(t, now):
                bumped.append(t.code())
    rooms = {}
    for name, room in sorted(clinic.rooms.items()):
        cur = clinic.active_in_room(name)
        rooms[name] = [cur.code() if cur else None, room.is_open]
    free = {f"{s.start_time:%H:%M}": f for s, f in clinic.availability("G", DAY)}
    return {
        "result": result,
        "error": error,
        "waiting": waiting,
        "estimate": estimate,
        "typical": typical,
        "ticket_estimate": dict(sorted(ticket_estimate.items())),
        "bumped": sorted(bumped),
        "status": {
            t.code(): str(t.status) for t in sorted(clinic.tickets.values(), key=lambda t: t.pk)
        },
        "rooms": rooms,
        "messages": [[m.kind, m.to_masked, m.message] for m in clinic.outbox],
        "bookings": [[b.patient_name, b.state] for b in clinic.bookings.values()],
        "free_general": free,
    }


def run(scenario):
    clinic = seed.new_clinic()
    out = []
    for step in scenario["steps"]:
        now = at(step["t"])
        result, error = None, None
        try:
            kind = step["op"]
            if kind == "check_in":
                t = clinic.check_in(
                    line=step["line"],
                    patient_name=step["name"],
                    phone=step["phone"],
                    priority=step["priority"],
                    is_return=step["return"],
                    now=now,
                )
                result = t.code()
            elif kind == "call_next":
                t = clinic.call_next(step["room"], now=now)
                result = t.code() if t else None
            elif kind in ("start", "complete", "skip", "rejoin", "recall", "cancel"):
                t = clinic.ticket_by_code(step["ticket"])
                getattr(clinic, kind)(t.pk, now=now)
            elif kind == "set_priority":
                clinic.change_priority(
                    clinic.ticket_by_code(step["ticket"]).pk, step["priority"], now=now
                )
            elif kind == "transfer":
                t = clinic.transfer(clinic.ticket_by_code(step["ticket"]).pk, step["line"], now=now)
                result = t.code()
            elif kind == "toggle_room":
                clinic.toggle_room(step["room"])
            elif kind == "book":
                slot = next(
                    s
                    for s, _ in clinic.availability(step["line"], DAY)
                    if f"{s.start_time:%H:%M}" == step["slot"]
                )
                clinic.book(
                    slot.pk, DAY, patient_name=step["name"], phone=step.get("phone", ""), now=now
                )
            elif kind == "cancel_booking":
                clinic.cancel_booking(find_booking(clinic, step["appt"]).pk)
            elif kind == "arrive":
                b = find_booking(clinic, step["appt"])
                t = clinic.mark_arrived(
                    b.pk, now=now, priority=step.get("priority", Priority.ROUTINE.value)
                )
                result = t.code()
            elif kind == "refresh":
                clinic.refresh(now)
            elif kind == "observe":
                pass
            else:  # pragma: no cover
                raise ValueError(kind)
        except Exception as exc:  # the error class name is part of the recorded behaviour
            error = type(exc).__name__
        out.append(observe(clinic, now, result, error))
    codes = {t.pk: t.code() for t in clinic.tickets.values()}
    events = [
        [codes[e.ticket], e.action, e.from_status, e.to_status, e.detail] for e in clinic.events
    ]
    return {"steps": out, "events": events}


class EngineParity(unittest.TestCase):
    def test_every_scenario_matches_the_recorded_django_result(self):
        self.assertGreaterEqual(len(SCENARIOS), 7)
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario["name"]):
                got = run(scenario)
                want = scenario["expect"]
                for i, (g, w) in enumerate(zip(got["steps"], want["steps"], strict=True)):
                    self.assertEqual(g, w, f"step {i}: {scenario['steps'][i]}")
                self.assertEqual(got["events"], want["events"], "audit trail")


class SeedState(unittest.TestCase):
    def test_seed_is_deterministic_and_interesting(self):
        a, b = seed.seeded_clinic(), seed.seeded_clinic()
        now = seed.START_NOW
        self.assertEqual(
            [t.code() for t in a.waiting_tickets("G", now)],
            [t.code() for t in b.waiting_tickets("G", now)],
        )
        first = a.waiting_tickets("G", now)[0]
        self.assertTrue(a.is_effectively_bumped(first, now), "someone has waited past the bump")
        self.assertGreaterEqual(a.service_time_for("G", now).samples, 5)

    def test_names_never_reach_messages(self):
        clinic = seed.seeded_clinic()
        names = {t.patient_name for t in clinic.tickets.values()}
        for m in clinic.outbox:
            for name in names:
                self.assertNotIn(name.split()[0] + " ", m.message)


if __name__ == "__main__":
    unittest.main()
