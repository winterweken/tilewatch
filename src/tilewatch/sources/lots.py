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


@dataclass(frozen=True)
class GpkgSource:
    """A City GeoPackage refreshed monthly: lots, and the address points that place permits."""
    source: str
    table: str  # lot_files | address_files
    prefix: str
    package_url: str
    resource_name: str
    max_bytes: int
    min_features: int
    refresh_days: int
    keep: int


def _latest(conn, spec: "GpkgSource"):
    return conn.execute(f"SELECT * FROM {spec.table} ORDER BY ckan_last_modified DESC, id DESC LIMIT 1").fetchone()


def is_due(conn, spec: "GpkgSource", ckan_last_modified: datetime) -> bool:
    row = _latest(conn, spec)
    if row is None:
        return True
    ours = datetime.fromisoformat(row["ckan_last_modified"])
    return ckan_last_modified - ours > timedelta(days=spec.refresh_days)


def current_path(conn, spec: "GpkgSource") -> Path | None:
    for row in conn.execute(f"SELECT path FROM {spec.table} ORDER BY ckan_last_modified DESC, id DESC"):
        if Path(row["path"]).exists():
            return Path(row["path"])
    return None


def _lots() -> GpkgSource:
    return GpkgSource(SOURCE, "lot_files", "lots", PACKAGE_URL, config.LOTS_RESOURCE_NAME, MAX_BYTES, MIN_LOTS,
                      config.LOTS_REFRESH_DAYS, config.LOTS_KEEP)


def lots_due(conn, ckan_last_modified: datetime, now: datetime) -> bool:
    return is_due(conn, _lots(), ckan_last_modified)


def current_lots_path(conn) -> Path | None:
    return current_path(conn, _lots())


def resource(client: httpx.Client, sleep, package_url: str, name: str, label: str) -> tuple[str, datetime]:
    """The download URL and last-modified time of one CKAN resource, served over https from the City's host."""
    r = _retry(lambda: client.get(package_url, follow_redirects=False, headers={"User-Agent": config.USER_AGENT},
                                  timeout=config.TIMEOUT_S), sleep)
    try:
        data = r.json()
        for res in data["result"]["resources"]:
            if res.get("name") == name:
                parts = urlsplit(res["url"])
                if parts.scheme != "https" or parts.netloc != CKAN_HOST:
                    raise SourceUnavailable(f"{label}: not served over https from {CKAN_HOST}")
                return res["url"], _when(res["last_modified"])
    except (KeyError, TypeError, ValueError) as e:
        raise SourceUnavailable(f"{label}: unexpected answer ({type(e).__name__})") from e
    raise SourceUnavailable(f"{label}: {name} not listed")


def download_gpkg(client: httpx.Client, url: str, tmp: Path, sleep, max_bytes: int, min_features: int,
                  label: str) -> str:
    """Stream a GeoPackage to tmp with retries; check it opens and has at least min_features. Returns its sha256."""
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
                        if size > max_bytes:
                            raise SourceUnavailable(f"{label} download: more than {max_bytes} bytes")
                        f.write(chunk)
                        digest.update(chunk)
        except httpx.HTTPError as e:
            error = type(e).__name__
            continue
        try:
            n = int(pyogrio.read_info(str(tmp))["features"])
        except Exception as e:  # GDAL raises its own types for a damaged file
            raise SourceUnavailable(f"{label} download: not a readable GeoPackage") from e
        if n < min_features:
            raise SourceUnavailable(f"{label} download: only {n} features")
        return digest.hexdigest()
    raise SourceUnavailable(f"{label} download: {error}")


def refresh_gpkg(conn, client: httpx.Client, now: datetime, raw_dir: Path, spec: GpkgSource,
                 sleep: Callable[[float], None] = time.sleep) -> LotsResult:
    """Download the City's file when it is refresh_days newer than ours (or ours is missing); keep the newest few. A
    failed download keeps the last file; it writes source_unavailable only when there is no file at all."""
    fetch_id = _start(conn, spec.source, now)
    try:
        url, city = resource(client, sleep, spec.package_url, spec.resource_name, spec.source)
        if current_path(conn, spec) is not None and not is_due(conn, spec, city):
            _finish(conn, fetch_id, now, True)
            return LotsResult("current")
        raw_dir.mkdir(parents=True, exist_ok=True)
        dest = raw_dir / f"{spec.prefix}-{city:%Y%m%d%H%M%S}.gpkg"
        tmp = dest.with_name(dest.stem + ".tmp.gpkg")
        try:
            sha = download_gpkg(client, url, tmp, sleep, spec.max_bytes, spec.min_features, spec.source)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        conn.execute(f"INSERT INTO {spec.table} (ckan_last_modified, path, sha256, downloaded_at) VALUES (?,?,?,?)",
                     (city.isoformat(), str(dest), sha, iso(now)))
        keep = {r["path"] for r in conn.execute(
            f"SELECT path FROM {spec.table} ORDER BY ckan_last_modified DESC, id DESC LIMIT ?", (spec.keep,))}
        for f in raw_dir.glob(f"{spec.prefix}-*.gpkg"):
            if str(f) not in keep:
                f.unlink(missing_ok=True)
                f.with_name(f.name + ".npz").unlink(missing_ok=True)
        _finish(conn, fetch_id, now, True)
        return LotsResult("downloaded")
    except SourceUnavailable as e:
        if current_path(conn, spec) is None:
            write_event(conn, now, Event("source_unavailable", spec.source, note=str(e)))
        _finish(conn, fetch_id, now, False, str(e))
        return LotsResult("failed", str(e))


def refresh_lots(conn, client: httpx.Client, now: datetime, raw_dir: Path,
                 sleep: Callable[[float], None] = time.sleep) -> LotsResult:
    return refresh_gpkg(conn, client, now, raw_dir, _lots(), sleep)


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
