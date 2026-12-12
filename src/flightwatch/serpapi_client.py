"""All SerpApi Google Flights calls.

Nothing else in the app talks to the API. Every search is counted against the
monthly budget before it is sent (see ``SearchBudget``). The account check
used by "Test key" calls SerpApi's free Account API, which costs no search.

Errors never leak the API key: messages are written here, never copied from
httpx (whose messages can contain the request URL with the key in it).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum
from typing import Any, Protocol

import httpx

SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"
DEFAULT_TIMEOUT = 30.0

# SerpApi says this (HTTP 200, "error" field) when Google found no flights.
_NO_RESULTS_MARKERS = ("hasn't returned any results", "no results")
_OUT_OF_SEARCHES_MARKERS = ("run out of searches", "out of searches")


class TripType(IntEnum):
    ROUND_TRIP = 1
    ONE_WAY = 2


class TravelClass(IntEnum):
    ECONOMY = 1
    PREMIUM_ECONOMY = 2
    BUSINESS = 3
    FIRST = 4


class MaxStops(IntEnum):
    """SerpApi ``stops`` values."""

    ANY = 0
    NONSTOP = 1
    ONE_OR_FEWER = 2
    TWO_OR_FEWER = 3


class ErrorKind(StrEnum):
    INVALID_KEY = "invalid_key"
    QUOTA_EXHAUSTED = "quota_exhausted"  # the SerpApi account has no searches left
    BUDGET_EXHAUSTED = "budget_exhausted"  # FlightWatch's own monthly budget; not sent
    RATE_LIMITED = "rate_limited"
    NETWORK = "network"
    SERVER = "server"
    BAD_REQUEST = "bad_request"


class SerpApiError(Exception):
    """A search or account call that failed. ``kind`` says why; never contains the key."""

    def __init__(self, kind: ErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


class SearchBudget(Protocol):
    """Counts searches against the monthly budget before they are sent."""

    def reserve(self, watch_id: int | None) -> int | None:
        """Record one search and return a token, or None if the budget is used up."""

    def release(self, token: int) -> None:
        """Undo a reservation for a request that provably never left this machine."""


@dataclass(frozen=True)
class SearchQuery:
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    outbound_date: date
    return_date: date | None = None
    trip_type: TripType = TripType.ROUND_TRIP
    adults: int = 1
    travel_class: TravelClass = TravelClass.ECONOMY
    max_stops: MaxStops = MaxStops.ANY
    currency: str = "CHF"
    hl: str = "en"
    gl: str | None = None

    def params(self) -> dict[str, str]:
        """SerpApi request parameters, without the API key."""
        if self.trip_type == TripType.ROUND_TRIP and self.return_date is None:
            raise ValueError("a round trip needs a return date")
        params = {
            "engine": "google_flights",
            "departure_id": ",".join(code.strip().upper() for code in self.origins),
            "arrival_id": ",".join(code.strip().upper() for code in self.destinations),
            "outbound_date": self.outbound_date.isoformat(),
            "type": str(int(self.trip_type)),
            "adults": str(self.adults),
            "travel_class": str(int(self.travel_class)),
            "currency": self.currency.upper(),
            "hl": self.hl,
        }
        if self.trip_type == TripType.ROUND_TRIP and self.return_date is not None:
            params["return_date"] = self.return_date.isoformat()
        if self.max_stops != MaxStops.ANY:
            params["stops"] = str(int(self.max_stops))
        if self.gl:
            params["gl"] = self.gl
        return params


@dataclass(frozen=True)
class SearchResult:
    """The cheapest option of one search. ``price`` is None when no flights were found."""

    price: int | None
    price_level: str | None = None  # "low" / "typical" / "high"
    typical_low: int | None = None
    typical_high: int | None = None
    airlines: tuple[str, ...] = ()
    stops: int | None = None
    duration_minutes: int | None = None
    booking_url: str | None = None
    response_hash: str = ""


@dataclass(frozen=True)
class AccountInfo:
    plan_name: str | None
    searches_per_month: int | None
    searches_left: int | None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(value)


def response_hash(data: dict[str, Any]) -> str:
    """Hash of the flight data, ignoring per-request metadata (ids, timings)."""
    content = {k: v for k, v in data.items() if k not in ("search_metadata", "search_parameters")}
    blob = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def parse_search(data: dict[str, Any]) -> SearchResult:
    """Turn a Google Flights response into a SearchResult (SPEC 2)."""
    error = data.get("error")
    if isinstance(error, str) and error:
        if any(marker in error.lower() for marker in _NO_RESULTS_MARKERS):
            return SearchResult(price=None, response_hash=response_hash(data))
        raise _classify_error(200, error)

    options = [
        option
        for key in ("best_flights", "other_flights")
        for option in data.get(key) or []
        if isinstance(option, dict) and _int_or_none(option.get("price")) is not None
    ]

    insights = data.get("price_insights") or {}
    level = insights.get("price_level")
    level = level.lower() if isinstance(level, str) else None
    typical = insights.get("typical_price_range") or []
    typical_low = _int_or_none(typical[0]) if len(typical) == 2 else None
    typical_high = _int_or_none(typical[1]) if len(typical) == 2 else None
    url = (data.get("search_metadata") or {}).get("google_flights_url")
    url = url if isinstance(url, str) else None
    digest = response_hash(data)

    if not options:
        return SearchResult(
            price=None,
            price_level=level,
            typical_low=typical_low,
            typical_high=typical_high,
            booking_url=url,
            response_hash=digest,
        )

    best = min(options, key=lambda option: _int_or_none(option["price"]) or 0)
    legs = [leg for leg in best.get("flights") or [] if isinstance(leg, dict)]
    airlines: list[str] = []
    for leg in legs:
        name = leg.get("airline")
        if isinstance(name, str) and name and name not in airlines:
            airlines.append(name)
    duration = _int_or_none(best.get("total_duration"))
    if duration is None and legs:
        durations = [_int_or_none(leg.get("duration")) for leg in legs]
        duration = sum(d for d in durations if d is not None) or None

    return SearchResult(
        price=_int_or_none(best["price"]),
        price_level=level,
        typical_low=typical_low,
        typical_high=typical_high,
        airlines=tuple(airlines),
        stops=max(0, len(legs) - 1) if legs else None,
        duration_minutes=duration,
        booking_url=url,
        response_hash=digest,
    )


def _classify_error(status: int, message: str) -> SerpApiError:
    text = message.lower()
    if status == 401 or "invalid api key" in text:
        return SerpApiError(ErrorKind.INVALID_KEY, "SerpApi rejected the API key.")
    if any(marker in text for marker in _OUT_OF_SEARCHES_MARKERS):
        return SerpApiError(
            ErrorKind.QUOTA_EXHAUSTED, "Your SerpApi account has run out of searches."
        )
    if status == 429:
        return SerpApiError(ErrorKind.RATE_LIMITED, "SerpApi is rate limiting requests.")
    if 400 <= status < 500:
        return SerpApiError(ErrorKind.BAD_REQUEST, f"SerpApi refused the request: {message}")
    return SerpApiError(ErrorKind.SERVER, f"SerpApi error: {message}")


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        return str(body["error"])
    return f"HTTP {response.status_code}"


class SerpApiClient:
    """Thin client over httpx. Pass ``http`` (e.g. with a MockTransport) in tests."""

    def __init__(
        self,
        api_key: str,
        budget: SearchBudget,
        *,
        http: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._api_key = api_key
        self._budget = budget
        self._http = http or httpx.Client(timeout=timeout)

    def __repr__(self) -> str:  # never show the key
        return "SerpApiClient(api_key=***)"

    def close(self) -> None:
        self._http.close()

    def search(self, query: SearchQuery, *, watch_id: int | None = None) -> SearchResult:
        """Run one Google Flights search. Costs one search from the budget."""
        params = query.params()
        token = self._budget.reserve(watch_id)
        if token is None:
            raise SerpApiError(
                ErrorKind.BUDGET_EXHAUSTED,
                "The monthly search budget is used up; checks resume after the reset.",
            )
        try:
            response = self._http.get(SEARCH_URL, params={**params, "api_key": self._api_key})
        except httpx.ConnectError:
            # The connection never opened, so SerpApi did not see (or bill) it.
            self._budget.release(token)
            raise SerpApiError(ErrorKind.NETWORK, "Could not reach SerpApi.") from None
        except httpx.TimeoutException:
            raise SerpApiError(ErrorKind.NETWORK, "SerpApi did not answer in time.") from None
        except httpx.TransportError:
            raise SerpApiError(ErrorKind.NETWORK, "Network error talking to SerpApi.") from None
        return parse_search(self._json(response))

    def account(self) -> AccountInfo:
        """Check the key with the Account API (free, does not use a search)."""
        try:
            response = self._http.get(ACCOUNT_URL, params={"api_key": self._api_key})
        except httpx.TimeoutException:
            raise SerpApiError(ErrorKind.NETWORK, "SerpApi did not answer in time.") from None
        except httpx.TransportError:
            raise SerpApiError(ErrorKind.NETWORK, "Could not reach SerpApi.") from None
        data = self._json(response)
        plan = data.get("plan_name")
        return AccountInfo(
            plan_name=plan if isinstance(plan, str) else None,
            searches_per_month=_int_or_none(data.get("searches_per_month")),
            searches_left=_int_or_none(data.get("total_searches_left")),
        )

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        if response.status_code != 200:
            raise _classify_error(response.status_code, _error_message(response))
        try:
            data = response.json()
        except ValueError:
            raise SerpApiError(ErrorKind.SERVER, "SerpApi sent an unreadable answer.") from None
        if not isinstance(data, dict):
            raise SerpApiError(ErrorKind.SERVER, "SerpApi sent an unexpected answer.")
        return data
