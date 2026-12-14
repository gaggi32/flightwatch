"""CHANGELOG.md read as data, for the "What's new" card after an update. No Qt here.

Same rules as the sibling apps (Dash, Lingo, Flashcards): ``## [x.y.z] - date``
starts a version, ``### Added`` a section, ``- `` an item and an indented line
carries on the item above it. Release builds bundle the file next to the other
resources; a source checkout reads it from the repository.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

CAP = 5  # at most this many versions on the card

_VERSION = re.compile(r"^##\s+\[v?(\d+\.\d+\.\d+)\](?:\s*[-–—]\s*(\S+))?\s*$")
_SECTION = re.compile(r"^###\s+(.+?)\s*$")
_ITEM = re.compile(r"^[-*]\s+(.+)$")


@dataclass
class Entry:
    version: str
    date: str = ""  # as written, "" when the heading has none
    sections: list[tuple[str, list[str]]] = field(default_factory=list)

    @property
    def changes(self) -> int:
        return sum(len(items) for _heading, items in self.sections)


def parse(text: str) -> list[Entry]:
    """Every released version in file order (newest first); "Unreleased" is skipped."""
    entries: list[Entry] = []
    entry: Entry | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            match = _VERSION.match(line)
            entry = Entry(match[1], match[2] or "") if match else None
            if entry is not None:
                entries.append(entry)
            continue
        if entry is None:
            continue
        if heading := _SECTION.match(line):
            entry.sections.append((heading[1], []))
        elif entry.sections:
            items = entry.sections[-1][1]
            if item := _ITEM.match(line):
                items.append(item[1].strip())
            elif items and re.match(r"^\s+\S", line):
                items[-1] += f" {line.strip()}"
    for e in entries:
        e.sections = [s for s in e.sections if s[1]]
    return entries


def _parts(version: str) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def whats_new(entries: list[Entry], last_seen: str, running: str, *, fresh: bool) -> list[Entry]:
    """The versions to show after an update, newest first; empty when there is nothing to show.

    ``fresh`` is a new install: nobody needs the history of an app they just
    met. An update from a version that did not record ``last_seen`` yet shows
    the running version only.
    """
    now = _parts(running)
    if now is None or fresh:  # a development build, or a new install
        return []
    seen = _parts(last_seen)
    picked = []
    for entry in entries:
        version = _parts(entry.version)
        if version is None or not entry.sections:
            continue
        if version == now if seen is None else seen < version <= now:
            picked.append(entry)
    return picked[:CAP]


def load() -> list[Entry]:
    """The bundled changelog, or the repository's when running from source."""
    bundled = resources.files("flightwatch.resources").joinpath("CHANGELOG.md")
    try:
        return parse(bundled.read_text("utf-8"))
    except OSError:
        pass
    try:
        return parse((Path(__file__).resolve().parents[2] / "CHANGELOG.md").read_text("utf-8"))
    except OSError:
        return []
