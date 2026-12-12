"""Bundled IATA airport list and the search behind the airport autocomplete (SPEC 7).

The list in ``resources/airports.json`` comes from OurAirports (public
domain), built by ``scripts/build_airports.py``. No Qt here.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib import resources

_CODE_RE = re.compile(r"\b([A-Za-z]{3})\b")


@dataclass(frozen=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str
    size: int = 1  # 3 large, 2 medium, 1 small

    @property
    def place(self) -> str:
        return ", ".join(part for part in (self.city, self.country) if part)

    @property
    def label(self) -> str:
        """What the autocomplete shows: "ZRH  Zürich Airport · Zurich, Switzerland"."""
        return (
            f"{self.iata}  {self.name} · {self.place}"
            if self.place
            else f"{self.iata}  {self.name}"
        )


def fold(text: str) -> str:
    """Lower case without accents, so "zurich" finds "Zürich"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


@cache
def load_airports() -> tuple[Airport, ...]:
    raw = resources.files("flightwatch.resources").joinpath("airports.json").read_text("utf-8")
    return tuple(
        Airport(iata=str(e[0]), name=str(e[1]), city=str(e[2]), country=str(e[3]), size=int(e[4]))
        for e in json.loads(raw)
    )


@cache
def _index() -> dict[str, Airport]:
    return {a.iata: a for a in load_airports()}


@cache
def _folded() -> tuple[tuple[Airport, str, str, str], ...]:
    return tuple((a, fold(a.city), fold(a.name), fold(a.country)) for a in load_airports())


_WORD_SPLIT = re.compile(r"[\s\-/(),.]+")


def _word_prefix(query: str, text: str) -> bool:
    return any(word.startswith(query) for word in _WORD_SPLIT.split(text))


def by_code(code: str) -> Airport | None:
    return _index().get(code.strip().upper())


def search(
    text: str, limit: int = 12, airports: tuple[Airport, ...] | None = None
) -> list[Airport]:
    """Airports matching ``text`` by code, city, name or country, best match first.

    Order: exact code, code prefix, city prefix, name word prefix, then any
    other substring match; ties go to bigger airports.
    """
    query = fold(text.strip())
    if not query:
        return []
    rows = (
        _folded()
        if airports is None
        else tuple((a, fold(a.city), fold(a.name), fold(a.country)) for a in airports)
    )
    scored: list[tuple[int, int, str, Airport]] = []
    for airport, city, name, country in rows:
        code = airport.iata.casefold()
        if code == query:
            score = 0
        elif code.startswith(query):
            score = 1
        elif city.startswith(query):
            score = 2
        elif _word_prefix(query, name) or _word_prefix(query, city):
            score = 3
        elif query in name or query in city:
            score = 4
        elif country.startswith(query):
            score = 5
        else:
            continue
        scored.append((score, -airport.size, airport.iata, airport))
    scored.sort(key=lambda item: item[:3])
    return [item[3] for item in scored[:limit]]


def parse_codes(text: str) -> list[str]:
    """Three-letter codes in free text ("zrh, GVA") as upper case, in order, no duplicates."""
    codes: list[str] = []
    for match in _CODE_RE.finditer(text):
        code = match.group(1).upper()
        if code not in codes:
            codes.append(code)
    return codes
