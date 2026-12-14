# FlightWatch

FlightWatch is an open-source desktop app that watches Google Flights prices
for the routes and dates you choose, around the clock, and alerts you on your
PC and phone when a price is worth booking. Prices come from
[SerpApi](https://serpapi.com/google-flights-api); phone alerts go through
[ntfy](https://ntfy.sh).

> Status: stable (1.2.0). Windows, macOS and Linux. See
> [CHANGELOG.md](CHANGELOG.md) for what changed and
> [docs/SPEC.md](docs/SPEC.md) for the full design.

![Dashboard: the search budget, and one boarding pass per watch with the best
price now, the change since the last check, Google's rating and the last
prices](docs/screenshots/dashboard.png)

## Features
- Watches with several departure and destination airports and as many date
  pairs as you like; generate dates such as "every Saturday in July with a
  4-week stay"
- Airport autocomplete from a bundled list of about 4,000 airports
- Checks spread over your monthly SerpApi budget automatically; the add/edit
  dialog shows the resulting check interval while you add dates. Once a day
  the app asks SerpApi (for free) how many searches your account really has
  left, so searches made elsewhere with the same key are taken into account
- Alerts for target price, price drops, Google "low" rating, new all-time
  lows, price rises and problems (budget low, invalid key, failing checks)
- Desktop toasts and ntfy phone notifications, with optional quiet hours
- Dashboard with one boarding pass per watch, sorted by price, drop or
  departure
- Compare your dates side by side: the latest price of every date pair, the
  cheapest marked, and the price history of one pair or all of them (target
  line, the range Google calls usual, hover details)
- A sortable table of checks with CSV export, and an alert history by day with
  filters and search
- Dark and light theme, each with a warmer "eye comfort" variant; animations
  can be calmed or switched off
- First-run setup wizard, runs from the system tray
- A notice when a new version is out (can be switched off)

## Screens
- **Dashboard** (above): searches left and how often each date pair is checked
  (the mark on the bar is an even pace over the month), pause and resume, one
  boarding pass per watch.
- **Watch**: click a pass. Your dates with their prices, the price history,
  recent checks, "Check now" (shows how many searches it costs), edit, pause;
  export and delete are in the "..." menu.

  ![Watch page: best and lowest price, the dates compared, and the price
  history with the target line and the usual range](docs/screenshots/watch-detail.png)
- **Add / edit watch**: four steps (route, dates, travellers, alerts). The
  footer shows how often each date pair will be checked as you add dates.

  ![The dates step of the watch dialog, with generated date
  pairs](docs/screenshots/watch-dialog.png)
- **Alerts**: every alert by day, filtered by watch, kind or text.
  Double-click an alert to open its Google Flights search.

  ![Alerts grouped by day, with filters](docs/screenshots/alerts.png)
- **Settings**: theme, eye comfort and motion, SerpApi key (with a free "Test
  key" check), budget, quiet hours, ntfy, start with the system, keep running
  in the tray, notices about new versions.

  ![Settings: look, SerpApi key and search budget](docs/screenshots/settings.png)

Shortcuts: `Ctrl+1`, `2`, `3` for Dashboard, Alerts and Settings, `Ctrl+N` for
a new watch, `Ctrl+,` for Settings, `Esc` to go back.

The screenshots use made-up demo data. `python scripts/take_screenshots.py`
renders them again (add `--theme light` for the light theme).

## Getting started
1. Download FlightWatch (see [Download](#download)) or
   [run it from source](#run-from-source).
2. Start it. The first-run wizard asks for your SerpApi key (below), tests
   it and optionally sets up phone alerts.
3. Add a watch: departure and destination airports, one or more date pairs,
   travellers and the alerts you want. Sensible alert defaults are on.
4. Leave FlightWatch running. Closing the window keeps it in the system tray,
   and Settings > "Start with the system" starts it when you log in. Checks are
   spread over the month so your search budget lasts until it resets.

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
Get the installer for your system from the [Releases](../../releases) page.
Each has a `.sha256` file to check the download.
- **Windows**: `FlightWatch-<version>-windows-setup.exe`. Run it; it installs
  for your user only (no admin rights needed), adds FlightWatch to the Start
  menu and can be removed under Settings > Apps. Installing a newer version
  over it keeps your watches and settings.
- **macOS** (Apple Silicon): `FlightWatch-<version>-macos.dmg`. Open it and
  drag FlightWatch to Applications.
- **Linux** (x86-64): `FlightWatch-<version>-linux-x86_64.AppImage`, one file
  that runs on most distributions. Make it executable
  (`chmod +x FlightWatch-*.AppImage`, or Properties > Allow executing) and
  start it. To get a menu entry, use a tool such as Gear Lever or
  AppImageLauncher.

The builds are not code-signed, so your system warns the first time:
- **Windows**: SmartScreen says "Windows protected your PC". Click
  **More info**, then **Run anyway**.
- **macOS**: Gatekeeper says the app "cannot be opened" or is "damaged".
  Move FlightWatch.app to Applications, then open **System Settings >
  Privacy & Security** and click **Open Anyway** (or right-click the app >
  Open). If it still says "damaged", run
  `xattr -dr com.apple.quarantine /Applications/FlightWatch.app` in Terminal.
- **Linux**: the AppImage needs FUSE (`fuse3`, present on most desktops; on
  older systems `libfuse2`) and the usual Qt desktop libraries
  (`libxcb-cursor0`, `libegl1`). Without FUSE, start it with
  `--appimage-extract-and-run`.

### Updates
FlightWatch asks GitHub once a day whether a newer version is out and then
shows a notice on the dashboard and one desktop message. "Download" opens the
release page in your browser; quit FlightWatch from the tray and install the
new version over the old one. Nothing is downloaded or installed by itself.
Switch it off under Settings > "Tell me about new versions"; "Check now" below
it works either way. Versions up to 1.1.0 do not have this yet, so look at the
[Releases](../../releases) page once yourself.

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
builds the app into `dist/`, and `python scripts/package.py <version>` turns
that into the installer for your system. Publishing a GitHub release builds
and attaches the installers for all three systems; see [CONTRIBUTING.md](CONTRIBUTING.md) for
local builds and the release steps.

## Airport data
The airport list in `src/flightwatch/resources/airports.json` comes from
[OurAirports](https://ourairports.com/data/) (public domain): airports with
an IATA code and scheduled service. To refresh it, download `airports.csv`
and `countries.csv` from there and run
`python scripts/build_airports.py airports.csv countries.csv`.

## Privacy
FlightWatch has no account, no server of its own and no analytics or
telemetry. Your data stays on your computer:

- **Watches, prices and alert history** are stored in a SQLite database in
  your user data folder (Windows `%LOCALAPPDATA%\FlightWatch`, macOS
  `~/Library/Application Support/FlightWatch`, Linux
  `~/.local/share/FlightWatch`), next to the settings file and a log.
- **Your SerpApi key** is kept in the system keyring (Windows Credential
  Manager, macOS Keychain, Secret Service on Linux), never in a plain file,
  and is never written to the log.

The app sends requests to three places only:

- **SerpApi**, for each price check and for "Test key": the airports,
  dates, number of travellers, cabin, stops and currency of the search, with
  your API key. See [SerpApi's privacy policy](https://serpapi.com/privacy).
- **Your ntfy server**, only if you set up phone alerts: the alert text and
  the Google Flights link. On the public ntfy.sh server anyone who knows
  your topic name can read these messages, so pick a hard-to-guess topic or
  use your own server.
- **GitHub**, once a day unless you switch it off in Settings: it asks for the
  latest FlightWatch release. The request contains nothing about you or your
  watches; like any website, GitHub sees your IP address. See
  [GitHub's privacy statement](https://docs.github.com/site-policy/privacy-policies/github-privacy-statement).

Links you click (Google Flights, SerpApi, ntfy help) open in your browser.

## License
[MIT](LICENSE)
