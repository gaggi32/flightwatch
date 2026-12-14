# Contributing to FlightWatch

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Set up
FlightWatch needs Python 3.12.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m flightwatch
```

To try the app without touching your own watches, point it at a scratch
folder: set `FLIGHTWATCH_DATA_DIR=/some/empty/folder` before starting it.

## Before you open a pull request
Run the same checks as CI (Linux, Windows and macOS):

```sh
ruff check .
ruff format .
mypy
pytest
```

- Keep business logic (`checker.py`, `scheduler.py`, `db.py`, ...) free of Qt;
  a test enforces this.
- Network calls never run on the UI thread, and every SerpApi call goes
  through `serpapi_client.py`.
- Tests never use the network or a real API key. Save fake responses as
  fixtures (remove any keys from them).
- Never commit secrets, real API responses with keys, or your own database.
- Small, focused commits with clear messages.

## Generated files
- `src/flightwatch/resources/icon.png`, `icon.ico`, `icon.icns`: drawn by
  `python scripts/build_icons.py`. Change the drawing there, run it, commit
  all three files.
- `src/flightwatch/resources/airports.json`: see "Airport data" in the README.
- `docs/screenshots/*.png`: rendered from made-up demo data by
  `python scripts/take_screenshots.py` (offscreen, no network, your own data
  and key untouched). Re-run it after visible UI changes and commit the PNGs.
- `src/flightwatch/_version.py`: written from the release tag during a
  release build, never committed.

## Build the app locally
```sh
pip install -e ".[build]"
python scripts/write_version.py v0.0.0-local   # optional, else 0.0.0.dev0
pyinstaller flightwatch.spec --noconfirm --clean
```

The result is `dist/FlightWatch/` (Windows, Linux) or `dist/FlightWatch.app`
(macOS). Check it with the hidden debug command, which runs one check against
a bundled fake response and spends no searches:

```sh
# Windows (Git Bash); on macOS run dist/FlightWatch.app/Contents/MacOS/FlightWatch
QT_QPA_PLATFORM=offscreen FLIGHTWATCH_DATA_DIR=/tmp/fw-test dist/FlightWatch/FlightWatch.exe --debug-check
echo $?   # 0 = the bundle found its resources and the check ran
```

To make the installer from that build (output in the current folder):

```sh
python scripts/package.py v0.0.0-local
```

- Windows: `FlightWatch-<tag>-windows-setup.exe`, from `installer/windows.iss`.
  Needs [Inno Setup 6](https://jrsoftware.org/isdl.php); `ISCC.exe` is found in
  its usual folders or through `$ISCC`. Never change the `AppId` in the script:
  it is how a new version replaces the old one.
- macOS: `FlightWatch-<tag>-macos.dmg`, with `hdiutil` (built in).
- Linux: `FlightWatch-<tag>-linux-x86_64.AppImage`. Needs
  [appimagetool](https://github.com/AppImage/appimagetool/releases) on PATH or
  in `$APPIMAGETOOL`; it downloads the AppImage runtime while it builds.

Delete `src/flightwatch/_version.py` afterwards, or the app run from source
keeps reporting that version.

PyInstaller cannot cross-compile: each system builds its own app. Windows
builds are about 125 MB unpacked.

## Making a release
Releases are built by GitHub Actions (`.github/workflows/release.yml`) when a
GitHub release is **published**. The version shown in the app comes from the
release tag.

1. Make sure `main` is green in CI and the app starts from source.
2. Pick the version, as `vMAJOR.MINOR.PATCH` (for example `v1.2.0`, or
   `v1.2.0-beta.1` for a test build). Other tags fail the build.
3. Write the release notes (what changed for users), and update
   `CHANGELOG.md` and the `version` in `pyproject.toml` to match. Commit and
   push to `main`.
4. Create and publish the release on that tag, either on GitHub (Releases >
   Draft a new release > choose a new tag > Publish) or with the GitHub CLI:

   ```sh
   gh release create v1.2.0 --target main --title "FlightWatch 1.2.0" --notes-file notes.md
   ```

   Tick "Set as a pre-release" (`--prerelease`) for beta builds. A release
   saved as a draft does not start the build; publishing it does.
5. Watch the run (`gh run watch`, or the Actions tab). Each system builds
   the app, makes its installer, installs or mounts it and runs the debug
   check against the bundled fake response from there, then attaches the
   installer to the release with a `.sha256` checksum file. Expect six files:
   `-windows-setup.exe`, `-macos.dmg`, `-linux-x86_64.AppImage` and their
   checksums.
6. Download one installer, check it (`sha256sum -c <file>.sha256`, on macOS
   `shasum -a 256 -c ...`), install it and start the app.

Installed apps announce the release to their users within about a day, each
once the installer for its system is attached. Pre-releases are not announced.
The installer names (`updates.INSTALLERS`) and the repository name
(`updates.REPO`) are what they look for, so do not change them lightly.

To try the installers without releasing anything, run the workflow by hand
(Actions > Release > Run workflow, or `gh workflow run release.yml -f tag=v1.2.0-test`).
The installers are then kept as workflow artifacts on that run.

If a job fails:
- A macOS job "cancelled" with no steps run did not get a runner: re-run only
  the failed jobs (`gh run rerun <run id> --failed`). The finished uploads
  stay attached.
- Runs that never start with a billing message: Actions minutes on a private
  repository are paid (macOS counts ten times). Fix the billing or release
  from a public repository.
- A build error: fix it on `main`, then re-run the workflow, or delete the
  release and its tag (`gh release delete v1.2.0 --cleanup-tag`) and publish
  it again.

The builds are not code-signed, so Windows SmartScreen and macOS Gatekeeper
warn on first start; the README explains how to open them anyway.
