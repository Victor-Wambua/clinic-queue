from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client
from django.utils import timezone

from clinic.domain import QueueRules
from clinic.models import AppointmentSlot, Room, ServiceLine
from clinic.services import notifications, tickets

# A Monday morning in Nairobi. Every service takes `now` explicitly, so tests never sleep.
NOW = timezone.make_aware(datetime(2026, 3, 2, 10, 0))
RULES = QueueRules(starvation_minutes=45, skip_grace_minutes=10, notify_position=3)


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def rules():
    return RULES


@pytest.fixture(autouse=True)
def clean_outbox():
    notifications.MemoryNotifier.outbox.clear()
    yield
    notifications.MemoryNotifier.outbox.clear()


@pytest.fixture
def general(db):
    return ServiceLine.objects.create(
        name="General", prefix="G", default_service_minutes=10, sort_order=0
    )


@pytest.fixture
def maternal(db):
    return ServiceLine.objects.create(
        name="Maternal", prefix="M", default_service_minutes=15, sort_order=1
    )


@pytest.fixture
def room1(general):
    return Room.objects.create(name="Room 1", service_line=general)


@pytest.fixture
def room2(general):
    return Room.objects.create(name="Room 2", service_line=general)


@pytest.fixture
def make_user(db):
    User = get_user_model()

    def make(username: str, role: str | None):
        user = User.objects.create_user(username=username, password="pw-for-tests-only")
        if role:
            user.groups.add(Group.objects.get(name=role))
        return user

    return make


@pytest.fixture
def reception(make_user):
    return make_user("rita", "reception")


@pytest.fixture
def clinician(make_user):
    return make_user("clive", "clinician")


@pytest.fixture
def admin_user(make_user):
    return make_user("ada", "admin")


@pytest.fixture
def login():
    def _login(user) -> Client:
        client = Client(HTTP_HOST="localhost")
        client.force_login(user)
        return client

    return _login


@pytest.fixture
def check_in(general, reception, now):
    """check_in(name, minutes_ago=0, priority='routine', line=None) -> Ticket."""

    def make(name="Patient", minutes_ago=0, priority="routine", line=None, **kwargs):
        return tickets.check_in(
            service_line=line or general,
            patient_name=name,
            priority=priority,
            actor=reception,
            now=now - timedelta(minutes=minutes_ago),
            **kwargs,
        )

    return make


@pytest.fixture
def monday_slot(general):
    """General, Mondays 10:30, capacity 2."""
    return AppointmentSlot.objects.create(
        service_line=general, weekday=0, start_time=time(10, 30), duration_minutes=30, capacity=2
    )
