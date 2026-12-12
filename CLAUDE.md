# FlightWatch: project guide for Claude Code

FlightWatch is an open-source desktop app that watches Google Flights prices
(via SerpApi) for chosen routes and dates around the clock, and alerts the
user on their PC and phone when defined events happen.

The full product spec is in docs/SPEC.md. Read it before any work.
The build plan is in docs/SESSIONS.md. Do only the session you are asked to do.

## Stack (do not change without asking)
- Python 3.12
- UI: PySide6 (Qt 6), charts with pyqtgraph
- HTTP: httpx
- Storage: SQLite via the standard library sqlite3
- Secrets: keyring (the SerpApi key is never written to a plain file)
- Scheduling: QTimer in the app process, no external scheduler
- Phone alerts: ntfy.sh (HTTP POST)
- Packaging: PyInstaller, one-folder build, zipped per OS
- CI: GitHub Actions
- Tests: pytest, pytest-qt; lint: ruff; types: mypy (non-strict)

## Layout
src/flightwatch/
  __main__.py        entry point (python -m flightwatch)
  app.py             QApplication setup, theme, tray icon
  config.py          settings model + load/save (platformdirs)
  db.py              SQLite schema, migrations, queries
  serpapi_client.py  all SerpApi calls, nothing else talks to the API
  checker.py         runs one check, decides which alerts fire (pure logic)
  scheduler.py       budget/interval maths, tick planning, batch runner (no Qt)
  background.py      QTimer loop + QThreadPool worker driving scheduler.py
  alerts.py          ntfy sending, delivery, quiet-hours summary (no Qt)
  autostart.py       start with system: Windows/macOS/Linux in one module
  debug.py           hidden --debug-check: one check against a fake response
  ui/                windows, widgets, styles (one file per screen); tray.py
  resources/         icons, qss theme
tests/
.github/workflows/

## Rules
- Keep business logic (checker.py, scheduler maths, db.py) free of Qt so it
  can be unit tested without a display.
- Never block the UI thread: network calls run in a QThreadPool worker.
- Never commit secrets, tokens, real API responses with keys, or the user's DB.
- Every SerpApi call goes through serpapi_client.py and is counted against
  the monthly budget before it is sent.
- All prices are stored as integers in the user's chosen currency.
- Store user data in platformdirs.user_data_dir("FlightWatch").
- After each change: run `ruff check .`, `ruff format .`, `pytest`. Fix
  failures before saying a task is done.
- Keep README.md up to date when features or setup steps change.
- Small, focused commits with clear messages. Do not push or tag releases
  unless asked.