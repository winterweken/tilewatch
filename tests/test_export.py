import itertools
import json
from datetime import UTC, datetime, timedelta

import pytest

from conftest import obs, tile
from tilewatch import db
from tilewatch.compare import METHOD_VERSION
from tilewatch.export import export
from tilewatch.observe import backfill, run_observe
from tilewatch.sources import SourceUnavailable

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
D2021 = datetime(2021, 11, 19, 19, 51, 56, tzinfo=UTC)
D2025 = datetime(2025, 12, 3, 12, 0, tzinfo=UTC)


def city(client, urls):
    out = {}
    for u in urls:
        if "/2024/" in u or "/2026/" in u:
            out[u] = obs(u, present=False, status=302)
        elif "52K" in u:
            out[u] = obs(u, when=D2025, size=5)
        else:
            out[u] = obs(u, when=D2021, size=7)
    return out


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    run_observe(c, None, NOW, fetch_index_fn=lambda cl: [tile("50G_NORTH3"), tile("52K")], head_many_fn=city)
    backfill(c, None, NOW, years=range(2021, 2027), head_many_fn=city)
    return c


def read(path):
    return json.loads(path.read_text())


def test_exports_all_files(conn, tmp_path):
    export(conn, tmp_path, NOW)
    for name in ("tiles.geojson", "events.json", "summary.json", "status.json",
                 "tiles/50G_NORTH3.json", "tiles/52K.json"):
        assert (tmp_path / name).exists(), name
    fc = read(tmp_path / "tiles.geojson")
    assert fc["type"] == "FeatureCollection" and len(fc["features"]) == 2
    props = {f["properties"]["name"]: f["properties"] for f in fc["features"]}["50G_NORTH3"]
    assert props["folder"] == 2025
    assert props["skp"]["edition"] == "2021"
    assert props["skp"]["last_modified"] == "2021-11-19T19:51:56Z"
    assert props["skp"]["served_in"] == [2021, 2022, 2023, 2025]


def test_tile_file_has_history_and_events(conn, tmp_path):
    export(conn, tmp_path, NOW)
    t = read(tmp_path / "tiles/50G_NORTH3.json")
    assert [h["folder_year"] for h in t["skp"]["history"]] == [2021, 2022, 2023, 2025]
    assert t["events"] == []


def test_summary_counts_editions(conn, tmp_path):
    export(conn, tmp_path, NOW)
    s = read(tmp_path / "summary.json")
    assert s["tiles"] == 2 and s["folder"] == 2025
    assert s["skp_by_edition"] == {"2021": 1, "2025": 1}
    assert s["generated_at"] == "2026-11-29T09:00:00Z"


def test_events_newest_first(conn, tmp_path):
    export(conn, tmp_path, NOW)
    ev = read(tmp_path / "events.json")
    assert ev[0]["kind"] == "tracking_started" and ev[0]["before"] is None


def test_status_fresh_then_stale_after_48h(conn, tmp_path):
    conn.execute("INSERT INTO fetches (source, started_at, finished_at, ok) VALUES "
                 "('massing_releases', '2026-11-29T09:00:00Z', '2026-11-29T09:00:00Z', 1), "
                 "('applications', '2026-11-29T09:00:00Z', '2026-11-29T09:00:00Z', 1), "
                 "('lots', '2026-11-29T09:00:00Z', '2026-11-29T09:00:00Z', 1)")
    export(conn, tmp_path, NOW + timedelta(hours=47))
    assert read(tmp_path / "status.json")["stale_sources"] == []
    export(conn, tmp_path, NOW + timedelta(hours=49))
    st = read(tmp_path / "status.json")
    assert st["stale_sources"] == ["tile_index", "tile_files", "massing_releases", "applications"]  # lots: 45 days
    export(conn, tmp_path, NOW + timedelta(days=46))
    assert "lots" in read(tmp_path / "status.json")["stale_sources"]
    assert st["sources"]["tile_index"]["last_success"] == "2026-11-29T09:00:00Z"


