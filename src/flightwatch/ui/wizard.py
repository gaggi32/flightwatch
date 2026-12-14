"""First-run wizard (SPEC 7): welcome, get a SerpApi key, paste and test it,
optional ntfy setup, then create the first watch.

Shown once, when ``settings.first_run_done`` is false. The key goes to the
keyring as soon as the user leaves the key step; the ntfy topic is saved
with the settings at the end.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import replace

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from flightwatch import alerts, config
from flightwatch.serpapi_client import AccountInfo, SerpApiError
from flightwatch.ui import icons, motion, tasks, theme
from flightwatch.ui.settings_view import NTFY_HELP, SERPAPI_SIGNUP, account_text, test_key
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.tray import app_icon
from flightwatch.ui.widgets import PageStack, button, hbox, label

PAGES = 4


def suggest_topic() -> str:
    """A hard-to-guess ntfy topic (topics are public to anyone who knows the name)."""
    alphabet = string.ascii_lowercase + string.digits
    return "flightwatch-" + "".join(secrets.choice(alphabet) for _ in range(10))


class Dots(QWidget):
    """Step indicator: one dot per page, a longer one glides to where you are."""

    DOT, LONG, GAP = 6, 22, 6

    def __init__(self, count: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._count = count
        self._at = 0.0
        self._from = 0.0
        self._index = 0
        self._tween = motion.Tween(self, self._step)
        self.setFixedSize((count - 1) * (self.DOT + self.GAP) + self.LONG, 12)

    def set_current(self, index: int) -> None:
        self._index = index
        self._from = self._at
        self._tween.run(motion.GLIDE_MS if self.isVisible() else 0)

    def _step(self, t: float) -> None:
        self._at = motion.mix(self._from, self._index, t)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        x, y = 0.0, (self.height() - self.DOT) / 2
        for i in range(self._count):
            near = max(0.0, 1.0 - abs(i - self._at))  # 1 for the current one, 0 for the rest
            width = motion.mix(self.DOT, self.LONG, near)
            painter.setBrush(QColor(p.accent if i <= self._at + 0.5 else p.border_strong))
            painter.drawRoundedRect(QRectF(x, y, width, self.DOT), self.DOT / 2, self.DOT / 2)
            x += width + self.GAP
        painter.end()


class FirstRunWizard(QDialog):
    """``create_watch`` is True after the user chose to create a watch at the end."""

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.create_watch = False
        self.key_ok = False
        self.setWindowTitle("Welcome to FlightWatch")
        self.setModal(True)
        self.resize(640, 520)
        self.setMinimumSize(560, 480)

        self.stack = PageStack()
        self.stack.addWidget(self._welcome())
        self.stack.addWidget(self._key_page())
        self.stack.addWidget(self._ntfy_page())
        self.stack.addWidget(self._done_page())

        self.dots = Dots(PAGES)
        self.back_button = button("Back", "ghost")
        self.skip_button = button("Skip", "ghost")
        self.next_button = button("Get started", "primary")
        footer = QFrame()
        footer.setObjectName("dialogFooter")
        f = hbox(self.dots, None, self.back_button, self.skip_button, self.next_button)
        f.setContentsMargins(4 * SPACE, 2 * SPACE, 4 * SPACE, 2 * SPACE)
        footer.setLayout(f)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.stack, 1)
        root.addWidget(footer)

        self.back_button.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        self.skip_button.clicked.connect(self._skip)
        self.next_button.clicked.connect(self._next)
        self.go(0)

    # --- pages ------------------------------------------------------------------

    @staticmethod
    def _page() -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6 * SPACE, 5 * SPACE, 6 * SPACE, 3 * SPACE)
        layout.setSpacing(2 * SPACE)
        return page, layout

    def _welcome(self) -> QWidget:
        page, layout = self._page()
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(56, 56))
        layout.addWidget(logo)
        layout.addWidget(label("Welcome to FlightWatch", "title"))
        layout.addWidget(
            label(
                "FlightWatch keeps an eye on Google Flights prices for the routes and dates "
                "you choose, day and night, and tells you when a price is worth booking.",
                "muted",
                wrap=True,
            )
        )
        layout.addSpacing(SPACE)
        p = theme.current()
        for icon_name, text in (
            ("search", "Prices come from SerpApi. The free plan has 250 searches a month."),
            ("clock", "Checks are spread over the month so the searches last."),
            ("bell", "Alerts on this computer, and on your phone if you like."),
        ):
            pic = QLabel()
            pic.setPixmap(icons.pixmap(icon_name, p.accent, 20))
            row = hbox(pic, label(text, wrap=True), spacing=12)
            row.setStretch(1, 1)
            layout.addLayout(row)
        layout.addStretch(1)
        layout.addWidget(label("Setup takes about two minutes.", "caption"))
        return page

    def _key_page(self) -> QWidget:
        page, layout = self._page()
        layout.addWidget(label("Connect SerpApi", "title"))
        layout.addWidget(
            label(
                "1. Create a free account at SerpApi.\n"
                "2. Copy your private API key from its dashboard.\n"
                "3. Paste it here and test it. Testing does not use a search.",
                "muted",
                wrap=True,
            )
        )
        open_site = button("Open serpapi.com", None, "external")
        open_site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SERPAPI_SIGNUP)))
        layout.addLayout(hbox(open_site, None))
        layout.addSpacing(SPACE)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Paste your API key")
        self.key_edit.setText(config.get_api_key() or "")
        self.test_button = button("Test key", None, "key")
        row = hbox(self.key_edit, self.test_button)
        row.setStretch(0, 1)
        layout.addLayout(row)
        self.key_result = label("", "caption", wrap=True)
        layout.addWidget(self.key_result)
        layout.addStretch(1)
        layout.addWidget(
            label("The key is stored in your system keyring, never in a file.", "caption")
        )
        self.test_button.clicked.connect(self._test_key)
        self.key_edit.textChanged.connect(self._key_changed)
        return page

    def _ntfy_page(self) -> QWidget:
        page, layout = self._page()
        layout.addWidget(label("Alerts on your phone", "title"))
        layout.addWidget(
            label(
                "Optional. Install the free ntfy app (Android or iOS), tap + and subscribe to "
                "the topic below. FlightWatch sends price alerts there.",
                "muted",
                wrap=True,
            )
        )
        help_link = button("How to set up the ntfy app", "link")
        help_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(NTFY_HELP)))
        layout.addWidget(help_link)
        layout.addSpacing(SPACE)
        self.topic_edit = QLineEdit(self.store.settings.ntfy_topic or suggest_topic())
        self.topic_edit.setPlaceholderText("Topic name")
        self.ntfy_test = button("Send test", None, "phone")
        row = hbox(self.topic_edit, self.ntfy_test)
        row.setStretch(0, 1)
        layout.addLayout(row)
        self.ntfy_result = label(
            "Anyone who knows the topic can read it, so keep it hard to guess.",
            "caption",
            wrap=True,
        )
        layout.addWidget(self.ntfy_result)
        layout.addStretch(1)
        self.ntfy_test.clicked.connect(self._test_ntfy)
        return page

    def _done_page(self) -> QWidget:
        page, layout = self._page()
        pic = QLabel()
        pic.setPixmap(icons.pixmap("check", theme.current().accent, 40))
        layout.addWidget(pic)
        layout.addWidget(label("You're set", "title"))
        self.done_text = label("", "muted", wrap=True)
        layout.addWidget(self.done_text)
        layout.addSpacing(SPACE)
        self.create_button = button("Create my first watch", "primary", "plus")
        self.create_button.clicked.connect(self._create)
        layout.addLayout(hbox(self.create_button, None))
        layout.addStretch(1)
        layout.addWidget(label("You can change everything later in Settings.", "caption"))
        return page

    # --- navigation ----------------------------------------------------------------

    def go(self, index: int) -> None:
        index = max(0, min(PAGES - 1, index))
        self.stack.show_step(index)
        self.dots.set_current(index)
        self.back_button.setVisible(index > 0)
        self.skip_button.setVisible(index in (1, 2))
        self.next_button.setText(["Get started", "Continue", "Continue", "Finish"][index])
        self.next_button.setProperty("variant", "ghost" if index == 3 else "primary")
        theme.repolish(self.next_button)
        self.next_button.setEnabled(True)  # the key page disables it until a key is typed
        if index == 1:
            self._key_changed()
            self.key_edit.setFocus()
        if index == 3:
            has_key = bool(config.get_api_key())
            self.done_text.setText(
                "FlightWatch runs in the tray and checks prices on its own. Add a watch: a route "
                "and the dates you could fly."
                if has_key
                else "No SerpApi key yet, so nothing is checked until you add one in Settings. "
                "You can already set up your watches."
            )

    def _key_changed(self) -> None:
        self.key_ok = False
        if self.stack.currentIndex() == 1:
            self.next_button.setEnabled(bool(self.key_edit.text().strip()))

    def _next(self) -> None:
        index = self.stack.currentIndex()
        if index == 1 and not self._save_key():
            return
        if index == PAGES - 1:
            self._finish()
            return
        self.go(index + 1)

    def _skip(self) -> None:
        index = self.stack.currentIndex()
        if index == 2:
            self.topic_edit.clear()
        self.next_button.setEnabled(True)
        self.go(index + 1)

    def _save_key(self) -> bool:
        key = self.key_edit.text().strip()
        if not key:
            return True
        try:
            config.set_api_key(key)
        except Exception as exc:  # keyring backends raise their own errors
            self.key_result.setText(f"Could not save the key in the system keyring: {exc}")
            theme.set_prop(self.key_result, "role", "error")
            return False
        return True

    def _test_key(self) -> None:
        key = self.key_edit.text().strip()
        if not key:
            return
        self.test_button.setEnabled(False)
        self.key_result.setText("Testing…")
        theme.set_prop(self.key_result, "role", "caption")

        def done(info: AccountInfo) -> None:
            self.key_ok = True
            self.test_button.setEnabled(True)
            self.key_result.setText(account_text(info))
            theme.set_prop(self.key_result, "tone", "good")

        def failed(exc: Exception) -> None:
            self.test_button.setEnabled(True)
            self.key_result.setText(
                exc.message if isinstance(exc, SerpApiError) else "Could not test the key."
            )
            theme.set_prop(self.key_result, "role", "error")

        tasks.run(lambda: test_key(key), done, failed)

    def _test_ntfy(self) -> None:
        topic = self.topic_edit.text().strip()
        if not alerts.valid_topic(topic):
            self.ntfy_result.setText("Use letters, digits, - and _ only (max 64).")
            theme.set_prop(self.ntfy_result, "role", "error")
            return
        settings = replace(self.store.settings, ntfy_topic=topic)
        self.ntfy_test.setEnabled(False)

        def done(_r: object) -> None:
            self.ntfy_test.setEnabled(True)
            self.ntfy_result.setText("Sent. It should pop up on your phone in a few seconds.")
            theme.set_prop(self.ntfy_result, "role", "caption")
            theme.set_prop(self.ntfy_result, "tone", "good")

        def failed(exc: Exception) -> None:
            self.ntfy_test.setEnabled(True)
            self.ntfy_result.setText(str(exc) or "Sending failed.")
            theme.set_prop(self.ntfy_result, "role", "error")

        tasks.run(lambda: alerts.send_test_ntfy(settings), done, failed)

    def _create(self) -> None:
        self.create_watch = True
        self._finish()

    def _finish(self) -> None:
        topic = self.topic_edit.text().strip()
        if topic and not alerts.valid_topic(topic):
            topic = ""
        new = replace(
            self.store.settings,
            first_run_done=True,
            ntfy_topic=topic or self.store.settings.ntfy_topic,
        )
        self.store.settingsChanged.emit(new)
        self.accept()

    def reject(self) -> None:
        """Closing the wizard also counts as done: it never nags again."""
        new = replace(self.store.settings, first_run_done=True)
        self.store.settingsChanged.emit(new)
        super().reject()
