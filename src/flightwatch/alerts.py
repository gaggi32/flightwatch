"""Desktop (tray toast) and phone (ntfy.sh) notifications (SPEC 6).

The checker stores alerts with status "pending" (or "held" during quiet
hours). ``deliver`` sends the pending ones to ntfy, marks them delivered and
returns them so the caller can show desktop toasts. ``release_held`` turns
the alerts held during quiet hours into one summary afterwards.

No Qt here: the desktop toast is shown by whatever implements ``DesktopSink``
(the tray icon in ``ui/tray.py``). ntfy messages are published as JSON so
titles with non-ASCII text (arrows, accents) survive; the JSON ``click``
field is the same as ntfy's Click header.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

from flightwatch import db
from flightwatch.config import Settings
from flightwatch.scheduler import in_quiet_hours

log = logging.getLogger(__name__)

NTFY_TIMEOUT = 15.0
SUMMARY_MAX_LINES = 8
_TOPIC_RE = re.compile(r"^[-_A-Za-z0-9]{1,64}$")
_ERROR_RULES = {"quota_low", "quota_exhausted", "invalid_key", "failures"}


class DesktopSink(Protocol):
    """Shows a desktop toast. ``watch_id`` is opened when the toast is clicked."""

    def show_alert(self, title: str, message: str, watch_id: int | None = None) -> None: ...


class NtfyError(Exception):
    """Sending to ntfy failed. The message never contains more than the server's host."""


@dataclass(frozen=True)
class Notice:
    """One thing to show on the desktop (an alert or a quiet-hours summary)."""

    title: str
    message: str
    watch_id: int | None = None
    url: str | None = None


@dataclass
class DeliveryResult:
    notices: list[Notice] = field(default_factory=list)
    delivered_ids: list[int] = field(default_factory=list)
    ntfy_errors: list[str] = field(default_factory=list)


# --- ntfy ----------------------------------------------------------------------


def valid_topic(topic: str) -> bool:
    return bool(_TOPIC_RE.match(topic.strip()))


def ntfy_payload(
    settings: Settings, title: str, message: str, url: str | None, *, error: bool = False
) -> dict[str, Any]:
    """JSON body for ntfy's publish endpoint (POST to the server root)."""
    payload: dict[str, Any] = {
        "topic": settings.ntfy_topic.strip(),
        "title": title,
        "message": message,
        "tags": ["warning"] if error else ["airplane"],
        "priority": 3 if error else 4,
    }
    if url:
        payload["click"] = url
        payload["actions"] = [{"action": "view", "label": "Open Google Flights", "url": url}]
    return payload


def send_ntfy(
    settings: Settings,
    title: str,
    message: str,
    url: str | None = None,
    *,
    error: bool = False,
    http: httpx.Client | None = None,
) -> None:
    """Publish one message to the user's ntfy topic. Raises NtfyError on failure."""
    topic = settings.ntfy_topic.strip()
    if not valid_topic(topic):
        raise NtfyError("The ntfy topic may only use letters, digits, - and _ (max 64).")
    server = settings.ntfy_server
    host = httpx.URL(server).host or server
    client = http or httpx.Client(timeout=NTFY_TIMEOUT)
    try:
        response = client.post(
            server + "/", json=ntfy_payload(settings, title, message, url, error=error)
        )
    except httpx.TimeoutException:
        raise NtfyError(f"ntfy server {host} did not answer in time.") from None
    except httpx.HTTPError:
        raise NtfyError(f"Could not reach the ntfy server {host}.") from None
    finally:
        if http is None:
            client.close()
    if response.status_code >= 400:
        raise NtfyError(f"ntfy server {host} refused the message (HTTP {response.status_code}).")


def send_test_ntfy(settings: Settings, http: httpx.Client | None = None) -> None:
    """The "Send test alert" button for the phone channel."""
    send_ntfy(
        settings,
        "FlightWatch test alert",
        "Phone alerts work. You will get price alerts here.",
        "https://www.google.com/travel/flights",
        http=http,
    )


# --- delivering stored alerts ----------------------------------------------------


