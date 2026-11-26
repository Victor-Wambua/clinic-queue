"""Wait-time estimation. Pure functions, no database.

Why medians: consultation lengths are skewed. One complicated case that runs 50 minutes drags
a mean far above what the next patient will experience; the median barely moves. When there is
little data we lean on the configured default rather than trusting two or three samples.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from statistics import median

# Durations outside this range are almost always a forgotten "complete" tap or an accidental
# double tap, not a real consultation, so they are ignored.
MIN_PLAUSIBLE_MINUTES = 1.0
MAX_PLAUSIBLE_MINUTES = 180.0


@dataclass(frozen=True)
class ServiceTime:
    minutes: float
    samples: int
    source: str  # "recent" | "blended" | "default"


def clean_durations(minutes: list[float]) -> list[float]:
    return [m for m in minutes if MIN_PLAUSIBLE_MINUTES <= m <= MAX_PLAUSIBLE_MINUTES]


def typical_service_time(
    recent_minutes: list[float], default_minutes: float, min_samples: int
) -> ServiceTime:
    """Rolling median of recent consultations, shrunk towards the default when data is thin.

    - no usable samples: the configured default
    - fewer than `min_samples`: a blend, weighted by how many samples we have
    - otherwise: the median of the samples
    """
    samples = clean_durations(recent_minutes)
    n = len(samples)
    if n == 0:
        return ServiceTime(float(default_minutes), 0, "default")
    observed = float(median(samples))
    if n >= min_samples:
        return ServiceTime(observed, n, "recent")
    weight = n / min_samples
    return ServiceTime(weight * observed + (1 - weight) * default_minutes, n, "blended")


def estimate_wait_minutes(
    ahead: int, open_rooms: int, busy_rooms: int, service_minutes: float
) -> float | None:
    """Minutes until a patient with `ahead` people in front of them reaches a room.

    Each open room is a server. Free rooms are available now; a busy room is assumed to be
    half-way through its consultation. People ahead take the earliest available room in turn.
    Returns None when no room is open, because any number would be a guess.
    """
    if open_rooms <= 0:
        return None
    busy = min(max(busy_rooms, 0), open_rooms)
    available = [0.0] * (open_rooms - busy) + [service_minutes / 2] * busy
    heapq.heapify(available)
    for _ in range(max(ahead, 0)):
        heapq.heappush(available, heapq.heappop(available) + service_minutes)
    return heapq.heappop(available)


def round_for_display(minutes: float | None, step: int = 5) -> int | None:
    """Round to the nearest `step` minutes. Precision we do not have should not be shown."""
    if minutes is None:
        return None
    return int(step * round(minutes / step))
