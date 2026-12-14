"""Smoke tests for the session 1 skeleton."""

import importlib
import subprocess
import sys

import pytest

import flightwatch

MODULES = [
    "flightwatch.__main__",
    "flightwatch.app",
    "flightwatch.config",
    "flightwatch.db",
    "flightwatch.serpapi_client",
    "flightwatch.checker",
    "flightwatch.scheduler",
    "flightwatch.alerts",
    "flightwatch.autostart",
    "flightwatch.background",
    "flightwatch.debug",
    "flightwatch.ui",
    "flightwatch.ui.main_window",
    "flightwatch.ui.tray",
    "flightwatch.ui.theme",
    "flightwatch.ui.icons",
    "flightwatch.ui.widgets",
    "flightwatch.ui.tasks",
    "flightwatch.ui.store",
    "flightwatch.ui.sidebar",
    "flightwatch.ui.dashboard",
    "flightwatch.ui.watch_detail",
    "flightwatch.ui.watch_dialog",
    "flightwatch.ui.alerts_view",
    "flightwatch.ui.settings_view",
    "flightwatch.ui.wizard",
    "flightwatch.airports",
    "flightwatch.datepairs",
    "flightwatch.summary",
    "flightwatch.changelog",
    "flightwatch.updates",
    "flightwatch.ui.updater",
    "flightwatch.ui.motion",
    "flightwatch.ui.whats_new",
    "flightwatch.resources",
]

# CLAUDE.md: business logic must stay importable without Qt.
QT_FREE_MODULES = [
    "flightwatch.config",
    "flightwatch.db",
    "flightwatch.checker",
    "flightwatch.serpapi_client",
    "flightwatch.scheduler",
    "flightwatch.alerts",
    "flightwatch.autostart",
    "flightwatch.debug",
    "flightwatch.airports",
    "flightwatch.datepairs",
    "flightwatch.summary",
    "flightwatch.changelog",
    "flightwatch.updates",
]


def test_version_is_a_string() -> None:
    assert isinstance(flightwatch.__version__, str)
    assert flightwatch.__version__


@pytest.mark.parametrize("name", MODULES)
def test_module_imports_and_has_docstring(name: str) -> None:
    module = importlib.import_module(name)
    assert module.__doc__, f"{name} has no module docstring"


@pytest.mark.parametrize("name", QT_FREE_MODULES)
def test_business_logic_does_not_import_qt(name: str) -> None:
    code = f"import sys, {name}; sys.exit('PySide6' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], check=False)
    assert result.returncode == 0, f"{name} pulls in PySide6"
