"""The hidden debug check: fake response, throw-away database, no searches spent."""

import json
import sqlite3
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from flightwatch import app as app_module
from flightwatch import db, debug, scheduler
from flightwatch.checker import run_check
from flightwatch.config import Settings


def test_bundled_fixture_loads() -> None:
    data = debug.load_fixture()
    assert data["search_metadata"]["google_flights_url"].startswith("https://")
    assert "api_key" not in json.dumps(data)


def test_fixture_from_file_must_be_an_object(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError):
        debug.load_fixture(path)


def test_demo_watch_makes_the_price_rules_fire(conn: sqlite3.Connection) -> None:
    data = debug.load_fixture()
    now = scheduler.local_now()
    watch = debug.prepare_db(conn, data, now)
    assert watch.origins == ["ZRH"] and watch.destinations == ["UIO", "GYE"]
    ledger = scheduler.BudgetLedger(conn, 10, 1)
    client = debug.FixtureClient(data, ledger)
    report = run_check(conn, client, ledger, watch, watch.date_pairs[0], now)
    assert report.check is not None and report.check.price == 1094
    assert {a.rule for a in report.alerts} == {"target", "drop", "low_level", "all_time_low"}
    assert db.searches_used(conn, ledger.cycle_start()) == 1  # counted in the throw-away ledger


def test_debug_command_is_hidden_and_parsed() -> None:
    assert app_module.parse_args(["--debug-check"]).debug_check == ""
    assert app_module.parse_args(["--debug-check", "f.json"]).debug_check == "f.json"
    assert app_module.parse_args([]).debug_check is None
    assert app_module.parse_args(["--minimized", "-platform", "offscreen"]).minimized


def test_run_debug_check_end_to_end(qapp: QApplication, capsys: pytest.CaptureFixture[str]) -> None:
    code = app_module.run_debug_check(qapp, Settings(), None)
    out = capsys.readouterr().out
    assert code == 0, out
    assert "no search spent" in out
    assert "alert [target]" in out and "alert [all_time_low]" in out
    assert out.count("[toast]") == 1  # one check, one grouped notification


def test_network_problem_none_when_the_client_starts() -> None:
    assert debug.network_problem() is None


def test_network_problem_reports_missing_ca_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build that lost certifi's cacert.pem must fail the debug check."""
    import certifi

    monkeypatch.setattr(certifi, "where", lambda: str(tmp_path / "missing.pem"))
    problem = debug.network_problem()
    assert problem is not None and problem.startswith("FileNotFoundError")


def test_run_debug_check_fails_without_ca_bundle(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import certifi

    monkeypatch.setattr(certifi, "where", lambda: str(tmp_path / "missing.pem"))
    assert app_module.run_debug_check(qapp, Settings(), None) == 3
    assert "HTTP client cannot start" in capsys.readouterr().out


def test_run_debug_check_fails_without_the_changelog(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(app_module.changelog, "load", lambda: [])
    assert app_module.run_debug_check(qapp, Settings(), None) == 4
    assert "CHANGELOG.md is missing" in capsys.readouterr().out
