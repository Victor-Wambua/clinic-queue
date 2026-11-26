"""One place to ask "what time is it?".

Normally this is just `timezone.now()`. In development, `manage.py simulate` stores a virtual
clock in the database so the board, reception and clinician screens (separate processes) all
see the same compressed time. It is hard-disabled unless SIMULATION_CLOCK_ENABLED is set.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.conf import settings
from django.utils import timezone


def now() -> datetime:
    real = timezone.now()
    if not getattr(settings, "SIMULATION_CLOCK_ENABLED", False):
        return real
    from .models import SimulationClock

    clock = SimulationClock.objects.filter(pk=1, active=True).first()
    if clock is None:
        return real
    elapsed = (real - clock.anchor_real).total_seconds() * clock.speed
    return clock.anchor_virtual + timedelta(seconds=elapsed)


def today() -> date:
    return timezone.localtime(now()).date()
