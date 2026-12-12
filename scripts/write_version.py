"""Write src/flightwatch/_version.py from a release tag (SPEC 9).

The release workflow runs this before PyInstaller, so the app shows the
version of the release it was built for:
    python scripts/write_version.py v1.2.0   ->  __version__ = "1.2.0"

_version.py is git-ignored; without it the app reports 0.0.0.dev0.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "src" / "flightwatch" / "_version.py"
# 1.2.3, optionally with a pre-release or build suffix: 1.2.3-beta.1, 1.2.3rc1
TAG = re.compile(r"^v?(\d+\.\d+\.\d+(?:[-.+]?[0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*)?)$")


def version_from_tag(tag: str) -> str:
    """``v1.2.0`` -> ``1.2.0``; raises ValueError for anything that is not a version."""
    match = TAG.match(tag.strip())
    if not match:
        raise ValueError(f"release tag {tag!r} is not a version like v1.2.0")
    return match.group(1)


def write(tag: str, target: Path = TARGET) -> str:
    version = version_from_tag(tag)
    target.write_text(
        f'"""Written by scripts/write_version.py from the release tag."""\n\n'
        f'__version__ = "{version}"\n',
        encoding="utf-8",
    )
    return version


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python scripts/write_version.py <tag>", file=sys.stderr)
        return 2
    try:
        version = write(argv[0])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"version {version} -> {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
