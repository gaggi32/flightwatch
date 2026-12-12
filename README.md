# FlightWatch

FlightWatch is an open-source desktop app that watches Google Flights prices
for the routes and dates you choose, around the clock, and alerts you on your
PC and phone when a price is worth booking. Prices come from
[SerpApi](https://serpapi.com/google-flights-api); phone alerts go through
[ntfy](https://ntfy.sh).

> Status: early development. The data and logic layer, alerts (desktop
> toast and ntfy), background checking and the tray icon work and are
> tested. The screens (dashboard, watch editor, settings) are not built yet,
> so watches cannot be added from the app so far. See
> [docs/SPEC.md](docs/SPEC.md) for the full plan.

## Planned features
- Watches with several routes and date pairs each
- Checks spread over your monthly SerpApi budget automatically
- Alerts for target price, price drops, Google "low" rating, new all-time lows
- Desktop toasts and ntfy phone notifications
- Price history charts, dark and light theme, runs from the system tray

## Run from source
Requires Python 3.12.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m flightwatch
```

`python -m flightwatch --minimized` starts straight in the system tray (this
is what "Start with system" uses). Closing the window keeps FlightWatch
running in the tray; quit from the tray menu.

## Development
```sh
ruff check .
ruff format .
mypy
pytest
```

To try alerts without spending a SerpApi search, run the hidden debug check:

```sh
python -m flightwatch --debug-check            # bundled fake response
python -m flightwatch --debug-check FILE.json  # or your own saved response
```

It runs one check against fake data in a throw-away database (your own
watches and budget are not touched), shows the desktop toast, and sends a
real ntfy message if a topic is set in your settings.

Tests never touch the network or a real API key: SerpApi answers come from
fake JSON fixtures in `tests/fixtures/serpapi/`, and any real HTTP request
fails the test.

CI runs the same checks on Linux, Windows and macOS for every push and pull
request.

## Privacy
Your data stays on your computer. The app only sends requests to SerpApi
and, if you set it up, to your ntfy server. Your SerpApi key is kept in the
system keyring, never in a plain file.

## License
[MIT](LICENSE)
