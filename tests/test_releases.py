from datetime import UTC, date, datetime

from tilewatch import db
from tilewatch.releases import RELEASES, edition_of, folder_year, latest_release, listed_years, release_dates


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def test_seed_dates():
    assert list(RELEASES) == ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2025"]
    assert RELEASES["2025"].isoformat() == "2025-12-02"


def test_2021_skp_is_2021_edition():
    assert edition_of(utc(2021, 11, 19, 19, 51, 56)) == "2021"


def test_dwg_dated_day_before_2020_release_is_2020_edition():
    assert edition_of(utc(2020, 11, 19, 4, 3, 26)) == "2020"


def test_2025_tile_after_release():
    assert edition_of(utc(2025, 12, 5)) == "2025"


def test_2019_file():
    assert edition_of(utc(2019, 11, 19, 19, 15, 2)) == "2019"


def test_before_all_releases():
    assert edition_of(utc(2015, 6, 1)) == "pre-2016"


def test_none_date():
    assert edition_of(None) is None


def test_folder_year():
    assert folder_year("https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/50G_NORTH3.skp") == 2025
    assert folder_year("https://example.com/x") is None


def test_edition_uses_given_dates():
    dates = {**RELEASES, "2026": date(2026, 12, 1)}
    assert edition_of(utc(2026, 12, 3), dates) == "2026"
    assert edition_of(utc(2026, 12, 3)) == "2025"


def _release_row(conn, year, published, listed=1):
    conn.execute(
        "INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, first_seen) "
        "VALUES (?, ?, 'r', 'u', ?, 1, ?, '2026-12-01T09:00:00Z')", (year, published, published + "T00:00:00Z", listed))


def test_release_dates_adds_new_year():
    conn = db.connect(":memory:")
    assert release_dates(conn) == RELEASES
    _release_row(conn, "2026", "2026-12-01")
    dates = release_dates(conn)
    assert dates["2026"] == date(2026, 12, 1) and dates["2025"] == date(2025, 12, 2)


def test_latest_release():
    conn = db.connect(":memory:")
    assert listed_years(conn) == sorted(RELEASES) and latest_release(conn) == "2025"
    for y, d in RELEASES.items():
        _release_row(conn, y, d.isoformat())
    _release_row(conn, "2026", "2026-12-01")
    assert latest_release(conn) == "2026"
    conn.execute("UPDATE releases SET listed=0 WHERE year='2026'")
    assert latest_release(conn) == "2025" and "2026" not in listed_years(conn)
