"""SMS-style notifications behind a small pluggable interface.

Shipped notifiers:
  * ConsoleNotifier       - logs the message (development default)
  * FileNotifier          - appends JSON lines to a file (an "outbox" you can tail or demo from)
  * MemoryNotifier        - keeps messages in a list (used by the test suite)
  * NullNotifier          - discards messages (bulk demo data generation)
  * AfricasTalkingNotifier- adapter shaped like the Africa's Talking bulk SMS endpoint.
                            UNTESTED AGAINST THE LIVE API: it has never sent a real message and
                            is never called by the tests. Verify with a sandbox account first.

Messages never contain a patient's name, only the ticket number.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from django.conf import settings

from ..domain import ordinal
from ..models import Notification, Ticket

logger = logging.getLogger(__name__)


class NotifierError(Exception):
    """A notifier could not deliver a message."""


class Notifier(ABC):
    name = "base"

    @abstractmethod
    def send(self, to: str, message: str) -> None:
        """Deliver `message` to the E.164 number `to`. Raise NotifierError on failure."""


class ConsoleNotifier(Notifier):
    name = "console"

    def send(self, to: str, message: str) -> None:
        logger.info("SMS to %s: %s", mask_phone(to), message)


class FileNotifier(Notifier):
    name = "file"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def send(self, to: str, message: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            record = {"to": mask_phone(to), "message": message}
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError as exc:
            raise NotifierError(str(exc)) from exc


class NullNotifier(Notifier):
    """Drops messages. Used while generating bulk demo data."""

    name = "null"

    def send(self, to: str, message: str) -> None:
        return None


class MemoryNotifier(Notifier):
    name = "memory"
    outbox: list[tuple[str, str]] = []

    def send(self, to: str, message: str) -> None:
        MemoryNotifier.outbox.append((to, message))


class AfricasTalkingNotifier(Notifier):
    """Adapter shaped like Africa's Talking `POST /version1/messaging`.

    UNTESTED AGAINST THE LIVE API. Written from the public documentation; request construction
    is unit-tested for shape, but `send()` has never been run against a real or sandbox account.
    """

    name = "africastalking"
    endpoint = "https://api.africastalking.com/version1/messaging"

    def __init__(self, username: str, api_key: str, sender_id: str = "", timeout: float = 10.0):
        if not username or not api_key:
            raise NotifierError("AT_USERNAME and AT_API_KEY are required for africastalking.")
        self.username, self.api_key, self.sender_id, self.timeout = (
            username,
            api_key,
            sender_id,
            timeout,
        )

    def build_request(self, to: str, message: str) -> urllib.request.Request:
        fields = {"username": self.username, "to": to, "message": message}
        if self.sender_id:
            fields["from"] = self.sender_id
        return urllib.request.Request(
            self.endpoint,
            data=urllib.parse.urlencode(fields).encode(),
            headers={
                "apiKey": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )

    def send(self, to: str, message: str) -> None:  # pragma: no cover - needs the live API
        try:
            with urllib.request.urlopen(self.build_request(to, message), timeout=self.timeout) as r:
                body = json.loads(r.read().decode())
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise NotifierError(f"Africa's Talking request failed: {exc}") from exc
        recipients = body.get("SMSMessageData", {}).get("Recipients", [])
        if not recipients or recipients[0].get("status") != "Success":
            raise NotifierError(f"Africa's Talking rejected the message: {recipients!r}")


def get_notifier() -> Notifier:
    kind = settings.NOTIFIER
    if kind == "console":
        return ConsoleNotifier()
    if kind == "file":
        return FileNotifier(settings.NOTIFIER_FILE)
    if kind == "memory":
        return MemoryNotifier()
    if kind == "null":
        return NullNotifier()
    if kind == "africastalking":
        return AfricasTalkingNotifier(
            settings.AT_USERNAME, settings.AT_API_KEY, settings.AT_SENDER_ID
        )
    raise NotifierError(f"Unknown NOTIFIER '{kind}'.")


# --- helpers -----------------------------------------------------------------------------------


def normalise_phone(raw: str) -> str:
    """'0700 000 001' / '+254 700 000 001' / '254700000001' -> '+254700000001'. '' if blank."""
    digits = re.sub(r"[^\d+]", "", raw or "")
    if not digits:
        return ""
    if digits.startswith("+254"):
        return digits
    if digits.startswith("254"):
        return "+" + digits
    if digits.startswith("0"):
        return "+254" + digits[1:]
    return digits


def mask_phone(phone: str) -> str:
    return f"{phone[:7]}***{phone[-2:]}" if len(phone) >= 10 else "***"


# --- message templates -------------------------------------------------------------------------


def _clinic() -> str:
    return settings.CLINIC_NAME


def issued_message(ticket: Ticket, position: int, wait_minutes: int | None) -> str:
    wait = f" Estimated wait about {wait_minutes} min." if wait_minutes else ""
    return (
        f"{_clinic()}: your ticket is {ticket.code}. "
        f"You are {ordinal(position)} in line.{wait} Please stay nearby."
    )


def position_message(ticket: Ticket, position: int) -> str:
    return (
        f"{_clinic()}: ticket {ticket.code}, you are now {ordinal(position)} in line. "
        "Please come back to the waiting area."
    )


def called_message(ticket: Ticket, room_name: str) -> str:
    return f"{_clinic()}: ticket {ticket.code}, please proceed to {room_name}."


def notify(ticket: Ticket, kind: str, message: str, now: datetime) -> bool:
    """Send `message` if the ticket has a phone number. Failures are logged, never raised."""
    if not ticket.phone:
        return False
    notifier = None
    try:
        notifier = get_notifier()
        notifier.send(ticket.phone, message)
        ok, error = True, ""
    except Exception as exc:
        logger.warning("Notification for %s failed: %s", ticket.code, exc)
        ok, error = False, str(exc)[:200]
    Notification.objects.create(
        ticket=ticket,
        kind=kind,
        message=message,
        to_masked=mask_phone(ticket.phone),
        channel=notifier.name if notifier else settings.NOTIFIER,
        ok=ok,
        error=error,
        created_at=now,
    )
    return ok
