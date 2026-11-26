"""Run a time-compressed stream of arrivals so the board and consoles move on their own."""

from __future__ import annotations

import random
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from clinic import clock
from clinic.demo import engine
from clinic.models import Room, SimulationClock


class Command(BaseCommand):
    help = "Time-compressed simulation of a clinic morning (development only). Ctrl-C to stop."

    def add_arguments(self, parser):
        parser.add_argument(
            "--speed",
            type=float,
            default=60.0,
            help="Simulated seconds per real second (default 60).",
        )
        parser.add_argument(
            "--minutes", type=int, default=180, help="Simulated minutes of arrivals (default 180)."
        )
        parser.add_argument(
            "--rate", type=float, default=1.0, help="Arrival-rate multiplier (default 1.0)."
        )
        parser.add_argument("--seed", type=int, default=None, help="Random seed.")
        parser.add_argument(
            "--reset-clock", action="store_true", help="Remove the simulation clock and exit."
        )

    def handle(self, *args, **opts):
        if not settings.SIMULATION_CLOCK_ENABLED:
            raise CommandError(
                "The simulation clock is disabled in these settings (development only)."
            )
        if opts["reset_clock"]:
            SimulationClock.objects.all().delete()
            self.stdout.write("Simulation clock removed; screens use the real time again.")
            return
        if not Room.objects.exists():
            raise CommandError("No rooms found. Run `python manage.py seed_demo` first.")
        User = get_user_model()
        reception = User.objects.filter(username="reception").first()
        clinician = User.objects.filter(username="clinician").first()
        rng = random.Random(opts["seed"])

        existing = SimulationClock.objects.filter(pk=1).first()
        start = clock.now()
        end = start + timedelta(minutes=opts["minutes"])
        SimulationClock.objects.update_or_create(
            pk=1,
            defaults={
                "anchor_real": timezone.now(),
                "anchor_virtual": start,
                "speed": opts["speed"],
                "active": True,
            },
        )
        self.stdout.write(
            f"Simulating {opts['minutes']} minutes starting {timezone.localtime(start):%H:%M} at {opts['speed']:g}x. "
            "Open /board/ to watch. Ctrl-C to stop."
        )
        arrivals = engine.walkin_plan(rng, start, end, rate_scale=opts["rate"])
        sim = engine.DaySimulator(
            rng=rng, arrivals=arrivals, reception=reception, clinician=clinician
        )
        sim.adopt_existing(start)
        try:
            while True:
                now = clock.now()
                sim.advance_to(now)
                if now >= end and sim.next_event_time is None:
                    break
                time.sleep(0.5)
        except KeyboardInterrupt:
            self.stdout.write("Stopped.")
        finally:
            self._restore_clock(existing)

    def _restore_clock(self, existing):
        """Leave the clock as we found it: removed, or running in real time from where it got to."""
        if existing is None:
            SimulationClock.objects.all().delete()
            return
        SimulationClock.objects.filter(pk=1).update(
            anchor_real=timezone.now(), anchor_virtual=clock.now(), speed=1.0
        )
