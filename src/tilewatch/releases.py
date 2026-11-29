"""Massing releases and the edition a tile file was cut from (design: Methods, Tile files and editions)."""
import re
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


def edition_of(last_modified: datetime | None) -> str | None:
    """The newest release published on or before the file's date + 30 days; 'pre-2016' if none."""
    if last_modified is None:
        return None
    limit = (last_modified + EDITION_WINDOW).date()
    found = [year for year, published in RELEASES.items() if published <= limit]
    return max(found) if found else "pre-2016"


def folder_year(url: str) -> int | None:
    """The year folder a tile URL sits in, e.g. 2025."""
    m = _FOLDER.search(url)
    return int(m.group(1)) if m else None
