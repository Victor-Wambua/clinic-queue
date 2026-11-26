"""Service-level checks that the state machine is actually enforced and audited."""

import pytest

from clinic.domain import InvalidTransition, Status
from clinic.models import TicketEvent
from clinic.services import tickets


def events(ticket):
    return list(
        TicketEvent.objects.filter(ticket=ticket).values_list("action", "from_status", "to_status")
    )


def test_happy_path_records_every_step(check_in, room1, clinician, now):
    t = check_in("Amina")
    t = tickets.call_next(room1, actor=clinician, now=now)
    t = tickets.start(t, actor=clinician, now=now)
    t = tickets.complete(t, actor=clinician, now=now)
    assert t.status == Status.COMPLETED
    assert events(t) == [
        ("check_in", "", "waiting"),
        ("call", "waiting", "called"),
        ("start", "called", "in_service"),
        ("complete", "in_service", "completed"),
    ]


@pytest.mark.parametrize(
    ("action", "kwargs"),
    [
        (tickets.start, {}),
        (tickets.complete, {}),
        (tickets.skip, {}),
        (tickets.rejoin, {}),
    ],
)
def test_actions_on_a_waiting_ticket_are_rejected(check_in, clinician, now, action, kwargs):
    t = check_in("Brian")
    with pytest.raises(InvalidTransition):
        action(t, actor=clinician, now=now, **kwargs)
    t.refresh_from_db()
    assert t.status == Status.WAITING
    assert events(t) == [("check_in", "", "waiting")]  # a refused move leaves no trace


def test_cannot_complete_a_ticket_that_was_only_called(check_in, room1, clinician, now):
    check_in("Cynthia")
    t = tickets.call_next(room1, actor=clinician, now=now)
    with pytest.raises(InvalidTransition):
        tickets.complete(t, actor=clinician, now=now)


def test_terminal_tickets_cannot_be_reopened(check_in, room1, clinician, now):
    check_in("Daniel")
    t = tickets.call_next(room1, actor=clinician, now=now)
    t = tickets.start(t, actor=clinician, now=now)
    t = tickets.complete(t, actor=clinician, now=now)
    for action in (tickets.start, tickets.skip, tickets.cancel, tickets.rejoin, tickets.complete):
        with pytest.raises(InvalidTransition):
            action(t, actor=clinician, now=now)
    with pytest.raises(InvalidTransition):
        tickets.recall(t, actor=clinician, now=now)


def test_in_service_patients_cannot_be_skipped(check_in, room1, clinician, now):
    check_in("Esther")
    t = tickets.call_next(room1, actor=clinician, now=now)
    t = tickets.start(t, actor=clinician, now=now)
    with pytest.raises(InvalidTransition):
        tickets.skip(t, actor=clinician, now=now)


def test_recall_only_works_while_called(check_in, clinician, now):
    t = check_in("Felix")
    with pytest.raises(InvalidTransition):
        tickets.recall(t, actor=clinician, now=now)


def test_audit_events_record_who_and_when(check_in, room1, clinician, reception, now):
    check_in("Grace")
    called = tickets.call_next(room1, actor=clinician, now=now)
    rows = list(called.events.all())
    assert rows[0].actor == reception and rows[1].actor == clinician
    assert rows[1].at == now


def test_audit_events_are_append_only(check_in):
    t = check_in("Hassan")
    event = t.events.first()
    event.detail = "tampered"
    with pytest.raises(PermissionError):
        event.save()
    with pytest.raises(PermissionError):
        event.delete()
