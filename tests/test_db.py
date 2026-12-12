"""SQLite schema, migrations and queries."""

import sqlite3
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from flightwatch import db
from flightwatch.config import AlertRules
from flightwatch.serpapi_client import MaxStops, TravelClass, TripType

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def make_watch(**overrides: object) -> db.Watch:
    watch = db.Watch(
        name="Ecuador summer",
        origins=["ZRH"],
        destinations=["UIO", "GYE"],
        date_pairs=[
            db.DatePair(date(2027, 7, 3), date(2027, 7, 31)),
            db.DatePair(date(2027, 7, 10), date(2027, 8, 7)),
        ],
    )
    for key, value in overrides.items():
        setattr(watch, key, value)
    return watch


# --- migrations ---------------------------------------------------------------


def test_fresh_database_is_at_latest_version(conn: sqlite3.Connection) -> None:
    assert db.schema_version(conn) == db.SCHEMA_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"watches", "date_pairs", "checks", "alerts", "searches"} <= tables


def test_migrate_is_idempotent_and_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "fw.db"
    first = db.connect(path)
    db.add_watch(first, make_watch(), now=T0)
    first.close()
    again = db.connect(path)
    assert db.migrate(again) == db.SCHEMA_VERSION
    assert len(db.list_watches(again)) == 1
    again.close()


def test_migrations_apply_in_order_from_any_version(monkeypatch: pytest.MonkeyPatch) -> None:
    extra = "ALTER TABLE watches ADD COLUMN note TEXT NOT NULL DEFAULT '';"
    conn = db.connect(":memory:")
    db.add_watch(conn, make_watch(), now=T0)
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, extra])
    before = db.SCHEMA_VERSION
    monkeypatch.setattr(db, "SCHEMA_VERSION", len(db.MIGRATIONS))
    assert db.migrate(conn) == before + 1
    assert conn.execute("SELECT note FROM watches").fetchone()[0] == ""


def test_failed_migration_rolls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = db.connect(":memory:")
    before = db.SCHEMA_VERSION
    broken = "CREATE TABLE half_done (x INTEGER); THIS IS NOT SQL;"
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, broken])
    monkeypatch.setattr(db, "SCHEMA_VERSION", len(db.MIGRATIONS))
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(conn)
    assert not conn.in_transaction
    assert db.schema_version(conn) == before
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "half_done" not in tables


def test_a_version_1_database_gains_account_snapshots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "old.db"
    with monkeypatch.context() as m:  # a database made by the first release
        m.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
        m.setattr(db, "SCHEMA_VERSION", 1)
        old = db.connect(path)
        db.add_watch(old, make_watch(), now=T0)
        old.close()
    conn = db.connect(path)
    assert db.schema_version(conn) == db.SCHEMA_VERSION
    assert len(db.list_watches(conn)) == 1
    db.add_account_snapshot(conn, db.AccountSnapshot(T0, 42, 250))
    assert db.latest_account_snapshot(conn) == db.AccountSnapshot(T0, 42, 250)
    conn.close()


def test_account_snapshots_keep_only_the_latest(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "fw.db")
    for i in range(15):
        db.add_account_snapshot(conn, db.AccountSnapshot(T0 + timedelta(days=i), 100 - i))
    assert conn.execute("SELECT COUNT(*) FROM account_snapshots").fetchone()[0] == 10
    latest = db.latest_account_snapshot(conn)
    assert latest is not None and latest.searches_left == 86
    conn.close()


def test_newer_schema_is_refused() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    with pytest.raises(RuntimeError):
        db.migrate(conn)


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValueError):
        db.to_db_time(datetime(2026, 1, 1))


def test_timestamps_are_stored_in_utc() -> None:
    zurich_winter = timezone(timedelta(hours=1))
    stored = db.to_db_time(datetime(2026, 12, 1, 9, 0, tzinfo=zurich_winter))
    assert stored == "2026-12-01T08:00:00+00:00"
    assert db.from_db_time(stored) == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


# --- watches ------------------------------------------------------------------


def test_add_and_get_watch_round_trip(conn: sqlite3.Connection) -> None:
    rules = AlertRules(target_enabled=True, target_price=999, rise_enabled=True)
    watch = make_watch(
        trip_type=TripType.ROUND_TRIP,
        adults=2,
        travel_class=TravelClass.PREMIUM_ECONOMY,
        max_stops=MaxStops.ONE_OR_FEWER,
        currency="chf",
        rules=rules,
    )
    db.add_watch(conn, watch, now=T0)
    assert watch.id is not None
    assert all(p.id is not None and p.watch_id == watch.id for p in watch.date_pairs)

    loaded = db.get_watch(conn, watch.id)
    assert loaded is not None
    assert loaded.name == "Ecuador summer"
    assert loaded.origins == ["ZRH"]
    assert loaded.destinations == ["UIO", "GYE"]
    assert loaded.adults == 2
    assert loaded.travel_class == TravelClass.PREMIUM_ECONOMY
    assert loaded.max_stops == MaxStops.ONE_OR_FEWER
    assert loaded.currency == "CHF"
    assert loaded.rules == rules
    assert loaded.created_at == T0
    assert [p.outbound for p in loaded.date_pairs] == [date(2027, 7, 3), date(2027, 7, 10)]
    assert loaded.route == "ZRH → UIO/GYE"


