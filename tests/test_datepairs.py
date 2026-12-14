"""Date pair generation and validation for the watch dialog."""

from datetime import date

import pytest

from flightwatch import datepairs


def test_every_saturday_in_july_with_a_four_week_stay() -> None:
    start, end = datepairs.month_bounds(2027, 7)
    pairs = datepairs.every_weekday(5, start, end, 28)
    assert [p[0] for p in pairs] == [date(2027, 7, d) for d in (3, 10, 17, 24, 31)]
    assert pairs[0][1] == date(2027, 7, 31)
    assert pairs[-1][1] == date(2027, 8, 28)


def test_one_way_pairs_have_no_return() -> None:
    pairs = datepairs.every_weekday(0, date(2027, 1, 1), date(2027, 1, 31), None)
    assert all(ret is None for _, ret in pairs)
    assert pairs[0][0] == date(2027, 1, 4)  # first Monday


def test_past_dates_are_skipped() -> None:
    pairs = datepairs.every_weekday(
        5, date(2027, 7, 1), date(2027, 7, 31), 7, today=date(2027, 7, 15)
    )
    assert pairs[0][0] == date(2027, 7, 17)


def test_generation_is_capped() -> None:
    pairs = datepairs.every_weekday(0, date(2027, 1, 1), date(2040, 1, 1), 7)
    assert len(pairs) == datepairs.MAX_GENERATED


def test_bad_arguments() -> None:
    with pytest.raises(ValueError):
        datepairs.every_weekday(7, date(2027, 1, 1), date(2027, 2, 1), 7)
    with pytest.raises(ValueError):
        datepairs.every_weekday(1, date(2027, 1, 1), date(2027, 2, 1), 0)


def test_validate() -> None:
    today = date(2027, 1, 10)
    ok = datepairs.validate(date(2027, 2, 1), date(2027, 2, 8), round_trip=True, today=today)
    assert ok == ""
    assert "past" in datepairs.validate(date(2027, 1, 9), None, round_trip=False, today=today)
    assert "return date" in datepairs.validate(date(2027, 2, 1), None, round_trip=True, today=today)
    assert "before" in datepairs.validate(
        date(2027, 2, 8), date(2027, 2, 1), round_trip=True, today=today
    )
    assert datepairs.validate(date(2027, 2, 1), None, round_trip=False, today=today) == ""


def test_merge_skips_duplicates_and_sorts() -> None:
    a = (date(2027, 3, 1), date(2027, 3, 8))
    b = (date(2027, 2, 1), date(2027, 2, 8))
    merged, added = datepairs.merge([a], [b, a, b])
    assert merged == [b, a]
    assert added == 1


def test_label() -> None:
    assert datepairs.label(date(2027, 7, 3), date(2027, 7, 31)) == (
        "Sat 3 Jul → Sat 31 Jul 2027 · 28 nights"
    )
    assert datepairs.label(date(2027, 7, 3), date(2027, 7, 4)).endswith("1 night")
    assert datepairs.label(date(2027, 7, 3), None) == "Sat 3 Jul 2027"


def test_short_label() -> None:
    assert datepairs.short_label(date(2027, 2, 27), date(2027, 3, 20)) == (
        "27 Feb → 20 Mar 2027 · 21 nights"
    )
    assert datepairs.short_label(date(2027, 2, 27), None) == "27 Feb 2027"
