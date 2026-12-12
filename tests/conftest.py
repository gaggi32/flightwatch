"""Shared test setup."""

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import keyring
import pytest
from keyring.backend import KeyringBackend

# Run Qt tests without opening real windows on the developer's desktop.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).parent / "fixtures" / "serpapi"


def load_fixture(name: str) -> dict[str, Any]:
    """A saved fake SerpApi response (no real keys, no network)."""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach the internet: real httpx transports fail loudly."""
    import httpx

    def refuse(self: object, request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"test tried a real HTTP request to {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


@pytest.fixture
def fixture_json() -> Callable[[str], dict[str, Any]]:
    return load_fixture


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    from flightwatch import db

    connection = db.connect(":memory:")
    yield connection
    connection.close()


class MemoryKeyring(KeyringBackend):
    """Keeps passwords in a dict so tests never touch the real system keyring."""

    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        from keyring.errors import PasswordDeleteError

        if (service, username) not in self.store:
            raise PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture
def memory_keyring() -> Iterator[MemoryKeyring]:
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture
def ui_store(qapp: Any, tmp_path: Path, memory_keyring: MemoryKeyring) -> Iterator[Any]:
    """A Store with a real (never started) CheckRunner on a temporary database."""
    from flightwatch.background import CheckRunner
    from flightwatch.config import Settings
    from flightwatch.ui import theme
    from flightwatch.ui.store import Store

    if not qapp.styleSheet() or theme.current().name != "dark":
        theme.apply(qapp, "dark")  # restyling every live widget is slow: only when needed
    settings = Settings(first_run_done=True)
    runner = CheckRunner(tmp_path / "fw.db", settings)
    store = Store(tmp_path / "fw.db", settings, runner)
    yield store
    runner.shutdown()
    store.close()
