"""Who may do what. Reception cannot act as a clinician and vice versa."""

import pytest
from django.urls import reverse

from clinic.models import Ticket

STAFF_PAGES = ["reception", "appointments", "clinician", "dashboard", "export_csv"]


@pytest.mark.parametrize("name", STAFF_PAGES)
def test_anonymous_users_are_sent_to_login(client, name):
    response = client.get(reverse(name))
    assert response.status_code == 302 and response["Location"].startswith(reverse("login"))


def test_board_and_login_are_public(client, general):
    assert client.get(reverse("board")).status_code == 200
    assert client.get(reverse("board_panel")).status_code == 200
    assert client.get(reverse("login")).status_code == 200


def test_reception_pages_are_for_reception(login, reception, clinician):
    assert login(reception).get(reverse("reception")).status_code == 200
    assert login(clinician).get(reverse("reception")).status_code == 403


def test_clinician_console_is_for_clinicians(login, reception, clinician, room1):
    assert login(clinician).get(reverse("clinician")).status_code == 200
    assert login(reception).get(reverse("clinician")).status_code == 403


def test_dashboard_is_admin_only(login, reception, clinician, admin_user):
    for user in (reception, clinician):
        client = login(user)
        assert client.get(reverse("dashboard")).status_code == 403
        assert client.get(reverse("export_csv")).status_code == 403
    assert login(admin_user).get(reverse("dashboard")).status_code == 200


def test_user_without_a_role_sees_nothing_staff(login, make_user):
    client = login(make_user("nobody", None))
    for name in STAFF_PAGES:
        assert client.get(reverse(name)).status_code == 403


def test_reception_cannot_call_next_or_advance_a_ticket(login, reception, room1, check_in, now):
    ticket = check_in("a")
    client = login(reception)
    assert client.post(reverse("call_next", args=[room1.pk])).status_code == 403
    assert client.post(reverse("ticket_start", args=[ticket.pk])).status_code == 403
    assert client.post(reverse("ticket_complete", args=[ticket.pk])).status_code == 403
    ticket.refresh_from_db()
    assert ticket.status == "waiting" and ticket.room is None


def test_clinician_cannot_check_in_or_cancel(login, clinician, general, check_in):
    ticket = check_in("a")
    client = login(clinician)
    response = client.post(
        reverse("check_in"),
        {"service_line": general.pk, "priority": "routine", "patient_name": "x"},
    )
    assert response.status_code == 403
    assert client.post(reverse("ticket_cancel", args=[ticket.pk])).status_code == 403
    assert Ticket.objects.count() == 1 and Ticket.objects.get().status == "waiting"


def test_audit_trail_is_admin_only(login, reception, admin_user, check_in):
    ticket = check_in("a")
    assert login(reception).get(reverse("ticket_audit", args=[ticket.pk])).status_code == 403
    assert login(admin_user).get(reverse("ticket_audit", args=[ticket.pk])).status_code == 200


def test_admin_can_use_every_screen(login, admin_user, room1):
    client = login(admin_user)
    for name in ("reception", "appointments", "clinician", "dashboard"):
        assert client.get(reverse(name)).status_code == 200


def test_state_changing_endpoints_reject_get(login, clinician, room1):
    client = login(clinician)
    assert client.get(reverse("call_next", args=[room1.pk])).status_code == 405


def test_csrf_is_enforced(general, reception, check_in):
    from django.test import Client

    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    client.force_login(reception)
    response = client.post(
        reverse("check_in"),
        {"service_line": general.pk, "priority": "routine", "patient_name": "x"},
    )
    assert response.status_code == 403
    assert not Ticket.objects.exists()
