"""Bundled airport list and the autocomplete search."""

from flightwatch import airports


def test_list_is_bundled_and_has_the_big_airports() -> None:
    data = airports.load_airports()
    assert len(data) > 3000
    zrh = airports.by_code("zrh")
    assert zrh is not None
    assert zrh.city == "Zurich"
    assert zrh.country == "Switzerland"
    assert zrh.size == 3
    assert airports.by_code("XXX") is None


def test_exact_code_comes_first() -> None:
    assert airports.search("UIO")[0].iata == "UIO"
    assert airports.search("gye")[0].iata == "GYE"


def test_city_and_accent_insensitive_search() -> None:
    assert airports.search("zurich")[0].iata == "ZRH"
    assert airports.search("Zürich")[0].iata == "ZRH"
    assert airports.search("quito")[0].iata == "UIO"


def test_bigger_airports_win_ties() -> None:
    codes = [a.iata for a in airports.search("london", limit=5)]
    assert "LHR" in codes[:3]


def test_name_word_prefix() -> None:
    codes = [a.iata for a in airports.search("heathrow")]
    assert codes[0] == "LHR"


def test_empty_and_unknown_queries() -> None:
    assert airports.search("") == []
    assert airports.search("   ") == []
    assert airports.search("qqqqqqq") == []


def test_limit() -> None:
    assert len(airports.search("a", limit=5)) == 5


def test_label_shows_code_name_and_place() -> None:
    zrh = airports.by_code("ZRH")
    assert zrh is not None
    assert zrh.label.startswith("ZRH  ")
    assert "Zurich, Switzerland" in zrh.label


def test_parse_codes() -> None:
    assert airports.parse_codes("zrh, GVA zrh / bsl") == ["ZRH", "GVA", "BSL"]
    assert airports.parse_codes("Zurich") == []
