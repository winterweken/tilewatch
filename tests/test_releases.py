from datetime import datetime, timezone

from tilewatch.releases import RELEASES, edition_of, folder_year


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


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
