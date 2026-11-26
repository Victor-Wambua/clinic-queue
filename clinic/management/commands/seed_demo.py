"""Create a realistic synthetic clinic: service lines, rooms, slots, staff, and a busy morning."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.test import override_settings
from django.utils import timezone

from clinic import clock
from clinic.demo import engine
from clinic.models import (
    Appointment,
    AppointmentSlot,
    Notification,
    Room,
    ServiceLine,
    SimulationClock,
    Ticket,
)
from clinic.services import appointments, tickets

DEMO_PASSWORD = "clinic-demo"  # synthetic demo accounts only; never used outside seed data

LINES = [
    ("General", "G", 9, 0),
    ("Maternal", "M", 12, 1),
    ("Paediatric", "P", 9, 2),
]
ROOMS = [
    ("Room 1", "G"),
    ("Room 2", "G"),
    ("Room 3", "M"),
    ("Room 4", "P"),
]
SLOT_CAPACITY = {"G": 2, "M": 1, "P": 1}


def aware(day: date, at: time) -> datetime:
    return timezone.make_aware(datetime.combine(day, at))


class Command(BaseCommand):
    help = "Generate synthetic demo data, including a simulated busy morning (development only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset", action="store_true", help="Delete existing queue data first."
        )
        parser.add_argument("--days", type=int, default=6, help="Past days of history (default 6).")
        parser.add_argument("--seed", type=int, default=7, help="Random seed (default 7).")
        parser.add_argument(
            "--real-clock",
            action="store_true",
            help="Keep the real clock instead of pinning 'now' to 10:40 on the busy morning.",
        )
        parser.add_argument("--force", action="store_true", help="Allow when DEBUG is off.")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError(
                "seed_demo creates demo accounts with a known password. Use --force to override."
            )
        if Ticket.objects.exists() and not opts["reset"]:
            raise CommandError("Queue data already exists. Re-run with --reset to start over.")
        if opts["reset"]:
            self._wipe()
        rng = random.Random(opts["seed"])
        reception, clinician = self._create_staff()
        self._create_structure()

        use_clock = settings.SIMULATION_CLOCK_ENABLED and not opts["real_clock"]
        today = timezone.localdate()
        # The virtual "now" for today: a busy mid-morning, so the demo never opens on an empty clinic.
        now = aware(today, time(10, 40)) if use_clock else timezone.now()

        with override_settings(NOTIFIER="null"):
            for offset in range(opts["days"], 0, -1):
                self._simulate_past_day(rng, today - timedelta(days=offset), reception, clinician)
            self._simulate_today(rng, today, now, reception, clinician)

        if use_clock:
            SimulationClock.objects.update_or_create(
                pk=1,
                defaults={
                    "anchor_real": timezone.now(),
                    "anchor_virtual": now,
                    "speed": 1.0,
                    "active": True,
                },
            )
            self.stdout.write(
                f"Clock pinned to {timezone.localtime(now):%H:%M} today and running in real time."
            )
        self._summary()

    # -- setup --------------------------------------------------------------------------------

    def _wipe(self):
        Notification.objects.all().delete()
        Appointment.objects.all().delete()
        Ticket.objects.all().update(transferred_from=None)
        Ticket.objects.all().delete()
        SimulationClock.objects.all().delete()

    def _create_staff(self):
        User = get_user_model()
        made = {}
        for username, role, superuser in [
            ("reception", "reception", False),
            ("clinician", "clinician", False),
            ("admin", "admin", True),
        ]:
            user, _ = User.objects.get_or_create(username=username)
            user.set_password(DEMO_PASSWORD)  # re-seeding always restores the known demo state
            user.is_staff = user.is_superuser = superuser
            user.save()
            user.groups.add(Group.objects.get_or_create(name=role)[0])
            made[username] = user
        return made["reception"], made["clinician"]

    def _create_structure(self):
        lines = {}
        for name, prefix, minutes, order in LINES:
            lines[prefix], _ = ServiceLine.objects.update_or_create(
                prefix=prefix,
                defaults={
                    "name": name,
                    "default_service_minutes": minutes,
                    "sort_order": order,
                    "is_active": True,
                },
            )
        for name, prefix in ROOMS:
            Room.objects.update_or_create(
                name=name, defaults={"service_line": lines[prefix], "is_open": True}
            )
        for prefix, line in lines.items():
            for weekday in range(7):
                minute = 8 * 60 + 30
                while minute <= 15 * 60 + 30:
                    AppointmentSlot.objects.get_or_create(
                        service_line=line,
                        weekday=weekday,
                        start_time=time(minute // 60, minute % 60),
                        defaults={"duration_minutes": 30, "capacity": SLOT_CAPACITY[prefix]},
                    )
                    minute += 30

    # -- simulation ---------------------------------------------------------------------------

    def _book_day(self, rng, day: date, *, book_from: datetime, until: datetime | None = None):
        """Pre-book roughly 55 percent of each slot's capacity with fake patients."""
        booked = []
        for slot in AppointmentSlot.objects.select_related("service_line").filter(
            weekday=day.weekday()
        ):
            if until and appointments.slot_start(slot, day) > until:
                continue
            for _ in range(slot.capacity):
                if rng.random() < 0.55:
                    booked.append(
                        appointments.book(
                            slot,
                            day,
                            patient_name=engine.fake_name(rng),
                            phone=engine.fake_phone(rng) if rng.random() < 0.7 else "",
                            now=book_from,
                        )
                    )
        return booked

    def _simulate_past_day(self, rng, day: date, reception, clinician):
        opens, closes = aware(day, time(8, 0)), aware(day, time(16, 45))
        scale = 0.5 if day.weekday() >= 5 else 0.8
        arrivals = engine.walkin_plan(rng, opens, closes, rate_scale=scale)
        booked = self._book_day(rng, day, book_from=opens - timedelta(days=1))
        arrivals += engine.appointment_plan(rng, booked)
        sim = engine.DaySimulator(
            rng=rng,
            arrivals=sorted(arrivals, key=lambda a: a.at),
            reception=reception,
            clinician=clinician,
        )
        sim.advance_to(None)
        tickets.expire_skipped(closes + timedelta(hours=3))
        appointments.sweep_no_shows(closes + timedelta(hours=3))

    def _simulate_today(self, rng, today: date, now: datetime, reception, clinician):
        window_start = now - timedelta(hours=3)
        # A busy morning: the rate table peaks at 9-11 and a little extra pressure on General.
        arrivals = engine.walkin_plan(rng, window_start, now, rate_scale=1.15)
        booked = self._book_day(
            rng, today, book_from=window_start - timedelta(days=1), until=now + timedelta(hours=5)
        )
        arrivals += engine.appointment_plan(rng, booked)
        sim = engine.DaySimulator(
            rng=rng,
            arrivals=sorted(arrivals, key=lambda a: a.at),
            reception=reception,
            clinician=clinician,
        )
        sim.advance_to(now)
        tickets.expire_skipped(now)

    def _summary(self):
        day = clock.today()
        today_tickets = Ticket.objects.filter(visit_date=day)
        waiting = today_tickets.filter(status="waiting").count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {Ticket.objects.count()} tickets across {Ticket.objects.values('visit_date').distinct().count()} days; "
                f"today: {today_tickets.count()} checked in, {waiting} waiting."
            )
        )
        self.stdout.write(f"Demo logins (password '{DEMO_PASSWORD}'): reception, clinician, admin")
