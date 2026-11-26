import json
import urllib.parse
from datetime import timedelta

import pytest

from clinic.models import Notification
from clinic.services import notifications, tickets


def outbox():
    return list(notifications.MemoryNotifier.outbox)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0700 000 001", "+254700000001"),
        ("+254 700 000 001", "+254700000001"),
        ("254700000001", "+254700000001"),
        ("0100-000-001", "+254100000001"),
        ("", ""),
        (None, ""),
    ],
)
def test_phone_normalisation(raw, expected):
    assert notifications.normalise_phone(raw) == expected


def test_check_in_with_a_phone_sends_one_ticket_sms(check_in):
    t = check_in("a", phone="0700 000 001")
    assert t.phone == "+254700000001"
    sent = outbox()
    assert len(sent) == 1 and sent[0][0] == "+254700000001"
    assert "G-001" in sent[0][1] and "1st in line" in sent[0][1]


def test_no_phone_means_no_sms_and_no_log_row(check_in):
    t = check_in("a")
    assert outbox() == [] and not t.notifications.exists()


def test_ticket_sms_includes_the_estimate_when_there_is_one(general, room1, check_in, now):
    check_in("first", minutes_ago=5)
    check_in("second", minutes_ago=3)
    check_in("third", minutes_ago=2, phone="0700000003")
    assert "3rd in line" in outbox()[-1][1] and "Estimated wait" in outbox()[-1][1]


def test_notification_failure_never_breaks_check_in(monkeypatch, check_in):
    class Broken(notifications.Notifier):
        name = "broken"

        def send(self, to, message):
            raise notifications.NotifierError("gateway down")

    monkeypatch.setattr(notifications, "get_notifier", Broken)
    t = check_in("a", phone="0700000001")
    row = t.notifications.get()
    assert t.pk and row.ok is False and "gateway down" in row.error


def test_third_in_line_message_is_sent_once(general, room1, check_in, clinician, now, rules):
    for i in range(5):
        check_in(f"p{i}", minutes_ago=20 - i, phone=f"07000000{i:02d}")
    notifications.MemoryNotifier.outbox.clear()
    tickets.call_next(
        room1, actor=clinician, now=now, rules=rules
    )  # 1st called; p1 now 1st ... p3 3rd
    kinds = list(Notification.objects.order_by("id").values_list("kind", flat=True))
    assert kinds.count("position") == 1
    position_msg = [m for _, m in outbox() if "now 3rd in line" in m]
    assert len(position_msg) == 1
    # Next call: someone new reaches 3rd place, but nobody is told twice
    current = tickets.Ticket.objects.get(status="called")
    tickets.complete(tickets.start(current, actor=clinician, now=now), actor=clinician, now=now)
    tickets.call_next(room1, actor=clinician, now=now + timedelta(minutes=1), rules=rules)
    notified = list(
        Notification.objects.filter(kind="position").values_list("ticket_id", flat=True)
    )
    assert len(notified) == 2 and len(set(notified)) == 2


def test_called_message_names_the_room(room1, check_in, clinician, now, rules):
    check_in("a", phone="0700000001")
    notifications.MemoryNotifier.outbox.clear()
    tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    assert any("please proceed to Room 1" in m for _, m in outbox())


def test_recall_sends_the_call_message_again(room1, check_in, clinician, now, rules):
    check_in("a", phone="0700000001")
    t = tickets.call_next(room1, actor=clinician, now=now, rules=rules)
    notifications.MemoryNotifier.outbox.clear()
    tickets.recall(t, actor=clinician, now=now)
    assert len(outbox()) == 1 and "Room 1" in outbox()[0][1]


# --- notifier implementations ------------------------------------------------------------------


def test_file_notifier_appends_json_lines(tmp_path):
    path = tmp_path / "out" / "sms.jsonl"
    notifier = notifications.FileNotifier(path)
    notifier.send("+254700000001", "hello")
    notifier.send("+254700000002", "again")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [r["message"] for r in rows] == ["hello", "again"]
    assert rows[0]["to"] == "+254700***01"  # the outbox masks numbers too


def test_file_notifier_wraps_os_errors(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(notifications.NotifierError):
        notifications.FileNotifier(blocker / "sub" / "sms.jsonl").send("+254700000001", "x")


def test_console_notifier_logs_masked(caplog):
    with caplog.at_level("INFO"):
        notifications.ConsoleNotifier().send("+254700000001", "hi there")
    assert "hi there" in caplog.text and "+254700000001" not in caplog.text


@pytest.mark.parametrize(
    ("setting", "cls"),
    [
        ("console", notifications.ConsoleNotifier),
        ("memory", notifications.MemoryNotifier),
        ("null", notifications.NullNotifier),
    ],
)
def test_factory_picks_the_configured_notifier(settings, setting, cls):
    settings.NOTIFIER = setting
    assert isinstance(notifications.get_notifier(), cls)


def test_factory_builds_file_notifier_from_settings(settings, tmp_path):
    settings.NOTIFIER, settings.NOTIFIER_FILE = "file", str(tmp_path / "x.jsonl")
    assert isinstance(notifications.get_notifier(), notifications.FileNotifier)


def test_unknown_notifier_is_an_error(settings):
    settings.NOTIFIER = "carrier-pigeon"
    with pytest.raises(notifications.NotifierError):
        notifications.get_notifier()


def test_africas_talking_needs_credentials(settings):
    settings.NOTIFIER, settings.AT_USERNAME, settings.AT_API_KEY = "africastalking", "", ""
    with pytest.raises(notifications.NotifierError):
        notifications.get_notifier()


def test_africas_talking_request_shape_only():
    """Shape of the HTTP request only. send() is never called: the adapter is untested live."""
    notifier = notifications.AfricasTalkingNotifier("sandbox", "not-a-real-key", sender_id="CLINIC")
    request = notifier.build_request("+254700000001", "Ticket G-001")
    assert request.full_url == "https://api.africastalking.com/version1/messaging"
    assert request.get_method() == "POST"
    assert request.get_header("Apikey") == "not-a-real-key"
    fields = urllib.parse.parse_qs(request.data.decode())
    assert fields == {
        "username": ["sandbox"],
        "to": ["+254700000001"],
        "message": ["Ticket G-001"],
        "from": ["CLINIC"],
    }
