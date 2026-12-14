"""Date pairs for a watch: validation and generation (SPEC 7, add/edit watch step 2).

"Every Saturday in July with a 4-week stay" becomes a list of
(outbound, return) pairs. No Qt here.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

MAX_GENERATED = 60  # a generator run never adds more than this many pairs

WEEKDAYS = list(calendar.day_name)  # Monday first, matches date.weekday()

Pair = tuple[date, date | None]


def month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def every_weekday(
    weekday: int, start: date, end: date, stay_days: int | None, *, today: date | None = None
) -> list[Pair]:
    """One pair per ``weekday`` (0 = Monday) in [start, end], skipping past dates.

    ``stay_days`` None makes one-way pairs. At most ``MAX_GENERATED`` pairs.
    """
    if not 0 <= weekday <= 6:
        raise ValueError("weekday must be 0-6")
    if stay_days is not None and stay_days < 1:
        raise ValueError("a stay is at least one day")
    first = max(start, today) if today else start
    first += timedelta(days=(weekday - first.weekday()) % 7)
    pairs: list[Pair] = []
    day = first
    while day <= end and len(pairs) < MAX_GENERATED:
        pairs.append((day, day + timedelta(days=stay_days) if stay_days is not None else None))
        day += timedelta(days=7)
    return pairs


def validate(outbound: date, return_date: date | None, *, round_trip: bool, today: date) -> str:
    """An error message for a pair the user wants to add, or "" when it is fine."""
    if outbound < today:
        return "The outbound date is in the past."
    if round_trip:
        if return_date is None:
            return "A round trip needs a return date."
        if return_date < outbound:
            return "The return date is before the outbound date."
    return ""


def merge(existing: list[Pair], new: list[Pair]) -> tuple[list[Pair], int]:
    """``existing`` plus the pairs of ``new`` not already in it, sorted. Also returns how many
    were added."""
    seen = set(existing)
    added: list[Pair] = []
    for pair in new:
        if pair not in seen:
            seen.add(pair)
            added.append(pair)
    merged = sorted([*existing, *added], key=lambda p: (p[0], p[1] or p[0]))
    return merged, len(added)


def label(outbound: date, return_date: date | None) -> str:
    """ "Sat 4 Jul → Sat 1 Aug 2026" style, compact and readable."""

    def short(d: date) -> str:
        return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"

    if return_date is None:
        return f"{short(outbound)} {outbound.year}"
    nights = (return_date - outbound).days
    stay = "1 night" if nights == 1 else f"{nights} nights"
    return f"{short(outbound)} → {short(return_date)} {return_date.year} · {stay}"


def short_label(outbound: date, return_date: date | None) -> str:
    """ "27 Feb → 20 Mar 2027 · 21 nights": ``label`` without the weekdays."""
    out = f"{outbound.day} {outbound:%b}"
    if return_date is None:
        return f"{out} {outbound.year}"
    nights = (return_date - outbound).days
    stay = "1 night" if nights == 1 else f"{nights} nights"
    return f"{out} → {return_date.day} {return_date:%b} {return_date.year} · {stay}"
