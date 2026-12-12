"""Build src/flightwatch/resources/airports.json from OurAirports data.

OurAirports (https://ourairports.com/data/) is public domain. Download
airports.csv and countries.csv, then run:

    python scripts/build_airports.py airports.csv countries.csv

Keeps airports with an IATA code and scheduled passenger service. Each entry
is [iata, name, city, country, size] with size 3 large, 2 medium, 1 small.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

SIZES = {"large_airport": 3, "medium_airport": 2, "small_airport": 1}
OUT = Path(__file__).resolve().parent.parent / "src" / "flightwatch" / "resources" / "airports.json"


def main(airports_csv: str, countries_csv: str) -> None:
    with open(countries_csv, encoding="utf-8", newline="") as fh:
        countries = {row["code"]: row["name"] for row in csv.DictReader(fh)}
    best: dict[str, list[object]] = {}
    with open(airports_csv, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            code = (row["iata_code"] or "").strip().upper()
            size = SIZES.get(row["type"])
            if len(code) != 3 or not code.isalpha() or size is None:
                continue
            if row["scheduled_service"] != "yes":
                continue
            entry = [
                code,
                row["name"].strip(),
                (row["municipality"] or "").strip(),
                countries.get(row["iso_country"], row["iso_country"]),
                size,
            ]
            if code not in best or size > int(best[code][4]):  # type: ignore[call-overload]
                best[code] = entry
    rows = sorted(best.values(), key=lambda e: str(e[0]))
    OUT.write_text(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(rows)} airports to {OUT}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
