"""Massing releases and the edition a tile file was cut from (design: Methods, Tile files and editions)."""
import re
import sqlite3
from collections.abc import Mapping
from datetime import date, datetime, timedelta

# CKAN last_modified of each 3DMassingShapefile_<year>_WGS84.zip, as observed 2026-11-28. No 2024 release.
RELEASES: dict[str, date] = {
    "2016": date(2016, 11, 15),
    "2017": date(2017, 11, 15),
    "2018": date(2018, 11, 14),
    "2019": date(2019, 11, 7),
    "2020": date(2020, 11, 20),
    "2021": date(2021, 11, 15),
    "2022": date(2022, 11, 30),
    "2023": date(2023, 12, 8),
    "2025": date(2025, 12, 2),
}
EDITION_WINDOW = timedelta(days=30)
_FOLDER = re.compile(r"/3d-massing/(\d{4})/")


def edition_of(last_modified: datetime | None, releases: Mapping[str, date] = RELEASES) -> str | None:
    """The newest release published on or before the file's date + 30 days; 'pre-2016' if none."""
    if last_modified is None:
        return None
    limit = (last_modified + EDITION_WINDOW).date()
    found = [year for year, published in releases.items() if published <= limit]
    return max(found) if found else "pre-2016"


def folder_year(url: str) -> int | None:
    """The year folder a tile URL sits in, e.g. 2025."""
    m = _FOLDER.search(url)
    return int(m.group(1)) if m else None


def release_dates(conn: sqlite3.Connection) -> dict[str, date]:
    """Publish date of every release seen: the seed table plus releases first seen by the watcher."""
    dates = dict(RELEASES)
    for r in conn.execute("SELECT year, published FROM releases"):
        dates[r["year"]] = date.fromisoformat(r["published"])
    return dates


def listed_years(conn: sqlite3.Connection) -> list[str]:
    """Years the City lists now, oldest first; the seed years until the watcher has read the catalogue."""
    years = [r["year"] for r in conn.execute("SELECT year FROM releases WHERE listed=1 ORDER BY year")]
    return years or sorted(RELEASES)


def latest_release(conn: sqlite3.Connection) -> str:
    return listed_years(conn)[-1]


def known_years(conn: sqlite3.Connection) -> list[str]:
    """Every release ever seen, listed or not, oldest first: the chain consecutive pairs are compared along."""
    years = [r["year"] for r in conn.execute("SELECT year FROM releases ORDER BY year")]
    return years or sorted(RELEASES)
