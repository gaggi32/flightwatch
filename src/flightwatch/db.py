"""SQLite schema, migrations and queries for watches, checks, alerts and search usage.

Uses the standard library sqlite3. Prices are stored as integers in the
watch's currency. Timestamps are stored as ISO 8601 strings in UTC; every
function takes and returns timezone-aware datetimes. No Qt here.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from flightwatch.config import AlertRules
from flightwatch.serpapi_client import MaxStops, TravelClass, TripType

# Each entry upgrades the schema by one version (PRAGMA user_version).
# Never edit a released migration: append a new one. Ids that end up in alert
# dedup keys use AUTOINCREMENT so a deleted row's id is never reused.
MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE watches (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT    NOT NULL,
        origins       TEXT    NOT NULL,           -- comma-separated IATA codes
        destinations  TEXT    NOT NULL,
        trip_type     INTEGER NOT NULL DEFAULT 1, -- 1 round trip, 2 one way
        adults        INTEGER NOT NULL DEFAULT 1,
        travel_class  INTEGER NOT NULL DEFAULT 1,
        max_stops     INTEGER NOT NULL DEFAULT 0, -- SerpApi "stops" value, 0 = any
        currency      TEXT    NOT NULL,
        rules         TEXT    NOT NULL DEFAULT '{}',
        enabled       INTEGER NOT NULL DEFAULT 1,
        created_at    TEXT    NOT NULL
    );

    CREATE TABLE date_pairs (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        watch_id        INTEGER NOT NULL REFERENCES watches(id) ON DELETE CASCADE,
        outbound_date   TEXT    NOT NULL,
        return_date     TEXT,
        enabled         INTEGER NOT NULL DEFAULT 1,
        last_checked_at TEXT
    );
    CREATE INDEX idx_date_pairs_watch ON date_pairs(watch_id);

    CREATE TABLE checks (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        watch_id         INTEGER NOT NULL REFERENCES watches(id) ON DELETE CASCADE,
        date_pair_id     INTEGER NOT NULL REFERENCES date_pairs(id) ON DELETE CASCADE,
        checked_at       TEXT    NOT NULL,
        price            INTEGER,
        price_level      TEXT,
        typical_low      INTEGER,
        typical_high     INTEGER,
        airlines         TEXT    NOT NULL DEFAULT '',
        stops            INTEGER,
        duration_minutes INTEGER,
        booking_url      TEXT,
        response_hash    TEXT    NOT NULL DEFAULT '',
        error_kind       TEXT,
        error            TEXT
    );
    CREATE INDEX idx_checks_watch ON checks(watch_id, checked_at);
    CREATE INDEX idx_checks_pair ON checks(date_pair_id, checked_at);

    CREATE TABLE alerts (
        id           INTEGER PRIMARY KEY,
        watch_id     INTEGER REFERENCES watches(id) ON DELETE CASCADE,
        date_pair_id INTEGER REFERENCES date_pairs(id) ON DELETE SET NULL,
        check_id     INTEGER REFERENCES checks(id) ON DELETE SET NULL,
        rule         TEXT    NOT NULL,
        price        INTEGER,
        title        TEXT    NOT NULL,
        message      TEXT    NOT NULL,
        url          TEXT,
        dedup_key    TEXT    NOT NULL UNIQUE,
        created_at   TEXT    NOT NULL,
        status       TEXT    NOT NULL DEFAULT 'pending' -- pending / held / delivered
    );
    CREATE INDEX idx_alerts_created ON alerts(created_at);

    -- One row per search sent (or about to be sent): the budget ledger.
    CREATE TABLE searches (
        id       INTEGER PRIMARY KEY,
        at       TEXT    NOT NULL,
        watch_id INTEGER REFERENCES watches(id) ON DELETE SET NULL
    );
    CREATE INDEX idx_searches_at ON searches(at);
    """,
    # 2: what the SerpApi Account API last said (searches left on the account)
    """
    CREATE TABLE account_snapshots (
        id                 INTEGER PRIMARY KEY,
        at                 TEXT    NOT NULL,
        searches_left      INTEGER NOT NULL,
        searches_per_month INTEGER
    );
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


# --- time helpers -----------------------------------------------------------


def to_db_time(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def from_db_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _now() -> datetime:
    return datetime.now(UTC)


# --- connection and migrations ------------------------------------------------


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (and create or upgrade) the database. Use ":memory:" in tests."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply all pending migrations, each in its own transaction. Returns the new version."""
    current = schema_version(conn)
    if current > SCHEMA_VERSION:
        raise RuntimeError(f"database schema v{current} is newer than this app (v{SCHEMA_VERSION})")
    for version in range(current + 1, SCHEMA_VERSION + 1):
        script = MIGRATIONS[version - 1]
        # executescript commits first, so wrap the script in its own transaction.
        try:
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.rollback()
            raise
    return schema_version(conn)


