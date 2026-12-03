import json
import math
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import box

from tilewatch import db
from tilewatch.compare import OUTSIDE, to_lonlat
from tilewatch.developments import build
from tilewatch.developments.build import sites_from
from tilewatch.sources.applications import Application
from tilewatch.sources.lots import Lots

TODAY = date(2026, 12, 3)
X0, Y0 = -8838000.0, 5412000.0
K = 1 / math.cos(math.radians(43.65))


def lonlat(dx, dy):
    x, y = to_lonlat(np.array([[X0 + dx, Y0 + dy]]))[0]
    return (float(x), float(y))


def app(rsn, at=(20, 20), status="Under Review", submitted=date(2025, 1, 2), text="A 10-storey building",
        ftype="OZ", number=None):
    return Application(rsn=rsn, number=number or f"N{rsn}", foldertype=ftype, type_desc="Rezoning",
                       status_desc=status, submit_date=submitted, milestone="Report", milestone_date=date(2025, 6, 1),
                       description=text, address=f"{rsn} Front St W", url=None, points=(lonlat(*at),))


def store(conn, *apps):
    from tilewatch.developments import status
    for a in apps:
        conn.execute("INSERT INTO applications (rsn, record, status_group, listed, first_seen, last_seen) "
                     "VALUES (?,?,?,1,'x','x')",
                     (a.rsn, json.dumps(a.as_record()), status.group(a.status_desc, a.foldertype)))


LOTS = Lots(np.array([1, 2]), np.array([box(X0, Y0, X0 + 60, Y0 + 40), box(X0 + 200, Y0, X0 + 260, Y0 + 40)],
                                       dtype=object))


@pytest.fixture
def conn():
    return db.connect(":memory:")


def test_height_from_newest_open_application(conn):
    store(conn, app(1, text="11 storey (35m)", submitted=date(2023, 1, 1)),
          app(2, text="revised: a height of 50 metres", submitted=date(2025, 1, 1)),
          app(3, text="landscaping only", submitted=date(2026, 1, 1)))
    r = sites_from(conn, LOTS, TODAY)
    assert len(r.sites) == 1
    s = r.sites[0]
    assert (s.height, s.height_src, s.height_from) == (50.0, "stated: 50 m", "N2")
    assert [a["number"] for a in s.apps] == ["N3", "N2", "N1"]


def test_storeys_source_label(conn):
    store(conn, app(1, text="a 55-storey tower"))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert (s.height, s.height_src) == (176.0, "from 55 storeys × 3.2 m")


def test_expired_approval_not_drawn_and_counted(conn):
    store(conn, app(1, status="Council Approved", submitted=date(2015, 1, 1)))
    r = sites_from(conn, LOTS, TODAY)
    assert r.sites == [] and r.hidden_expired == 1


def test_cofa_only_site(conn):
    store(conn, app(1, status="Approved", ftype="MV", text="a 4-storey addition"))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.cofa and s.status == "cofa" and (s.height, s.height_src) == (3.2, "not stated")


def test_status_and_merge_and_not_placed(conn):
    store(conn, app(1, status="TLAB Appeal"), app(2, status="Council Approved", at=(30, 30)),
          app(3, at=(220, 20)), app(4, at=(900, 900)))
    r = sites_from(conn, LOTS, TODAY)
    assert [s.status for s in r.sites] == ["appealed", "under_review"]
    assert r.not_placed == 1
    assert r.sites[0].site_id == 1 and r.sites[1].site_id == 2


def test_block_and_point_and_tile(conn):
    store(conn, app(1))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.block.area >= 0.9 * 60 * 40 and s.tile == OUTSIDE
    lon, lat = s.point_lonlat
    assert -79.5 < lon < -79.3 and 43.6 < lat < 43.7


def _release(conn, year, published):
    conn.execute("INSERT OR IGNORE INTO releases (year, published, resource_id, url, ckan_last_modified, listed, "
                 "first_seen, file_sha256) VALUES (?,?,?,?,?,1,'x',?)", (year, published, "r", "u", published, "sha" + year))


def _pair(conn, old, new, published, cls, geom):
    from tilewatch.releases import RELEASES
    _release(conn, old, RELEASES[old].isoformat())
    _release(conn, new, published)
    conn.execute("INSERT OR IGNORE INTO pairs VALUES (?,?,3,?,?,'t','x')", (old, new, "sha" + old, "sha" + new))
    conn.execute("INSERT INTO pair_changes VALUES (?,?,?,?)", (old, new, cls, shapely.to_wkb(geom)))


