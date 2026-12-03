import json
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np
import pyogrio.raw
import pytest
import shapely
from shapely.geometry import box

from tilewatch import db
from tilewatch.sources import lots
from tilewatch.sources.lots import current_lots_path, lots_due, read_lots, refresh_lots

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
LON, LAT = -79.3832, 43.6532  # Toronto City Hall


def write_gpkg(path, n=3):
    geoms = [shapely.MultiPolygon([box(LON + k * 1e-3, LAT, LON + k * 1e-3 + 5e-4, LAT + 5e-4)]) for k in range(n)]
    types = ["COMMON"] * (n - 1) + ["RESERVE"]
    pyogrio.raw.write(str(path), shapely.to_wkb(np.array(geoms, dtype=object)),
                      [np.arange(100, 100 + n), np.array(types, dtype=object)], fields=["PARCELID", "FEATURE_TYPE"],
                      geometry_type="MultiPolygon", crs="EPSG:4326", driver="GPKG",
                      layer="Property Boundaries - 4326")
    return path


def package(last_modified: str):
    return {"success": True, "result": {"resources": [
        {"name": "Property Boundaries - 4326.csv", "url": "https://ckan0.cf.opendata.inter.prod-toronto.ca/x.csv",
         "last_modified": last_modified, "id": "c"},
        {"name": "Property Boundaries - 4326.gpkg", "id": "g", "last_modified": last_modified,
         "url": "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/d/resource/g/download/lots.gpkg"}]}}


def client(tmp_path, last_modified, fail=False):
    body = write_gpkg(tmp_path / "src.gpkg").read_bytes()

    def handler(request):
        if "package_show" in str(request.url):
            return httpx.Response(200, json=package(last_modified))
        return httpx.Response(500) if fail else httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(lots, "MIN_LOTS", 2)


@pytest.fixture
def conn():
    return db.connect(":memory:")


def test_due_rules(conn):
    city = datetime(2026, 12, 3, tzinfo=UTC)
    assert lots_due(conn, city, NOW)
    conn.execute("INSERT INTO lot_files (ckan_last_modified, path, sha256, downloaded_at) VALUES (?,?,?,?)",
                 ((city - timedelta(days=10)).isoformat(), "x", "s", NOW.isoformat()))
    assert not lots_due(conn, city, NOW)
    assert lots_due(conn, city + timedelta(days=21), NOW)


def test_download_keeps_newest_two(conn, tmp_path):
    raw = tmp_path / "raw"
    for k in range(3):
        when = (NOW + timedelta(days=40 * k)).replace(tzinfo=None).isoformat()
        r = refresh_lots(conn, client(tmp_path, when), NOW + timedelta(days=40 * k), raw, sleep=lambda s: None)
        assert r.status == "downloaded", r.error
    assert len(list(raw.glob("*.gpkg"))) == 2
    assert conn.execute("SELECT COUNT(*) FROM lot_files").fetchone()[0] == 3
    assert current_lots_path(conn) == max(raw.glob("*.gpkg"))
    r = refresh_lots(conn, client(tmp_path, when), NOW + timedelta(days=81), raw, sleep=lambda s: None)
    assert r.status == "current"


def test_failed_download_keeps_last_file(conn, tmp_path):
    raw = tmp_path / "raw"
    refresh_lots(conn, client(tmp_path, "2026-12-01T00:00:00"), NOW, raw, sleep=lambda s: None)
    first = current_lots_path(conn)
    r = refresh_lots(conn, client(tmp_path, "2027-02-01T00:00:00", fail=True), NOW, raw, sleep=lambda s: None)
    assert r.status == "failed" and current_lots_path(conn) == first and first.exists()
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_first_download_failing_is_source_unavailable(conn, tmp_path):
    r = refresh_lots(conn, client(tmp_path, "2026-12-01T00:00:00", fail=True), NOW, tmp_path / "raw",
                     sleep=lambda s: None)
    assert r.status == "failed" and current_lots_path(conn) is None
    row = conn.execute("SELECT kind, subject FROM events").fetchone()
    assert (row["kind"], row["subject"]) == ("source_unavailable", "lots")


def test_read_lots_only_common_in_mercator(tmp_path):
    lt = read_lots(write_gpkg(tmp_path / "l.gpkg"))
    assert sorted(lt.ids.tolist()) == [100, 101]
    x, y = shapely.get_coordinates(lt.geoms[0])[0]
    assert abs(x - -8836700) < 5000 and abs(y - 5410900) < 5000
    assert json.dumps(lt.ids.tolist())


def test_missing_file_is_downloaded_again(conn, tmp_path):
    raw = tmp_path / "raw"
    refresh_lots(conn, client(tmp_path, "2026-12-01T00:00:00"), NOW, raw, sleep=lambda s: None)
    current_lots_path(conn).unlink()
    r = refresh_lots(conn, client(tmp_path, "2026-12-01T00:00:00"), NOW, raw, sleep=lambda s: None)
    assert r.status == "downloaded" and current_lots_path(conn).exists()