def test_one_way_pair_has_no_return(conn: sqlite3.Connection) -> None:
    watch = make_watch(trip_type=TripType.ONE_WAY, date_pairs=[db.DatePair(date(2027, 1, 5))])
    db.add_watch(conn, watch, now=T0)
    assert watch.id is not None
    loaded = db.get_watch(conn, watch.id)
    assert loaded is not None
    assert loaded.date_pairs[0].return_date is None
    assert loaded.date_pairs[0].label == "2027-01-05"


def test_update_watch_keeps_adds_and_removes_pairs(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None
    kept, removed = watch.date_pairs
    kept.enabled = False
    watch.date_pairs = [kept, db.DatePair(date(2027, 9, 1), date(2027, 9, 20))]
    watch.name = "Renamed"
    db.update_watch(conn, watch)

    loaded = db.get_watch(conn, watch.id)
    assert loaded is not None
    assert loaded.name == "Renamed"
    ids = [p.id for p in loaded.date_pairs]
    assert kept.id in ids and removed.id not in ids and len(ids) == 2
    assert loaded.date_pairs[0].enabled is False


def test_update_requires_id(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        db.update_watch(conn, make_watch())


def test_list_enable_and_delete_cascades(conn: sqlite3.Connection) -> None:
    a = db.add_watch(conn, make_watch(name="A"), now=T0)
    b = db.add_watch(conn, make_watch(name="B"), now=T0)
    assert a.id is not None and b.id is not None
    db.set_watch_enabled(conn, b.id, False)
    assert [w.name for w in db.list_watches(conn)] == ["A", "B"]
    assert [w.name for w in db.list_watches(conn, enabled_only=True)] == ["A"]
    assert db.active_pair_count(conn) == 2

    pair_id = a.date_pairs[0].id
    assert pair_id is not None
    db.add_check(conn, db.Check(watch_id=a.id, date_pair_id=pair_id, checked_at=T0, price=1))
    db.delete_watch(conn, a.id)
    assert db.get_watch(conn, a.id) is None
    assert (
        conn.execute("SELECT COUNT(*) FROM date_pairs WHERE watch_id = ?", (a.id,)).fetchone()[0]
        == 0
    )
    assert conn.execute("SELECT COUNT(*) FROM checks").fetchone()[0] == 0


def test_active_pairs_respects_watch_and_pair_flags() -> None:
    watch = make_watch()
    watch.date_pairs[1].enabled = False
    assert len(watch.active_pairs) == 1
    watch.enabled = False
    assert watch.active_pairs == []


def test_last_checked_is_persisted(tmp_path: Path) -> None:
    path = tmp_path / "fw.db"
    conn = db.connect(path)
    watch = db.add_watch(conn, make_watch(), now=T0)
    pair_id = watch.date_pairs[0].id
    assert pair_id is not None and watch.id is not None
    db.set_pair_checked(conn, pair_id, T0)
    conn.close()

    conn = db.connect(path)
    loaded = db.get_watch(conn, watch.id)
    assert loaded is not None
    assert loaded.date_pairs[0].last_checked_at == T0
    assert loaded.date_pairs[1].last_checked_at is None
    conn.close()


# --- checks and history ---------------------------------------------------------


def _check(watch: db.Watch, pair: int, minutes: int, price: int | None, **kw: object) -> db.Check:
    assert watch.id is not None
    pair_id = watch.date_pairs[pair].id
    assert pair_id is not None
    check = db.Check(
        watch_id=watch.id,
        date_pair_id=pair_id,
        checked_at=T0 + timedelta(minutes=minutes),
        price=price,
        **kw,  # type: ignore[arg-type]
    )
    return check


def test_check_round_trip_and_order(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None
    db.add_check(conn, _check(watch, 0, 0, 1200, airlines=["Iberia", "LATAM"], stops=1))
    db.add_check(conn, _check(watch, 0, 60, 1100, price_level="low", typical_low=1250))
    db.add_check(conn, _check(watch, 1, 30, 1300))
    checks = db.recent_checks(conn, watch.id)
    assert [c.price for c in checks] == [1100, 1300, 1200]
    oldest = checks[-1]
    assert oldest.airlines == ["Iberia", "LATAM"]
    assert oldest.stops == 1
    pair0 = watch.date_pairs[0].id
    assert [c.price for c in db.recent_checks(conn, watch.id, date_pair_id=pair0)] == [1100, 1200]
    assert len(db.recent_checks(conn, watch.id, limit=1)) == 1


def test_history_before_any_check(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None and watch.date_pairs[0].id is not None
    assert db.history(conn, watch.id, watch.date_pairs[0].id) == db.History()


def test_history_values(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None
    pair0, pair1 = (p.id for p in watch.date_pairs)
    assert pair0 is not None and pair1 is not None
    db.add_check(conn, _check(watch, 0, 0, 1200, price_level="typical"))
    db.add_check(conn, _check(watch, 1, 5, 950, price_level="low"))
    db.add_check(conn, _check(watch, 0, 10, 1000, price_level="low"))
    db.add_check(conn, _check(watch, 0, 20, 1100, price_level=None))
    db.add_check(conn, _check(watch, 0, 30, None, error_kind="network", error="x"))

    h = db.history(conn, watch.id, pair0)
    assert h.last_price == 1100  # last successful price, failures skipped
    assert h.last_level == "low"  # last known level, gaps skipped
    assert h.pair_low == 1000
    assert h.watch_low == 950
    assert h.failure_streak == 1


def test_failure_streak_counts_only_trailing_failures(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None and watch.date_pairs[0].id is not None
    db.add_check(conn, _check(watch, 0, 0, None, error_kind="network"))
    db.add_check(conn, _check(watch, 0, 10, 1000))
    first = db.add_check(conn, _check(watch, 1, 20, None, error_kind="server"))
    db.add_check(conn, _check(watch, 0, 30, None, error_kind="network"))
    h = db.history(conn, watch.id, watch.date_pairs[0].id)
    assert h.failure_streak == 2
    assert h.failure_streak_start == first.id


def test_no_results_check_is_not_a_failure(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    assert watch.id is not None and watch.date_pairs[0].id is not None
    db.add_check(conn, _check(watch, 0, 0, None))
    h = db.history(conn, watch.id, watch.date_pairs[0].id)
    assert h.failure_streak == 0
    assert h.last_price is None
    assert db.last_success_check_id(conn) == 1


# --- alerts -------------------------------------------------------------------


def _alert(key: str, minutes: int = 0, **kw: object) -> db.Alert:
    return db.Alert(
        rule="target",
        title="t",
        message="m",
        dedup_key=key,
        created_at=T0 + timedelta(minutes=minutes),
        **kw,  # type: ignore[arg-type]
    )


def test_insert_alert_deduplicates(conn: sqlite3.Connection) -> None:
    assert db.insert_alert(conn, _alert("target:1:900")) is not None
    assert db.insert_alert(conn, _alert("target:1:900", minutes=5)) is None
    assert db.insert_alert(conn, _alert("target:1:899", minutes=5)) is not None
    assert len(db.list_alerts(conn)) == 2


def test_list_alerts_filters_and_status(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch(), now=T0)
    a = db.insert_alert(conn, _alert("a", 0, watch_id=watch.id, status="held"))
    b = db.insert_alert(conn, _alert("b", 1, watch_id=watch.id))
    db.insert_alert(conn, _alert("c", 2))
    assert a is not None and b is not None and a.id is not None and b.id is not None
    assert [x.dedup_key for x in db.list_alerts(conn)] == ["c", "b", "a"]
    assert [x.dedup_key for x in db.list_alerts(conn, watch_id=watch.id)] == ["b", "a"]
    assert [x.dedup_key for x in db.list_alerts(conn, status="held")] == ["a"]
    db.set_alert_status(conn, [a.id, b.id], "delivered")
    db.set_alert_status(conn, [], "delivered")
    assert len(db.list_alerts(conn, status="delivered")) == 2


# --- search ledger --------------------------------------------------------------


def test_search_ledger_counts_in_window(conn: sqlite3.Connection) -> None:
    db.record_search(conn, T0 - timedelta(days=1))
    token = db.record_search(conn, T0)
    db.record_search(conn, T0 + timedelta(hours=1))
    assert db.searches_used(conn, T0) == 2
    assert db.searches_used(conn, T0, T0 + timedelta(minutes=30)) == 1
    db.delete_search(conn, token)
    assert db.searches_used(conn, T0) == 1


def test_current_prices_use_the_latest_check_per_active_pair(conn: sqlite3.Connection) -> None:
    watch = db.add_watch(conn, make_watch())
    other = db.add_watch(conn, make_watch(name="Lisbon", destinations=["LIS"], currency="EUR"))
    db.add_check(conn, _check(watch, 0, 0, 700))  # older and cheaper: not current any more
    db.add_check(conn, _check(watch, 0, 10, 950))
    db.add_check(conn, _check(watch, 1, 10, 900))
    db.add_check(conn, _check(watch, 1, 20, None, error_kind="network"))  # failures don't count
    db.add_check(conn, _check(other, 0, 5, 120))
    current = db.current_prices(conn)
    assert [(c.route, c.currency, c.price) for c in current] == [
        ("ZRH → LIS", "EUR", 120),
        ("ZRH → UIO/GYE", "CHF", 900),
    ]
    db.set_watch_enabled(conn, other.id or 0, False)
    assert [c.watch_id for c in db.current_prices(conn)] == [watch.id]
