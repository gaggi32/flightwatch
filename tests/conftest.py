"""Shared test setup."""

import os

# Run Qt tests without opening real windows on the developer's desktop.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