def test_crossref_after_submit_only(conn):
    inside = box(X0 + 5, Y0 + 5, X0 + 15, Y0 + 15)
    _pair(conn, "2022", "2023", "2023-12-08", "added", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "added", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "removed", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))  # elsewhere
    store(conn, app(1, submitted=date(2024, 5, 1)))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.crossref == {"checked_against": "2025",
                          "releases": [{"year": "2025", "added": 1, "reshaped": 0, "removed": 1}]}


def test_crossref_no_changes_and_no_newer_release(conn):
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))
    store(conn, app(1, submitted=date(2024, 5, 1)), app(2, at=(220, 20), submitted=date(2026, 1, 1)))
    a, b = sites_from(conn, LOTS, TODAY).sites
    assert a.crossref == {"checked_against": "2025", "releases": []}
    assert b.crossref == {"checked_against": None, "releases": []}


def test_unlisted_application_not_drawn(conn):
    store(conn, app(1))
    conn.execute("UPDATE applications SET listed=0")
    assert sites_from(conn, LOTS, TODAY).sites == []


def test_description_is_cut(conn):
    store(conn, app(1, text="x" * 400))
    d = sites_from(conn, LOTS, TODAY).sites[0].apps[0]["description"]
    assert len(d) == 301 and d.endswith("…")


def test_unknown_labels_listed(conn):
    store(conn, app(1, status="Brand New Label"))
    assert sites_from(conn, LOTS, TODAY).unknown_labels == ["Brand New Label"]



def test_minor_variance_never_sets_a_mixed_sites_height(conn):
    store(conn, app(1, text="a 40-storey tower", submitted=date(2024, 1, 1)),
          app(2, ftype="MV", status="Under Review", text="a 3-storey rear addition", submitted=date(2026, 1, 1)))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert not s.cofa and (s.height, s.height_from) == (128.0, "N1")


# --- the developments tile file ---

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class Fake:
    def __init__(self, fail=None, content=None):
        self.calls, self.argv, self.fail, self.content = 0, None, fail, content

    def __call__(self, cmd, **kw):
        self.calls += 1
        self.argv = cmd
        if self.fail:
            raise self.fail
        out = cmd[cmd.index("-o") + 1]
        work = Path(cmd[cmd.index("-t") + 1])
        assert work.parent != Path(out).parent  # the work folder is not in the public data dir
        with open(out, "wb") as fh:
            fh.write(self.content or f"pmtiles{self.calls}".encode())


def _build(conn, tmp_path, fake, lots=LOTS):
    return build.build_developments(conn, tmp_path / "lots.gpkg", tmp_path / "home", tmp_path / "out", NOW,
                                    run_fn=fake, read_fn=lambda p: lots)


def test_builds_then_skips_unchanged(conn, tmp_path):
    store(conn, app(1, status="TLAB Appeal"), app(2, status="Approved", ftype="MV", at=(220, 20)),
          app(3, status="Council Approved", submitted=date(2015, 1, 1), at=(500, 500)))
    fake = Fake()
    r = _build(conn, tmp_path, fake)
    assert (r.status, r.sites, r.error) == ("built", 2, None)
    out = tmp_path / "out"
    assert (out / "developments.pmtiles").exists()
    side = json.loads((out / "developments.json").read_text())
    assert side["version"] == build.TILE_VERSION == 2 and len(side["content_sha256"]) == 64
    assert side["built_at"] == "2026-12-03T09:00:00Z" and side["sites"] == 2
    assert side["by_status"] == {"under_review": 0, "approved": 0, "appealed": 1, "cofa": 1}
    assert (side["with_massing_changes"], side["not_placed"], side["outside_grid"], side["hidden_expired"],
            side["unknown_labels"]) == (0, 0, 2, 1, [])
    assert "Council Approved" in side["status_lists"]["approved"] and "Withdrawn" in side["status_lists"]["left_out"]
    assert side["cofa_types"] == ["CO", "MV", "TLAB"]
    argv = fake.argv
    assert "-Z10" in argv and "-z16" in argv and "--maximum-tile-bytes=100000" in argv
    layers = [argv[i + 1].split(":", 1)[0] for i, a in enumerate(argv) if a == "-L"]
    assert layers == ["blocks", "dots"]
    assert argv[argv.index("-o") + 1].endswith("developments.tmp.pmtiles")
    assert not list((tmp_path / "home").glob("developments-*"))  # the work folder is cleaned up
    assert _build(conn, tmp_path, fake).status == "unchanged" and fake.calls == 1


