"""The City's 3D Massing Context Tile index (ArcGIS feature service): names, outlines, download links."""
import re
from dataclasses import dataclass

import httpx

from tilewatch import config
from tilewatch.sources import SourceUnavailable

MIN_TILES = 150
PAGE = 1000
_NAME = re.compile(r"^[A-Za-z0-9_]+$")

__all__ = ["MIN_TILES", "SourceUnavailable", "TileRecord", "fetch_index"]


@dataclass(frozen=True)
class TileRecord:
    name: str
    outline: dict
    skp_url: str
    dwg_url: str


def _page(client: httpx.Client, offset: int) -> dict:
    params = {
        "where": "1=1",
        "outFields": "Tile_Name,DownloadSK,DownloadCA",
        "outSR": "4326",
        "f": "geojson",
        "resultOffset": str(offset),
        "resultRecordCount": str(PAGE),
    }
    try:
        r = client.get(config.INDEX_URL + "/query", params=params, timeout=config.TIMEOUT_S)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"tile index: {type(e).__name__}") from e
    if r.status_code != 200:
        raise SourceUnavailable(f"tile index: HTTP {r.status_code}")
    try:
        doc = r.json()
    except ValueError as e:
        raise SourceUnavailable("tile index: answer is not JSON") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("features"), list):
        raise SourceUnavailable("tile index: answer has no features")
    return doc


def _more(doc: dict) -> bool:
    props = doc.get("properties") or {}
    return bool(doc.get("exceededTransferLimit") or props.get("exceededTransferLimit"))


def _record(feature: dict) -> TileRecord:
    props = feature.get("properties") or {}
    name = props.get("Tile_Name")
    if not isinstance(name, str) or not _NAME.match(name):
        raise SourceUnavailable(f"tile index: a tile has a bad name ({name!r})")
    skp, dwg = props.get("DownloadSK"), props.get("DownloadCA")
    for url in (skp, dwg):
        if not isinstance(url, str) or not url.startswith(config.FILE_BASE + "/"):
            raise SourceUnavailable(f"tile index: tile {name} links outside the City's file server")
    geometry = feature.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") not in ("Polygon", "MultiPolygon"):
        raise SourceUnavailable(f"tile index: tile {name} has no outline")
    return TileRecord(name=name, outline=geometry, skp_url=skp, dwg_url=dwg)


def fetch_index(client: httpx.Client) -> list[TileRecord]:
    """Every tile in the index, paging until ArcGIS says there is no more."""
    features, offset = [], 0
    while True:
        doc = _page(client, offset)
        features.extend(doc["features"])
        if not _more(doc) or not doc["features"]:
            break
        offset += len(doc["features"])
    tiles, seen = [], set()
    for feature in features:
        rec = _record(feature)
        if rec.name in seen:
            raise SourceUnavailable(f"tile index: tile {rec.name} is listed twice")
        seen.add(rec.name)
        tiles.append(rec)
    if len(tiles) < MIN_TILES:
        raise SourceUnavailable(f"tile index: only {len(tiles)} tiles (expected at least {MIN_TILES})")
    return tiles
