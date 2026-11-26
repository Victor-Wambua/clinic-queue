"""Wait-time estimation: rolling median, fallbacks, and the room model."""

from datetime import timedelta

import pytest

from clinic.domain import QueueRules
from clinic.services import estimator, tickets


def test_median_resists_one_long_consultation():
    samples = [8, 9, 10, 9, 8, 9, 10, 55]
    result = estimator.typical_service_time(samples, default_minutes=12, min_samples=5)
    assert result.source == "recent" and result.minutes == 9.0
    assert sum(samples) / len(samples) > 14  # the mean would have said "almost 15"


def test_no_data_falls_back_to_the_configured_default():
    result = estimator.typical_service_time([], default_minutes=12, min_samples=5)
    assert (result.minutes, result.samples, result.source) == (12.0, 0, "default")


def test_thin_data_is_blended_with_the_default():
    result = estimator.typical_service_time([6, 6], default_minutes=12, min_samples=5)
    assert result.source == "blended" and result.samples == 2
    assert result.minutes == pytest.approx(0.4 * 6 + 0.6 * 12)


def test_blend_moves_monotonically_from_default_to_observed():
    values = [estimator.typical_service_time([6] * n, 12, 5).minutes for n in range(0, 6)]
    assert values == sorted(values, reverse=True) and values[0] == 12 and values[-1] == 6


def test_implausible_durations_are_ignored():
    assert estimator.clean_durations([0.2, 0.9, 1, 30, 180, 181, 600]) == [1, 30, 180]
    result = estimator.typical_service_time([0.1, 0.2, 400], default_minutes=10, min_samples=3)
    assert result.source == "default"


def test_single_free_room_has_no_wait():
    assert (
        estimator.estimate_wait_minutes(ahead=0, open_rooms=1, busy_rooms=0, service_minutes=10)
        == 0
    )


def test_busy_room_is_assumed_half_finished():
    assert estimator.estimate_wait_minutes(0, 1, 1, 10) == 5
    assert estimator.estimate_wait_minutes(1, 1, 1, 10) == 15
    assert estimator.estimate_wait_minutes(3, 1, 1, 10) == 35


def test_more_rooms_divide_the_queue():
    one = estimator.estimate_wait_minutes(6, 1, 1, 10)
    two = estimator.estimate_wait_minutes(6, 2, 2, 10)
    assert two < one
    assert (
        estimator.estimate_wait_minutes(2, 2, 0, 10) == 10
    )  # two free rooms take two patients; the third waits 10


def test_wait_grows_with_the_queue():
    waits = [estimator.estimate_wait_minutes(n, 2, 2, 9) for n in range(0, 10)]
    assert waits == sorted(waits)


def test_no_open_room_means_no_estimate():
    assert estimator.estimate_wait_minutes(5, 0, 0, 10) is None


def test_busy_rooms_are_capped_at_open_rooms():
    assert estimator.estimate_wait_minutes(0, 1, 5, 10) == 5


@pytest.mark.parametrize(
    ("raw", "shown"), [(None, None), (0, 0), (2.4, 0), (2.6, 5), (12.4, 10), (12.6, 15), (62, 60)]
)
def test_display_rounding(raw, shown):
    assert estimator.round_for_display(raw) == shown


# --- the database-backed side ----------------------------------------------------------------


def finish(line, minutes, ended_at, user=None):
    t = tickets.check_in(
        service_line=line,
        patient_name="p",
        now=ended_at - timedelta(minutes=minutes + 5),
        send_sms=False,
    )
    from clinic.models import Ticket

    Ticket.objects.filter(pk=t.pk).update(
        status="completed", started_at=ended_at - timedelta(minutes=minutes), completed_at=ended_at
    )


def test_service_time_uses_only_the_most_recent_samples(general, now):
    rules = QueueRules(estimator_window_size=5, estimator_min_samples=3)
    for i in range(5):
        finish(general, 30, now - timedelta(hours=3, minutes=i))  # old and slow
    for i in range(5):
        finish(general, 6, now - timedelta(minutes=10 + i))  # recent and quick
    result = tickets.service_time_for(general, now, rules)
    assert result.minutes == 6 and result.samples == 5


def test_service_time_ignores_data_older_than_the_window(general, now):
    rules = QueueRules(estimator_window_days=7, estimator_min_samples=2)
    for i in range(4):
        finish(general, 6, now - timedelta(days=8, minutes=i))
    result = tickets.service_time_for(general, now, rules)
    assert result.source == "default" and result.minutes == general.default_service_minutes


def test_line_estimate_combines_queue_rooms_and_service_time(general, room1, check_in, now, rules):
    for i in range(6):
        finish(general, 8, now - timedelta(minutes=20 + i))
    for name in ("a", "b", "c", "d"):
        check_in(name)
    # one open, free room; four waiting; median 8 -> the newcomer is fifth and waits 4 x 8
    assert tickets.estimate_for_line(general, now, rules) == 32


def test_estimate_is_none_when_every_room_is_closed(general, room1, check_in, now, rules):
    check_in("a")
    room1.is_open = False
    room1.save()
    assert tickets.estimate_for_line(general, now, rules) is None


def test_ticket_estimate_depends_on_position(general, room1, check_in, now, rules):
    a, b = check_in("a", minutes_ago=10), check_in("b", minutes_ago=5)
    assert tickets.estimate_for_ticket(a, now, rules) == 0
    assert tickets.estimate_for_ticket(b, now, rules) == general.default_service_minutes