def test_block_features_carry_the_panel_fields(conn, tmp_path):
    store(conn, app(1, text="a height of 50 metres"))
    seen = {}

    def capture(cmd, **kw):
        for i, a in enumerate(cmd):
            if a == "-L":
                name, path = cmd[i + 1].split(":", 1)
                seen[name] = [json.loads(line) for line in Path(path).read_text().splitlines()]
        Fake()(cmd)

    _build(conn, tmp_path, capture)
    (b,), (d,) = seen["blocks"], seen["dots"]
    assert b["geometry"]["type"] == "Polygon" and d["geometry"]["type"] == "Point"
    p = b["properties"]
    assert (p["site_id"], p["status"], p["cofa"], p["height"], p["height_src"], p["height_from"]) == (
        1, "under_review", False, 50.0, "stated: 50 m", "N1")
    assert json.loads(p["apps"])[0]["number"] == "N1" and json.loads(p["crossref"])["releases"] == []
    assert d["properties"] == {"site_id": 1, "status": "under_review", "cofa": False}


def test_rebuilds_on_tile_version(conn, tmp_path):
    store(conn, app(1))
    fake = Fake()
    _build(conn, tmp_path, fake)
    sidecar = tmp_path / "out" / "developments.json"
    side = json.loads(sidecar.read_text())
    del side["version"]
    sidecar.write_text(json.dumps(side))
    assert _build(conn, tmp_path, fake).status == "built" and fake.calls == 2


def test_rebuilds_when_a_site_changes(conn, tmp_path):
    store(conn, app(1))
    fake = Fake()
    _build(conn, tmp_path, fake)
    store(conn, app(2, at=(220, 20)))
    assert _build(conn, tmp_path, fake).status == "built" and fake.calls == 2


def test_failure_keeps_last_pair(conn, tmp_path):
    store(conn, app(1))
    _build(conn, tmp_path, Fake())
    out = tmp_path / "out"
    first = (out / "developments.pmtiles").read_bytes()
    side = (out / "developments.json").read_text()
    sites_file = (out / "developments.sites.json").read_text()
    store(conn, app(2, at=(220, 20)))
    boom = subprocess.CalledProcessError(1, "tippecanoe", stderr=b"x" * 900)
    r = _build(conn, tmp_path, Fake(fail=boom))
    assert r.status == "failed" and r.error and len(r.error) < 700
    assert (out / "developments.pmtiles").read_bytes() == first
    assert (out / "developments.json").read_text() == side
    assert (out / "developments.sites.json").read_text() == sites_file
    assert not list(out.glob("*.tmp*")) and not list(out.glob("*.prev.*"))


def test_no_lots_is_no_lots(conn, tmp_path):
    store(conn, app(1))
    fake = Fake()
    r = build.build_developments(conn, None, tmp_path / "home", tmp_path / "out", NOW, run_fn=fake)
    assert (r.status, r.sites) == ("no_lots", 0) and fake.calls == 0
    assert not (tmp_path / "out" / "developments.json").exists()


def test_tile_sites_grouped_by_tile(conn, tmp_path, monkeypatch):
    store(conn, app(1, text="a 55-storey tower"), app(2, at=(220, 20)))
    monkeypatch.setattr(build, "latest_index", lambda c: {"48N": type("T", (), {"outline": {
        "type": "Polygon", "coordinates": [[list(lonlat(-10, -10)), list(lonlat(100, -10)), list(lonlat(100, 60)),
                                            list(lonlat(-10, 60)), list(lonlat(-10, -10))]]}})()})
    _build(conn, tmp_path, Fake())
    by_tile = build.tile_sites(conn, tmp_path / "out")
    assert sorted(by_tile) == ["48N", OUTSIDE]
    (s,) = by_tile["48N"]
    assert set(s) == {"site_id", "status", "cofa", "height", "height_src", "numbers", "address", "at", "crossref"}
    assert s["numbers"] == ["N1"] and s["address"] == "1 Front St W" and s["height"] == 176.0
    lon, lat, z = s["at"].split(",")
    assert z == "17" and len(lon.split(".")[1]) == 6 and len(lat.split(".")[1]) == 6
    assert "geometry" not in json.dumps(by_tile)


