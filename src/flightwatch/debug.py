"""Hidden debug check: one check against a saved fake response, no searches spent.

``python -m flightwatch --debug-check [FILE.json]`` (see ``app.py``) builds a
throw-away database with a demo watch whose history makes the price rules
fire, runs one check through the normal background worker with
``FixtureClient`` instead of SerpApi, and delivers the alerts: a real desktop
toast, and a real ntfy message if a topic is set in Settings. The user's own
database and SerpApi budget are never touched. No Qt here.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

import httpx

from flightwatch import db
from flightwatch.config import AlertRules
from flightwatch.serpapi_client import (
    ErrorKind,
    SearchBudget,
    SearchQuery,
    SearchResult,
    SerpApiError,
    TripType,
    parse_search,
)

DEFAULT_FIXTURE = "debug_search.json"
DEMO_WATCH_NAME = "Debug check (fake data)"


def load_fixture(path: Path | None = None) -> dict[str, Any]:
    """The given JSON file, or the bundled fake Google Flights response."""
    if path is None:
        text = resources.files("flightwatch.resources").joinpath("fixtures", DEFAULT_FIXTURE)
        data = json.loads(text.read_text(encoding="utf-8"))
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the fixture must be a JSON object like a SerpApi response")
    return data


def network_problem() -> str | None:
    """Build (and close) the HTTP client real checks use, without sending anything.

    This loads the bundled CA certificates, so a build or install that lost
    them fails the debug check instead of every real check later.
    """
    try:
        httpx.Client().close()
    except Exception as exc:  # report whatever broke
        return f"{type(exc).__name__}: {exc}"
    return None


class FixtureClient:
    """Stands in for ``SerpApiClient``: answers every search from one saved response.

    It still reserves from the budget it is given (the throw-away database's
    ledger), so the check runs exactly like a real one.
    """

    def __init__(self, data: dict[str, Any], budget: SearchBudget) -> None:
        self._data = data
        self._budget = budget

    def search(self, query: SearchQuery, *, watch_id: int | None = None) -> SearchResult:
        query.params()  # same validation as a real search
        if self._budget.reserve(watch_id) is None:
            raise SerpApiError(ErrorKind.BUDGET_EXHAUSTED, "Debug budget used up.")
        return parse_search(self._data)


def prepare_db(conn: sqlite3.Connection, data: dict[str, Any], now: datetime) -> db.Watch:
    """Add a demo watch whose history makes target, drop and all-time-low alerts fire.

    The route and dates come from the fixture's search_parameters when present.
    """
    result = parse_search(data)
    params = data.get("search_parameters") or {}
    origins = str(params.get("departure_id") or "ZRH").split(",")
    destinations = str(params.get("arrival_id") or "UIO").split(",")
    currency = str(params.get("currency") or "CHF")
    outbound = _date(params.get("outbound_date"), None) or now.date() + timedelta(days=90)
    back = _date(params.get("return_date"), None)
    price = result.price or 1000
    previous = price + max(100, price // 5)  # higher earlier price: a drop and a new low

    watch = db.Watch(
        name=DEMO_WATCH_NAME,
        origins=origins,
        destinations=destinations,
        trip_type=TripType.ROUND_TRIP if back else TripType.ONE_WAY,
        currency=currency,
        rules=AlertRules(target_enabled=True, target_price=price + 50, errors_enabled=False),
        date_pairs=[db.DatePair(outbound=outbound, return_date=back)],
    )
    db.add_watch(conn, watch, now - timedelta(days=2))
    pair = watch.date_pairs[0]
    assert watch.id is not None and pair.id is not None
    db.add_check(
        conn,
        db.Check(
            watch_id=watch.id,
            date_pair_id=pair.id,
            checked_at=now - timedelta(days=1),
            price=previous,
            price_level="typical",
        ),
    )
    db.set_pair_checked(conn, pair.id, now - timedelta(days=1))
    return watch


def _date(value: Any, default: date | None) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else default
    except ValueError:
        return default
