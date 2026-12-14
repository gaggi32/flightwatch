"""The "What's new" card the dashboard shows once after an update.

Read from CHANGELOG.md (``flightwatch/changelog.py``). "Got it" folds it away
and remembers the version.
"""

from __future__ import annotations

import html
import re
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from flightwatch.changelog import Entry
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import Badge, Card, button, capped, hbox, label

TAGS = {
    "added": ("New", "good"),
    "changed": ("Improved", "accent"),
    "fixed": ("Fixed", "warn"),
    "removed": ("Removed", "bad"),
}


def date_text(iso: str) -> str:
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{day.day} {day:%b %Y}"


def rich(text: str) -> str:
    """The changelog's **bold** as bold, `code` as plain words, nothing else as HTML."""
    safe = html.escape(text, quote=False)
    safe = re.sub(r"\*\*(.+?)\*\*", r"<span style='font-weight:600'>\1</span>", safe)
    return re.sub(r"`(.+?)`", r"\1", safe)


class WhatsNewCard(Card):
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("card", parent)
        self.title = label("What's new", "h2")
        self.version = label("", "caption")
        self.done_button = button("Got it")
        self.done_button.clicked.connect(self.dismissed)
        head = QVBoxLayout()
        head.setSpacing(0)
        head.addWidget(self.title)
        head.addWidget(self.version)
        row = hbox()
        row.addLayout(head, 1)
        row.addWidget(self.done_button, 0, Qt.AlignmentFlag.AlignTop)
        self.body.setContentsMargins(20, 2 * SPACE, 2 * SPACE, 20)
        self.body.addLayout(row)
        self._notes: QWidget | None = None

    def set_entries(self, entries: list[Entry]) -> None:
        if self._notes is not None:
            self._notes.deleteLater()
        notes = QWidget()
        layout = QVBoxLayout(notes)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.version.setText(
            f"FlightWatch {entries[0].version}, {date_text(entries[0].date)}" if entries else ""
        )
        for n, entry in enumerate(entries):
            if n:
                layout.addSpacing(SPACE)
                layout.addWidget(label(f"{entry.version}, {date_text(entry.date)}", "h3"))
            for heading, items in entry.sections:
                layout.addLayout(hbox(Badge(*TAGS.get(heading.lower(), (heading, ""))), None))
                for item in items:
                    text = label(rich(item), wrap=True)
                    text.setTextFormat(Qt.TextFormat.RichText)
                    layout.addWidget(text)
                layout.addSpacing(4)
        holder = QWidget()
        holder.setLayout(capped(notes, 760))
        self._notes = holder
        self.body.addWidget(holder)