def test_tile_sites_without_a_build_is_empty(conn, tmp_path):
    assert build.tile_sites(conn, tmp_path / "out") == {}


def test_crossref_pending_when_the_latest_release_is_not_compared_yet(conn):
    # Final review: "no changes (checked against 2025)" must not be claimed when the 2023→2025 pair never ran.
    _pair(conn, "2022", "2023", "2023-12-08", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))
    _release(conn, "2025", "2025-12-02")
    store(conn, app(1, submitted=date(2024, 5, 1)))
    assert sites_from(conn, LOTS, TODAY).sites[0].crossref == {"checked_against": None, "releases": [],
                                                                "pending": "2025"}


def test_minor_variance_approvals_expire_too(conn):
    # Final review: C of A approvals from 1999 were drawn as "changes coming".
    store(conn, app(1, status="Approved", ftype="MV", submitted=date(2015, 1, 1)),
          app(2, status="Under Review", ftype="MV", submitted=date(2015, 1, 1), at=(220, 20)))
    r = sites_from(conn, LOTS, TODAY)
    assert [s.status for s in r.sites] == ["cofa"] and r.hidden_expired == 1


def test_layers_have_their_own_zooms_and_nothing_is_thinned(conn, tmp_path):
    # Final review: the dots were dropped by rate below z13 and the blocks rode along in the city view.
    store(conn, app(1))
    seen = {}

    def capture(cmd, **kw):
        seen["argv"] = cmd
        for i, a in enumerate(cmd):
            if a == "-L":
                name, path = cmd[i + 1].split(":", 1)
                seen[name] = [json.loads(line) for line in Path(path).read_text().splitlines()]
        Fake()(cmd)

    _build(conn, tmp_path, capture)
    assert seen["blocks"][0]["tippecanoe"] == {"minzoom": 13}
    assert seen["dots"][0]["tippecanoe"] == {"maxzoom": 12}
    argv = seen["argv"]
    assert "-r1" in argv and not any("drop" in a for a in argv)



def test_crossref_pending_when_an_earlier_pair_is_missing(conn):
    # PR review: the 2023→2025 pair alone must not stand for a check of an application submitted before 2023.
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))
    _release(conn, "2022", "2022-11-01")
    store(conn, app(1, submitted=date(2023, 1, 1)), app(2, at=(220, 20), submitted=date(2024, 5, 1)))
    a, b = sites_from(conn, LOTS, TODAY).sites
    assert a.crossref == {"checked_against": None, "releases": [], "pending": "2023"}
    assert b.crossref == {"checked_against": "2025", "releases": []}


def test_crossref_pending_when_a_release_was_replaced(conn):
    # PR review: a pair cut from an earlier copy of a release is not a check of the current one.
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 5, Y0 + 5, X0 + 15, Y0 + 15))
    conn.execute("UPDATE releases SET file_sha256='sha2025-new' WHERE year='2025'")
    store(conn, app(1, submitted=date(2024, 5, 1)))
    assert sites_from(conn, LOTS, TODAY).sites[0].crossref == {"checked_against": None, "releases": [],
                                                                "pending": "2025"}


def test_sites_file_follows_a_tile_index_change(conn, tmp_path, monkeypatch):
    # PR review: a site moving to another tile changes no block, but its tile must still change in the sites file.
    store(conn, app(1))
    fake = Fake()
    _build(conn, tmp_path, fake)
    assert sorted(build.tile_sites(conn, tmp_path / "out")) == [OUTSIDE]
    monkeypatch.setattr(build, "latest_index", lambda c: {"48N": type("T", (), {"outline": {
        "type": "Polygon", "coordinates": [[list(lonlat(-10, -10)), list(lonlat(100, -10)), list(lonlat(100, 60)),
                                            list(lonlat(-10, 60)), list(lonlat(-10, -10))]]}})()})
    assert _build(conn, tmp_path, fake).status == "built"
    assert sorted(build.tile_sites(conn, tmp_path / "out")) == ["48N"]