# --- models -------------------------------------------------------------------


@dataclass
class DatePair:
    outbound: date
    return_date: date | None = None
    enabled: bool = True
    last_checked_at: datetime | None = None
    id: int | None = None
    watch_id: int | None = None

    @property
    def label(self) -> str:
        if self.return_date is None:
            return self.outbound.isoformat()
        return f"{self.outbound.isoformat()} → {self.return_date.isoformat()}"


@dataclass
class Watch:
    name: str
    origins: list[str]
    destinations: list[str]
    trip_type: TripType = TripType.ROUND_TRIP
    adults: int = 1
    travel_class: TravelClass = TravelClass.ECONOMY
    max_stops: MaxStops = MaxStops.ANY
    currency: str = "CHF"
    rules: AlertRules = field(default_factory=AlertRules)
    enabled: bool = True
    date_pairs: list[DatePair] = field(default_factory=list)
    created_at: datetime | None = None
    id: int | None = None

    @property
    def route(self) -> str:
        return f"{'/'.join(self.origins)} → {'/'.join(self.destinations)}"

    @property
    def active_pairs(self) -> list[DatePair]:
        return [p for p in self.date_pairs if p.enabled] if self.enabled else []


@dataclass
class Check:
    watch_id: int
    date_pair_id: int
    checked_at: datetime
    price: int | None = None
    price_level: str | None = None
    typical_low: int | None = None
    typical_high: int | None = None
    airlines: list[str] = field(default_factory=list)
    stops: int | None = None
    duration_minutes: int | None = None
    booking_url: str | None = None
    response_hash: str = ""
    error_kind: str | None = None
    error: str | None = None
    id: int | None = None

    @property
    def failed(self) -> bool:
        return self.error_kind is not None


@dataclass
class Alert:
    rule: str
    title: str
    message: str
    dedup_key: str
    created_at: datetime
    watch_id: int | None = None
    date_pair_id: int | None = None
    check_id: int | None = None
    price: int | None = None
    url: str | None = None
    status: str = "pending"
    id: int | None = None


# --- watches ------------------------------------------------------------------


def _codes(value: str) -> list[str]:
    return [code for code in value.split(",") if code]


def _pair_from_row(row: sqlite3.Row) -> DatePair:
    return DatePair(
        id=row["id"],
        watch_id=row["watch_id"],
        outbound=date.fromisoformat(row["outbound_date"]),
        return_date=date.fromisoformat(row["return_date"]) if row["return_date"] else None,
        enabled=bool(row["enabled"]),
        last_checked_at=from_db_time(row["last_checked_at"]),
    )


def _watch_from_row(conn: sqlite3.Connection, row: sqlite3.Row) -> Watch:
    pairs = conn.execute(
        "SELECT * FROM date_pairs WHERE watch_id = ? ORDER BY outbound_date, id", (row["id"],)
    ).fetchall()
    try:
        rules_data = json.loads(row["rules"])
    except ValueError:
        rules_data = {}
    return Watch(
        id=row["id"],
        name=row["name"],
        origins=_codes(row["origins"]),
        destinations=_codes(row["destinations"]),
        trip_type=TripType(row["trip_type"]),
        adults=row["adults"],
        travel_class=TravelClass(row["travel_class"]),
        max_stops=MaxStops(row["max_stops"]),
        currency=row["currency"],
        rules=AlertRules.from_dict(rules_data if isinstance(rules_data, dict) else {}),
        enabled=bool(row["enabled"]),
        created_at=from_db_time(row["created_at"]),
        date_pairs=[_pair_from_row(p) for p in pairs],
    )


def _watch_values(watch: Watch) -> tuple[object, ...]:
    return (
        watch.name,
        ",".join(c.strip().upper() for c in watch.origins),
        ",".join(c.strip().upper() for c in watch.destinations),
        int(watch.trip_type),
        watch.adults,
        int(watch.travel_class),
        int(watch.max_stops),
        watch.currency.upper(),
        json.dumps(watch.rules.to_dict(), sort_keys=True),
        int(watch.enabled),
    )


