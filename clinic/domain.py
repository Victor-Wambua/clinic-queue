"""Pure queue rules: statuses, legal transitions, priority ordering.

Nothing in this module touches the database, so every rule can be unit-tested with plain values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import models


class Status(models.TextChoices):
    WAITING = "waiting", "Waiting"
    CALLED = "called", "Called"
    IN_SERVICE = "in_service", "In consultation"
    COMPLETED = "completed", "Completed"
    SKIPPED = "skipped", "Skipped (grace period)"
    NO_SHOW = "no_show", "No-show"
    CANCELLED = "cancelled", "Cancelled"
    TRANSFERRED = "transferred", "Transferred"


class Priority(models.TextChoices):
    ROUTINE = "routine", "Routine"
    URGENT = "urgent", "Urgent"
    EMERGENCY = "emergency", "Emergency"


# Lower rank is seen first.
PRIORITY_RANK = {Priority.EMERGENCY: 0, Priority.URGENT: 1, Priority.ROUTINE: 2}

TRANSITIONS: dict[str, frozenset[str]] = {
    Status.WAITING: frozenset({Status.CALLED, Status.CANCELLED, Status.TRANSFERRED}),
    Status.CALLED: frozenset(
        {Status.IN_SERVICE, Status.SKIPPED, Status.CANCELLED, Status.TRANSFERRED}
    ),
    Status.IN_SERVICE: frozenset({Status.COMPLETED, Status.TRANSFERRED}),
    Status.SKIPPED: frozenset({Status.WAITING, Status.NO_SHOW, Status.CANCELLED}),
    Status.COMPLETED: frozenset(),
    Status.NO_SHOW: frozenset(),
    Status.CANCELLED: frozenset(),
    Status.TRANSFERRED: frozenset(),
}

TERMINAL = frozenset(s for s, targets in TRANSITIONS.items() if not targets)
ACTIVE_IN_ROOM = frozenset({Status.CALLED, Status.IN_SERVICE})


class InvalidTransition(Exception):
    """Raised when a ticket is asked to move between two statuses that are not connected."""

    def __init__(self, source: str, target: str):
        self.source, self.target = source, target
        super().__init__(f"A ticket cannot go from '{source}' to '{target}'.")


def can_transition(source: str, target: str) -> bool:
    return target in TRANSITIONS.get(source, frozenset())


def assert_transition(source: str, target: str) -> None:
    if not can_transition(source, target):
        raise InvalidTransition(source, target)


@dataclass(frozen=True)
class QueueRules:
    """Tunable numbers. Read from Django settings in production, constructed directly in tests."""

    starvation_minutes: int = 45
    skip_grace_minutes: int = 10
    notify_position: int = 3
    late_grace_minutes: int = 15
    appointment_no_show_minutes: int = 60
    estimator_window_size: int = 20
    estimator_window_days: int = 7
    estimator_min_samples: int = 5


def effective_rank(
    priority: str, arrived_at: datetime, now: datetime, starvation_minutes: int | None
) -> int:
    """Rank used for ordering. Routine patients waiting too long are bumped up one level.

    Emergencies are never overtaken and nobody is bumped *into* the emergency level; a bumped
    routine patient is treated as urgent, no further.
    """
    rank = PRIORITY_RANK[Priority(priority)]
    if (
        priority == Priority.ROUTINE
        and starvation_minutes
        and now - arrived_at >= timedelta(minutes=starvation_minutes)
    ):
        return PRIORITY_RANK[Priority.URGENT]
    return rank


def queue_sort_key(
    *,
    priority: str,
    arrived_at: datetime,
    queue_since: datetime,
    now: datetime,
    starvation_minutes: int | None,
    pk: int = 0,
) -> tuple[int, datetime, int]:
    """Sort key for the waiting list: effective level, then who has been in line longest."""
    return (effective_rank(priority, arrived_at, now, starvation_minutes), queue_since, pk)


def ordinal(n: int) -> str:
    """1 -> '1st', 2 -> '2nd', 11 -> '11th'."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
