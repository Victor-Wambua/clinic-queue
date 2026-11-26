"""Privacy by design: the public board and outgoing messages never carry a patient's name."""

import re

from django.urls import reverse
from django.utils import timezone

from clinic.services import notifications, tickets

NAMES = ["Wanjiru Zzyzx", "Quentin Qwerty-Odhiambo"]
PHONE = "0700000123"


def seed_busy_clinic(general, room1, room2, reception, clinician):
    now = timezone.now()
    tickets.check_in(
        service_line=general, patient_name=NAMES[0], phone=PHONE, actor=reception, now=now
    )
    tickets.check_in(
        service_line=general, patient_name=NAMES[1], phone="0700000124", actor=reception, now=now
    )
    tickets.check_in(service_line=general, patient_name="Third Person", actor=reception, now=now)
    called = tickets.call_next(room1, actor=clinician, now=now)
    started = tickets.call_next(room2, actor=clinician, now=now)
    tickets.start(started, actor=clinician, now=now)
    return called, started


def test_board_shows_codes_but_never_names(client, general, room1, room2, reception, clinician):
    called, started = seed_busy_clinic(general, room1, room2, reception, clinician)
    for url in (reverse("board"), reverse("board_panel")):
        html = client.get(url).content.decode()
        assert called.code in html and started.code in html
        assert "G-003" in html  # still waiting, so listed as next up by number
        for forbidden in (*NAMES, "Third Person", "Wanjiru", "Quentin", PHONE, "0700000124"):
            assert forbidden not in html
        # not even the individual words of a name, nor any user-supplied text field
        assert "patient_name" not in html


def test_board_html_has_no_patient_data_for_any_ticket_state(
    client, general, room1, reception, clinician
):
    now = timezone.now()
    t = tickets.check_in(
        service_line=general, patient_name="Secret Skippy", actor=reception, now=now
    )
    t = tickets.call_next(room1, actor=clinician, now=now)
    tickets.skip(t, actor=clinician, now=now)
    html = client.get(reverse("board")).content.decode()
    assert "Secret" not in html and "Skippy" not in html


def test_board_is_not_cached(client, general):
    response = client.get(reverse("board"))
    assert "no-cache" in response["Cache-Control"] or "max-age=0" in response["Cache-Control"]


def test_board_announces_updates_politely_to_screen_readers(client, general):
    html = client.get(reverse("board")).content.decode()
    assert re.search(r'aria-live="polite"', html)


def test_sms_texts_contain_the_ticket_not_the_name(general, room1, reception, clinician, now):
    tickets.check_in(
        service_line=general, patient_name="Name Hidden", phone=PHONE, actor=reception, now=now
    )
    tickets.call_next(room1, actor=clinician, now=now)
    messages = [m for _, m in notifications.MemoryNotifier.outbox]
    assert len(messages) == 2
    assert all("G-001" in m for m in messages)
    assert not any("Name" in m or "Hidden" in m for m in messages)


def test_notification_log_masks_phone_numbers(general, reception, now):
    t = tickets.check_in(
        service_line=general, patient_name="x", phone="0700000123", actor=reception, now=now
    )
    logged = t.notifications.get()
    assert logged.to_masked == "+254700***23" and "0700000123" not in logged.to_masked


def test_csv_export_has_no_names_or_phones(client, login, admin_user, general, reception):
    now = timezone.now()
    tickets.check_in(
        service_line=general, patient_name="Export Person", phone=PHONE, actor=reception, now=now
    )
    response = login(admin_user).get(reverse("export_csv"))
    body = response.content.decode()
    assert response.status_code == 200 and "G-001" in body
    assert "Export" not in body and "Person" not in body and "700000123" not in body


def test_security_headers_are_set(client, general):
    response = client.get(reverse("board"))
    csp = response["Content-Security-Policy"]
    assert (
        "default-src 'self'" in csp
        and "'unsafe-inline'" not in csp
        and "frame-ancestors 'none'" in csp
    )
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"


def test_no_inline_scripts_or_styles_in_staff_pages(login, reception, general, room1):
    html = login(reception).get(reverse("reception")).content.decode()
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert " style=" not in html