def _save_pairs(conn: sqlite3.Connection, watch: Watch) -> None:
    assert watch.id is not None
    keep = [p.id for p in watch.date_pairs if p.id is not None]
    placeholders = ",".join("?" * len(keep)) or "NULL"
    conn.execute(
        f"DELETE FROM date_pairs WHERE watch_id = ? AND id NOT IN ({placeholders})",
        (watch.id, *keep),
    )
    for pair in watch.date_pairs:
        values = (
            pair.outbound.isoformat(),
            pair.return_date.isoformat() if pair.return_date else None,
            int(pair.enabled),
            to_db_time(pair.last_checked_at) if pair.last_checked_at else None,
        )
        if pair.id is None:
            cur = conn.execute(
                "INSERT INTO date_pairs (outbound_date, return_date, enabled, last_checked_at, "
                "watch_id) VALUES (?, ?, ?, ?, ?)",
                (*values, watch.id),
            )
            pair.id = cur.lastrowid
        else:
            conn.execute(
                "UPDATE date_pairs SET outbound_date = ?, return_date = ?, enabled = ?, "
                "last_checked_at = ? WHERE id = ? AND watch_id = ?",
                (*values, pair.id, watch.id),
            )
        pair.watch_id = watch.id


def add_watch(conn: sqlite3.Connection, watch: Watch, now: datetime | None = None) -> Watch:
    """Insert a watch and its date pairs; fills in the ids on the passed object."""
    watch.created_at = watch.created_at or now or _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO watches (name, origins, destinations, trip_type, adults, travel_class, "
            "max_stops, currency, rules, enabled, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*_watch_values(watch), to_db_time(watch.created_at)),
        )
        watch.id = cur.lastrowid
        _save_pairs(conn, watch)
    return watch


def update_watch(conn: sqlite3.Connection, watch: Watch) -> Watch:
    """Save changes. Pairs with an id are updated, new ones added, missing ones deleted."""
    if watch.id is None:
        raise ValueError("watch has no id; use add_watch")
    with conn:
        conn.execute(
            "UPDATE watches SET name = ?, origins = ?, destinations = ?, trip_type = ?, "
            "adults = ?, travel_class = ?, max_stops = ?, currency = ?, rules = ?, enabled = ? "
            "WHERE id = ?",
            (*_watch_values(watch), watch.id),
        )
        _save_pairs(conn, watch)
    return watch


def get_watch(conn: sqlite3.Connection, watch_id: int) -> Watch | None:
    row = conn.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
    return _watch_from_row(conn, row) if row else None


def list_watches(conn: sqlite3.Connection, *, enabled_only: bool = False) -> list[Watch]:
    sql = "SELECT * FROM watches"
    if enabled_only:
        sql += " WHERE enabled = 1"
    rows = conn.execute(sql + " ORDER BY id").fetchall()
    return [_watch_from_row(conn, row) for row in rows]


def delete_watch(conn: sqlite3.Connection, watch_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))


def set_watch_enabled(conn: sqlite3.Connection, watch_id: int, enabled: bool) -> None:
    with conn:
        conn.execute("UPDATE watches SET enabled = ? WHERE id = ?", (int(enabled), watch_id))


def set_pair_checked(conn: sqlite3.Connection, pair_id: int, at: datetime) -> None:
    """Persist the last-run time so a restart does not spend the search again."""
    with conn:
        conn.execute(
            "UPDATE date_pairs SET last_checked_at = ? WHERE id = ?", (to_db_time(at), pair_id)
        )


def active_pair_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM date_pairs p JOIN watches w ON w.id = p.watch_id "
        "WHERE w.enabled = 1 AND p.enabled = 1"
    ).fetchone()
    return int(row[0])


# --- checks -------------------------------------------------------------------


def _check_from_row(row: sqlite3.Row) -> Check:
    checked_at = from_db_time(row["checked_at"])
    assert checked_at is not None
    return Check(
        id=row["id"],
        watch_id=row["watch_id"],
        date_pair_id=row["date_pair_id"],
        checked_at=checked_at,
        price=row["price"],
        price_level=row["price_level"],
        typical_low=row["typical_low"],
        typical_high=row["typical_high"],
        airlines=_codes(row["airlines"]),
        stops=row["stops"],
        duration_minutes=row["duration_minutes"],
        booking_url=row["booking_url"],
        response_hash=row["response_hash"],
        error_kind=row["error_kind"],
        error=row["error"],
    )


def add_check(conn: sqlite3.Connection, check: Check) -> Check:
    with conn:
        cur = conn.execute(
            "INSERT INTO checks (watch_id, date_pair_id, checked_at, price, price_level, "
            "typical_low, typical_high, airlines, stops, duration_minutes, booking_url, "
            "response_hash, error_kind, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check.watch_id,
                check.date_pair_id,
                to_db_time(check.checked_at),
                check.price,
                check.price_level,
                check.typical_low,
                check.typical_high,
                ",".join(a.replace(",", " ") for a in check.airlines),
                check.stops,
                check.duration_minutes,
                check.booking_url,
                check.response_hash,
                check.error_kind,
                check.error,
            ),
        )
    check.id = cur.lastrowid
    return check


