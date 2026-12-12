# FlightWatch

FlightWatch is an open-source desktop app that watches Google Flights prices
for the routes and dates you choose, around the clock, and alerts you on your
PC and phone when a price is worth booking. Prices come from
[SerpApi](https://serpapi.com/google-flights-api); phone alerts go through
[ntfy](https://ntfy.sh).

> Status: early development. The data and logic layer (settings, database,
> SerpApi client, alert rules, budget maths) is done and tested; the app
> still opens an empty window while alerts and the UI are being built. See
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

## Development
```sh
ruff check .
ruff format .
mypy
pytest
```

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
