from datetime import timedelta

import pytest

from clinic.models import Ticket
from clinic.services import stats, tickets


def finished(line, now, wait, service, name="p", status="completed"):
    arrived = now - timedelta(minutes=wait + service + 5)
    t = tickets.check_in(service_line=line, patient_name=name, now=arrived, send_sms=False)
    Ticket.objects.filter(pk=t.pk).update(
        status=status,
        started_at=arrived + timedelta(minutes=wait),
        completed_at=arrived + timedelta(minutes=wait + service) if status == "completed" else None,
    )
    return t


def test_day_statistics(general, maternal, now):
    for wait, service in [(10, 8), (20, 10), (30, 12)]:
        finished(general, now, wait, service)
    finished(maternal, now, 5, 20)
    tickets.check_in(
        service_line=general,
        patient_name="no-show",
        now=now - timedelta(minutes=50),
        send_sms=False,
    )
    Ticket.objects.filter(patient_name="no-show").update(status="no_show")
    tickets.check_in(service_line=general, patient_name="still-waiting", now=now, send_sms=False)

    s = stats.day_stats(now.date())
    assert (s.checked_in, s.seen, s.no_shows, s.still_open) == (6, 4, 1, 1)
    assert s.median_wait == 15  # waits 5, 10, 20, 30
    assert s.median_service == 11  # services 8, 10, 12, 20
    assert s.no_show_rate == 1 / 5  # one no-show among five resolved tickets
    assert s.longest_wait == 30
    assert {ls.line.name: ls.seen for ls in s.by_line} == {"General": 3, "Maternal": 1}


def test_empty_day_has_no_invented_numbers(db, now):
    s = stats.day_stats(now.date())
    assert s.median_wait is None and s.median_service is None and s.no_show_rate is None
    assert s.busiest_hour is None and sum(n for _, n in s.hourly) == 0


def test_transferred_patients_count_once(general, maternal, room1, check_in, clinician, now, rules):
    check_in("a")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    tickets.transfer(tickets.start(t, actor=clinician, now=now), maternal, actor=clinician, now=now)
    assert stats.day_stats(now.date()).checked_in == 1


def test_hourly_buckets_use_local_time(general, now):
    for minutes in (0, 10, 70):
        tickets.check_in(
            service_line=general,
            patient_name="p",
            now=now + timedelta(minutes=minutes),
            send_sms=False,
        )
    hourly = dict(stats.day_stats(now.date()).hourly)
    assert hourly[10] == 2 and hourly[11] == 1


def test_bar_chart_geometry_scales_to_the_peak():
    chart = stats.bar_chart([(8, 0), (9, 10), (10, 5)])
    heights = [b["h"] for b in chart["bars"]]
    assert heights[0] == 0 and heights[1] == pytest.approx(2 * heights[2], abs=0.1)
    assert [b["peak"] for b in chart["bars"]] == [False, True, False]
    assert chart["ticks"][0]["v"] == 0 and chart["ticks"][-1]["v"] >= 10
    assert all(0 <= b["y"] <= chart["height"] for b in chart["bars"])


def test_bar_chart_with_no_data_does_not_divide_by_zero():
    chart = stats.bar_chart([(h, 0) for h in range(7, 19)])
    assert all(b["h"] == 0 for b in chart["bars"])


def test_csv_has_one_row_per_ticket_and_no_personal_data(general, now):
    finished(general, now, 10, 5, name="Private Person")
    body = stats.tickets_csv(now.date())
    lines = body.strip().splitlines()
    assert len(lines) == 2 and "Private" not in body
    assert lines[1].split(",")[1] == "G-001" and ",10.0," in lines[1] and lines[1].endswith(",5.0")