def recent_checks(
    conn: sqlite3.Connection, watch_id: int, *, date_pair_id: int | None = None, limit: int = 30
) -> list[Check]:
    """Most recent checks first."""
    sql = "SELECT * FROM checks WHERE watch_id = ?"
    args: list[object] = [watch_id]
    if date_pair_id is not None:
        sql += " AND date_pair_id = ?"
        args.append(date_pair_id)
    sql += " ORDER BY checked_at DESC, id DESC LIMIT ?"
    args.append(limit)
    return [_check_from_row(row) for row in conn.execute(sql, args).fetchall()]


@dataclass(frozen=True)
class History:
    """What the alert rules need to know about the past, before the new check."""

    last_price: int | None = None  # last successful price for this date pair
    last_level: str | None = None  # last known Google price level for this date pair
    pair_low: int | None = None  # lowest price ever seen for this date pair
    watch_low: int | None = None  # lowest price ever seen for the whole watch
    target_alerted_low: int | None = None  # lowest price a target alert fired at (pair)
    failure_streak: int = 0  # failed checks in a row for this watch
    failure_streak_start: int | None = None  # check id where that streak began


def history(conn: sqlite3.Connection, watch_id: int, date_pair_id: int) -> History:
    last = conn.execute(
        "SELECT price FROM checks WHERE date_pair_id = ? AND error_kind IS NULL "
        "AND price IS NOT NULL ORDER BY checked_at DESC, id DESC LIMIT 1",
        (date_pair_id,),
    ).fetchone()
    level = conn.execute(
        "SELECT price_level FROM checks WHERE date_pair_id = ? AND price_level IS NOT NULL "
        "ORDER BY checked_at DESC, id DESC LIMIT 1",
        (date_pair_id,),
    ).fetchone()
    pair_low = conn.execute(
        "SELECT MIN(price) FROM checks WHERE date_pair_id = ? AND error_kind IS NULL",
        (date_pair_id,),
    ).fetchone()[0]
    watch_low = conn.execute(
        "SELECT MIN(price) FROM checks WHERE watch_id = ? AND error_kind IS NULL", (watch_id,)
    ).fetchone()[0]
    target_low = conn.execute(
        "SELECT MIN(price) FROM alerts WHERE date_pair_id = ? AND rule = 'target'",
        (date_pair_id,),
    ).fetchone()[0]

    streak = 0
    streak_start: int | None = None
    for row in conn.execute(
        "SELECT id, error_kind FROM checks WHERE watch_id = ? ORDER BY checked_at DESC, id DESC",
        (watch_id,),
    ):
        if row["error_kind"] is None:
            break
        streak += 1
        streak_start = row["id"]

    return History(
        last_price=last["price"] if last else None,
        last_level=level["price_level"] if level else None,
        pair_low=pair_low,
        watch_low=watch_low,
        target_alerted_low=target_low,
        failure_streak=streak,
        failure_streak_start=streak_start,
    )


def last_success_check_id(conn: sqlite3.Connection) -> int:
    """Id of the newest check that did not fail (any watch), or 0 if none."""
    row = conn.execute("SELECT MAX(id) FROM checks WHERE error_kind IS NULL").fetchone()
    return int(row[0] or 0)


@dataclass(frozen=True)
class CurrentPrice:
    """Lowest of the latest prices over a watch's active date pairs."""

    watch_id: int
    route: str
    currency: str
    price: int


def current_prices(conn: sqlite3.Connection) -> list[CurrentPrice]:
    """Per enabled watch: the lowest latest successful price of its active pairs, cheapest first."""
    rows = conn.execute(
        "SELECT w.id, w.origins, w.destinations, w.currency, MIN(c.price) AS price "
        "FROM checks c "
        "JOIN (SELECT date_pair_id, MAX(id) AS id FROM checks "
        "      WHERE error_kind IS NULL AND price IS NOT NULL GROUP BY date_pair_id) latest "
        "  ON latest.id = c.id "
        "JOIN date_pairs p ON p.id = c.date_pair_id "
        "JOIN watches w ON w.id = c.watch_id "
        "WHERE w.enabled = 1 AND p.enabled = 1 "
        "GROUP BY w.id ORDER BY price, w.id"
    ).fetchall()
    return [
        CurrentPrice(
            watch_id=row["id"],
            route=f"{'/'.join(_codes(row['origins']))} → {'/'.join(_codes(row['destinations']))}",
            currency=row["currency"],
            price=row["price"],
        )
        for row in rows
    ]


