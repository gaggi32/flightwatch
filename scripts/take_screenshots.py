"""Render the README screenshots from made-up demo data.

    python scripts/take_screenshots.py [OUT_DIR] [--theme dark|light]

Writes dashboard.png, watch-detail.png, watch-dialog.png, alerts.png and
settings.png into OUT_DIR (default docs/screenshots). Everything runs
offscreen on a throw-away database with an in-memory keyring: no window
opens, your own data and key are not touched and nothing goes to the network.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # else no text offscreen

import keyring
from keyring.backend import KeyringBackend

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


class _DemoKeyring(KeyringBackend):
    """A fake saved key, so the screens look set up. Never leaves this process."""

    priority = 1

    def get_password(self, service: str, username: str) -> str | None:
        return "demo-key-not-real"

    def set_password(self, service: str, username: str, password: str) -> None:
        return None

    def delete_password(self, service: str, username: str) -> None:
        return None


def _seed(store: object, now: datetime) -> list[int]:
    from flightwatch import db
    from flightwatch.config import AlertRules
    from flightwatch.serpapi_client import MaxStops

    conn = store.conn  # type: ignore[attr-defined]
    rng = random.Random(7)
    start = date.today() + timedelta(days=75)
    url = "https://www.google.com/travel/flights"

    def watch(name, origins, destinations, pairs, prices, level, airlines, **kw):  # type: ignore[no-untyped-def]
        w = db.Watch(
            name=name,
            origins=origins,
            destinations=destinations,
            date_pairs=[
                db.DatePair(start + timedelta(days=o), start + timedelta(days=r)) for o, r in pairs
            ],
            **kw,
        )
        # Straight into the database: Store.save_watch would wake the runner,
        # which would check the new (never-checked) pairs.
        w = db.add_watch(conn, w, now=now - timedelta(days=12))
        assert w.id is not None
        for p_index, pair in enumerate(w.date_pairs):
            assert pair.id is not None
            offset = p_index * 35
            for n, price in enumerate(prices):
                db.add_check(
                    conn,
                    db.Check(
                        watch_id=w.id,
                        date_pair_id=pair.id,
                        checked_at=now - timedelta(hours=(len(prices) - n) * 8 + p_index),
                        price=price + offset,
                        price_level=level(price),
                        typical_low=prices[0] - 90,
                        typical_high=prices[0] + 60,
                        airlines=airlines,
                        stops=1,
                        duration_minutes=870 + p_index * 25,
                        booking_url=url,
                    ),
                )
            db.set_pair_checked(conn, pair.id, now - timedelta(hours=2, minutes=10 + p_index * 40))
        return w.id

    walk, price = [], 1180
    for _ in range(30):
        price = max(990, min(1260, price + rng.randint(-45, 38)))
        walk.append(price)
    ecuador = watch(
        "Ecuador family trip",
        ["ZRH"],
        ["UIO", "GYE"],
        [(0, 21), (7, 28), (14, 35)],
        walk,
        lambda p: "low" if p < 1100 else "typical",
        ["Iberia", "KLM"],
        adults=3,
        rules=AlertRules(target_enabled=True, target_price=1050),
    )
    lisbon = watch(
        "Lisbon long weekend",
        ["ZRH", "BSL"],
        ["LIS"],
        [(30, 34)],
        [312, 298, 305, 289, 276, 281, 264, 259],
        lambda p: "low" if p < 270 else "typical",
        ["TAP Air Portugal"],
        max_stops=MaxStops.NONSTOP,
    )
    watch(
        "New York in spring",
        ["GVA"],
        ["JFK", "EWR"],
        [(100, 110), (107, 117)],
        [742, 768, 781, 795, 812, 836],
        lambda p: "high" if p > 800 else "typical",
        ["SWISS", "United"],
    )

    alerts = [
        (
            ecuador,
            "all_time_low",
            "ZRH → UIO/GYE: CHF 1'012",
            "New all-time low (was CHF 1'034)",
            1012,
            3,
        ),
        (lisbon, "low_level", "ZRH/BSL → LIS: CHF 264", "Google rates this price as low", 264, 11),
        (
            ecuador,
            "target",
            "ZRH → UIO/GYE: CHF 1'034",
            "At or below your target of CHF 1'050",
            1034,
            27,
        ),
        (lisbon, "drop", "ZRH/BSL → LIS: CHF 276", "Down CHF 13 since last check", 276, 40),
        (
            None,
            "quota_low",
            "FlightWatch: search budget almost used up",
            "23 of 240 searches left this cycle.",
            None,
            70,
        ),
    ]
    for n, (watch_id, rule, title, message, amount, hours) in enumerate(alerts):
        db.insert_alert(
            conn,
            db.Alert(
                rule=rule,
                title=title,
                message=message,
                dedup_key=f"demo:{n}",
                created_at=now - timedelta(hours=hours),
                watch_id=watch_id,
                price=amount,
                url=url if amount else None,
                status="delivered",
            ),
        )
    return [ecuador]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", nargs="?", type=Path, default=ROOT / "docs" / "screenshots")
    parser.add_argument("--theme", choices=["dark", "light"], default="dark")
    args = parser.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    keyring.set_keyring(_DemoKeyring())
    tmp = Path(tempfile.mkdtemp(prefix="fw-shots-"))
    os.environ["FLIGHTWATCH_DATA_DIR"] = str(tmp)

    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QWidget

    from flightwatch import scheduler
    from flightwatch.app import create_app
    from flightwatch.background import CheckRunner
    from flightwatch.config import Settings
    from flightwatch.serpapi_client import SearchResult
    from flightwatch.ui import theme
    from flightwatch.ui.main_window import MainWindow
    from flightwatch.ui.store import Store
    from flightwatch.ui.watch_dialog import WatchDialog

    class _Offline:
        """Stands in for SerpApi if anything were due: answers locally, sends nothing."""

        def search(self, query: object, *, watch_id: int | None = None) -> SearchResult:
            return SearchResult(price=None)

    app = create_app([])
    theme.apply(app, args.theme)
    settings = Settings(first_run_done=True, theme=args.theme, ntfy_topic="flightwatch-demo-7f3k")
    runner = CheckRunner(tmp / "fw.db", settings, client_factory=lambda _ledger: _Offline())
    store = Store(tmp / "fw.db", settings, runner)
    [ecuador] = _seed(store, scheduler.local_now())

    def settle(ms: int = 700) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def shot(widget: QWidget, name: str) -> None:
        settle()
        widget.grab().save(str(out / f"{name}.png"))
        print("wrote", out / f"{name}.png")

    window = MainWindow(store)
    window.resize(1280, 820)
    window.show()
    runner.tick()  # plan only: nothing is due
    window.refresh()
    window.navigate("dashboard")
    shot(window, "dashboard")
    window.show_watch(ecuador)
    shot(window, "watch-detail")
    window.navigate("alerts")
    shot(window, "alerts")
    window.navigate("settings")
    shot(window, "settings")

    dialog = WatchDialog(store, store.watch(ecuador), parent=window)
    dialog.show()
    dialog.go(1)
    settle()
    if focused := dialog.focusWidget():
        focused.clearFocus()  # no selected text in the date field
    shot(dialog, "watch-dialog")
    dialog.close()

    window.allow_quit()
    window.close()
    runner.shutdown()
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
