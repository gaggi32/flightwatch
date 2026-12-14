"""Is a newer FlightWatch out? Asks GitHub for the latest release. No Qt here.

FlightWatch never downloads or installs anything itself: the app shows a notice
and opens the release page in the browser. The request carries nothing about the
user, and it costs no SerpApi search.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

import httpx

REPO = "michi-121/flightwatch"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"  # never a pre-release
TIMEOUT = 15.0
# What scripts/package.py names the installer for each system.
INSTALLERS = {
    "win32": "-windows-setup.exe",
    "darwin": "-macos.dmg",
    "linux": "-linux-x86_64.AppImage",
}

_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(.*)")


class UpdateError(Exception):
    """The check failed. The message can be shown to the user."""


@dataclass(frozen=True)
class Release:
    version: str  # without the "v"
    url: str  # its page on GitHub


def _key(version: str) -> tuple[int, int, int, bool] | None:
    """Sorts versions; a pre-release (1.2.0-beta.1) comes before its release (1.2.0)."""
    match = _VERSION.fullmatch(version.strip())
    if match is None:
        return None
    return int(match[1]), int(match[2]), int(match[3]), not match[4]


def is_release_build(version: str) -> bool:
    """False for an app run from source or built as a test (0.0.0...)."""
    key = _key(version)
    return key is not None and key[:3] != (0, 0, 0)


def is_newer(version: str, running: str) -> bool:
    new, now = _key(version), _key(running)
    return new is not None and now is not None and new > now


def fetch_latest(
    *, platform: str = sys.platform, transport: httpx.BaseTransport | None = None
) -> Release | None:
    """The latest release, or None while it has no installer for this system.

    A release is published first and its installers are attached some minutes
    later, when they are built. Raises UpdateError.
    """
    try:
        # Redirects: GitHub answers with one when a repository or account is renamed.
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True, transport=transport) as client:
            response = client.get(
                LATEST_URL,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "FlightWatch"},
            )
    except httpx.HTTPError as exc:
        raise UpdateError("Could not reach GitHub. Check your internet connection.") from exc
    if response.status_code in (403, 429):
        raise UpdateError("GitHub is refusing more requests for now. Try again in an hour.")
    if response.status_code != 200:
        raise UpdateError(f"GitHub could not answer (error {response.status_code}).")
    try:
        data = response.json()
        version = str(data["tag_name"]).removeprefix("v")
        url = str(data["html_url"])
        names = [str(a["name"]) for a in data["assets"] if a.get("state") == "uploaded"]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UpdateError("GitHub sent an answer FlightWatch does not understand.") from exc
    if _key(version) is None or not url.startswith("https://github.com/"):
        raise UpdateError("GitHub sent an answer FlightWatch does not understand.")
    installer = INSTALLERS.get(platform)
    if installer is None or not any(name.endswith(installer) for name in names):
        return None
    return Release(version, url)
