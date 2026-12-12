"""Alert delivery: ntfy messages, desktop notices, grouping and quiet-hours summaries."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from flightwatch import alerts, db
from flightwatch.config import Settings

T0 = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
URL = "https://www.google.com/travel/flights?tfs=FAKE"


class Ntfy:
    """A fake ntfy server: records requests, answers with ``status``."""

    def __init__(self, status: int = 200, fail: Exception | None = None) -> None:
        self.status = status
        self.fail = fail
        self.requests: list[httpx.Request] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        return httpx.Response(self.status, json={"id": "x"})

    def bodies(self) -> list[dict[str, object]]:
        return [json.loads(r.content) for r in self.requests]


def settings(topic: str = "fw-test_topic", **kw: object) -> Settings:
    return Settings(ntfy_topic=topic, **kw)  # type: ignore[arg-type]


def add_alert(
    conn: sqlite3.Connection,
    key: str,
    *,
    rule: str = "drop",
    check_id: int | None = None,
    title: str = "ZRH → UIO: CHF 900",
    message: str = "Down CHF 100 since last check\nEcuador · 2027-07-03 → 2027-07-31 · KLM",
    price: int | None = 900,
    status: str = "pending",
    minutes: int = 0,
    watch_id: int | None = None,
) -> db.Alert:
    saved = db.insert_alert(
        conn,
        db.Alert(
            rule=rule,
            title=title,
            message=message,
            dedup_key=key,
            created_at=T0 + timedelta(minutes=minutes),
            check_id=check_id,
            price=price,
            url=URL if price is not None else None,
            status=status,
            watch_id=watch_id,
        ),
    )
    assert saved is not None
    return saved


@pytest.fixture
def watch_ids(conn: sqlite3.Connection) -> list[int]:
    """Two watches so alerts can point at real rows."""
    ids = []
    for name in ("A", "B"):
        watch = db.add_watch(conn, db.Watch(name=name, origins=["ZRH"], destinations=["UIO"]))
        assert watch.id is not None
        ids.append(watch.id)
    return ids


# --- ntfy ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("topic", "ok"),
    [("flightwatch", True), ("a-b_C9", True), ("", False), ("has space", False), ("x" * 65, False)],
)
def test_topic_validation(topic: str, ok: bool) -> None:
    assert alerts.valid_topic(topic) is ok


def test_ntfy_message_has_title_price_dates_airlines_and_click_link() -> None:
    ntfy = Ntfy()
    alerts.send_ntfy(
        settings(ntfy_server="https://ntfy.example.org/"),
        "ZRH → UIO: CHF 900",
        "Down CHF 100\nEcuador · 2027-07-03 → 2027-07-31 · KLM",
        URL,
        http=ntfy.client,
    )
    (request,) = ntfy.requests
    assert request.method == "POST"
    assert str(request.url) == "https://ntfy.example.org/"
    body = ntfy.bodies()[0]
    assert body["topic"] == "fw-test_topic"
    assert body["title"] == "ZRH → UIO: CHF 900"
    assert "2027-07-03 → 2027-07-31 · KLM" in str(body["message"])
    assert body["click"] == URL
    assert body["actions"] == [{"action": "view", "label": "Open Google Flights", "url": URL}]
    assert body["tags"] == ["airplane"]


def test_error_message_uses_warning_tag_and_no_link() -> None:
    body = alerts.ntfy_payload(settings(), "Key rejected", "Check it", None, error=True)
    assert body["tags"] == ["warning"]
    assert "click" not in body


def test_invalid_topic_is_refused_without_a_request() -> None:
    ntfy = Ntfy()
    with pytest.raises(alerts.NtfyError, match="topic"):
        alerts.send_ntfy(settings("bad topic"), "t", "m", http=ntfy.client)
    assert ntfy.requests == []


@pytest.mark.parametrize(
    ("ntfy", "match"),
    [
        (Ntfy(status=403), "HTTP 403"),
        (Ntfy(fail=httpx.ConnectError("down")), "Could not reach"),
        (Ntfy(fail=httpx.ReadTimeout("slow")), "in time"),
    ],
)
def test_ntfy_failures_raise_ntfy_error(ntfy: Ntfy, match: str) -> None:
    with pytest.raises(alerts.NtfyError, match=match) as info:
        alerts.send_ntfy(settings(), "t", "m", http=ntfy.client)
    assert "fw-test_topic" not in str(info.value)  # only the host is named


def test_send_test_ntfy() -> None:
    ntfy = Ntfy()
    alerts.send_test_ntfy(settings(), http=ntfy.client)
    assert ntfy.bodies()[0]["title"] == "FlightWatch test alert"


# --- delivering pending alerts ---------------------------------------------------


def test_deliver_sends_marks_delivered_and_returns_notices(
    conn: sqlite3.Connection, watch_ids: list[int]
) -> None:
    add_alert(conn, "a", watch_id=watch_ids[0])
    add_alert(conn, "b", title="Other", minutes=1, watch_id=watch_ids[1])
    ntfy = Ntfy()
    result = alerts.deliver(conn, settings(), http=ntfy.client)
    assert [n.title for n in result.notices] == ["ZRH → UIO: CHF 900", "Other"]  # oldest first
    assert result.notices[0].watch_id == watch_ids[0]
    assert len(ntfy.requests) == 2
    assert db.list_alerts(conn, status="pending") == []
    assert len(db.list_alerts(conn, status="delivered")) == 2
    # Nothing left: a second delivery sends nothing.
    assert alerts.deliver(conn, settings(), http=ntfy.client).notices == []
    assert len(ntfy.requests) == 2


@pytest.fixture
def check_id(conn: sqlite3.Connection) -> int:
    watch = db.add_watch(
        conn,
        db.Watch(
            name="A", origins=["ZRH"], destinations=["UIO"], date_pairs=[db.DatePair(T0.date())]
        ),
    )
    assert watch.id is not None and watch.date_pairs[0].id is not None
    check = db.add_check(conn, db.Check(watch.id, watch.date_pairs[0].id, T0, price=900))
    assert check.id is not None
    return check.id


def test_alerts_of_one_check_become_one_notification(
    conn: sqlite3.Connection, check_id: int
) -> None:
    add_alert(
        conn, "t", rule="target", check_id=check_id, message="At or below target\nEcuador · d"
    )
    add_alert(conn, "d", rule="drop", check_id=check_id, message="Down CHF 100\nEcuador · d")
    add_alert(conn, "q", rule="quota_low", check_id=check_id, title="Budget low", message="5 left")
    ntfy = Ntfy()
    result = alerts.deliver(conn, settings(), http=ntfy.client)
    assert [n.title for n in result.notices] == ["ZRH → UIO: CHF 900", "Budget low"]
    assert result.notices[0].message == "At or below target\nDown CHF 100\nEcuador · d"
    assert result.notices[0].url == URL
    assert [b["tags"] for b in ntfy.bodies()] == [["airplane"], ["warning"]]
    assert len(result.delivered_ids) == 3


def test_no_topic_means_desktop_only(conn: sqlite3.Connection) -> None:
    add_alert(conn, "a")
    ntfy = Ntfy()
    result = alerts.deliver(conn, settings(topic=""), http=ntfy.client)
    assert ntfy.requests == []
    assert len(result.notices) == 1
    assert result.ntfy_errors == []


def test_ntfy_failure_still_marks_delivered_and_reports_once(conn: sqlite3.Connection) -> None:
    add_alert(conn, "a")
    add_alert(conn, "b", title="Other", minutes=1)
    result = alerts.deliver(conn, settings(), http=Ntfy(status=500).client)
    assert len(result.notices) == 2
    assert len(result.ntfy_errors) == 1
    assert db.list_alerts(conn, status="pending") == []


def test_held_alerts_are_not_delivered_by_deliver(conn: sqlite3.Connection) -> None:
    add_alert(conn, "a", status="held")
    assert alerts.deliver(conn, settings(topic="")).notices == []
    assert alerts.has_undelivered(conn, include_held=False) is False
    assert alerts.has_undelivered(conn, include_held=True) is True


# --- quiet hours -----------------------------------------------------------------


def test_release_held_sends_one_summary(conn: sqlite3.Connection) -> None:
    add_alert(conn, "a", title="ZRH → UIO: CHF 900", price=900, status="held")
    add_alert(conn, "b", title="ZRH → LIS: CHF 120", price=120, status="held", minutes=1)
    add_alert(conn, "c", rule="quota_low", title="Budget low", price=None, status="held")
    ntfy = Ntfy()
    result = alerts.release_held(conn, settings(), http=ntfy.client)
    (notice,) = result.notices
    assert notice.title == "FlightWatch: 3 alerts during quiet hours"
    assert notice.message.splitlines() == [
        "ZRH → UIO: CHF 900",
        "Budget low",
        "ZRH → LIS: CHF 120",
    ]
    assert notice.url == URL  # link of the cheapest price
    assert len(ntfy.requests) == 1
    assert db.list_alerts(conn, status="held") == []
    assert alerts.release_held(conn, settings(), http=ntfy.client).notices == []


def test_summary_is_capped() -> None:
    many = [
        db.Alert(rule="drop", title=f"alert {i}", message="m", dedup_key=str(i), created_at=T0)
        for i in range(12)
    ]
    notice = alerts.summarize(many)
    assert notice is not None
    lines = notice.message.splitlines()
    assert len(lines) == alerts.SUMMARY_MAX_LINES + 1
    assert lines[-1] == "…and 4 more in the alert history"
    assert alerts.summarize([]) is None


def test_now_quiet() -> None:
    night = datetime(2026, 12, 12, 23, 0, tzinfo=UTC)
    on = settings(quiet_hours_enabled=True, quiet_start="22:00", quiet_end="07:00")
    assert alerts.now_quiet(on, night)
    assert not alerts.now_quiet(on, night.replace(hour=12))
    assert not alerts.now_quiet(settings(quiet_hours_enabled=False), night)
