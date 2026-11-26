from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from clinic.models import Appointment, AppointmentSlot, Ticket


def future_slot(general, capacity=1):
    """A slot later today (or tomorrow) so the real-time views accept a booking."""
    when = timezone.localtime() + timedelta(days=1)
    slot = AppointmentSlot.objects.create(
        service_line=general,
        weekday=when.weekday(),
        start_time=when.time().replace(second=0, microsecond=0),
        capacity=capacity,
    )
    return slot, when.date()


def post_booking(client, slot, day, name="Booked Person", phone="0700 000 009"):
    return client.post(reverse("appointment_book"), {
        "service_line": slot.service_line_id, "date": day.isoformat(), "slot": slot.pk,
        "patient_name": name, "phone": phone,
    })  # fmt: skip


def test_booking_through_the_screen(login, reception, general):
    slot, day = future_slot(general)
    response = post_booking(login(reception), slot, day)
    assert response.status_code == 302
    appt = Appointment.objects.get()
    assert appt.phone == "+254700000009" and appt.created_by == reception


def test_second_booking_of_a_full_slot_is_refused_with_a_message(login, reception, general):
    slot, day = future_slot(general, capacity=1)
    client = login(reception)
    post_booking(client, slot, day, "First")
    response = post_booking(client, slot, day, "Second")
    assert response.status_code == 302
    page = client.get(response["Location"]).content.decode()
    assert "slot is full" in page
    assert Appointment.objects.count() == 1


def test_slot_picker_shows_free_places(login, reception, general):
    slot, day = future_slot(general, capacity=2)
    post_booking(login(reception), slot, day)
    html = (
        login(reception)
        .get(reverse("slot_picker"), {"service_line": general.pk, "date": day.isoformat()})
        .content.decode()
    )
    assert "1 free" in html


def test_marking_arrival_issues_a_ticket(login, reception, general):
    now = timezone.localtime()
    slot = AppointmentSlot.objects.create(
        service_line=general,
        weekday=now.weekday(),
        start_time=(now - timedelta(minutes=5)).time().replace(microsecond=0),
        capacity=1,
    )
    appt = Appointment.objects.create(
        slot=slot, date=now.date(), slot_index=0, patient_name="Booked Today"
    )
    response = login(reception).post(reverse("appointment_arrived", args=[appt.pk]))
    ticket = Ticket.objects.get()
    assert response["Location"] == reverse("ticket_slip", args=[ticket.pk])
    appt.refresh_from_db()
    assert appt.state == "arrived" and appt.ticket == ticket


def test_cancelling_through_the_screen(login, reception, general):
    slot, day = future_slot(general)
    client = login(reception)
    post_booking(client, slot, day)
    appt = Appointment.objects.get()
    client.post(reverse("appointment_cancel", args=[appt.pk]))
    appt.refresh_from_db()
    assert appt.state == "cancelled"


def test_appointments_screen_survives_garbage_query_values(login, reception, general):
    client = login(reception)
    assert (
        client.get(
            reverse("appointments"), {"date": "not-a-date", "service_line": "abc"}
        ).status_code
        == 200
    )