def test_export_survives_index_outage(conn, tmp_path):
    def down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    later = NOW + timedelta(days=3)
    run_observe(conn, None, later, fetch_index_fn=down, head_many_fn=city)
    export(conn, tmp_path, later)
    assert len(read(tmp_path / "tiles.geojson")["features"]) == 2
    st = read(tmp_path / "status.json")
    assert "tile_index" in st["stale_sources"]
    assert st["sources"]["tile_index"]["last_attempt"] == "2026-12-02T09:00:00Z"


def test_export_before_any_index(tmp_path):
    export(db.connect(":memory:"), tmp_path, NOW)
    assert read(tmp_path / "tiles.geojson")["features"] == []
    assert read(tmp_path / "status.json")["stale_sources"] == ["tile_index", "tile_files", "massing_releases",
                                                               "applications", "lots"]


def test_writes_are_atomic(conn, tmp_path):
    export(conn, tmp_path, NOW)
    assert not list(tmp_path.rglob("*.tmp"))


def test_moved_link_not_described_by_the_old_files_check(conn, tmp_path):
    # The City repoints a tile to a 2026 folder and the new link's check fails: the old 2025 file's date, edition and
    # 'served' must not be shown against the new link.
    def timeouts(client, urls):
        return {u: obs(u, present=False, status=None, error="ConnectTimeout") for u in urls}

    later = NOW + timedelta(days=1)
    run_observe(conn, None, later, fetch_index_fn=lambda cl: [tile("50G_NORTH3", 2026), tile("52K")],
                head_many_fn=timeouts)
    export(conn, tmp_path, later)
    skp = read(tmp_path / "tiles/50G_NORTH3.json")["skp"]
    assert skp["url"].endswith("/2026/SketchUp/50G_NORTH3.skp")
    assert skp["checked"] is False
    assert skp["present"] is False
    assert skp["last_modified"] is None and skp["edition"] is None and skp["size"] is None
    assert skp["served_in"] == []
    assert all(not h["same_as_current"] for h in skp["history"])


def test_checked_link_is_marked_checked(conn, tmp_path):
    export(conn, tmp_path, NOW)
    assert read(tmp_path / "tiles/50G_NORTH3.json")["skp"]["checked"] is True


SEED_YEARS = ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2025"]
COUNTS = ("polygons_old", "polygons_new", "same", "reshaped", "added", "removed", "height_changed", "max_zeroed",
          "src_relabel", "surf_zeroed", "msl_zeroed")


def _with_pairs(c, changes):
    from tilewatch.releases import RELEASES
    for y in SEED_YEARS:
        c.execute("INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, "
                  "first_seen, file_sha256) VALUES (?,?,?,?,?,1,1,'2026-12-03T09:00:00Z',?)",
                  (y, RELEASES[y].isoformat(), "r", "u", RELEASES[y].isoformat() + "T00:00:00Z", "sha" + y))
    for a, b in itertools.pairwise(SEED_YEARS):
        c.execute("INSERT INTO pairs VALUES (?,?,?,?,?,'h','2026-12-03T09:00:00Z')",
                  (a, b, METHOD_VERSION, "sha" + a, "sha" + b))
        for t in ("50G_NORTH3", "52K", "_outside"):
            row = dict.fromkeys(COUNTS, 0)
            row.update(changes.get((a, b, t), {}))
            c.execute(f"INSERT INTO pair_tiles (old, new, tile, {', '.join(COUNTS)}) VALUES (?,?,?,{','.join('?' * 11)})",
                      (a, b, t, *[row[k] for k in COUNTS]))


