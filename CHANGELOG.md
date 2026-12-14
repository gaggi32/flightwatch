# Changelog

All notable changes to FlightWatch are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.2.0] - 2026-12-14

### Added
- FlightWatch tells you when a new version is out: a notice on the dashboard
  and one desktop message, with a button that opens the download page. It asks
  GitHub once a day and sends nothing about you. You can switch this off in
  Settings, where "Check now" also shows which version you have.

### Changed
- Notices on the dashboard use their full width.

## [1.1.0] - 2026-12-14

### Added
- Compare dates: the watch page shows every date pair with its latest price,
  marks the cheapest and draws the one you pick. "All dates" gives each pair
  its own colour.
- Sort the dashboard by lowest price, biggest drop or soonest departure.
- See at a glance how a price compares with what Google calls usual, on the
  dashboard and on the watch page.
- A count next to Alerts for what came in since you last looked.
- "Eye comfort" in Settings: warmer, softer colours for both themes.
- "Motion" in Settings: full, calm or off.
- "What's new" on the dashboard after an update.
- Shortcuts: Ctrl+1, 2 and 3 for the pages, Ctrl+N for a new watch, Ctrl+, for
  Settings, Esc to go back.

### Changed
- A new look throughout, dark and light, with its own typeface (IBM Plex Sans)
  and a new icon. Each watch is drawn as a boarding pass.
- Alerts are a list grouped by day instead of a table.
- The search budget shows whether you are ahead of an even pace.
- Deleting a watch moved into the "..." menu of its page.
- The watch page and the dates step fit the smallest window size.

## [1.0.3] - 2026-12-14

### Fixed
- The price chart's hover box is no longer cut off when the price is near the
  top of the chart; it now always stays inside the plot.

## [1.0.2] - 2026-12-13

### Changed
- Downloads are now installers instead of zips: a setup program for Windows
  (per-user, Start menu entry, uninstaller), a disk image for macOS and an
  AppImage for Linux.
- On Linux, "Start with system" points at the AppImage file, so it keeps
  working when the app runs from an AppImage.
- The hidden `--debug-check` (run on every release build) now also starts the
  real HTTP client, so a build missing its CA certificates fails there instead
  of every background check later.

## [1.0.1] - 2026-12-12

### Changed
- Smaller Linux download: the Linux build drops debug symbols and the unused
  GTK theme plugin with its libraries.

## [1.0.0] - 2026-12-12

The first stable release.

### Added
- Watches with one or more departure and destination airports, round trip or
  one way, as many date pairs as you like, travellers, cabin class, maximum
  stops and currency. Generate date pairs such as "every Saturday in July
  with a 4-week stay".
- Airport autocomplete from a bundled list of about 4,000 airports
  (OurAirports, public domain).
- Prices from Google Flights through SerpApi. Checks are spread over the
  month so your search budget lasts until it resets; you set the plan size,
  the budget, the billing day and the shortest interval. The add/edit dialog
  shows the resulting check interval as you add dates. Once a day the app
  asks SerpApi's free Account API how many searches are really left, so a
  key also used elsewhere never runs the account dry.
- Restarting the app or waking the computer never spends searches twice:
  overdue checks run once, not as a backlog.
- Alerts for a target price, price drops, Google's "low" rating, new
  all-time lows, price rises (off by default) and problems (budget almost
  used up, invalid key, three failed checks in a row). The same alert for the
  same price never comes twice.
- Desktop notifications from the tray icon (click to open the watch) and
  phone notifications through ntfy, with a test button for each. Optional
  quiet hours hold alerts and send one summary afterwards.
- Dashboard with a card per watch (price, change, Google rating, next check,
  sparkline), price history chart per date pair with target line and
  Google's typical range, sortable table of checks with CSV export, and an
  alert history with filters.
- Dark and light theme, first-run wizard, system tray with "Check all now"
  and pause, start with the system on Windows, macOS and Linux.
- Builds for Windows, macOS and Linux, attached to each GitHub release with
  SHA-256 checksums.

### Security
- The SerpApi key is kept in the system keyring and never written to a file,
  including the app's log.

[Unreleased]: https://github.com/michi-121/flightwatch/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/michi-121/flightwatch/releases/tag/v1.2.0
[1.1.0]: https://github.com/michi-121/flightwatch/releases/tag/v1.1.0
[1.0.3]: https://github.com/michi-121/flightwatch/releases/tag/v1.0.3
[1.0.2]: https://github.com/michi-121/flightwatch/releases/tag/v1.0.2
[1.0.1]: https://github.com/michi-121/flightwatch/releases/tag/v1.0.1
[1.0.0]: https://github.com/michi-121/flightwatch/releases/tag/v1.0.0
