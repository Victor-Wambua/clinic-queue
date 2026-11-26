from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone

from clinic import clock
from clinic.models import SimulationClock, Ticket


def test_clock_is_real_time_when_disabled(db, settings):
    settings.SIMULATION_CLOCK_ENABLED = False
    SimulationClock.objects.create(
        anchor_real=timezone.now(), anchor_virtual=timezone.now() - timedelta(days=3), speed=60
    )
    assert abs(clock.now() - timezone.now()) < timedelta(seconds=2)


def test_virtual_clock_runs_at_the_configured_speed(db, settings):
    settings.SIMULATION_CLOCK_ENABLED = True
    real = timezone.now()
    virtual = real - timedelta(hours=5)
    SimulationClock.objects.create(
        anchor_real=real - timedelta(seconds=30), anchor_virtual=virtual, speed=60
    )
    assert abs((clock.now() - virtual) - timedelta(minutes=30)) < timedelta(seconds=5)


def test_inactive_clock_is_ignored(db, settings):
    settings.SIMULATION_CLOCK_ENABLED = True
    SimulationClock.objects.create(
        anchor_real=timezone.now(), anchor_virtual=timezone.now() - timedelta(days=1), active=False
    )
    assert abs(clock.now() - timezone.now()) < timedelta(seconds=2)


def test_simulate_runs_a_short_compressed_session_and_restores_the_clock(db, settings):
    settings.SIMULATION_CLOCK_ENABLED = True
    settings.DEBUG = True
    call_command("seed_demo", "--days", "0", "--real-clock", verbosity=0)
    before = Ticket.objects.count()
    call_command(
        "simulate", "--minutes", "5", "--speed", "900", "--rate", "6", "--seed", "1", verbosity=0
    )
    assert Ticket.objects.count() > before
    assert not SimulationClock.objects.exists()  # the command leaves no virtual clock behind


def test_reset_clock_flag_removes_the_clock(db, settings):
    settings.SIMULATION_CLOCK_ENABLED = True
    SimulationClock.objects.create(anchor_real=timezone.now(), anchor_virtual=timezone.now())
    call_command("simulate", "--reset-clock", verbosity=0)
    assert not SimulationClock.objects.exists()
