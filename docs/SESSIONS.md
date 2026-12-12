# Build plan: one prompt per Claude Code session

Start each session in the repo folder with `claude` and paste the prompt.
End each session by reviewing the diff and committing.

## Session 1: skeleton and tooling
Read CLAUDE.md and docs/SPEC.md. Create the project skeleton exactly as in
the CLAUDE.md layout: pyproject.toml (deps, ruff, mypy, pytest config),
.gitignore, LICENSE (MIT), empty modules with docstrings, a minimal
PySide6 window that opens via `python -m flightwatch`, and ci.yml from
SPEC section 9. Add a short README. Make sure ruff and pytest pass.

## Session 2: data and logic
Implement config.py, db.py (schema + migrations), serpapi_client.py,
checker.py and the budget/interval maths in scheduler.py per SPEC 2–5,
without any UI. Write thorough pytest tests using saved fake SerpApi JSON
fixtures (no real keys, no network). Cover every alert rule, deduplication,
budget reset and the sleep/wake catch-up case.

## Session 3: alerts and background running
Implement alerts.py (tray toast + ntfy), the QTimer scheduler with
QThreadPool workers, tray icon and menu, minimise to tray, and the
start-with-system module (SPEC 6, 8). Add a hidden debug command that runs
one check against a fixture so it can be tested without spending searches.

## Session 4: the UI
Build all screens from SPEC 7: theme (dark/light QSS), sidebar, dashboard
cards with sparklines, watch detail chart and table, add/edit watch dialog
with airport autocomplete (bundle an IATA airport list as JSON), alerts
history, settings, first-run wizard. Focus on a polished look. Run the app
and tell me what to check by hand.

## Session 5: packaging and releases
Create flightwatch.spec for PyInstaller, app icons, and release.yml from
SPEC 9. Make the version come from the release tag. Test a local
PyInstaller build on this machine. Write the release steps into
CONTRIBUTING.md.

## Session 6: polish
Go through docs/SPEC.md and list anything missing or rough, then fix it.
Complete README (screenshots placeholders, setup, privacy note), CHANGELOG,
issue templates. Run the full test suite and lint.