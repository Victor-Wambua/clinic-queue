"""Daily statistics for the admin dashboard and CSV export. Contains no patient names."""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from statistics import median

from django.utils import timezone

from ..domain import Status
from ..models import ServiceLine, Ticket, TicketEvent

OPEN_HOUR, CLOSE_HOUR = 7, 19  # hours shown on the busiest-hours chart


@dataclass
class LineStats:
    line: ServiceLine
    seen: int = 0
    no_shows: int = 0
    median_wait: float | None = None
    median_service: float | None = None


@dataclass
class DayStats:
    day: date
    checked_in: int = 0
    seen: int = 0
    no_shows: int = 0
    cancelled: int = 0
    still_open: int = 0
    median_wait: float | None = None
    median_service: float | None = None
    longest_wait: float | None = None
    no_show_rate: float | None = None
    hourly: list[tuple[int, int]] = field(default_factory=list)
    by_line: list[LineStats] = field(default_factory=list)
    by_priority: dict[str, int] = field(default_factory=dict)
    busiest_hour: int | None = None
    bumped_calls: int = 0


def _minutes(td) -> float:
    return td.total_seconds() / 60


def _med(values: list[float]) -> float | None:
    return float(median(values)) if values else None


def day_stats(day: date) -> DayStats:
    tickets = list(Ticket.objects.filter(visit_date=day).select_related("service_line"))
    stats = DayStats(day=day)
    # A transferred ticket is a continuation of one visit, so count each visit once.
    visits = [t for t in tickets if t.transferred_from_id is None]
    stats.checked_in = len(visits)
    counts = Counter(t.status for t in tickets)
    stats.seen = counts[Status.COMPLETED]
    stats.no_shows = counts[Status.NO_SHOW]
    stats.cancelled = counts[Status.CANCELLED]
    stats.still_open = sum(
        counts[s] for s in (Status.WAITING, Status.CALLED, Status.IN_SERVICE, Status.SKIPPED)
    )
    resolved = stats.seen + stats.no_shows
    stats.no_show_rate = stats.no_shows / resolved if resolved else None

    waits = [_minutes(t.wait_duration) for t in tickets if t.wait_duration is not None]
    services = [_minutes(t.service_duration) for t in tickets if t.service_duration is not None]
    stats.median_wait, stats.median_service = _med(waits), _med(services)
    stats.longest_wait = max(waits) if waits else None

    hours = Counter(timezone.localtime(t.arrived_at).hour for t in visits)
    stats.hourly = [(h, hours.get(h, 0)) for h in range(OPEN_HOUR, CLOSE_HOUR)]
    if hours:
        stats.busiest_hour = max(hours, key=lambda h: (hours[h], -h))

    stats.by_priority = dict(Counter(t.priority for t in visits))

    # Calls where the anti-starvation rule changed who was next (recorded on the audit trail).
    stats.bumped_calls = TicketEvent.objects.filter(
        action="call", detail__startswith="Waited", ticket__visit_date=day
    ).count()

    for line in ServiceLine.objects.all():
        line_tickets = [t for t in tickets if t.service_line_id == line.pk]
        ls = LineStats(line=line)
        ls.seen = sum(1 for t in line_tickets if t.status == Status.COMPLETED)
        ls.no_shows = sum(1 for t in line_tickets if t.status == Status.NO_SHOW)
        ls.median_wait = _med(
            [_minutes(t.wait_duration) for t in line_tickets if t.wait_duration is not None]
        )
        ls.median_service = _med(
            [_minutes(t.service_duration) for t in line_tickets if t.service_duration is not None]
        )
        if line_tickets:
            stats.by_line.append(ls)
    return stats


def tickets_csv(day: date) -> str:
    """One row per ticket. Deliberately excludes names and phone numbers."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "date", "ticket", "service_line", "priority", "return_visit", "late_booking",
            "status", "checked_in", "called", "consultation_start", "completed",
            "wait_minutes", "service_minutes",
        ]
    )  # fmt: skip

    def hhmm(value):
        return timezone.localtime(value).strftime("%H:%M:%S") if value else ""

    for t in Ticket.objects.filter(visit_date=day).select_related("service_line"):
        wait = t.wait_duration
        service = t.service_duration
        writer.writerow(
            [
                day.isoformat(),
                t.code,
                t.service_line.name,
                t.priority,
                "yes" if t.is_return else "no",
                "yes" if t.is_late else "no",
                t.status,
                hhmm(t.arrived_at),
                hhmm(t.called_at),
                hhmm(t.started_at),
                hhmm(t.completed_at),
                f"{_minutes(wait):.1f}" if wait is not None else "",
                f"{_minutes(service):.1f}" if service is not None else "",
            ]
        )
    return out.getvalue()


def bar_chart(hourly: list[tuple[int, int]], width: int = 960, height: int = 260) -> dict:
    """Geometry for an inline SVG bar chart (no JS library). Returns plain numbers for the template."""
    left, right, top, bottom = 36, 8, 12, 28
    plot_w, plot_h = width - left - right, height - top - bottom
    peak = max((n for _, n in hourly), default=0)
    axis_max = max(4, ((peak + 3) // 4) * 4)  # round up to a multiple of 4
    slot = plot_w / max(len(hourly), 1)
    bar_w = slot * 0.66
    bars = []
    for i, (hour, n) in enumerate(hourly):
        h = plot_h * n / axis_max
        bars.append(
            {
                "x": round(left + i * slot + (slot - bar_w) / 2, 1),
                "y": round(top + plot_h - h, 1),
                "w": round(bar_w, 1),
                "h": round(h, 1),
                "label_x": round(left + i * slot + slot / 2, 1),
                "hour": f"{hour:02d}",
                "n": n,
                "peak": n == peak and n > 0,
            }
        )
    ticks = [
        {"y": round(top + plot_h - plot_h * v / axis_max, 1), "v": v}
        for v in range(0, axis_max + 1, axis_max // 4)
    ]
    return {
        "width": width, "height": height, "left": left, "right": width - right,
        "label_y": height - 8, "bars": bars, "ticks": ticks,
    }  # fmt: skip
