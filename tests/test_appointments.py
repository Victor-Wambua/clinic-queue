from datetime import date, time, timedelta

import pytest
from django.db import IntegrityError, transaction

from clinic.domain import QueueRules
from clinic.models import Appointment, AppointmentSlot
from clinic.services import appointments, tickets

MONDAY = date(2026, 3, 2)


def book(slot, name="Patient", day=MONDAY, now=None, **kw):
    return appointments.book(slot, day, patient_name=name, now=now, **kw)


def test_capacity_is_enforced(monday_slot, now):
    book(monday_slot, "a", now=now)
    book(monday_slot, "b", now=now)
    with pytest.raises(appointments.SlotFull):
        book(monday_slot, "c", now=now)
    assert Appointment.objects.count() == 2


def test_single_capacity_slot_cannot_be_double_booked(general, now):
    slot = AppointmentSlot.objects.create(
        service_line=general, weekday=0, start_time=time(11, 0), capacity=1
    )
    book(slot, "a", now=now)
    with pytest.raises(appointments.SlotFull):
        book(slot, "b", now=now)


def test_database_constraint_is_the_last_line_of_defence(monday_slot):
    """Even if two requests raced past the capacity check, the same place cannot be taken twice."""
    Appointment.objects.create(slot=monday_slot, date=MONDAY, slot_index=0, patient_name="a")
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(slot=monday_slot, date=MONDAY, slot_index=0, patient_name="b")


def test_cancelling_frees_the_place(monday_slot, now):
    a = book(monday_slot, "a", now=now)
    book(monday_slot, "b", now=now)
    appointments.cancel_booking(a)
    again = book(monday_slot, "c", now=now)
    assert again.slot_index == a.slot_index
    assert [x.free for x in appointments.availability(monday_slot.service_line, MONDAY)] == [0]


def test_availability_counts_only_the_chosen_date(monday_slot, now):
    book(monday_slot, "a", now=now)
    next_monday = MONDAY + timedelta(days=7)
    assert appointments.availability(monday_slot.service_line, MONDAY)[0].free == 1
    assert appointments.availability(monday_slot.service_line, next_monday)[0].free == 2


def test_slot_must_run_on_that_weekday(monday_slot, now):
    with pytest.raises(appointments.BookingError, match="does not run"):
        book(monday_slot, "a", day=MONDAY + timedelta(days=1), now=now)


def test_past_slots_cannot_be_booked(monday_slot, now):
    with pytest.raises(appointments.BookingError, match="passed"):
        book(monday_slot, "a", now=now + timedelta(hours=2))


def test_a_name_is_required(monday_slot, now):
    with pytest.raises(appointments.BookingError):
        book(monday_slot, "  ", now=now)


def test_phone_is_normalised(monday_slot, now):
    assert book(monday_slot, "a", phone="0700 000 001", now=now).phone == "+254700000001"


# --- arrival and late handling -----------------------------------------------------------------


def arrive(appt, at, reception, rules=None):
    return appointments.mark_arrived(
        appt, actor=reception, now=at, rules=rules or QueueRules(late_grace_minutes=15)
    )


def test_on_time_arrival_holds_the_slot_time_in_the_queue(
    monday_slot, general, check_in, reception, now
):
    appt = book(monday_slot, "booked", now=now)
    walkin = check_in("walk-in", minutes_ago=-5)  # 10:05, before the 10:30 slot
    start = appointments.slot_start(monday_slot, MONDAY)
    ticket = arrive(appt, start, reception)
    assert ticket.queue_since == start and not ticket.is_late
    appt.refresh_from_db()
    assert appt.state == Appointment.State.ARRIVED and appt.ticket == ticket
    order = [t.patient_name for t in tickets.waiting_tickets(general, start, QueueRules())]
    assert order == ["walk-in", "booked"]  # walk-in arrived earlier than the slot time
    assert walkin.pk


def test_booked_patient_ahead_of_walk_ins_who_arrived_after_the_slot_time(
    monday_slot, general, reception, now
):
    appt = book(monday_slot, "booked", now=now)
    start = appointments.slot_start(monday_slot, MONDAY)
    tickets.check_in(service_line=general, patient_name="walk-in", now=start + timedelta(minutes=5))
    arrive(appt, start + timedelta(minutes=10), reception)  # 10 min late, inside the grace
    order = [
        t.patient_name
        for t in tickets.waiting_tickets(general, start + timedelta(minutes=10), QueueRules())
    ]
    assert order == ["booked", "walk-in"]


def test_early_arrival_is_not_flagged_late(monday_slot, reception, now):
    appt = book(monday_slot, "early", now=now)
    ticket = arrive(appt, now, reception)  # 10:00, half an hour early
    assert not ticket.is_late and ticket.arrived_at == now


def test_arrival_inside_grace_is_on_time(monday_slot, reception, now):
    appt = book(monday_slot, "a", now=now)
    start = appointments.slot_start(monday_slot, MONDAY)
    assert not arrive(appt, start + timedelta(minutes=15), reception).is_late


def test_late_arrival_joins_like_a_walk_in(monday_slot, general, reception, now):
    appt = book(monday_slot, "late", now=now)
    start = appointments.slot_start(monday_slot, MONDAY)
    arrived = start + timedelta(minutes=16)
    tickets.check_in(
        service_line=general, patient_name="on-time-walk-in", now=start + timedelta(minutes=12)
    )
    ticket = arrive(appt, arrived, reception)
    assert ticket.is_late and ticket.queue_since == arrived
    order = [t.patient_name for t in tickets.waiting_tickets(general, arrived, QueueRules())]
    assert order == ["on-time-walk-in", "late"]
    assert "arrived late" in ticket.events.first().detail


def test_late_grace_is_configurable(monday_slot, reception, now):
    appt = book(monday_slot, "a", now=now)
    start = appointments.slot_start(monday_slot, MONDAY)
    ticket = arrive(
        appt, start + timedelta(minutes=10), reception, QueueRules(late_grace_minutes=5)
    )
    assert ticket.is_late


def test_cannot_check_in_the_same_appointment_twice(monday_slot, reception, now):
    appt = book(monday_slot, "a", now=now)
    arrive(appt, now, reception)
    with pytest.raises(appointments.BookingError):
        arrive(appt, now, reception)


def test_appointment_for_another_day_cannot_arrive_today(monday_slot, reception, now):
    appt = book(monday_slot, "a", day=MONDAY + timedelta(days=7), now=now)
    with pytest.raises(appointments.BookingError, match="not for today"):
        arrive(appt, now, reception)


def test_cancelled_appointment_cannot_arrive(monday_slot, reception, now):
    appt = appointments.cancel_booking(book(monday_slot, "a", now=now))
    with pytest.raises(appointments.BookingError):
        arrive(appt, now, reception)


def test_sweep_marks_long_overdue_bookings_as_no_shows(monday_slot, now):
    appt = book(monday_slot, "ghost", now=now)
    rules = QueueRules(appointment_no_show_minutes=60)
    start = appointments.slot_start(monday_slot, MONDAY)
    assert appointments.sweep_no_shows(start + timedelta(minutes=59), rules) == 0
    assert appointments.sweep_no_shows(start + timedelta(minutes=60), rules) == 1
    appt.refresh_from_db()
    assert appt.state == Appointment.State.NO_SHOW
