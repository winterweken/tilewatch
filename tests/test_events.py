from datetime import UTC, datetime

from conftest import obs, tile
from tilewatch.events import KINDS, diff_file, diff_index, diff_releases
from tilewatch.sources.massing import ReleaseResource

URL = "https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/52K.skp"
LATER = datetime(2026, 12, 1, tzinfo=UTC)


def kinds(events):
    return [e.kind for e in events]


def test_kinds_are_fixed():
    assert KINDS == ("tracking_started", "source_unavailable", "tile_added", "no_longer_listed",
                     "tile_link_moved", "tile_file_changed", "file_no_longer_served", "file_served_again",
                     "release_published", "release_replaced", "application_added", "application_status_changed",
                     "application_no_longer_listed", "permit_issued", "permit_completed",
                     "permit_no_longer_listed", "site_in_release")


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


def _res(year, size=90, day=2):
    return ReleaseResource(year, "id", "https://ckan0.cf.opendata.inter.prod-toronto.ca/x.zip",
                           datetime(int(year), 12, day, tzinfo=UTC), size)


def _row(r, listed=1):
    return {"ckan_last_modified": f"{r.last_modified:%Y-%m-%dT%H:%M:%SZ}", "size": r.size, "listed": listed}


def test_first_catalogue_makes_no_events():
    assert diff_releases(None, [_res("2025")]) == []


def test_release_events():
    prev = {"2023": _row(_res("2023")), "2025": _row(_res("2025")), "2022": _row(_res("2022"))}
    ev = diff_releases(prev, [_res("2023", size=91), _res("2025"), _res("2026")])
    assert [(e.kind, e.subject) for e in ev] == [("release_published", "2026 release"),
                                               ("no_longer_listed", "2022 release"),
                                               ("release_replaced", "2023 release")]
    assert ev[2].before["size"] == 90 and ev[2].after["size"] == 91


def test_unlisted_release_is_not_reported_twice_and_relisting_is_published():
    prev = {"2022": _row(_res("2022"), listed=0)}
    assert diff_releases(prev, []) == []
    assert [e.kind for e in diff_releases(prev, [_res("2022")])] == ["release_published"]
