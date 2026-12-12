"""SerpApi client: request building, parsing and error handling, on fake fixtures."""

from collections.abc import Callable
from datetime import date

import httpx
import pytest

from conftest import load_fixture
from flightwatch.serpapi_client import (
    ACCOUNT_URL,
    ErrorKind,
    MaxStops,
    SearchQuery,
    SerpApiClient,
    SerpApiError,
    TravelClass,
    TripType,
    parse_search,
    response_hash,
)

FAKE_KEY = "test-key-not-real"

QUERY = SearchQuery(
    origins=("zrh",),
    destinations=("UIO", "GYE"),
    outbound_date=date(2027, 7, 3),
    return_date=date(2027, 7, 31),
)


class FakeBudget:
    def __init__(self, left: int = 10) -> None:
        self.left = left
        self.reserved: list[int | None] = []
        self.released: list[int] = []

    def reserve(self, watch_id: int | None) -> int | None:
        if self.left <= 0:
            return None
        self.left -= 1
        self.reserved.append(watch_id)
        return len(self.reserved)

    def release(self, token: int) -> None:
        self.left += 1
        self.released.append(token)


def make_client(
    handler: Callable[[httpx.Request], httpx.Response], budget: FakeBudget | None = None
) -> tuple[SerpApiClient, FakeBudget, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    budget = budget or FakeBudget()

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    http = httpx.Client(transport=httpx.MockTransport(wrapped))
    return SerpApiClient(FAKE_KEY, budget, http=http), budget, seen


def respond(status: int, fixture: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(status, json=load_fixture(fixture))


# --- request ------------------------------------------------------------------


def test_round_trip_params() -> None:
    params = QUERY.params()
    assert params == {
        "engine": "google_flights",
        "departure_id": "ZRH",
        "arrival_id": "UIO,GYE",
        "outbound_date": "2027-07-03",
        "return_date": "2027-07-31",
        "type": "1",
        "adults": "1",
        "travel_class": "1",
        "currency": "CHF",
        "hl": "en",
    }
    assert "api_key" not in params


def test_one_way_params_with_options() -> None:
    query = SearchQuery(
        origins=("ZRH",),
        destinations=("LIS",),
        outbound_date=date(2027, 5, 1),
        return_date=date(2027, 5, 8),  # ignored for one way
        trip_type=TripType.ONE_WAY,
        adults=2,
        travel_class=TravelClass.BUSINESS,
        max_stops=MaxStops.NONSTOP,
        currency="eur",
        gl="ch",
    )
    params = query.params()
    assert params["type"] == "2"
    assert "return_date" not in params
    assert params["stops"] == "1"
    assert params["adults"] == "2"
    assert params["travel_class"] == "3"
    assert params["currency"] == "EUR"
    assert params["gl"] == "ch"


def test_round_trip_without_return_date_is_rejected() -> None:
    with pytest.raises(ValueError):
        SearchQuery(
            origins=("ZRH",), destinations=("LIS",), outbound_date=date(2027, 1, 1)
        ).params()


def test_search_sends_key_and_params_and_counts_budget() -> None:
    client, budget, seen = make_client(respond(200, "round_trip_low"))
    client.search(QUERY, watch_id=7)
    assert len(seen) == 1
    url = seen[0].url
    assert url.host == "serpapi.com"
    assert url.params["api_key"] == FAKE_KEY
    assert url.params["arrival_id"] == "UIO,GYE"
    assert budget.reserved == [7]


# --- parsing ------------------------------------------------------------------


def test_parse_takes_lowest_price_across_best_and_other_flights() -> None:
    result = parse_search(load_fixture("round_trip_low"))
    assert result.price == 1094  # from other_flights, cheaper than best_flights
    assert result.airlines == ("Avianca", "LATAM")
    assert result.stops == 1
    assert result.duration_minutes == 1010
    assert result.price_level == "low"
    assert (result.typical_low, result.typical_high) == (1250, 1700)
    assert result.booking_url == "https://www.google.com/travel/flights?hl=en&tfs=FAKE-ZRH-UIO"
    assert len(result.response_hash) == 64


def test_parse_rounds_float_prices_and_lowercases_level() -> None:
    result = parse_search(load_fixture("one_way_typical"))
    assert result.price == 140
    assert isinstance(result.price, int)
    assert result.price_level == "typical"
    assert result.stops == 0
    assert result.airlines == ("SWISS",)


def test_parse_other_flights_only_sums_leg_durations() -> None:
    result = parse_search(load_fixture("other_flights_only"))
    assert result.price == 310
    assert result.duration_minutes == 210
    assert result.airlines == ("Edelweiss", "TAP Air Portugal")
    assert result.price_level is None
    assert result.booking_url is None


def test_parse_no_results_is_not_an_error() -> None:
    result = parse_search(load_fixture("no_results"))
    assert result.price is None


def test_parse_empty_lists_give_no_price() -> None:
    result = parse_search({"best_flights": [], "other_flights": [{"flights": []}]})
    assert result.price is None


def test_response_hash_ignores_metadata() -> None:
    a = load_fixture("round_trip_low")
    b = load_fixture("round_trip_low")
    b["search_metadata"]["id"] = "another-request"
    b["search_parameters"]["hl"] = "de"
    assert response_hash(a) == response_hash(b)
    b["best_flights"][0]["price"] = 1
    assert response_hash(a) != response_hash(b)


# --- errors -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "fixture", "kind"),
    [
        (401, "invalid_key", ErrorKind.INVALID_KEY),
        (429, "out_of_searches", ErrorKind.QUOTA_EXHAUSTED),
        (429, "rate_limited", ErrorKind.RATE_LIMITED),
        (400, "bad_request", ErrorKind.BAD_REQUEST),
        (400, "invalid_key", ErrorKind.INVALID_KEY),
    ],
)
def test_http_errors_are_classified(status: int, fixture: str, kind: ErrorKind) -> None:
    client, _, _ = make_client(respond(status, fixture))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == kind
    assert FAKE_KEY not in str(info.value)


def test_server_error_and_unreadable_body() -> None:
    client, _, _ = make_client(lambda r: httpx.Response(503, text="<html>down</html>"))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.SERVER

    client, _, _ = make_client(lambda r: httpx.Response(200, text="not json"))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.SERVER


def test_error_field_in_200_response() -> None:
    client, _, _ = make_client(lambda r: httpx.Response(200, json={"error": "Something broke."}))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.SERVER


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


def test_network_down_refunds_the_search_and_hides_the_key() -> None:
    url_with_key = f"https://serpapi.com/search.json?api_key={FAKE_KEY}"
    client, budget, _ = make_client(_raise(httpx.ConnectError(f"failed {url_with_key}")))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.NETWORK
    assert FAKE_KEY not in info.value.message
    assert info.value.__cause__ is None and info.value.__suppress_context__
    assert budget.released == [1]
    assert budget.left == 10


def test_timeout_keeps_the_search_counted() -> None:
    client, budget, _ = make_client(_raise(httpx.ReadTimeout("slow")))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.NETWORK
    assert budget.released == []  # the request may have reached SerpApi
    assert budget.left == 9


def test_budget_exhausted_sends_nothing() -> None:
    client, _, seen = make_client(respond(200, "round_trip_low"), FakeBudget(left=0))
    with pytest.raises(SerpApiError) as info:
        client.search(QUERY)
    assert info.value.kind == ErrorKind.BUDGET_EXHAUSTED
    assert seen == []


def test_budget_is_counted_before_sending() -> None:
    budget = FakeBudget()
    order: list[str] = []
    original = budget.reserve

    def reserve(watch_id: int | None) -> int | None:
        order.append("reserve")
        return original(watch_id)

    budget.reserve = reserve  # type: ignore[method-assign]

    def handler(request: httpx.Request) -> httpx.Response:
        order.append("send")
        return httpx.Response(200, json=load_fixture("round_trip_low"))

    client, _, _ = make_client(handler, budget)
    client.search(QUERY)
    assert order == ["reserve", "send"]


def test_account_check_is_free_and_parsed() -> None:
    client, budget, seen = make_client(respond(200, "account"))
    info = client.account()
    assert info.plan_name == "Free Plan"
    assert info.searches_per_month == 250
    assert info.searches_left == 212
    assert budget.reserved == []
    assert str(seen[0].url).startswith(ACCOUNT_URL)


def test_account_check_with_bad_key() -> None:
    client, _, _ = make_client(respond(401, "invalid_key"))
    with pytest.raises(SerpApiError) as info:
        client.account()
    assert info.value.kind == ErrorKind.INVALID_KEY


def test_repr_hides_key() -> None:
    client, _, _ = make_client(respond(200, "account"))
    assert FAKE_KEY not in repr(client)


def test_real_network_is_blocked_in_tests() -> None:
    client = SerpApiClient(FAKE_KEY, FakeBudget())  # default transport, no mock
    with pytest.raises(AssertionError, match="real HTTP request"):
        client.search(QUERY)
