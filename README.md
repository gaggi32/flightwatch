# FlightWatch

FlightWatch is an open-source desktop app that watches Google Flights prices
for the routes and dates you choose, around the clock, and alerts you on your
PC and phone when a price is worth booking. Prices come from
[SerpApi](https://serpapi.com/google-flights-api); phone alerts go through
[ntfy](https://ntfy.sh).

> Status: early development. See [docs/SPEC.md](docs/SPEC.md) for the full
> plan.

## Features
- Watches with several departure and destination airports and as many date
  pairs as you like; generate dates such as "every Saturday in July with a
  4-week stay"
- Airport autocomplete from a bundled list of about 4,000 airports
- Checks spread over your monthly SerpApi budget automatically; the add/edit
  dialog shows the resulting check interval while you add dates
- Alerts for target price, price drops, Google "low" rating, new all-time
  lows, price rises and problems (budget low, invalid key, failing checks)
- Desktop toasts and ntfy phone notifications, with optional quiet hours
- Dashboard with price cards and sparklines, a price history chart per date
  pair (target line, Google's typical range, hover details), a sortable table
  of checks with CSV export, and an alert history with filters
- Dark and light theme, first-run setup wizard, runs from the system tray

## Screens
- **Dashboard**: searches used this cycle, days until the reset, pause and
  resume, one card per watch.
- **Watch detail**: click a card. Chart, recent checks, "Check now" (shows
  how many searches it costs), edit, delete, pause the watch.
- **Alerts**: every alert sent, filtered by watch, kind or text.
  Double-click an alert to open its Google Flights search.
- **Settings**: SerpApi key (with a free "Test key" check), budget, quiet
  hours, ntfy, theme, start with the system, minimise to tray.

## Get a SerpApi key
Create a free account at [serpapi.com](https://serpapi.com/users/sign_up)
(250 searches a month), copy your API key from its dashboard and paste it in
the first-run wizard or in Settings. "Test key" uses SerpApi's free Account
API, so it does not cost a search.

## Phone alerts with ntfy
Install the free [ntfy app](https://docs.ntfy.sh/subscribe/phone/), tap +
and subscribe to a topic, then enter the same topic in Settings (the wizard
suggests a random one). Anyone who knows a topic name can read it, so keep it
hard to guess. "Send test to phone" checks the setup.

## Download
Get the zip for your system from the
[Releases](../../releases) page: `FlightWatch-<version>-windows.zip`,
`-macos.zip` (Apple Silicon) or `-linux.zip`. Each has a `.sha256` file to
check the download. Unpack it anywhere and start FlightWatch; there is no
installer.

The builds are not code-signed, so your system warns the first time:
- **Windows**: SmartScreen says "Windows protected your PC". Click
  **More info**, then **Run anyway**.
- **macOS**: Gatekeeper says the app "cannot be opened" or is "damaged".
  Move FlightWatch.app to Applications, then open **System Settings >
  Privacy & Security** and click **Open Anyway** (or right-click the app >
  Open). If it still says "damaged", run
  `xattr -dr com.apple.quarantine /Applications/FlightWatch.app` in Terminal.
- **Linux**: run `FlightWatch/FlightWatch` from the unpacked folder. It needs
  the usual Qt desktop libraries (`libxcb-cursor0`, `libegl1`), which most
  desktops already have.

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

Set `FLIGHTWATCH_DATA_DIR` to an empty folder to run the app with a scratch
settings file and database instead of your own.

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

## Build from source
`pip install -e ".[build]"`, then `pyinstaller flightwatch.spec --noconfirm`
builds the app into `dist/`. Publishing a GitHub release builds and attaches
the zips for all three systems; see [CONTRIBUTING.md](CONTRIBUTING.md) for
local builds and the release steps.

## Airport data
The airport list in `src/flightwatch/resources/airports.json` comes from
[OurAirports](https://ourairports.com/data/) (public domain): airports with
an IATA code and scheduled service. To refresh it, download `airports.csv`
and `countries.csv` from there and run
`python scripts/build_airports.py airports.csv countries.csv`.

## Privacy
Your data stays on your computer. The app only sends requests to SerpApi
and, if you set it up, to your ntfy server. Your SerpApi key is kept in the
system keyring, never in a plain file.

## License
[MIT](LICENSE)
