"""CHANGELOG.md as data for the "What's new" card."""

from flightwatch import changelog

TEXT = """# Changelog

## [Unreleased]

### Added
- Not out yet

## [1.2.0] - 2026-12-20

### Added
- One thing
  that goes on
- Another

### Fixed

## [1.1.0] - 2026-12-10

### Fixed
- A bug

## [1.0.0]

### Added
- The start
"""


def test_parse_reads_versions_sections_and_wrapped_items() -> None:
    entries = changelog.parse(TEXT)
    assert [(e.version, e.date) for e in entries] == [
        ("1.2.0", "2026-12-20"),
        ("1.1.0", "2026-12-10"),
        ("1.0.0", ""),
    ]
    assert entries[0].sections == [("Added", ["One thing that goes on", "Another"])]
    assert entries[0].changes == 2


def test_whats_new_shows_everything_since_the_last_seen_version() -> None:
    entries = changelog.parse(TEXT)

    def shown(last_seen: str, running: str = "1.2.0", fresh: bool = False) -> list[str]:
        found = changelog.whats_new(entries, last_seen, running, fresh=fresh)
        return [e.version for e in found]

    assert shown("1.0.0") == ["1.2.0", "1.1.0"]
    assert shown("1.2.0") == []
    assert shown("") == ["1.2.0"]  # updated from a version that did not keep track
    assert shown("", fresh=True) == []
    assert shown("1.0.0", running="1.1.0") == ["1.1.0"]
    assert shown("1.0.0", running="0.0.0+dev") == []


def test_the_real_changelog_can_be_read() -> None:
    entries = changelog.load()
    assert entries
    assert all(e.sections for e in entries)
