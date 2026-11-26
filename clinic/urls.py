from django.contrib.auth import views as auth_views
from django.urls import path

from .views import auth_views as home_views
from .views import board, clinician, dashboard, reception

urlpatterns = [
    path("", home_views.home, name="home"),
    path("healthz/", home_views.healthz, name="healthz"),
    path(
        "login/",
        auth_views.LoginView.as_view(template_name="registration/login.html"),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    # Public display board (ticket numbers only)
    path("board/", board.board, name="board"),
    path("board/panel/", board.board_panel, name="board_panel"),
    # Reception
    path("reception/", reception.index, name="reception"),
    path("reception/queue/", reception.queue_partial, name="reception_queue"),
    path("reception/check-in/", reception.check_in, name="check_in"),
    path("reception/ticket/<int:pk>/", reception.ticket_slip, name="ticket_slip"),
    path("reception/ticket/<int:pk>/cancel/", reception.cancel_ticket, name="ticket_cancel"),
    path("reception/ticket/<int:pk>/rejoin/", reception.rejoin_ticket, name="ticket_rejoin"),
    path("reception/ticket/<int:pk>/priority/", reception.priority_ticket, name="ticket_priority"),
    path("reception/appointments/", reception.appointment_list, name="appointments"),
    path("reception/appointments/slots/", reception.slot_picker, name="slot_picker"),
    path("reception/appointments/book/", reception.book_appointment, name="appointment_book"),
    path(
        "reception/appointments/<int:pk>/arrived/",
        reception.appointment_arrived,
        name="appointment_arrived",
    ),
    path(
        "reception/appointments/<int:pk>/cancel/",
        reception.appointment_cancel,
        name="appointment_cancel",
    ),
    # Clinician console
    path("clinician/", clinician.console, name="clinician"),
    path("clinician/queue/", clinician.queue_partial, name="clinician_queue"),
    path("clinician/panel/", clinician.panel_partial, name="clinician_panel"),
    path("clinician/room/<int:room_id>/call-next/", clinician.call_next, name="call_next"),
    path("clinician/room/<int:room_id>/toggle/", clinician.toggle_room, name="room_toggle"),
    path("clinician/ticket/<int:pk>/start/", clinician.start_ticket, name="ticket_start"),
    path("clinician/ticket/<int:pk>/complete/", clinician.complete_ticket, name="ticket_complete"),
    path("clinician/ticket/<int:pk>/recall/", clinician.recall_ticket, name="ticket_recall"),
    path("clinician/ticket/<int:pk>/skip/", clinician.skip_ticket, name="ticket_skip"),
    path("clinician/ticket/<int:pk>/rejoin/", clinician.rejoin_ticket, name="clinician_rejoin"),
    path("clinician/ticket/<int:pk>/transfer/", clinician.transfer_ticket, name="ticket_transfer"),
    # Admin
    path("dashboard/", dashboard.dashboard, name="dashboard"),
    path("dashboard/export.csv", dashboard.export_csv, name="export_csv"),
    path("dashboard/ticket/<int:pk>/", dashboard.ticket_audit, name="ticket_audit"),
]
