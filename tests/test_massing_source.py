import hashlib
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pyogrio.raw
import pytest
import shapely

from conftest import client_for
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import ReleaseResource, download_release, fetch_releases

FIXTURE = Path(__file__).parent / "fixtures" / "ckan_package_3d-massing.json"
URL = "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/x/resource/y/download/3dmassingshapefile_2023_wgs84.zip"


def no_sleep(_s):
    pass


def package(mutate=None):
    data = json.loads(FIXTURE.read_text())
    if mutate:
        mutate(data)
    return lambda r: httpx.Response(200, json=data)


def test_lists_nine_shapefile_releases():
    rs = fetch_releases(client_for(package()), sleep=no_sleep)
    assert [r.year for r in rs] == ["2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023", "2025"]
    r25 = rs[-1]
    assert r25.last_modified == datetime(2025, 12, 2, 19, 10, 20, tzinfo=UTC)
    assert r25.size == 81415175
    assert r25.version == "2025-12-02T19:10:20Z|81415175"


def test_ignores_multipatch():
    rs = fetch_releases(client_for(package()), sleep=no_sleep)
    assert all("multipatch" not in r.url.lower() for r in rs)


def test_foreign_host_is_unavailable():
    def foreign(d):
        d["result"]["resources"][2]["url"] = "https://example.com/3dmassingshapefile_2016_wgs84.zip"

    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(package(foreign)), sleep=no_sleep)


def test_ckan_error_is_unavailable():
    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(lambda r: httpx.Response(503, text="down")), sleep=no_sleep)
    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(lambda r: httpx.Response(200, json={"success": False})), sleep=no_sleep)
    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(lambda r: httpx.Response(200, text="<html>")), sleep=no_sleep)


def _zip(tmp_path: Path, year: str, n: int = 3, with_shp: bool = True) -> bytes:
    folder = tmp_path / f"build{year}"
    folder.mkdir()
    name = f"3DMassingShapefile_{year}_WGS84"
    geoms = shapely.to_wkb(shapely.box(np.arange(n) * 10.0, 0, np.arange(n) * 10.0 + 5, 5))
    pyogrio.raw.write(str(folder / f"{name}.shp"), geoms, [np.full(n, 3.2)], fields=["AVG_HEIGHT"],
                      geometry_type="Polygon", crs="EPSG:3857", driver="ESRI Shapefile")
    out = tmp_path / f"{year}.src.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in folder.iterdir():
            if with_shp or f.suffix != ".shp":
                z.write(f, f.name)
    return out.read_bytes()


def _resource(size):
    return ReleaseResource("2023", "y", URL, datetime(2023, 12, 8, 16, 31, 52, tzinfo=UTC), size)


def test_download_returns_sha_and_count(tmp_path):
    body = _zip(tmp_path, "2023")
    dest = tmp_path / "massing" / "2023.zip"
    sha, n = download_release(client_for(lambda r: httpx.Response(200, content=body)), _resource(len(body)), dest,
                              sleep=no_sleep)
    assert sha == hashlib.sha256(body).hexdigest() and n == 3
    assert dest.read_bytes() == body


def test_download_checks_size(tmp_path):
    body = _zip(tmp_path, "2023")
    dest = tmp_path / "massing" / "2023.zip"
    dest.parent.mkdir()
    dest.write_bytes(b"previous copy")
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=body[:-10])), _resource(len(body)), dest,
                         sleep=no_sleep)
    assert dest.read_bytes() == b"previous copy"
    assert sorted(p.name for p in dest.parent.iterdir()) == ["2023.zip"]


def test_download_rejects_zip_without_shapefile(tmp_path):
    body = _zip(tmp_path, "2023", with_shp=False)
    dest = tmp_path / "massing" / "2023.zip"
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=body)), _resource(len(body)), dest,
                         sleep=no_sleep)
    assert not dest.exists()
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=b"not a zip")), _resource(None), dest,
                         sleep=no_sleep)


def test_download_does_not_follow_redirects(tmp_path):
    dest = tmp_path / "massing" / "2023.zip"
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(302, headers={"Location": "https://x/"})),
                         _resource(None), dest, sleep=no_sleep)


