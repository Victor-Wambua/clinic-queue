from django.contrib import admin

from . import models


@admin.register(models.ServiceLine)
class ServiceLineAdmin(admin.ModelAdmin):
    list_display = ("name", "prefix", "default_service_minutes", "sort_order", "is_active")
    list_editable = ("sort_order", "is_active")


@admin.register(models.Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("name", "service_line", "is_open")


@admin.register(models.AppointmentSlot)
class AppointmentSlotAdmin(admin.ModelAdmin):
    list_display = ("service_line", "weekday", "start_time", "duration_minutes", "capacity")
    list_filter = ("service_line", "weekday")


class TicketEventInline(admin.TabularInline):
    model = models.TicketEvent
    extra = 0
    can_delete = False
    readonly_fields = ("action", "from_status", "to_status", "actor", "detail", "at")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(models.Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("__str__", "visit_date", "priority", "status", "arrived_at")
    list_filter = ("visit_date", "service_line", "status", "priority")
    inlines = [TicketEventInline]


@admin.register(models.Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("__str__", "state", "slot_index")
    list_filter = ("date", "state")
