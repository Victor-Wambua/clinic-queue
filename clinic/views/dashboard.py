from __future__ import annotations

from datetime import date, timedelta

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .. import clock
from ..models import Ticket
from ..permissions import roles_required
from ..services import stats

admin_only = roles_required("admin")


def _day(raw: str | None) -> date:
    try:
        return date.fromisoformat(raw) if raw else clock.today()
    except ValueError:
        return clock.today()


def _fmt(minutes: float | None) -> str:
    return "n/a" if minutes is None else f"{minutes:.0f} min"


@admin_only
def dashboard(request):
    day = _day(request.GET.get("date"))
    s = stats.day_stats(day)
    tickets = (
        Ticket.objects.filter(visit_date=day)
        .select_related("service_line")
        .order_by("-arrived_at")[:12]
    )
    chart = stats.bar_chart(s.hourly)
    peak_label = f"{s.busiest_hour:02d}:00" if s.busiest_hour is not None else "n/a"
    return render(
        request,
        "clinic/dashboard.html",
        {
            "s": s,
            "day": day,
            "prev_day": day - timedelta(days=1),
            "next_day": day + timedelta(days=1) if day < clock.today() else None,
            "is_today": day == clock.today(),
            "chart": chart,
            "peak_label": peak_label,
            "median_wait": _fmt(s.median_wait),
            "median_service": _fmt(s.median_service),
            "longest_wait": _fmt(s.longest_wait),
            "no_show_pct": "n/a" if s.no_show_rate is None else f"{s.no_show_rate * 100:.0f}%",
            "recent": tickets,
            "chart_summary": ", ".join(f"{h:02d}:00 {n}" for h, n in s.hourly if n)
            or "no check-ins",
        },
    )


@admin_only
def export_csv(request):
    day = _day(request.GET.get("date"))
    response = HttpResponse(stats.tickets_csv(day), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="clinic-queue-{day.isoformat()}.csv"'
    return response


@admin_only
def ticket_audit(request, pk):
    ticket = get_object_or_404(Ticket.objects.select_related("service_line"), pk=pk)
    events = ticket.events.select_related("actor")
    return render(
        request,
        "clinic/ticket_audit.html",
        {
            "ticket": ticket,
            "events": [{"event": e, "at": timezone.localtime(e.at)} for e in events],
        },
    )
