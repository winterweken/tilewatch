import json
import os
import subprocess
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyogrio.raw
import shapely
from shapely.geometry import box

from tilewatch import db, massing_tiles
from tilewatch.compare import load_release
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
    f = next(features(load_release("2025", z)))
    lon, lat = f["geometry"]["coordinates"][0][0]
    assert -79.5 < lon < -79.3 and 43.6 < lat < 43.7
    assert f["properties"] == {"avg_height": 12.3, "max_height": 0.0, "height_src": "LiDAR"}


def test_missing_height_is_null(tmp_path):
    z = _zip(tmp_path, avg=(float("nan"),), mx=(5.0,))
    f = next(features(load_release("2025", z)))
    assert f["properties"]["avg_height"] is None and f["properties"]["max_height"] == 5.0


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
    assert side == {"year": "2025", "sha256": "a", "version": massing_tiles.TILE_VERSION, "buildings": 2,
                    "built_at": "2026-12-03T09:00:00Z"}
    assert "-l" in fake.argv and fake.argv[fake.argv.index("-l") + 1] == "massing"
    assert fake.argv[fake.argv.index("-o") + 1].endswith(".pmtiles")  # tippecanoe picks the format by extension
    assert "-Z14" in fake.argv and "-z16" in fake.argv  # no z13: those tiles were huge and drawn nearly transparent
    assert "--maximum-tile-bytes=100000" in fake.argv
    assert fake.argv[fake.argv.index("-t") + 1] == str(Path(fake.argv[-1]).parent)  # scratch goes with the work folder
    assert build_massing(conn, raw, out, NOW, run_fn=fake).status == "unchanged"
    assert fake.calls == 1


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

    monkeypatch.setattr(massing_tiles.os, "replace", replace)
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

    monkeypatch.setattr(massing_tiles.os, "replace", replace)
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
    assert Path(fake.argv[-1]).parent == work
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
