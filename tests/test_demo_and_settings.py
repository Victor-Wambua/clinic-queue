import importlib
import random
import sys
from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command

from clinic.demo import engine
from clinic.models import Appointment, Room, Ticket, TicketEvent


@pytest.fixture(autouse=True)
def debug_on(settings):
    settings.DEBUG = True  # pytest-django turns DEBUG off; seed_demo is a development-only command


@pytest.fixture
def seeded(db):
    call_command("seed_demo", "--days", "1", "--real-clock", verbosity=0)


def test_seed_creates_a_realistic_clinic(seeded):
    assert Room.objects.count() == 4
    assert Ticket.objects.count() > 100
    assert Ticket.objects.filter(priority="emergency").exists()
    assert Ticket.objects.filter(status="no_show").exists()
    assert Ticket.objects.filter(transferred_from__isnull=False).exists()
    assert Appointment.objects.filter(state="arrived").exists()


def test_seed_is_deterministic_for_a_seed(db):
    call_command("seed_demo", "--days", "1", "--real-clock", "--seed", "3", verbosity=0)
    first = list(
        Ticket.objects.order_by("visit_date", "service_line__prefix", "seq").values_list(
            "priority", "status"
        )[:40]
    )
    call_command("seed_demo", "--days", "1", "--real-clock", "--seed", "3", "--reset", verbosity=0)
    second = list(
        Ticket.objects.order_by("visit_date", "service_line__prefix", "seq").values_list(
            "priority", "status"
        )[:40]
    )
    assert first == second


def test_seed_refuses_to_overwrite_without_reset(seeded):
    with pytest.raises(CommandError, match="--reset"):
        call_command("seed_demo", "--days", "1", "--real-clock", verbosity=0)


def test_seed_refuses_outside_debug(db, settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="--force"):
        call_command("seed_demo", verbosity=0)


def test_every_seeded_ticket_has_a_valid_audit_chain(seeded):
    """The simulation drives the real services, so every ticket's history must be a legal path."""
    from clinic.domain import can_transition

    for ticket in Ticket.objects.prefetch_related("events"):
        events = list(ticket.events.all())
        assert events[0].action == "check_in"
        previous = ""
        for e in events:
            if e.from_status != e.to_status:
                assert e.from_status == previous and (
                    previous == "" or can_transition(previous, e.to_status)
                )
            previous = e.to_status
        assert previous == ticket.status


def test_seeded_audit_events_name_the_staff_member(seeded):
    names = set(TicketEvent.objects.exclude(actor=None).values_list("actor__username", flat=True))
    assert names == {"reception", "clinician"}


def test_seeded_waits_and_services_are_plausible(seeded):
    done = [
        t
        for t in Ticket.objects.filter(status="completed")
        if t.service_duration and t.wait_duration
    ]
    assert done
    assert all(timedelta(minutes=2) < t.service_duration < timedelta(minutes=50) for t in done)
    assert all(t.wait_duration >= timedelta(0) for t in done)


def test_simulate_is_disabled_without_the_dev_clock(db):
    with pytest.raises(CommandError, match="disabled"):
        call_command("simulate")


def test_walkin_plan_is_sorted_and_within_the_window(now):
    plan = engine.walkin_plan(random.Random(1), now, now + timedelta(hours=2))
    assert plan and plan == sorted(plan, key=lambda a: a.at)
    assert all(now <= a.at < now + timedelta(hours=2) for a in plan)
    assert all(a.phone == "" or a.phone.startswith("+254700000") for a in plan)


# --- settings split -----------------------------------------------------------------------------


def load_prod(monkeypatch, **env):
    for key in ("SECRET_KEY", "ALLOWED_HOSTS"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    sys.modules.pop("config.settings.prod", None)
    return importlib.import_module("config.settings.prod")


def test_prod_requires_a_real_secret_key(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY"):
        load_prod(monkeypatch, ALLOWED_HOSTS="example.org")
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY"):
        load_prod(monkeypatch, SECRET_KEY="short", ALLOWED_HOSTS="example.org")


def test_prod_requires_allowed_hosts(monkeypatch):
    with pytest.raises(ImproperlyConfigured, match="ALLOWED_HOSTS"):
        load_prod(monkeypatch, SECRET_KEY="x" * 60)


def test_prod_settings_are_locked_down(monkeypatch):
    prod = load_prod(monkeypatch, SECRET_KEY="k" * 60, ALLOWED_HOSTS="a.example.org, b.example.org")
    assert prod.DEBUG is False and prod.ALLOWED_HOSTS == ["a.example.org", "b.example.org"]
    assert prod.SESSION_COOKIE_SECURE and prod.CSRF_COOKIE_SECURE and prod.SECURE_SSL_REDIRECT
    assert prod.SECURE_HSTS_SECONDS >= 31536000
    assert prod.SIMULATION_CLOCK_ENABLED is False
    assert prod.SECRET_KEY == "k" * 60


def test_dev_settings_are_the_only_ones_with_debug_or_the_sim_clock():
    from config.settings import base, dev

    assert base.SIMULATION_CLOCK_ENABLED is False and not hasattr(base, "DEBUG")
    assert dev.DEBUG is True and dev.SIMULATION_CLOCK_ENABLED is True
