"""The whole day through the real HTTP screens: check in, call, serve, complete, report."""

import csv
import io

from django.urls import reverse

from clinic.models import Ticket, TicketEvent


def test_a_patient_journey_across_all_three_roles(
    login, reception, clinician, admin_user, general, maternal, room1, client
):
    rec, doc, boss = login(reception), login(clinician), login(admin_user)

    # Reception registers a routine and an urgent patient (one with a phone).
    r = rec.post(reverse("check_in"), {
        "service_line": general.pk, "priority": "routine", "patient_name": "Amina Test", "phone": "0700 000 001",
    })  # fmt: skip
    routine = Ticket.objects.get(patient_name="Amina Test")
    assert r.status_code == 302 and r["Location"] == reverse("ticket_slip", args=[routine.pk])
    slip = rec.get(r["Location"]).content.decode()
    assert "G-001" in slip and "Your name is never shown" in slip

    rec.post(reverse("check_in"), {
        "service_line": general.pk, "priority": "urgent", "patient_name": "Brian Test", "is_return": "on",
    })  # fmt: skip
    urgent = Ticket.objects.get(patient_name="Brian Test")
    assert urgent.is_return and urgent.code == "G-002"

    # The reception screen lists both, urgent first.
    page = rec.get(reverse("reception")).content.decode()
    assert page.index("G-002") < page.index("G-001")

    # The public board lists numbers only.
    board = client.get(reverse("board")).content.decode()
    assert "G-001" in board and "Amina" not in board and "Brian" not in board

    # The clinician calls next: the urgent patient, despite arriving second.
    doc.post(reverse("call_next", args=[room1.pk]))
    urgent.refresh_from_db()
    assert urgent.status == "called" and urgent.room == room1
    assert "G-002" in client.get(reverse("board_panel")).content.decode()

    # Start, then transfer is possible only once; here we complete.
    doc.post(reverse("ticket_start", args=[urgent.pk]))
    doc.post(reverse("ticket_complete", args=[urgent.pk]))
    urgent.refresh_from_db()
    assert urgent.status == "completed" and urgent.service_duration is not None

    # Call the routine patient, patient does not show: skip, then reception lets them back in.
    doc.post(reverse("call_next", args=[room1.pk]))
    doc.post(reverse("ticket_skip", args=[routine.pk]))
    routine.refresh_from_db()
    assert routine.status == "skipped"
    rec.post(reverse("ticket_rejoin", args=[routine.pk]))
    routine.refresh_from_db()
    assert routine.status == "waiting"

    # Second call, transfer to Maternal.
    doc.post(reverse("call_next", args=[room1.pk]))
    doc.post(reverse("ticket_start", args=[routine.pk]))
    doc.post(reverse("ticket_transfer", args=[routine.pk]), {"service_line": maternal.pk})
    routine.refresh_from_db()
    assert routine.status == "transferred"
    assert Ticket.objects.get(transferred_from=routine).code == "M-001"

    # Admin sees the results, the audit trail, and the CSV.
    dash = boss.get(reverse("dashboard")).content.decode()
    assert "Patients seen" in dash and "Busiest hours" in dash and "<svg" in dash
    audit = boss.get(reverse("ticket_audit", args=[urgent.pk])).content.decode()
    assert "check_in" in audit and "complete" in audit and "rita" in audit and "clive" in audit

    rows = list(csv.DictReader(io.StringIO(boss.get(reverse("export_csv")).content.decode())))
    by_code = {row["ticket"]: row for row in rows}
    assert by_code["G-002"]["status"] == "completed" and by_code["G-002"]["wait_minutes"] != ""
    assert by_code["M-001"]["status"] == "waiting"

    # Every state change was audited, in order, with the right person.
    actors = set(TicketEvent.objects.exclude(actor=None).values_list("actor__username", flat=True))
    assert actors == {"rita", "clive"}
    for ticket in Ticket.objects.all():
        chain = list(ticket.events.values_list("from_status", "to_status"))
        assert chain[0][0] == "" and all(
            chain[i][1] == chain[i + 1][0] for i in range(len(chain) - 1)
        )


def test_htmx_actions_return_fragments_not_pages(
    login, clinician, reception, general, room1, check_in
):
    check_in("a")
    # The test client runs in real time; the ticket above is dated at a fixed past day, so make a live one.
    from django.utils import timezone

    from clinic.services import tickets

    tickets.check_in(
        service_line=general, patient_name="Live Patient", actor=reception, now=timezone.now()
    )
    response = login(clinician).post(reverse("call_next", args=[room1.pk]), HTTP_HX_REQUEST="true")
    html = response.content.decode()
    assert response.status_code == 200 and "<html" not in html and "G-001" in html


def test_invalid_action_shows_a_message_instead_of_crashing(
    login, clinician, general, room1, reception
):
    from django.utils import timezone

    from clinic.services import tickets

    t = tickets.check_in(
        service_line=general, patient_name="x", actor=reception, now=timezone.now()
    )
    response = login(clinician).post(
        reverse("ticket_complete", args=[t.pk]), HTTP_HX_REQUEST="true"
    )
    assert response.status_code == 200 and "cannot go from" in response.content.decode()
    t.refresh_from_db()
    assert t.status == "waiting"


def test_check_in_form_rejects_bad_phone_numbers(login, reception, general):
    response = login(reception).post(reverse("check_in"), {
        "service_line": general.pk, "priority": "routine", "patient_name": "x", "phone": "12345",
    })  # fmt: skip
    assert response.status_code == 400 and not Ticket.objects.exists()


def test_check_in_requires_a_valid_priority_and_line(login, reception, general):
    client = login(reception)
    assert (
        client.post(
            reverse("check_in"),
            {"service_line": general.pk, "priority": "vip", "patient_name": "x"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            reverse("check_in"), {"service_line": 999, "priority": "routine", "patient_name": "x"}
        ).status_code
        == 400
    )


def test_patient_names_are_escaped(login, reception, general):
    from django.utils import timezone

    from clinic.services import tickets

    tickets.check_in(
        service_line=general,
        patient_name="<script>alert(1)</script>",
        actor=reception,
        now=timezone.now(),
    )
    html = login(reception).get(reverse("reception")).content.decode()
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_home_redirects_by_role(login, reception, clinician, admin_user, client):
    assert login(reception).get("/").url == reverse("reception")
    assert login(clinician).get("/").url == reverse("clinician")
    assert login(admin_user).get("/").url == reverse("dashboard")
    assert client.get("/").status_code == 302


def test_healthz(client):
    assert client.get(reverse("healthz")).json() == {"status": "ok"}