def test_http_or_odd_netloc_is_unavailable():
    for url in ("http://ckan0.cf.opendata.inter.prod-toronto.ca/x.zip",
                "https://user@ckan0.cf.opendata.inter.prod-toronto.ca/x.zip",
                "https://ckan0.cf.opendata.inter.prod-toronto.ca:8443/x.zip"):
        def odd(d, url=url):
            d["result"]["resources"][2]["url"] = url

        with pytest.raises(SourceUnavailable):
            fetch_releases(client_for(package(odd)), sleep=no_sleep)


def test_download_stops_once_past_the_expected_size(tmp_path, monkeypatch):
    import tilewatch.sources.massing as m

    served = []

    def endless():
        for _ in range(1000):
            served.append(1)
            yield b"x" * 1000

    dest = tmp_path / "massing" / "2023.zip"
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=endless())), _resource(5000), dest,
                         sleep=no_sleep)
    assert len(served) < 20 and not dest.exists()
    monkeypatch.setattr(m, "MAX_DOWNLOAD_BYTES", 3000)
    served.clear()
    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=endless())), _resource(None), dest,
                         sleep=no_sleep)
    assert len(served) < 20


def test_catalogue_size_cannot_raise_the_cap():
    def huge(d):
        d["result"]["resources"][2]["size"] = 10_000_000_000

    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(package(huge)), sleep=no_sleep)

    def negative(d):
        d["result"]["resources"][2]["size"] = -1

    with pytest.raises(SourceUnavailable):
        fetch_releases(client_for(package(negative)), sleep=no_sleep)


def test_download_cap_applies_even_with_a_large_size(tmp_path, monkeypatch):
    import tilewatch.sources.massing as m

    monkeypatch.setattr(m, "MAX_DOWNLOAD_BYTES", 3000)
    served = []

    def endless():
        for _ in range(1000):
            served.append(1)
            yield b"x" * 1000

    with pytest.raises(SourceUnavailable):
        download_release(client_for(lambda r: httpx.Response(200, content=endless())), _resource(10_000_000),
                         tmp_path / "massing" / "2023.zip", sleep=no_sleep)
    assert len(served) < 20


def test_download_accepts_the_older_file_name(tmp_path):
    folder = tmp_path / "old2016"
    folder.mkdir()
    geoms = shapely.to_wkb(shapely.box(np.arange(2) * 10.0, 0, np.arange(2) * 10.0 + 5, 5))
    pyogrio.raw.write(str(folder / "3DMassing_2016_WGS84.shp"), geoms, [np.full(2, 3.2)], fields=["Elevation"],
                      geometry_type="Polygon", crs="EPSG:4326", driver="ESRI Shapefile")
    src = tmp_path / "2016.src.zip"
    with zipfile.ZipFile(src, "w") as z:
        for f in folder.iterdir():
            z.write(f, f.name)
    body = src.read_bytes()
    r = ReleaseResource("2016", "y", URL, datetime(2016, 11, 15, 14, 1, 48, tzinfo=UTC), len(body))
    _sha, n = download_release(client_for(lambda q: httpx.Response(200, content=body)), r,
                              tmp_path / "massing" / "2016.zip", sleep=no_sleep)
    assert n == 2


def test_a_download_past_its_deadline_is_abandoned(tmp_path):
    body = _zip(tmp_path, "2023")
    ticks = iter([0.0] + [99.0] * 10)  # in time when the request starts, past the deadline once bytes arrive
    dest = tmp_path / "massing" / "2023.zip"
    with pytest.raises(SourceUnavailable, match="took too long"):
        download_release(client_for(lambda q: httpx.Response(200, content=body)), _resource(len(body)), dest,
                         sleep=no_sleep, deadline=10.0, clock=lambda: next(ticks))
    assert not dest.exists() and not list(dest.parent.glob("*.tmp.zip"))


def test_an_unreadable_shapefile_error_names_no_local_path(tmp_path):
    src = tmp_path / "bad.zip"
    with zipfile.ZipFile(src, "w") as z:
        for ext in ("shp", "shx", "dbf"):
            z.writestr(f"3DMassingShapefile_2025_WGS84.{ext}", b"not a shapefile")
    body = src.read_bytes()
    r = ReleaseResource("2025", "x", URL, datetime(2025, 12, 2, 17, 7, 4, tzinfo=UTC), len(body))
    with pytest.raises(SourceUnavailable) as e:
        download_release(client_for(lambda q: httpx.Response(200, content=body)), r, tmp_path / "m" / "2025.zip",
                         sleep=no_sleep)
    assert str(e.value) == "2025 release download: unreadable shapefile"
    assert e.value.__cause__ is not None
