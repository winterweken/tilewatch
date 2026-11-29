from datetime import UTC, datetime

from conftest import obs, tile
from tilewatch.events import KINDS, diff_file, diff_index

URL = "https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/52K.skp"
LATER = datetime(2026, 12, 1, tzinfo=UTC)


def kinds(events):
    return [e.kind for e in events]


def test_kinds_are_fixed():
    assert KINDS == ("tracking_started", "source_unavailable", "tile_added", "no_longer_listed",
                     "tile_link_moved", "tile_file_changed", "file_no_longer_served", "file_served_again")


def test_first_index_makes_no_events():
    assert diff_index(None, {"52K": tile("52K")}) == []


def test_new_tile_is_added():
    assert kinds(diff_index({}, {"52K": tile("52K")})) == ["tile_added"]


def test_missing_tile_is_no_longer_listed_not_closed():
    ev = diff_index({"52K": tile("52K")}, {})
    assert kinds(ev) == ["no_longer_listed"]
    assert ev[0].subject == "52K"


def test_moved_link():
    ev = diff_index({"52K": tile("52K", 2025)}, {"52K": tile("52K", 2026)})
    assert kinds(ev) == ["tile_link_moved"]
    assert ev[0].before["skp_url"].endswith("/2025/SketchUp/52K.skp")
    assert ev[0].after["skp_url"].endswith("/2026/SketchUp/52K.skp")


def test_unchanged_file_makes_no_event():
    assert diff_file("52K", "skp", obs(URL), obs(URL)) == []


def test_changed_date_is_file_changed():
    ev = diff_file("52K", "skp", obs(URL), obs(URL, when=LATER))
    assert kinds(ev) == ["tile_file_changed"]
    assert ev[0].subject == "52K" and ev[0].after["format"] == "skp"
    assert ev[0].after["last_modified"] == "2026-12-01T00:00:00Z"


def test_changed_size_is_file_changed():
    assert kinds(diff_file("52K", "skp", obs(URL), obs(URL, size=200))) == ["tile_file_changed"]


def test_missing_date_compares_size_only():
    no_date = obs(URL, when=None)
    assert diff_file("52K", "skp", obs(URL), no_date) == []
    assert kinds(diff_file("52K", "skp", obs(URL), obs(URL, when=None, size=5))) == ["tile_file_changed"]


def test_present_to_absent():
    assert kinds(diff_file("52K", "skp", obs(URL), obs(URL, present=False))) == ["file_no_longer_served"]


def test_absent_to_present():
    assert kinds(diff_file("52K", "skp", obs(URL, present=False), obs(URL))) == ["file_served_again"]


def test_error_observation_makes_no_event():
    assert diff_file("52K", "skp", obs(URL), obs(URL, present=False, error="500", status=500)) == []


def test_no_previous_makes_no_event():
    assert diff_file("52K", "skp", None, obs(URL)) == []