def test_summary_has_verdicts_and_pair_totals(conn, tmp_path):
    _with_pairs(conn, {("2022", "2023", "50G_NORTH3"): {"added": 4, "src_relabel": 9},
                       ("2022", "2023", "_outside"): {"added": 1}})
    export(conn, tmp_path, NOW)
    s = read(tmp_path / "summary.json")
    assert s["latest_release"] == "2025"
    assert [r["year"] for r in s["releases"]] == SEED_YEARS and s["releases"][-1]["published"] == "2025-12-02"
    assert s["skp_by_verdict"] == {"current": 1, "unchanged": 0, "redrawn": 0, "stale": 1, "unknown": 0}
    p = {(x["old"], x["new"]): x for x in s["pairs"]}
    assert len(p) == 8
    assert p[("2022", "2023")] == {"old": "2022", "new": "2023", "added": 5, "reshaped": 0, "removed": 0,
                                   "polygons_old": 0, "redrawn_share": None, "redrawn": False,
                                   "tiles_changed": 1, "outside_grid": {"added": 1, "reshaped": 0, "removed": 0}}
    props = {f["properties"]["name"]: f["properties"] for f in read(tmp_path / "tiles.geojson")["features"]}
    assert props["50G_NORTH3"]["skp"]["verdict"] == "stale"
    assert props["50G_NORTH3"]["skp"]["changes_since"] == {"added": 4, "reshaped": 0, "removed": 0}
    assert props["52K"]["skp"]["verdict"] == "current" and props["52K"]["skp"]["changes_since"] is None
    # Footprint changes per release, for the map's "Changes" colouring: every compared release, zero included.
    assert props["50G_NORTH3"]["changes"]["2023"] == 4 and props["50G_NORTH3"]["changes"]["2025"] == 0
    assert set(props["52K"]["changes"]) == set(SEED_YEARS[1:]) and not any(props["52K"]["changes"].values())
    t = read(tmp_path / "tiles/50G_NORTH3.json")
    assert t["skp"]["verdict"]["status"] == "stale" and t["skp"]["verdict"]["since"]["src_relabel"] == 9
    assert len(t["pairs"]) == 8 and t["pairs"][0]["old"] == "2016" and t["pairs"][6]["added"] == 4
    assert "massing_releases" in read(tmp_path / "status.json")["sources"]


def test_a_city_wide_retrace_does_not_make_a_file_stale(conn, tmp_path):
    # 2023→2025 reshaped 85 of the 100 footprints the city had: a re-trace. The 2021 SketchUp file of 50G_NORTH3 has no
    # change in an ordinary pair, so it reads "redrawn", not stale and not unchanged.
    _with_pairs(conn, {("2023", "2025", "50G_NORTH3"): {"polygons_old": 60, "reshaped": 50, "added": 7},
                       ("2023", "2025", "52K"): {"polygons_old": 40, "reshaped": 30, "removed": 5},
                       ("2021", "2022", "52K"): {"polygons_old": 40, "added": 1}})
    export(conn, tmp_path, NOW)
    s = read(tmp_path / "summary.json")
    p = {(x["old"], x["new"]): x for x in s["pairs"]}
    assert p[("2023", "2025")]["redrawn"] is True and p[("2023", "2025")]["redrawn_share"] == 0.85
    assert p[("2021", "2022")]["redrawn"] is False and p[("2021", "2022")]["redrawn_share"] == 0.0
    assert s["skp_by_verdict"] == {"current": 1, "unchanged": 0, "redrawn": 1, "stale": 0, "unknown": 0}
    f = read(tmp_path / "tiles/50G_NORTH3.json")["skp"]
    assert f["verdict"]["status"] == "redrawn" and f["changes_since"] is None
    assert f["verdict"]["redrawn_in"] == [{"old": "2023", "new": "2025", "added": 7, "reshaped": 50, "removed": 0}]
    assert f["verdict"]["changed_in"] == [] and not any(f["verdict"]["since"].values())


def test_no_pairs_yet_exports_unknown(conn, tmp_path):
    export(conn, tmp_path, NOW)
    s = read(tmp_path / "summary.json")
    assert s["skp_by_verdict"] == {"current": 1, "unchanged": 0, "redrawn": 0, "stale": 0, "unknown": 1}
    assert s["pairs"] == [] and s["latest_release"] == "2025"
    assert read(tmp_path / "tiles/50G_NORTH3.json")["pairs"] == []


def test_a_pair_left_from_an_older_copy_of_a_release_reads_not_known(conn, tmp_path):
    # 2022 was replaced by the City and its recompute failed: the stored 2022→2023 pair was cut from the old copy, so
    # the 2021 SketchUp file of 50G_NORTH3 must read "not known yet", never "unchanged" from out-of-date counts.
    _with_pairs(conn, {})
    conn.execute("UPDATE releases SET file_sha256='sha2022-new' WHERE year='2022'")
    export(conn, tmp_path, NOW)
    v = read(tmp_path / "tiles/50G_NORTH3.json")["skp"]["verdict"]
    assert v["status"] == "unknown" and ["2021", "2022"] in v["missing"] and ["2022", "2023"] in v["missing"]
    assert {(p["old"], p["new"]) for p in read(tmp_path / "summary.json")["pairs"]}.isdisjoint(
        {("2021", "2022"), ("2022", "2023")})


