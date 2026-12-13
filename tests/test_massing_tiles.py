import gc
import json
import os
import subprocess
import weakref
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyogrio.raw
import shapely
from shapely.geometry import box

from tilewatch import db, massing_tiles, publish
from tilewatch.compare import load_shapes
from tilewatch.massing_tiles import build_massing, features

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
X0, Y0 = -8838000.0, 5412000.0  # near Toronto City Hall, EPSG:3857


def _zip_release(tmp_path, year, name, geoms, crs, fields=None):
    folder = tmp_path / f"src{year}"
    folder.mkdir(exist_ok=True)
    fields = fields or {}
    pyogrio.raw.write(str(folder / f"{name}.shp"), shapely.to_wkb(np.array(geoms, dtype=object)),
                      [np.asarray(v) for v in fields.values()], fields=list(fields), geometry_type="Polygon",
                      crs=crs, driver="ESRI Shapefile")
    out = tmp_path / f"{year}.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in folder.iterdir():
            z.write(f, f.name)
    return out


def _zip(tmp_path, avg=(12.345,), mx=(0,), src=("LiDAR",)):
    n = len(avg)
    return _zip_release(tmp_path, "2025", "3DMassingShapefile_2025_WGS84",
                        [box(X0 + 20 * k, Y0, X0 + 20 * k + 10, Y0 + 10) for k in range(n)], "EPSG:3857",
                        {"AVG_HEIGHT": list(avg), "MAX_HEIGHT": list(mx), "HEIGHT_SRC": list(src)})


def test_features_are_lonlat_with_rounded_heights(tmp_path):
    z = _zip(tmp_path)
    f = next(features(load_shapes("2025", z)))
    lon, lat = f["geometry"]["coordinates"][0][0]
    assert -79.5 < lon < -79.3 and 43.6 < lat < 43.7
    assert f["properties"] == {"height": 12.3, "avg_height": 12.3, "max_height": 0.0, "height_src": "LiDAR"}


def test_features_of_a_faces_release_are_one_per_roof_level(tmp_path):
    z = _zip_parts(tmp_path)
    fs = list(features(load_shapes("2026", z)))
    assert [f["properties"]["height"] for f in fs] == [10.0, 20.0]
    assert {f["properties"]["avg_height"] for f in fs} == {15.0} and {f["properties"]["max_height"] for f in fs} == {20.0}


def test_missing_height_is_null(tmp_path):
    z = _zip(tmp_path, avg=(float("nan"),), mx=(5.0,))
    f = next(features(load_shapes("2025", z)))
    assert f["properties"]["avg_height"] is None and f["properties"]["max_height"] == 5.0
    assert f["properties"]["height"] is None


class Fake:
    def __init__(self, fail=None, content=None):
        self.calls, self.argv, self.fail, self.content = 0, None, fail, content

    def __call__(self, cmd, **kw):
        self.calls += 1
        self.argv = cmd
        if self.fail:
            raise self.fail
        out = cmd[cmd.index("-o") + 1]
        assert Path(cmd[-1]).parent.parent != Path(out).parent  # the work folder is not inside the public data dir
        assert not list(Path(out).parent.glob("massing-*"))  # no work folder in the public data dir mid-build
        with open(out, "wb") as fh:
            fh.write(self.content or f"pmtiles{self.calls}".encode())


def _zip_parts(tmp_path):
    """A release in the 2026 layout: building 7 with roofs at 110 and 120 m over ground 100 m."""
    faces = [shapely.Polygon([(x, Y0, z), (x + 10, Y0, z), (x + 10, Y0 + 10, z), (x, Y0 + 10, z)])
             for x, z in ((X0, 110.0), (X0 + 10, 120.0))]
    folder = tmp_path / "src2026"
    folder.mkdir()
    pyogrio.raw.write(str(folder / "3DMassingShapefile_2026_WGS84.shp"), shapely.to_wkb(np.array(faces, dtype=object)),
                      [np.array([7, 7], dtype=np.int64), np.array([100.0, 100.0]), np.array([10.0, 20.0])],
                      fields=["buildingid", "baseelev", "bldgheight"], geometry_type="Polygon Z", crs="EPSG:3857",
                      driver="ESRI Shapefile")
    out = tmp_path / "2026.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in folder.iterdir():
            z.write(f, f.name)
    return out


