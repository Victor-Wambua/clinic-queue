from datetime import datetime, timedelta

import pytest

from clinic.domain import (
    TERMINAL,
    TRANSITIONS,
    InvalidTransition,
    Priority,
    Status,
    assert_transition,
    can_transition,
    effective_rank,
    ordinal,
    queue_sort_key,
)

T0 = datetime(2026, 3, 2, 9, 0)
ALL = list(Status)


@pytest.mark.parametrize("source", ALL)
@pytest.mark.parametrize("target", ALL)
def test_transition_matrix_matches_the_table(source, target):
    allowed = target in TRANSITIONS[source]
    assert can_transition(source, target) is allowed
    if allowed:
        assert_transition(source, target)
    else:
        with pytest.raises(InvalidTransition):
            assert_transition(source, target)


def test_terminal_states_have_no_exits():
    assert {Status.COMPLETED, Status.NO_SHOW, Status.CANCELLED, Status.TRANSFERRED} == set(TERMINAL)
    for state in TERMINAL:
        assert not any(can_transition(state, other) for other in ALL)


def test_every_status_has_a_row():
    assert set(TRANSITIONS) == set(Status)


def test_cannot_complete_without_starting():
    assert not can_transition(Status.WAITING, Status.COMPLETED)
    assert not can_transition(Status.CALLED, Status.COMPLETED)


def test_invalid_transition_message_names_both_states():
    with pytest.raises(InvalidTransition, match=r"completed.*waiting"):
        assert_transition(Status.COMPLETED, Status.WAITING)


def test_priority_levels_are_ordered():
    now = T0 + timedelta(minutes=5)
    ranks = [
        effective_rank(p, T0, now, 45)
        for p in (Priority.EMERGENCY, Priority.URGENT, Priority.ROUTINE)
    ]
    assert ranks == sorted(ranks) and len(set(ranks)) == 3


def test_routine_is_bumped_only_after_the_threshold():
    just_before = T0 + timedelta(minutes=44, seconds=59)
    at_threshold = T0 + timedelta(minutes=45)
    assert effective_rank("routine", T0, just_before, 45) == effective_rank("routine", T0, T0, 45)
    assert effective_rank("routine", T0, at_threshold, 45) == effective_rank("urgent", T0, T0, 45)


def test_bumping_never_reaches_emergency_and_never_affects_urgent():
    much_later = T0 + timedelta(hours=8)
    assert effective_rank("routine", T0, much_later, 45) > effective_rank(
        "emergency", T0, much_later, 45
    )
    assert effective_rank("urgent", T0, much_later, 45) == effective_rank("urgent", T0, T0, 45)


def test_starvation_rule_can_be_switched_off():
    much_later = T0 + timedelta(hours=8)
    assert effective_rank("routine", T0, much_later, None) == effective_rank(
        "routine", T0, T0, None
    )
    assert effective_rank("routine", T0, much_later, 0) == effective_rank("routine", T0, T0, 0)


def test_threshold_is_configurable():
    at_20 = T0 + timedelta(minutes=20)
    assert effective_rank("routine", T0, at_20, 15) == effective_rank("urgent", T0, T0, 15)
    assert effective_rank("routine", T0, at_20, 30) == effective_rank("routine", T0, T0, 30)


def key(priority, arrived, since=None, now=T0 + timedelta(minutes=10), starvation=45, pk=0):
    return queue_sort_key(
        priority=priority, arrived_at=arrived, queue_since=since or arrived, now=now,
        starvation_minutes=starvation, pk=pk,
    )  # fmt: skip


def test_sort_key_orders_by_level_then_fifo():
    emergency_late = key("emergency", T0 + timedelta(minutes=9))
    urgent = key("urgent", T0 + timedelta(minutes=2))
    routine_early = key("routine", T0)
    routine_later = key("routine", T0 + timedelta(minutes=3))
    assert sorted([routine_later, routine_early, urgent, emergency_late]) == [
        emergency_late, urgent, routine_early, routine_later,
    ]  # fmt: skip


def test_ties_break_on_id():
    assert key("routine", T0, pk=1) < key("routine", T0, pk=2)


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (103, "103rd"),
    ],
)
def test_ordinal(n, text):
    assert ordinal(n) == text
