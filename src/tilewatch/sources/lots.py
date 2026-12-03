"""The City's property boundaries (CKAN "property-boundaries", the EPSG:4326 GeoPackage, about 160 MB).

Checked nightly, downloaded when the City's copy is more than LOTS_REFRESH_DAYS newer than ours; the newest
LOTS_KEEP files are kept. A failed download keeps the last file. Only COMMON lots are read, in Web Mercator.
"""
import hashlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np
import pyogrio
import pyogrio.raw
import shapely

from tilewatch import config
from tilewatch.compare import _to_mercator
from tilewatch.events import Event, iso
from tilewatch.observe import _finish, _start, write_event
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import CKAN_HOST, DOWNLOAD_TIMEOUT, _retry, _when

SOURCE = "lots"
PACKAGE_URL = f"https://{CKAN_HOST}/api/3/action/package_show?id={config.LOTS_PACKAGE}"
MAX_BYTES = 600_000_000
MIN_LOTS = 300_000


@dataclass
class LotsResult:
    status: str  # "downloaded" | "current" | "failed"
    error: str | None = None


@dataclass
class Lots:
    ids: np.ndarray
    geoms: np.ndarray  # EPSG:3857


def _latest(conn):
    return conn.execute("SELECT * FROM lot_files ORDER BY ckan_last_modified DESC, id DESC LIMIT 1").fetchone()


def lots_due(conn, ckan_last_modified: datetime, now: datetime) -> bool:
    row = _latest(conn)
    if row is None:
        return True
    ours = datetime.fromisoformat(row["ckan_last_modified"])
    return ckan_last_modified - ours > timedelta(days=config.LOTS_REFRESH_DAYS)


def current_lots_path(conn) -> Path | None:
    for row in conn.execute("SELECT path FROM lot_files ORDER BY ckan_last_modified DESC, id DESC"):
        if Path(row["path"]).exists():
            return Path(row["path"])
    return None


def _resource(client: httpx.Client, sleep) -> tuple[str, datetime]:
    r = _retry(lambda: client.get(PACKAGE_URL, follow_redirects=False, headers={"User-Agent": config.USER_AGENT},
                                  timeout=config.TIMEOUT_S), sleep)
    try:
        data = r.json()
        for res in data["result"]["resources"]:
            if res.get("name") == config.LOTS_RESOURCE_NAME:
                parts = urlsplit(res["url"])
                if parts.scheme != "https" or parts.netloc != CKAN_HOST:
                    raise SourceUnavailable(f"lots: not served over https from {CKAN_HOST}")
                return res["url"], _when(res["last_modified"])
    except (KeyError, TypeError, ValueError) as e:
        raise SourceUnavailable(f"lots: unexpected answer ({type(e).__name__})") from e
    raise SourceUnavailable(f"lots: {config.LOTS_RESOURCE_NAME} not listed")


def _download(client: httpx.Client, url: str, tmp: Path, sleep) -> str:
    error = "no answer"
    for attempt in range(config.HEAD_ATTEMPTS):
        if attempt:
            sleep(config.HEAD_BACKOFF_S[attempt - 1])
        digest, size = hashlib.sha256(), 0
        try:
            with client.stream("GET", url, follow_redirects=False, timeout=DOWNLOAD_TIMEOUT,
                               headers={"User-Agent": config.USER_AGENT}) as resp:
                if resp.status_code != 200:
                    error = f"HTTP {resp.status_code}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        break
                    continue
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_bytes():
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise SourceUnavailable(f"lots download: more than {MAX_BYTES} bytes")
                        f.write(chunk)
                        digest.update(chunk)
        except httpx.HTTPError as e:
            error = type(e).__name__
            continue
        try:
            n = int(pyogrio.read_info(str(tmp))["features"])
        except Exception as e:  # GDAL raises its own types for a damaged file
            raise SourceUnavailable("lots download: not a readable GeoPackage") from e
        if n < MIN_LOTS:
            raise SourceUnavailable(f"lots download: only {n} lots")
        return digest.hexdigest()
    raise SourceUnavailable(f"lots download: {error}")


def refresh_lots(conn, client: httpx.Client, now: datetime, raw_dir: Path,
                 sleep: Callable[[float], None] = time.sleep) -> LotsResult:
    fetch_id = _start(conn, SOURCE, now)
    try:
        url, city = _resource(client, sleep)
        if current_lots_path(conn) is not None and not lots_due(conn, city, now):
            _finish(conn, fetch_id, now, True)
            return LotsResult("current")
        raw_dir.mkdir(parents=True, exist_ok=True)
        dest = raw_dir / f"lots-{city:%Y%m%d%H%M%S}.gpkg"
        tmp = dest.with_name(dest.stem + ".tmp.gpkg")
        try:
            sha = _download(client, url, tmp, sleep)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        conn.execute("INSERT INTO lot_files (ckan_last_modified, path, sha256, downloaded_at) VALUES (?,?,?,?)",
                     (city.isoformat(), str(dest), sha, iso(now)))
        keep = {r["path"] for r in conn.execute(
            "SELECT path FROM lot_files ORDER BY ckan_last_modified DESC, id DESC LIMIT ?", (config.LOTS_KEEP,))}
        for f in raw_dir.glob("lots-*.gpkg"):
            if str(f) not in keep:
                f.unlink(missing_ok=True)
        _finish(conn, fetch_id, now, True)
        return LotsResult("downloaded")
    except SourceUnavailable as e:
        if current_lots_path(conn) is None:
            write_event(conn, now, Event("source_unavailable", SOURCE, note=str(e)))
        _finish(conn, fetch_id, now, False, str(e))
        return LotsResult("failed", str(e))


def read_lots(path: Path) -> Lots:
    """COMMON lots as EPSG:3857 polygons; invalid ones repaired with buffer(0), empty ones dropped."""
    _, _, wkb, fields = pyogrio.raw.read(str(path), columns=["PARCELID"], where="FEATURE_TYPE = 'COMMON'")
    geoms = shapely.from_wkb(wkb)
    ids = np.asarray(fields[0], dtype=np.int64)
    keep = ~shapely.is_missing(geoms)
    geoms, ids = shapely.force_2d(geoms[keep]), ids[keep]
    bad = ~shapely.is_valid(geoms)
    if bad.any():
        geoms[bad] = shapely.buffer(geoms[bad], 0)
    keep = ~shapely.is_empty(geoms)
    geoms = shapely.transform(geoms[keep], _to_mercator)
    return Lots(ids[keep], geoms)
