"""Settings model and load/save, plus the per-watch alert rules model.

Settings live as JSON in ``platformdirs.user_data_dir("FlightWatch")``. The
SerpApi key is stored with keyring and never written to a plain file. No Qt
here.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from datetime import time
from pathlib import Path
from typing import Any

import keyring
import keyring.errors
import platformdirs

APP_NAME = "FlightWatch"
SETTINGS_FILE = "settings.json"
DB_FILE = "flightwatch.db"
KEYRING_SERVICE = APP_NAME
KEYRING_USER = "serpapi_api_key"
DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DATA_DIR_ENV = "FLIGHTWATCH_DATA_DIR"


def data_dir() -> Path:
    """Folder for the user's settings and database (created if missing).

    ``FLIGHTWATCH_DATA_DIR`` overrides it, e.g. to try a build without
    touching your real watches.
    """
    override = os.environ.get(DATA_DIR_ENV)
    path = Path(override or platformdirs.user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_db_path() -> Path:
    return data_dir() / DB_FILE


def default_settings_path() -> Path:
    return data_dir() / SETTINGS_FILE


@dataclass
class AlertRules:
    """Per-watch alert rules (SPEC 5). Each rule can be switched off.

    Amounts are integers in the watch's currency.
    """

    # 1. Price at or below target.
    target_enabled: bool = False
    target_price: int | None = None
    # 2. Drop of at least ``drop_amount`` since the last check, or
    #    ``drop_percent`` % below the lowest price seen so far.
    drop_enabled: bool = True
    drop_amount: int | None = 50
    drop_percent: float | None = 5.0
    # 3. Google rates the price "low" (only when it changes to low).
    low_level_enabled: bool = True
    # 4. New all-time low for this watch.
    all_time_low_enabled: bool = True
    # 5. Rise of at least ``rise_amount`` since the last check ("book soon").
    rise_enabled: bool = False
    rise_amount: int | None = 50
    # 6. Errors: quota low, invalid key, failed checks in a row.
    errors_enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AlertRules:
        """Build rules from stored data; unknown keys and bad values fall back to defaults."""
        return _from_dict(cls, data or {})


@dataclass
class Settings:
    """App-wide settings. The SerpApi key is not part of this (see keyring helpers)."""

    plan_size: int = 250  # searches per month in the user's SerpApi plan
    monthly_budget: int = 240  # searches FlightWatch may spend per billing cycle
    billing_day: int = 1  # day of month the SerpApi quota resets (1-31)
    min_interval_minutes: int = 30
    quiet_hours_enabled: bool = False
    quiet_start: str = "22:00"
    quiet_end: str = "07:00"
    ntfy_topic: str = ""
    ntfy_server: str = DEFAULT_NTFY_SERVER
    theme: str = "dark"  # "dark" or "light"
    eye_comfort: bool = False  # warm colours with almost no blue light, in either theme
    motion: str = "full"  # "full", "calm" or "off"
    watch_sort: str = "added"  # order of the dashboard cards, see summary.SORTS
    start_with_system: bool = False
    minimize_to_tray: bool = True
    language: str = "en"
    default_currency: str = "CHF"
    paused: bool = False
    first_run_done: bool = False  # the first-run wizard was shown (or closed)
    last_seen_version: str = ""  # whose "What's new" card was read ("" before 1.1)
    check_updates: bool = True  # ask GitHub once a day whether a newer version is out
    update_skipped: str = ""  # the version the user does not want to hear about
    update_told: str = ""  # the version a desktop toast announced already
    alerts_seen_id: int = -1  # newest alert the user has seen (-1: not set yet)

    def __post_init__(self) -> None:
        self.plan_size = max(0, self.plan_size)
        self.monthly_budget = max(0, self.monthly_budget)
        self.billing_day = min(31, max(1, self.billing_day))
        self.min_interval_minutes = max(1, self.min_interval_minutes)
        if self.theme not in ("dark", "light"):
            self.theme = "dark"
        if self.motion not in ("full", "calm", "off"):
            self.motion = "full"
        for name in ("quiet_start", "quiet_end"):
            try:
                parse_hhmm(getattr(self, name))
            except ValueError:
                setattr(self, name, getattr(Settings, name))
        self.ntfy_server = self.ntfy_server.strip().rstrip("/") or DEFAULT_NTFY_SERVER
        self.default_currency = self.default_currency.strip().upper() or "CHF"

    @property
    def quiet_start_time(self) -> time:
        return parse_hhmm(self.quiet_start)

    @property
    def quiet_end_time(self) -> time:
        return parse_hhmm(self.quiet_end)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Settings:
        return _from_dict(cls, data or {})


def parse_hhmm(value: str) -> time:
    """Parse "HH:MM" (24 h). Raises ValueError on anything else."""
    hours, sep, minutes = value.partition(":")
    if not sep or not hours.isdigit() or not minutes.isdigit() or len(minutes) != 2:
        raise ValueError(f"not a HH:MM time: {value!r}")
    return time(int(hours), int(minutes))


def _from_dict[T](cls: type[T], data: dict[str, Any]) -> T:
    defaults = cls()
    kwargs: dict[str, Any] = {}
    for f in fields(cls):  # type: ignore[arg-type]
        if f.name not in data:
            continue
        value = data[f.name]
        default = getattr(defaults, f.name)
        if _type_ok(value, default, str(f.type)):
            kwargs[f.name] = value
    return cls(**kwargs)


def _type_ok(value: Any, default: Any, annotation: str) -> bool:
    if value is None:
        return "None" in annotation
    if isinstance(default, bool) or annotation.startswith("bool"):
        return isinstance(value, bool)
    if "float" in annotation:
        return isinstance(value, int | float) and not isinstance(value, bool)
    if "int" in annotation:
        return isinstance(value, int) and not isinstance(value, bool)
    if "str" in annotation:
        return isinstance(value, str)
    return True


def load_settings(path: Path | None = None) -> Settings:
    """Load settings; a missing or corrupt file gives the defaults."""
    path = path or default_settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    return Settings.from_dict(data)


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Write settings atomically (temp file + rename)."""
    path = path or default_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(settings.to_dict(), fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --- SerpApi key (keyring only, never a plain file) -------------------------


def get_api_key() -> str | None:
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER) or None
    except keyring.errors.KeyringError:
        return None


def set_api_key(key: str) -> None:
    key = key.strip()
    if not key:
        delete_api_key()
        return
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)


def delete_api_key() -> None:
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
