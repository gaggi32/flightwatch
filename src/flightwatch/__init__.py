"""FlightWatch: watches Google Flights prices via SerpApi and alerts on PC and phone."""

try:
    from flightwatch._version import __version__
except ImportError:  # not a release build: _version.py is written from the release tag
    __version__ = "0.0.0.dev0"

__all__ = ["__version__"]