def _site(site_id, cofa, built=False, coming=None, status=None):
    return {"site_id": site_id, "status": status or ("cofa" if cofa else "under_review"), "cofa": cofa,
            "height": 3.2, "height_src": "not stated", "numbers": [f"N{site_id}"], "permits": [],
            "built": built, "coming": (not cofa) if coming is None else coming, "address": "1 Front St W",
            "at": "-79.383000,43.653000,17", "crossref": {"checked_against": None, "releases": []}}


def test_tile_json_lists_sites_and_badge_skips_cofa(conn, tmp_path):
    (tmp_path / "developments.sites.json").write_text(json.dumps(
        {"52K": [_site(1, False), _site(2, True)], "_outside": [_site(3, False)]}))
    export(conn, tmp_path, NOW)
    assert [s["site_id"] for s in read(tmp_path / "tiles/52K.json")["sites"]] == [1, 2]
    props = {f["properties"]["name"]: f["properties"] for f in read(tmp_path / "tiles.geojson")["features"]}
    assert props["52K"]["coming"] == 1 and props["50G_NORTH3"]["coming"] == 0
    assert read(tmp_path / "summary.json")["developments"] == {"coming_tiles": 1, "coming_sites": 1,
                                                               "built_tiles": 0, "built_sites": 0}


def test_coming_excludes_recently_built_and_cofa(conn, tmp_path):
    (tmp_path / "developments.sites.json").write_text(json.dumps({"52K": [
        _site(1, False, built=True, coming=False, status="recently_built"),
        _site(2, True),
        _site(3, False, coming=True, status="under_construction")]}))
    export(conn, tmp_path, NOW)
    props = {f["properties"]["name"]: f["properties"] for f in read(tmp_path / "tiles.geojson")["features"]}
    assert props["52K"]["coming"] == 1


def test_built_badge_counts(conn, tmp_path):
    (tmp_path / "developments.sites.json").write_text(json.dumps({
        "52K": [_site(1, False, built=True, coming=True, status="recently_built"), _site(2, False)],
        "50G_NORTH3": [_site(3, False, built=True, coming=False, status="recently_built")],
        "_outside": [_site(4, False, built=True)]}))
    export(conn, tmp_path, NOW)
    props = {f["properties"]["name"]: f["properties"] for f in read(tmp_path / "tiles.geojson")["features"]}
    assert (props["52K"]["built"], props["52K"]["coming"]) == (1, 2)
    assert (props["50G_NORTH3"]["built"], props["50G_NORTH3"]["coming"]) == (1, 0)
    assert read(tmp_path / "summary.json")["developments"] == {"coming_tiles": 1, "coming_sites": 2,
                                                               "built_tiles": 2, "built_sites": 2}


def test_sites_file_from_before_permits_still_badges(conn, tmp_path):
    old = {k: v for k, v in _site(1, False).items() if k not in ("permits", "built", "coming")}
    (tmp_path / "developments.sites.json").write_text(json.dumps({"52K": [old]}))
    export(conn, tmp_path, NOW)
    props = {f["properties"]["name"]: f["properties"] for f in read(tmp_path / "tiles.geojson")["features"]}
    assert (props["52K"]["coming"], props["52K"]["built"]) == (1, 0)


def test_no_developments_yet(conn, tmp_path):
    export(conn, tmp_path, NOW)
    assert read(tmp_path / "tiles/52K.json")["sites"] == []
    assert all(f["properties"]["coming"] == f["properties"]["built"] == 0
               for f in read(tmp_path / "tiles.geojson")["features"])
    assert read(tmp_path / "summary.json")["developments"] == {"coming_tiles": 0, "coming_sites": 0,
                                                               "built_tiles": 0, "built_sites": 0}
