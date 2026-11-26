"""Priority ordering, anti-starvation, skip/rejoin, transfer and numbering."""

from datetime import timedelta

import pytest

from clinic.domain import QueueRules, Status
from clinic.models import Ticket
from clinic.services import tickets


def order(line, now, rules):
    return [t.patient_name for t in tickets.waiting_tickets(line, now, rules)]


def test_emergency_then_urgent_then_routine(general, check_in, now, rules):
    check_in("routine-first", minutes_ago=30)
    check_in("urgent", minutes_ago=10, priority="urgent")
    check_in("emergency", minutes_ago=1, priority="emergency")
    assert order(general, now, rules) == ["emergency", "urgent", "routine-first"]


def test_same_level_is_first_come_first_served(general, check_in, now, rules):
    check_in("second", minutes_ago=10)
    check_in("first", minutes_ago=20)
    check_in("third", minutes_ago=5)
    assert order(general, now, rules) == ["first", "second", "third"]


def test_routine_waiting_past_the_threshold_overtakes_newer_urgent(general, check_in, now, rules):
    """The anti-starvation rule: after N minutes a routine patient counts as urgent."""
    check_in("old-routine", minutes_ago=46)
    check_in("new-urgent", minutes_ago=2, priority="urgent")
    check_in("recent-routine", minutes_ago=10)
    assert order(general, now, rules) == ["old-routine", "new-urgent", "recent-routine"]


def test_just_under_the_threshold_does_not_overtake(general, check_in, now, rules):
    check_in("almost", minutes_ago=44)
    check_in("new-urgent", minutes_ago=2, priority="urgent")
    assert order(general, now, rules) == ["new-urgent", "almost"]


def test_bumped_routine_never_overtakes_an_emergency(general, check_in, now, rules):
    check_in("very-old-routine", minutes_ago=100)
    check_in("emergency", minutes_ago=1, priority="emergency")
    assert order(general, now, rules)[0] == "emergency"


def test_threshold_is_configurable(general, check_in, now):
    check_in("routine", minutes_ago=20)
    check_in("urgent", minutes_ago=5, priority="urgent")
    strict = QueueRules(starvation_minutes=15)
    relaxed = QueueRules(starvation_minutes=60)
    assert order(general, now, strict) == ["routine", "urgent"]
    assert order(general, now, relaxed) == ["urgent", "routine"]


def test_threshold_is_read_from_settings(general, check_in, now, settings):
    settings.QUEUE_STARVATION_MINUTES = 10
    check_in("routine", minutes_ago=12)
    check_in("urgent", minutes_ago=1, priority="urgent")
    assert [t.patient_name for t in tickets.waiting_tickets(general, now)] == ["routine", "urgent"]


def test_call_next_follows_the_ordering_and_records_why(
    general, room1, check_in, clinician, now, rules
):
    check_in("old-routine", minutes_ago=50)
    check_in("urgent", minutes_ago=3, priority="urgent")
    called = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    assert called.patient_name == "old-routine"
    assert "treated as urgent" in called.events.get(action="call").detail
    assert called.room == room1 and called.called_at == now


def test_call_next_on_an_empty_queue_returns_none(room1, clinician, now, rules):
    assert tickets.call_next(room1, actor=clinician, now=now, rules=rules) is None


def test_call_next_refuses_a_room_with_a_patient(room1, check_in, clinician, now, rules):
    check_in("a")
    check_in("b")
    tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    with pytest.raises(tickets.RoomBusy):
        tickets.call_next(room1, actor=clinician, now=now, rules=rules)


def test_call_next_refuses_a_closed_room(room1, check_in, clinician, now, rules):
    check_in("a")
    room1.is_open = False
    room1.save()
    with pytest.raises(tickets.RoomClosed):
        tickets.call_next(room1, actor=clinician, now=now, rules=rules)


def test_two_rooms_never_call_the_same_patient(room1, room2, check_in, clinician, now, rules):
    check_in("only")
    first = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    second = tickets.call_next(room2, actor=clinician, now=now, rules=rules)
    assert first.patient_name == "only" and second is None


def test_recall_counts_and_keeps_the_room(room1, check_in, clinician, now, rules):
    check_in("a")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    t = tickets.recall(t, actor=clinician, now=now + timedelta(minutes=2))
    t = tickets.recall(t, actor=clinician, now=now + timedelta(minutes=4))
    assert t.recall_count == 2 and t.status == Status.CALLED and t.room == room1
    assert t.last_called_at == now + timedelta(minutes=4)


# --- skip, grace period, rejoin ---------------------------------------------------------------


@pytest.fixture
def skipped(room1, check_in, clinician, now, rules):
    check_in("late-patient", minutes_ago=5)
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    return tickets.skip(t, actor=clinician, now=now)


def test_skipped_patient_leaves_the_waiting_list_and_frees_the_room(
    skipped, room1, check_in, clinician, now, rules
):
    assert skipped.status == Status.SKIPPED
    check_in("next-up")
    nxt = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    assert nxt.patient_name == "next-up"


def test_rejoin_within_grace_goes_to_the_back_of_their_level(
    general, skipped, check_in, reception, now, rules
):
    check_in("arrived-after", minutes_ago=-1)  # checks in one minute after the skip
    back = tickets.rejoin(skipped, actor=reception, now=now + timedelta(minutes=5), rules=rules)
    assert back.status == Status.WAITING and back.skipped_at is None
    assert order(general, now + timedelta(minutes=5), rules) == ["arrived-after", "late-patient"]


