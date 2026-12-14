"""Settings, alert rules and the keyring-only API key."""

import json
from datetime import time
from pathlib import Path

from conftest import MemoryKeyring
from flightwatch import config
from flightwatch.config import AlertRules, Settings, load_settings, save_settings


def test_defaults_match_spec() -> None:
    s = Settings()
    assert s.monthly_budget == 240
    assert s.plan_size == 250
    assert s.billing_day == 1
    assert s.min_interval_minutes == 30
    assert s.theme == "dark"
    assert s.ntfy_server == "https://ntfy.sh"


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    s = Settings(monthly_budget=900, billing_day=15, quiet_hours_enabled=True, ntfy_topic="abc")
    save_settings(s, path)
    assert load_settings(path) == s
    assert not list(tmp_path.glob(".settings-*")), "temp file left behind"


def test_missing_or_corrupt_file_gives_defaults(tmp_path: Path) -> None:
    assert load_settings(tmp_path / "nope.json") == Settings()
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load_settings(bad) == Settings()
    bad.write_text("[1, 2]", encoding="utf-8")
    assert load_settings(bad) == Settings()


def test_unknown_keys_and_wrong_types_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "monthly_budget": "lots",
                "billing_day": 10,
                "paused": 1,
                "future_option": True,
                "theme": "neon",
            }
        ),
        encoding="utf-8",
    )
    s = load_settings(path)
    assert s.monthly_budget == 240
    assert s.billing_day == 10
    assert s.paused is False
    assert s.theme == "dark"


def test_values_are_clamped() -> None:
    s = Settings(billing_day=40, monthly_budget=-5, min_interval_minutes=0)
    assert s.billing_day == 31
    assert s.monthly_budget == 0
    assert s.min_interval_minutes == 1
    assert Settings(billing_day=0).billing_day == 1


def test_quiet_hours_parse_and_bad_values_fall_back() -> None:
    s = Settings(quiet_start="23:30", quiet_end="6:05")
    assert s.quiet_start_time == time(23, 30)
    assert s.quiet_end_time == time(6, 5)
    assert Settings(quiet_start="25:00").quiet_start == "22:00"
    assert Settings(quiet_end="soon").quiet_end == "07:00"


def test_settings_file_never_contains_the_api_key(
    tmp_path: Path, memory_keyring: MemoryKeyring
) -> None:
    config.set_api_key("secret-test-key")
    path = tmp_path / "settings.json"
    save_settings(Settings(), path)
    assert "secret-test-key" not in path.read_text(encoding="utf-8")
    assert "api_key" not in path.read_text(encoding="utf-8")


def test_api_key_lives_in_keyring(memory_keyring: MemoryKeyring) -> None:
    assert config.get_api_key() is None
    config.set_api_key("  abc123  ")
    assert config.get_api_key() == "abc123"
    assert memory_keyring.store == {(config.KEYRING_SERVICE, config.KEYRING_USER): "abc123"}
    config.set_api_key("")
    assert config.get_api_key() is None
    config.delete_api_key()  # deleting twice is fine


def test_data_dir_uses_platformdirs(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[str, object]] = []

    def fake_user_data_dir(name: str, appauthor: object = None) -> str:
        calls.append((name, appauthor))
        return str(tmp_path / "FlightWatch")

    monkeypatch.delenv(config.DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(config.platformdirs, "user_data_dir", fake_user_data_dir)
    assert config.default_db_path() == tmp_path / "FlightWatch" / "flightwatch.db"
    assert (tmp_path / "FlightWatch").is_dir()
    assert calls[0][0] == "FlightWatch"


def test_data_dir_env_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(config.DATA_DIR_ENV, str(tmp_path / "trial"))
    assert config.default_settings_path() == tmp_path / "trial" / "settings.json"
    assert (tmp_path / "trial").is_dir()


def test_alert_rules_defaults_and_round_trip() -> None:
    rules = AlertRules()
    assert rules.rise_enabled is False  # SPEC 5.5: off by default
    assert rules.target_enabled is False  # no target until the user sets one
    assert rules.drop_enabled and rules.low_level_enabled and rules.all_time_low_enabled
    assert rules.errors_enabled
    custom = AlertRules(target_enabled=True, target_price=900, drop_percent=None)
    assert AlertRules.from_dict(custom.to_dict()) == custom


def test_alert_rules_from_bad_data() -> None:
    assert AlertRules.from_dict(None) == AlertRules()
    rules = AlertRules.from_dict({"target_price": "cheap", "drop_percent": 7, "x": 1})
    assert rules.target_price is None
    assert rules.drop_percent == 7


def test_look_settings_round_trip_and_refuse_nonsense() -> None:
    settings = Settings(eye_comfort=True, motion="calm", watch_sort="price", alerts_seen_id=7)
    assert Settings.from_dict(settings.to_dict()) == settings
    assert Settings.from_dict({"motion": "wild"}).motion == "full"
