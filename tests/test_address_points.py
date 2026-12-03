import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest
import shapely

from tilewatch import config, db
from tilewatch.sources import address_points as ap
from tilewatch.sources.address_points import (
    AddressPoints,
    address_key,
    current_address_path,
    read_address_points,
    refresh_address_points,
)

FIX = Path(__file__).parent / "fixtures" / "address_points.gpkg"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def test_address_key_normalises():
    assert address_key("0484", "roxton", "RD", " ") == "484 ROXTON RD"
    assert address_key("10", "Front", "St", "W") == "10 FRONT ST W"
    assert address_key("2815-2817", "ST CLAIR", "AVE", "E") == "2815 ST CLAIR AVE E"
    assert address_key("32", "Nineteenth", "St", "None") == "32 NINETEENTH ST"
    assert address_key("", "", "", "") == ""


def test_reads_points_and_caches(tmp_path, monkeypatch):
    path = tmp_path / "address-1.gpkg"
    shutil.copy(FIX, path)
    a = read_address_points(path)
    assert isinstance(a, AddressPoints) and len(a.ids) == 308
    assert len(a.keys) == len(a.ids) == len(a.xy)
    assert 7472178 in set(a.ids.tolist())  # the GEO_ID of two 2025 completions in permits_cleared.json
    x, y = shapely.get_x(a.xy[0]), shapely.get_y(a.xy[0])
    assert -9_000_000 < x < -8_700_000 and 5_300_000 < y < 5_500_000  # Web Mercator, Toronto
    assert (tmp_path / "address-1.gpkg.npz").exists()

    def boom(*a, **k):
        raise AssertionError("read the GeoPackage again")

    monkeypatch.setattr(ap.pyogrio.raw, "read", boom)
    b = read_address_points(path)
    assert np.array_equal(a.ids, b.ids) and list(a.keys) == list(b.keys)


def _client(last_modified, body, fail=False):
    def handler(request):
        if request.url.path.endswith("package_show"):
            return httpx.Response(200, json={"result": {"resources": [
                {"name": config.ADDRESS_RESOURCE_NAME, "last_modified": last_modified,
                 "url": "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/a/resource/b/download/ap.gpkg"}]}})
        return httpx.Response(500) if fail else httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(ap, "MIN_ADDRESS_POINTS", 10)


def test_refresh_uses_the_lots_rules(small, tmp_path):
    conn = db.connect(":memory:")
    body = FIX.read_bytes()
    raw = tmp_path / "raw"
    assert refresh_address_points(conn, _client("2026-11-01T00:00:00", body), NOW, raw, sleep=lambda s: None).status \
        == "downloaded"
    first = current_address_path(conn)
    assert first.name == "address-20261101000000.gpkg"
    assert refresh_address_points(conn, _client("2026-11-20T00:00:00", body), NOW, raw).status == "current"
    for stamp in ("2026-12-10T00:00:00", "2027-01-20T00:00:00"):
        refresh_address_points(conn, _client(stamp, body), NOW + timedelta(days=60), raw, sleep=lambda s: None)
    assert len(list(raw.glob("address-*.gpkg"))) == 2 and not first.exists()
    last = current_address_path(conn)
    r = refresh_address_points(conn, _client("2027-03-01T00:00:00", body, fail=True), NOW + timedelta(days=120), raw,
                               sleep=lambda s: None)
    assert r.status == "failed" and current_address_path(conn) == last


def test_too_few_points_is_unavailable(tmp_path):
    conn = db.connect(":memory:")
    r = refresh_address_points(conn, _client("2026-11-01T00:00:00", FIX.read_bytes()), NOW, tmp_path,
                               sleep=lambda s: None)
    assert r.status == "failed" and "only 308" in r.error
    assert conn.execute("SELECT kind FROM events").fetchone()["kind"] == "source_unavailable"
