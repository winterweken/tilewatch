import copy

import httpx
import pytest

from conftest import client_for
from tilewatch.sources.tile_index import SourceUnavailable, fetch_index


def _serve(pages):
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        offset = int(request.url.params.get("resultOffset", "0"))
        page = pages[offset]
        if isinstance(page, httpx.Response):
            return page
        return httpx.Response(200, json=page)

    return handler, calls


def test_parses_all_tiles(index_geojson):
    handler, _ = _serve({0: index_geojson})
    tiles = fetch_index(client_for(handler))
    assert len(tiles) == 165
    t = {x.name: x for x in tiles}["50G_NORTH3"]
    assert t.skp_url == "https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/50G_NORTH3.skp"
    assert t.dwg_url.endswith("/2025/AutoCAD/50G_NORTH3.dwg")
    assert t.outline["type"] == "Polygon"


def test_pages_until_no_transfer_limit(index_geojson):
    first = copy.deepcopy(index_geojson)
    first["features"] = index_geojson["features"][:100]
    first["exceededTransferLimit"] = True
    second = copy.deepcopy(index_geojson)
    second["features"] = index_geojson["features"][100:]
    handler, calls = _serve({0: first, 100: second})
    tiles = fetch_index(client_for(handler))
    assert len(tiles) == 165
    assert len(calls) == 2


def test_pages_on_properties_transfer_limit(index_geojson):
    first = copy.deepcopy(index_geojson)
    first["features"] = index_geojson["features"][:100]
    first["properties"] = {"exceededTransferLimit": True}
    second = copy.deepcopy(index_geojson)
    second["features"] = index_geojson["features"][100:]
    handler, _ = _serve({0: first, 100: second})
    assert len(fetch_index(client_for(handler))) == 165


def test_truncated_index_is_unavailable(index_geojson):
    short = copy.deepcopy(index_geojson)
    short["features"] = index_geojson["features"][:12]
    handler, _ = _serve({0: short})
    with pytest.raises(SourceUnavailable):
        fetch_index(client_for(handler))


def test_html_error_page_is_unavailable():
    handler, _ = _serve({0: httpx.Response(200, text="<html>Service unavailable</html>")})
    with pytest.raises(SourceUnavailable):
        fetch_index(client_for(handler))


def test_server_error_is_unavailable():
    handler, _ = _serve({0: httpx.Response(503, text="busy")})
    with pytest.raises(SourceUnavailable):
        fetch_index(client_for(handler))


def test_duplicate_tile_is_unavailable(index_geojson):
    dup = copy.deepcopy(index_geojson)
    dup["features"].append(copy.deepcopy(dup["features"][0]))
    handler, _ = _serve({0: dup})
    with pytest.raises(SourceUnavailable, match="52K"):
        fetch_index(client_for(handler))


def test_foreign_url_is_unavailable(index_geojson):
    bad = copy.deepcopy(index_geojson)
    bad["features"][0]["properties"]["DownloadSK"] = "https://evil.example/52K.skp"
    handler, _ = _serve({0: bad})
    with pytest.raises(SourceUnavailable, match="52K"):
        fetch_index(client_for(handler))