def _send_phone(
    settings: Settings, title: str, message: str, url: str | None, error: bool, http: Any
) -> str | None:
    if not settings.ntfy_topic.strip():
        return None
    try:
        send_ntfy(settings, title, message, url, error=error, http=http)
    except NtfyError as exc:
        log.warning("ntfy: %s", exc)
        return str(exc)
    return None


def group(alerts: list[db.Alert]) -> list[list[db.Alert]]:
    """Alerts from the same check with the same title become one notification.

    One check can fire several rules (target, drop, new low...); the user gets
    one toast and one phone message listing the reasons, while the history
    keeps every alert. Order is kept (oldest first).
    """
    groups: dict[tuple[object, ...], list[db.Alert]] = {}
    for alert in alerts:
        key = (alert.check_id, alert.title) if alert.check_id is not None else ("id", alert.id)
        groups.setdefault(key, []).append(alert)
    return list(groups.values())


def combine(alerts: list[db.Alert]) -> Notice:
    """One notice for a group: every headline, then the shared detail line."""
    first = alerts[0]
    if len(alerts) == 1:
        return Notice(first.title, first.message, first.watch_id, first.url)
    headlines = [a.message.split("\n", 1)[0] for a in alerts]
    _, _, details = first.message.partition("\n")
    message = "\n".join(headlines + ([details] if details else []))
    url = next((a.url for a in alerts if a.url), None)
    return Notice(first.title, message, first.watch_id, url)


def deliver(
    conn: sqlite3.Connection, settings: Settings, *, http: httpx.Client | None = None
) -> DeliveryResult:
    """Send every pending alert to ntfy and mark it delivered.

    An alert is marked delivered even if ntfy fails, so a broken phone setup
    never repeats desktop toasts; the error is returned for the UI instead.
    """
    result = DeliveryResult()
    pending = list(reversed(db.list_alerts(conn, status="pending")))  # oldest first
    for batch in group(pending):
        notice = combine(batch)
        is_error = all(a.rule in _ERROR_RULES for a in batch)
        error = _send_phone(settings, notice.title, notice.message, notice.url, is_error, http)
        if error and error not in result.ntfy_errors:
            result.ntfy_errors.append(error)
        result.delivered_ids += [a.id for a in batch if a.id is not None]
        result.notices.append(notice)
    db.set_alert_status(conn, result.delivered_ids, "delivered")
    return result


def summarize(alerts: list[db.Alert]) -> Notice | None:
    """One summary for alerts held during quiet hours (oldest first in the list)."""
    if not alerts:
        return None
    count = len(alerts)
    title = f"FlightWatch: {count} alert{'s' if count != 1 else ''} during quiet hours"
    lines = [a.title for a in alerts[:SUMMARY_MAX_LINES]]
    if count > SUMMARY_MAX_LINES:
        lines.append(f"…and {count - SUMMARY_MAX_LINES} more in the alert history")
    priced = [a for a in alerts if a.price is not None]
    best = min(priced, key=lambda a: a.price or 0) if priced else None
    watch_ids = {a.watch_id for a in alerts}
    watch_id = next(iter(watch_ids)) if len(watch_ids) == 1 else None
    return Notice(title, "\n".join(lines), watch_id, best.url if best else None)


def release_held(
    conn: sqlite3.Connection, settings: Settings, *, http: httpx.Client | None = None
) -> DeliveryResult:
    """After quiet hours: deliver all held alerts as one summary (SPEC 4)."""
    result = DeliveryResult()
    held = list(reversed(db.list_alerts(conn, status="held")))
    notice = summarize(held)
    if notice is None:
        return result
    error = _send_phone(settings, notice.title, notice.message, notice.url, False, http)
    if error:
        result.ntfy_errors.append(error)
    result.delivered_ids = [a.id for a in held if a.id is not None]
    result.notices.append(notice)
    db.set_alert_status(conn, result.delivered_ids, "delivered")
    return result


def has_undelivered(conn: sqlite3.Connection, *, include_held: bool) -> bool:
    if db.list_alerts(conn, status="pending", limit=1):
        return True
    return include_held and bool(db.list_alerts(conn, status="held", limit=1))


def now_quiet(settings: Settings, now: datetime) -> bool:
    """True while quiet hours are on and running: alerts are held, not sent."""
    return settings.quiet_hours_enabled and in_quiet_hours(
        now, settings.quiet_start_time, settings.quiet_end_time
    )