def _setup(tmp_path, sha="a", zipped=True):
    conn = db.connect(":memory:")
    conn.execute("INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, "
                 "first_seen, file_sha256) VALUES ('2025','2025-12-02','r','u','2025-12-02T00:00:00Z',1,1,"
                 "'2026-12-03T09:00:00Z',?)", (sha,))
    if zipped:
        _zip(tmp_path, avg=(10.0, 20.0), mx=(0, 0), src=("LiDAR", "LiDAR"))
    return conn, tmp_path, tmp_path / "out"


def test_builds_then_skips_same_sha(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    r1 = build_massing(conn, raw, out, NOW, run_fn=fake)
    assert r1.status == "built" and r1.year == "2025" and (out / "massing.pmtiles").exists()
    side = json.loads((out / "massing.json").read_text())
    assert side == {"year": "2025", "sha256": "a", "version": 5, "buildings": 2, "faces": False, "pairs": [],
                    "changes": [], "removed": 0, "built_at": "2026-12-03T09:00:00Z"}
    assert fake.argv[fake.argv.index("-L") + 1].startswith("massing:") and fake.argv.count("-L") == 1
    assert fake.argv[fake.argv.index("-o") + 1].endswith(".pmtiles")  # tippecanoe picks the format by extension
    assert "-Z14" in fake.argv and "-z16" in fake.argv  # no z13: those tiles were huge and drawn nearly transparent
    assert "--maximum-tile-bytes=100000" in fake.argv
    # scratch goes with the work folder
    assert fake.argv[fake.argv.index("-t") + 1] == str(Path(fake.argv[-1].split(":", 1)[1]).parent)
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "unchanged"
    assert fake.calls == 1


def test_sidecar_says_whether_the_tiles_hold_faces(tmp_path):
    conn, raw, out = _setup(tmp_path, zipped=False)
    conn.execute("UPDATE releases SET year='2026'")
    _zip_parts(tmp_path)
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "built"
    assert json.loads((out / "massing.json").read_text()) == {
        "year": "2026", "sha256": "a", "version": 5, "buildings": 2, "faces": True, "pairs": [], "changes": [],
        "removed": 0, "built_at": "2026-12-03T09:00:00Z"}


def test_rebuilds_when_the_city_replaces_the_release(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    conn.execute("UPDATE releases SET file_sha256='b'")
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"
    assert fake.calls == 2
    assert json.loads((out / "massing.json").read_text())["sha256"] == "b"


def test_rebuilds_an_unchanged_release_when_the_tile_version_changes(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    side = json.loads((out / "massing.json").read_text())
    del side["version"]  # a file from before TILE_VERSION existed
    (out / "massing.json").write_text(json.dumps(side))
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"
    assert fake.calls == 2
    assert json.loads((out / "massing.json").read_text())["version"] == massing_tiles.TILE_VERSION


def test_failure_keeps_the_last_good_file(tmp_path):
    conn, raw, out = _setup(tmp_path)
    build_massing(conn, raw, out, NOW, run_fn=Fake())
    first = (out / "massing.pmtiles").read_bytes()
    conn.execute("UPDATE releases SET file_sha256='b'")
    boom = subprocess.CalledProcessError(1, "tippecanoe", stderr=b"x" * 900)
    r = build_massing(conn, raw, out, NOW, run_fn=Fake(fail=boom))
    assert r.status == "failed" and r.error and len(r.error) < 700
    assert (out / "massing.pmtiles").read_bytes() == first
    assert json.loads((out / "massing.json").read_text())["sha256"] == "a"
    assert not list(out.glob("*.tmp*"))


def test_sidecar_write_failure_keeps_the_previous_pair(tmp_path, monkeypatch):
    conn, raw, out = _setup(tmp_path)
    build_massing(conn, raw, out, NOW, run_fn=Fake())
    first = (out / "massing.pmtiles").read_bytes()
    conn.execute("UPDATE releases SET file_sha256='b'")

    def full_disk(path, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(massing_tiles, "_stage_json", full_disk)
    r = build_massing(conn, raw, out, NOW, run_fn=Fake(content=b"new"))
    assert r.status == "failed"
    assert (out / "massing.pmtiles").read_bytes() == first
    assert json.loads((out / "massing.json").read_text())["sha256"] == "a"
    assert not (out / massing_tiles.PREV).exists()


def test_sidecar_rename_failure_restores_the_previous_tiles(tmp_path, monkeypatch):
    conn, raw, out = _setup(tmp_path)
    build_massing(conn, raw, out, NOW, run_fn=Fake())
    first = (out / "massing.pmtiles").read_bytes()
    conn.execute("UPDATE releases SET file_sha256='b'")
    real = os.replace

    def replace(src, dst):
        if Path(dst).name == "massing.json":
            raise OSError("rename failed")
        real(src, dst)

    monkeypatch.setattr(publish.os, "replace", replace)
    r = build_massing(conn, raw, out, NOW, run_fn=Fake(content=b"new"))
    assert r.status == "failed"
    assert (out / "massing.pmtiles").read_bytes() == first
    assert json.loads((out / "massing.json").read_text())["sha256"] == "a"
    assert not (out / massing_tiles.PREV).exists() and not list(out.glob("*.tmp*"))


def test_first_build_sidecar_failure_leaves_no_tiles(tmp_path, monkeypatch):
    conn, raw, out = _setup(tmp_path)
    real = os.replace

    def replace(src, dst):
        if Path(dst).name == "massing.json":
            raise OSError("rename failed")
        real(src, dst)

    monkeypatch.setattr(publish.os, "replace", replace)
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "failed"
    assert not (out / "massing.pmtiles").exists() and not (out / "massing.json").exists()


def test_tiles_left_under_prev_by_a_killed_run_are_put_back(tmp_path):
    conn, raw, out = _setup(tmp_path)
    build_massing(conn, raw, out, NOW, run_fn=Fake())
    first = (out / "massing.pmtiles").read_bytes()
    os.replace(out / "massing.pmtiles", out / massing_tiles.PREV)  # killed between the two renames
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "unchanged"
    assert (out / "massing.pmtiles").read_bytes() == first and not (out / massing_tiles.PREV).exists()


def test_tippecanoe_missing_is_failed_not_raised(tmp_path):
    conn, raw, out = _setup(tmp_path)
    r = build_massing(conn, raw, out, NOW, run_fn=Fake(fail=FileNotFoundError("tippecanoe")))
    assert r.status == "failed" and "FileNotFoundError" in r.error
    assert not (out / "massing.pmtiles").exists()


def test_no_zip_is_no_release(tmp_path):
    conn, raw, out = _setup(tmp_path, zipped=False)
    r = build_massing(conn, raw, out, NOW, run_fn=Fake())
    assert r.status == "no_release" and not out.exists()


def test_null_sha_is_no_release(tmp_path):
    conn, raw, out = _setup(tmp_path, sha=None)
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "no_release"


def test_corrupt_sidecar_rebuilds(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    (out / "massing.json").write_text('{"year": "20')
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"
    assert fake.calls == 2
    assert json.loads((out / "massing.json").read_text())["sha256"] == "a"


def test_missing_pmtiles_rebuilds_despite_matching_sha(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    (out / "massing.pmtiles").unlink()
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"
    assert fake.calls == 2 and (out / "massing.pmtiles").exists()


def test_work_folder_is_in_the_state_dir_and_tippecanoe_scratch_follows(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    work = Path(fake.argv[fake.argv.index("-t") + 1])
    assert work.parent == raw.parent and work.parent != out
    assert Path(fake.argv[-1].split(":", 1)[1]).parent == work
    assert not work.exists()  # cleaned up
    assert not list(out.glob("massing-*"))
    assert Path(fake.argv[fake.argv.index("-o") + 1]).parent == out  # same filesystem as the final file


def test_stale_leftovers_in_out_dir_are_removed_at_the_start(tmp_path):
    conn, raw, out = _setup(tmp_path)
    out.mkdir()
    (out / "massing-old").mkdir()
    (out / "massing-old" / "massing.geojsonl").write_text("x")
    (out / "massing.tmp.pmtiles").write_bytes(b"x")
    (out / "massing.pmtiles.tmp").write_bytes(b"x")
    keep = out / "summary.json"
    keep.write_text("{}")
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "built"
    assert not list(out.glob("massing-*")) and not (out / "massing.pmtiles.tmp").exists()
    assert keep.exists()


def test_stale_leftovers_are_removed_even_when_unchanged(tmp_path):
    conn, raw, out = _setup(tmp_path)
    build_massing(conn, raw, out, NOW, run_fn=Fake())
    (out / "massing-old").mkdir()
    (out / "massing.tmp.pmtiles").write_bytes(b"x")
    assert build_massing(conn, raw, out, NOW, run_fn=Fake()).status == "unchanged"
    assert not (out / "massing-old").exists() and not (out / "massing.tmp.pmtiles").exists()


def test_shapes_are_released_before_tippecanoe_runs(tmp_path, monkeypatch):
    conn, raw, out = _setup(tmp_path)
    real = massing_tiles.load_shapes
    refs = []

    def tracked(year, zip_path):
        shapes = real(year, zip_path)
        refs.append(weakref.ref(shapes))
        return shapes

    monkeypatch.setattr(massing_tiles, "load_shapes", tracked)
    alive = []

    class Check(Fake):
        def __call__(self, cmd, **kw):
            gc.collect()
            alive.append(refs[0]() is not None)
            return super().__call__(cmd, **kw)

    assert build_massing(conn, raw, out, NOW, run_fn=Check()).status == "built"
    assert alive == [False]  # the shape set must not be held in memory while tippecanoe runs


def _pair(conn, old, new, changes, method=None, new_sha="a", at="2026-12-03T08:00:00Z"):
    """A stored comparison old → new with its changed footprints; `old` is added as a release if it is not there."""
    conn.execute("INSERT OR IGNORE INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, "
                 "first_seen, file_sha256) VALUES (?,?,'r','u','x',1,1,'x','o')", (old, f"{old}-12-01"))
    conn.execute("INSERT INTO pairs (old, new, method, old_sha256, new_sha256, tiles_hash, computed_at) "
                 "VALUES (?,?,?,?,?,?,?)", (old, new, method or massing_tiles.METHOD_VERSION, "o", new_sha, "t", at))
    conn.executemany("INSERT INTO pair_changes VALUES (?,?,?,?)",
                     [(old, new, cls, shapely.to_wkb(g)) for cls, g in changes])


class Keep(Fake):
    """A fake tippecanoe that keeps what each layer's file held (the work folder is gone after the build)."""

    def __call__(self, cmd, **kw):
        self.lines = {}
        for i, a in enumerate(cmd):
            if a == "-L":
                name, path = cmd[i + 1].split(":", 1)
                self.lines[name] = [json.loads(line) for line in Path(path).read_text().splitlines()]
        return super().__call__(cmd, **kw)


def test_shapes_say_which_releases_changed_them(tmp_path):
    conn, raw, out = _setup(tmp_path)  # 2025: two 10 m squares, at X0 and X0 + 20
    first, second = box(X0, Y0, X0 + 10, Y0 + 10), box(X0 + 20, Y0, X0 + 30, Y0 + 10)
    gone = box(X0 + 100, Y0, X0 + 110, Y0 + 10)
    conn.execute("INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, first_seen, "
                 "file_sha256) VALUES ('2023','2023-12-08','r','u','x',1,1,'x','o')")
    _pair(conn, "2022", "2023", [("added", first)], new_sha="o")
    _pair(conn, "2023", "2025", [("reshaped", first), ("removed", gone)])
    fake = Keep()
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"
    a, b = fake.lines["massing"]
    assert a["properties"]["ch"] == "2023a,2025r"      # oldest first
    assert "ch" not in b["properties"]                 # nothing changed where the second one stands
    [r] = fake.lines["removed"]
    assert r["properties"] == {"year": "2025"}
    lon, lat = r["geometry"]["coordinates"][0][0]
    assert -79.5 < lon < -79.3 and 43.6 < lat < 43.7
    side = json.loads((out / "massing.json").read_text())
    assert side["changes"] == [{"old": "2022", "new": "2023"}, {"old": "2023", "new": "2025"}] and side["removed"] == 1
    assert second.area  # (the untouched square)


def test_a_pair_from_an_older_method_or_file_is_not_used(tmp_path):
    conn, raw, out = _setup(tmp_path)
    first = box(X0, Y0, X0 + 10, Y0 + 10)
    _pair(conn, "2022", "2025", [("added", first)], method=massing_tiles.METHOD_VERSION - 1)
    fake = Keep()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    assert all("ch" not in f["properties"] for f in fake.lines["massing"]) and "removed" not in fake.lines
    assert json.loads((out / "massing.json").read_text())["changes"] == []


def test_rebuilds_when_a_comparison_is_computed(tmp_path):
    conn, raw, out = _setup(tmp_path)
    fake = Fake()
    build_massing(conn, raw, out, NOW, run_fn=fake)
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "unchanged"
    _pair(conn, "2023", "2025", [("added", box(X0, Y0, X0 + 10, Y0 + 10))])
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"       # a new pair
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "unchanged"
    conn.execute("UPDATE pairs SET computed_at='2026-12-04T08:00:00Z'")
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "built"       # the pair was recomputed
