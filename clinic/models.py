from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from .domain import Priority, Status

phone_validator = RegexValidator(
    r"^(\+?254|0)[17]\d{8}$",
    "Enter a Kenyan mobile number such as 0700 000 001 or +254700000001.",
)


class ServiceLine(models.Model):
    """A queue patients join: General, Maternal, Paediatric... Configurable from the admin."""

    name = models.CharField(max_length=60, unique=True)
    prefix = models.CharField(
        max_length=2,
        unique=True,
        validators=[RegexValidator(r"^[A-Z]{1,2}$", "One or two capital letters.")],
        help_text="Letter(s) on the ticket, e.g. G gives G-014.",
    )
    default_service_minutes = models.PositiveSmallIntegerField(
        default=10,
        validators=[MinValueValidator(1)],
        help_text="Used for wait estimates until enough real consultations have been recorded.",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.prefix})"


class Room(models.Model):
    """A consultation room that serves one service line. Closed rooms are skipped by estimates."""

    name = models.CharField(max_length=60, unique=True)
    service_line = models.ForeignKey(ServiceLine, on_delete=models.PROTECT, related_name="rooms")
    is_open = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Ticket(models.Model):
    service_line = models.ForeignKey(ServiceLine, on_delete=models.PROTECT, related_name="tickets")
    visit_date = models.DateField(db_index=True)
    seq = models.PositiveIntegerField()

    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.ROUTINE)
    is_return = models.BooleanField(default=False, help_text="Return visit for the same problem.")
    is_late = models.BooleanField(default=False, help_text="Booked patient who missed the grace.")

    patient_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=16, blank=True, validators=[phone_validator])

    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING)
    arrived_at = models.DateTimeField(help_text="First check-in. Anti-starvation counts from here.")
    queue_since = models.DateTimeField(help_text="When this ticket took its place in line.")
    room = models.ForeignKey(Room, null=True, blank=True, on_delete=models.SET_NULL)
    called_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    skipped_at = models.DateTimeField(null=True, blank=True)
    recall_count = models.PositiveSmallIntegerField(default=0)
    last_called_at = models.DateTimeField(null=True, blank=True)
    near_notified = models.BooleanField(default=False)

    transferred_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="transfers"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["service_line", "visit_date", "seq"], name="unique_ticket_number_per_day"
            ),
        ]
        indexes = [models.Index(fields=["visit_date", "status"])]
        ordering = ["visit_date", "service_line", "seq"]

    def __str__(self) -> str:
        return self.code

    @property
    def code(self) -> str:
        return f"{self.service_line.prefix}-{self.seq:03d}"

    def waited(self, now) -> timedelta:
        """How long the patient has been in the building without being seen (or so far)."""
        end = self.started_at or now
        return max(end - self.arrived_at, timedelta(0))

    @property
    def wait_duration(self) -> timedelta | None:
        if self.started_at and self.transferred_from_id is None:
            return self.started_at - self.arrived_at
        return None

    @property
    def service_duration(self) -> timedelta | None:
        if self.started_at and self.completed_at:
            return self.completed_at - self.started_at
        return None


class TicketEvent(models.Model):
    """Append-only audit trail: who did what to which ticket, and when."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="events")
    action = models.CharField(max_length=40)
    from_status = models.CharField(max_length=12, blank=True)
    to_status = models.CharField(max_length=12, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    detail = models.CharField(max_length=200, blank=True)
    at = models.DateTimeField()

    class Meta:
        ordering = ["at", "id"]

    def __str__(self) -> str:
        return f"{self.ticket_id} {self.action} @ {self.at:%H:%M:%S}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError("Audit events are append-only and cannot be edited.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Audit events are append-only and cannot be deleted.")


class AppointmentSlot(models.Model):
    """A recurring weekly slot template, e.g. General, Mondays 09:30, 20 minutes, 2 patients."""

    service_line = models.ForeignKey(ServiceLine, on_delete=models.CASCADE, related_name="slots")
    weekday = models.PositiveSmallIntegerField(
        choices=[
            (i, n)
            for i, n in enumerate(
                ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            )
        ]
    )
    start_time = models.TimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=20)
    capacity = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["weekday", "start_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["service_line", "weekday", "start_time"], name="unique_slot_template"
            )
        ]

    def __str__(self) -> str:
        return f"{self.service_line.prefix} {self.get_weekday_display()} {self.start_time:%H:%M}"


class Appointment(models.Model):
    class State(models.TextChoices):
        BOOKED = "booked", "Booked"
        ARRIVED = "arrived", "Arrived"
        NO_SHOW = "no_show", "No-show"
        CANCELLED = "cancelled", "Cancelled"

    slot = models.ForeignKey(AppointmentSlot, on_delete=models.PROTECT, related_name="bookings")
    date = models.DateField(db_index=True)
    # 0..capacity-1. The unique constraint below is what actually prevents double booking.
    slot_index = models.PositiveSmallIntegerField()
    patient_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=16, blank=True, validators=[phone_validator])
    state = models.CharField(max_length=10, choices=State.choices, default=State.BOOKED)
    ticket = models.OneToOneField(
        Ticket, null=True, blank=True, on_delete=models.SET_NULL, related_name="appointment"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "slot__start_time", "slot_index"]
        constraints = [
            models.UniqueConstraint(
                fields=["slot", "date", "slot_index"],
                condition=~Q(state="cancelled"),
                name="no_double_booking",
            )
        ]

    def __str__(self) -> str:
        return f"{self.date} {self.slot.start_time:%H:%M} {self.slot.service_line.prefix}"


class Notification(models.Model):
    """A record of every message the system tried to send (phone numbers stored masked)."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30)
    message = models.CharField(max_length=320)
    to_masked = models.CharField(max_length=20)
    channel = models.CharField(max_length=30)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.kind} to {self.to_masked}"


class SimulationClock(models.Model):
    """Singleton row used only by `manage.py simulate` (development)."""

    anchor_real = models.DateTimeField()
    anchor_virtual = models.DateTimeField()
    speed = models.FloatField(default=60.0)
    active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return f"{self.speed:g}x from {self.anchor_virtual:%Y-%m-%d %H:%M}"