def test_rejoin_after_grace_is_refused_and_recorded_as_no_show(skipped, reception, now, rules):
    with pytest.raises(tickets.GraceExpired):
        tickets.rejoin(skipped, actor=reception, now=now + timedelta(minutes=11), rules=rules)
    skipped.refresh_from_db()
    assert skipped.status == Status.NO_SHOW
    assert skipped.events.last().action == "auto_no_show"


def test_grace_boundary_is_exact(skipped, reception, now, rules):
    just_inside = now + timedelta(minutes=9, seconds=59)
    assert tickets.grace_left(skipped, just_inside, rules) == timedelta(seconds=1)
    assert tickets.grace_left(skipped, now + timedelta(minutes=10), rules) == timedelta(0)


def test_expire_skipped_only_touches_expired_tickets(skipped, now, rules):
    assert tickets.expire_skipped(now + timedelta(minutes=5), rules) == 0
    assert tickets.expire_skipped(now + timedelta(minutes=10), rules) == 1
    skipped.refresh_from_db()
    assert skipped.status == Status.NO_SHOW


def test_grace_period_is_configurable(room1, check_in, clinician, now):
    check_in("a")
    rules = QueueRules(skip_grace_minutes=2)
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    t = tickets.skip(t, actor=clinician, now=now)
    assert tickets.expire_skipped(now + timedelta(minutes=2), rules) == 1


def test_call_next_expires_stale_skips_first(room1, skipped, check_in, clinician, now, rules):
    check_in("x")
    tickets.call_next(room1, actor=clinician, now=now + timedelta(minutes=30), rules=rules)
    skipped.refresh_from_db()
    assert skipped.status == Status.NO_SHOW


# --- transfer, cancel, priority, numbering ----------------------------------------------------


def test_transfer_closes_the_old_ticket_and_issues_a_new_one(
    general, maternal, room1, check_in, clinician, now, rules
):
    check_in("Irene", minutes_ago=40, priority="urgent")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    t = tickets.start(t, actor=clinician, now=now)
    new = tickets.transfer(t, maternal, actor=clinician, now=now)
    t.refresh_from_db()
    assert t.status == Status.TRANSFERRED
    assert new.code == "M-001" and new.status == Status.WAITING
    assert new.priority == "urgent" and new.patient_name == "Irene"
    assert new.arrived_at == t.arrived_at  # the wait so far still counts for anti-starvation
    assert new.transferred_from == t
    assert t.events.last().detail == "To Maternal"


def test_transfer_to_the_same_line_is_refused(general, room1, check_in, clinician, now, rules):
    check_in("a")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    with pytest.raises(tickets.QueueError):
        tickets.transfer(t, general, actor=clinician, now=now)


def test_transferred_patient_keeps_anti_starvation_credit(
    maternal, general, room1, check_in, clinician, now, rules
):
    check_in("long-wait", minutes_ago=50)
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    t = tickets.start(t, actor=clinician, now=now)
    new = tickets.transfer(t, maternal, actor=clinician, now=now)
    check_in("fresh-urgent", line=maternal, priority="urgent", minutes_ago=0)
    assert order(maternal, now, rules)[0] == "long-wait"
    assert new.wait_duration is None  # not counted again in wait statistics


def test_cancel_removes_from_queue(general, check_in, reception, now, rules):
    t = check_in("gone")
    tickets.cancel(t, actor=reception, now=now, reason="left")
    assert order(general, now, rules) == []
    assert t.events.last().detail == "left"


def test_priority_change_reorders_and_is_audited(general, check_in, reception, now, rules):
    a = check_in("a", minutes_ago=10)
    check_in("b", minutes_ago=5)
    tickets.change_priority(
        Ticket.objects.get(patient_name="b"), "emergency", actor=reception, now=now
    )
    assert order(general, now, rules) == ["b", "a"]
    assert Ticket.objects.get(patient_name="b").events.last().detail == "routine -> emergency"
    assert a.status == Status.WAITING


def test_priority_cannot_change_once_called(room1, check_in, reception, clinician, now, rules):
    check_in("a")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    with pytest.raises(tickets.QueueError):
        tickets.change_priority(t, "urgent", actor=reception, now=now)


def test_ticket_numbers_are_per_line_and_per_day(general, maternal, check_in, now):
    a, b = check_in("a"), check_in("b")
    m = check_in("m", line=maternal)
    tomorrow = tickets.check_in(
        service_line=general, patient_name="c", actor=None, now=now + timedelta(days=1)
    )
    assert (a.code, b.code, m.code, tomorrow.code) == ("G-001", "G-002", "M-001", "G-001")


def test_inactive_line_and_blank_name_are_refused(general, now):
    with pytest.raises(tickets.QueueError):
        tickets.check_in(service_line=general, patient_name="   ", now=now)
    general.is_active = False
    general.save()
    with pytest.raises(tickets.QueueError):
        tickets.check_in(service_line=general, patient_name="x", now=now)


def test_queue_is_scoped_to_the_day(general, check_in, now, rules):
    check_in("today")
    assert order(general, now + timedelta(days=1), rules) == []
