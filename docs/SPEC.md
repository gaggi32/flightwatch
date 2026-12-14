# FlightWatch: product spec

## 1. Goal
Let a traveller set up one or more flight "watches" (route + date pairs),
leave the app running day and night, and get alerted the moment a price is
worth booking, without wasting the limited monthly API quota.

## 2. Data source
- SerpApi Google Flights engine: https://serpapi.com/google-flights-api
  - engine=google_flights, departure_id, arrival_id (comma-separated allowed,
    e.g. "UIO,GYE"), outbound_date, return_date, type (1 round trip, 2 one way),
    adults, currency, hl, gl, stops, travel_class.
  - Use best_flights + other_flights; take the lowest "price".
  - Read price_insights.price_level ("low" / "typical" / "high"),
    price_insights.typical_price_range, and
    search_metadata.google_flights_url.
- Optional later: google_flights_calendar engine for a cheapest-date view.
- Free plan is 250 searches/month; the user sets their plan size in Settings.
- Handle: invalid key, quota exhausted, rate limit, network down, empty
  results. Show these in the UI, never crash.

## 3. Core concepts
Watch:
  id, name, origin(s), destination(s), trip type, list of date pairs
  (outbound, return), adults, cabin class, max stops, currency,
  rules (see 5), enabled flag, created_at.

Check:
  watch_id, date pair, timestamp, lowest price, price_level, airlines,
  stops, total duration, booking URL, raw-response hash, error (nullable).

## 4. Scheduling and budget
- Monthly budget B (default 240, configurable), reset on the user's billing
  day (default 1st).
- Each enabled date pair costs 1 search per check.
- Interval = remaining time in cycle / (remaining budget / active pairs),
  never shorter than a user minimum (default 30 min).
- Optional "quiet hours" where checks still run but alerts are held and
  delivered as one summary afterwards (user's choice).
- "Check now" button per watch, shows the cost before running.
- Persist last-run times so restarting the app does not re-spend searches.
- Once a day ask SerpApi's free Account API how many searches are really
  left and never plan more than that (the key may be used elsewhere).
- On wake from sleep, run any overdue check once, not a backlog.

## 5. Alert rules (per watch, each toggleable)
1. Price at or below target (CHF X). Fire once, then again only if it drops
   further.
2. Price drop of at least X since the last check, or X% below the lowest
   price seen so far.
3. Google rates the price "low" (only when it changes to low).
4. New all-time low for this watch.
5. Price rise of X (optional, off by default: "book soon" warning).
6. Errors: quota below 10%, invalid key, 3 failed checks in a row.
Deduplicate: same rule + same date pair + same price never alerts twice.

## 6. Notifications
- Desktop: native toast via Qt tray icon showMessage; clicking opens the
  watch in the app.
- Phone: ntfy.sh, user-set topic and optional server URL; include title,
  price, dates, airlines, and the Google Flights link as Click header.
- "Send test alert" button for each channel.
- Alert history screen.

## 7. UI (PySide6)
Look: the family look of the sibling apps: warm paper and ink, hairlines, flat
surfaces (no gradients, glass or shadows), one accent colour (petrol), IBM Plex
Sans (bundled), 8px spacing grid, clear hierarchy. Dark theme by default with a
light theme toggle; both have an "eye comfort" variant. Things move with one
easing (pages slide, highlights and cards glide, numbers count) and the Motion
setting makes that calm or off. Every screen works from 960x640 up.
Respect Windows/macOS high-DPI scaling.

Main window, left sidebar navigation:
- Dashboard
  - Cards per watch: route, best current price (large), change since last
    check (green/red arrow), Google price level badge, next check countdown,
    sparkline of the last 30 checks, "Open in Google Flights" button. Drawn as
    a boarding pass with the price on the stub; sortable.
  - Top bar: searches used / budget with a progress bar, days until reset,
    global pause/resume.
- Watch detail
  - Full price history chart (pyqtgraph) per date pair, target line drawn,
    typical price range as a shaded band, hover tooltip with details. The
    pairs stand above it with their latest prices; "All dates" draws them all.
  - Table of recent checks, sortable, export to CSV.
- Add / edit watch dialog (step layout)
  1. Route: airport autocomplete from a bundled IATA list, multiple
     destinations allowed.
  2. Dates: add several date pairs, or generate them ("every Saturday in July
     with a 4-week stay").
  3. Travellers, cabin, max stops, currency.
  4. Alert rules with sensible defaults.
  Show the estimated check interval live as the user adds date pairs.
- Alerts: history list by day with filters; the sidebar counts unseen alerts.
- What's new: after an update the dashboard shows the changelog since the
  version last seen, once.
- Update notice: once a day (setting, on by default) the app asks GitHub for the
  latest release. If it is newer and has an installer for this system, the
  dashboard shows a notice with "Download" (opens the release page) and "Skip
  this version", and the tray shows one toast per version, not in quiet hours.
  The app never downloads or installs anything itself.
- Settings: SerpApi key (masked, "Test key" button), plan size and billing
  day, minimum interval, quiet hours, ntfy topic/server, theme, eye comfort,
  motion, start with system, minimise to tray on close, update notice and
  "Check now". The UI is English only (no language
  setting).
- First-run wizard: welcome, get a SerpApi key link, paste key, test it,
  optional ntfy setup, create first watch.

Tray icon: shows lowest current price in tooltip; menu with Open, Check all
now, Pause, Quit. Closing the window minimises to tray (configurable).

## 8. Start with the system
- Windows: shortcut in the Startup folder or HKCU Run key.
- macOS: LaunchAgent plist in ~/Library/LaunchAgents.
- Linux: ~/.config/autostart .desktop file.
Toggle in Settings, implemented in one module.

## 9. Distribution and CI
Workflows in .github/workflows:
- ci.yml: on push and pull request; matrix ubuntu/windows/macos; install,
  ruff, mypy, pytest (Linux uses QT_QPA_PLATFORM=offscreen).
- release.yml: on release "published"; matrix windows-latest,
  macos-latest, ubuntu-latest; build with PyInstaller using
  flightwatch.spec; package as an installer per OS with
  scripts/package.py (Windows: Inno Setup FlightWatch-<tag>-windows-setup.exe,
  per-user install; macOS: FlightWatch-<tag>-macos.dmg; Linux:
  FlightWatch-<tag>-linux-x86_64.AppImage); smoke test the installed app;
  generate SHA256
  checksums; upload to the release with softprops/action-gh-release@v2;
  permissions: contents: write. Version string in the app comes from the
  release tag (written into src/flightwatch/_version.py during the build).
- App icons: .ico for Windows, .icns for macOS, .png for Linux, in
  resources/.
- README notes that unsigned builds trigger SmartScreen/Gatekeeper warnings
  and explains how to open them.

## 10. Repo extras
README.md with screenshots, features, install, "get a SerpApi key", ntfy
setup, build from source, privacy note (data stays local; requests go to
SerpApi, optionally ntfy, and GitHub for the update notice). LICENSE (MIT). CONTRIBUTING.md, CHANGELOG.md,
.gitignore for Python/PyInstaller, issue templates, pyproject.toml with
dependencies and a `flightwatch` script entry.

## 11. Out of scope
Booking, account logins, scraping Google directly, a cloud server.