# --- alerts -------------------------------------------------------------------


def _alert_from_row(row: sqlite3.Row) -> Alert:
    created_at = from_db_time(row["created_at"])
    assert created_at is not None
    return Alert(
        id=row["id"],
        watch_id=row["watch_id"],
        date_pair_id=row["date_pair_id"],
        check_id=row["check_id"],
        rule=row["rule"],
        price=row["price"],
        title=row["title"],
        message=row["message"],
        url=row["url"],
        dedup_key=row["dedup_key"],
        created_at=created_at,
        status=row["status"],
    )


def insert_alert(conn: sqlite3.Connection, alert: Alert) -> Alert | None:
    """Store an alert unless one with the same dedup key exists. Returns None for a duplicate."""
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO alerts (watch_id, date_pair_id, check_id, rule, price, title, "
            "message, url, dedup_key, created_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                alert.watch_id,
                alert.date_pair_id,
                alert.check_id,
                alert.rule,
                alert.price,
                alert.title,
                alert.message,
                alert.url,
                alert.dedup_key,
                to_db_time(alert.created_at),
                alert.status,
            ),
        )
    if cur.rowcount == 0:
        return None
    alert.id = cur.lastrowid
    return alert


def list_alerts(
    conn: sqlite3.Connection,
    *,
    watch_id: int | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Alert]:
    """Newest first."""
    sql = "SELECT * FROM alerts WHERE 1 = 1"
    args: list[object] = []
    if watch_id is not None:
        sql += " AND watch_id = ?"
        args.append(watch_id)
    if status is not None:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    args.append(limit)
    return [_alert_from_row(row) for row in conn.execute(sql, args).fetchall()]


def newest_alert_id(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM alerts").fetchone()[0])


def alerts_since(conn: sqlite3.Connection, alert_id: int) -> int:
    """How many alerts came after the given one."""
    return int(conn.execute("SELECT COUNT(*) FROM alerts WHERE id > ?", (alert_id,)).fetchone()[0])


def set_alert_status(conn: sqlite3.Connection, alert_ids: Iterable[int], status: str) -> None:
    ids = list(alert_ids)
    if not ids:
        return
    with conn:
        conn.execute(
            f"UPDATE alerts SET status = ? WHERE id IN ({','.join('?' * len(ids))})",
            (status, *ids),
        )


# --- search ledger (budget) ---------------------------------------------------


def record_search(conn: sqlite3.Connection, at: datetime, watch_id: int | None = None) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO searches (at, watch_id) VALUES (?, ?)", (to_db_time(at), watch_id)
        )
    assert cur.lastrowid is not None
    return cur.lastrowid


def delete_search(conn: sqlite3.Connection, search_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM searches WHERE id = ?", (search_id,))


def searches_used(conn: sqlite3.Connection, since: datetime, until: datetime | None = None) -> int:
    """Searches recorded in [since, until)."""
    sql = "SELECT COUNT(*) FROM searches WHERE at >= ?"
    args: list[object] = [to_db_time(since)]
    if until is not None:
        sql += " AND at < ?"
        args.append(to_db_time(until))
    return int(conn.execute(sql, args).fetchone()[0])


# --- SerpApi account snapshots ------------------------------------------------


@dataclass(frozen=True)
class AccountSnapshot:
    at: datetime
    searches_left: int
    searches_per_month: int | None = None


def add_account_snapshot(conn: sqlite3.Connection, snapshot: AccountSnapshot) -> None:
    """Store what the Account API said; only the latest few are kept."""
    with conn:
        conn.execute(
            "INSERT INTO account_snapshots (at, searches_left, searches_per_month) "
            "VALUES (?, ?, ?)",
            (to_db_time(snapshot.at), snapshot.searches_left, snapshot.searches_per_month),
        )
        conn.execute(
            "DELETE FROM account_snapshots WHERE id NOT IN "
            "(SELECT id FROM account_snapshots ORDER BY at DESC, id DESC LIMIT 10)"
        )


def latest_account_snapshot(conn: sqlite3.Connection) -> AccountSnapshot | None:
    row = conn.execute(
        "SELECT at, searches_left, searches_per_month FROM account_snapshots "
        "ORDER BY at DESC, id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    at = from_db_time(row["at"])
    assert at is not None
    return AccountSnapshot(at, int(row["searches_left"]), row["searches_per_month"])
