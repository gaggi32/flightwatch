"""Entry point: ``python -m flightwatch`` or the ``flightwatch`` script."""

import sys

from flightwatch.app import run


def main() -> int:
    """Start the desktop app and return its exit code."""
    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
