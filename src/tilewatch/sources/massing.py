"""The City's 3D Massing releases on CKAN: the catalogue entry of each shapefile zip, and its download.

A release is recognised by its catalogue entry (last_modified and size), never by the download's own HTTP headers:
the City re-uploaded every zip on 2026-04-13 and kept the catalogue dates.
"""
import hashlib
import os
import re
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pyogrio

from tilewatch import config
from tilewatch.sources import SourceUnavailable

CKAN_HOST = "ckan0.cf.opendata.inter.prod-toronto.ca"
CKAN_PACKAGE_URL = f"https://{CKAN_HOST}/api/3/action/package_show?id=3d-massing"
_NAME = re.compile(r"^3DMassingShapefile_(\d{4})_WGS84\.zip$")
DOWNLOAD_TIMEOUT = httpx.Timeout(config.TIMEOUT_S, read=60.0)
# A release zip is ~80–100 MB; a download past this (or past the catalogue size) is cut off, not stored.
MAX_DOWNLOAD_BYTES = 500_000_000


@dataclass(frozen=True)
class ReleaseResource:
    year: str
    resource_id: str
    url: str
    last_modified: datetime
    size: int | None

    @property
    def version(self) -> str:
        return f"{self.last_modified:%Y-%m-%dT%H:%M:%SZ}|{self.size}"


def shp_names(year: str) -> tuple[str, ...]:
    """The shapefile's name inside a release zip: 2021 on use the first, 2016–2020 the second."""
    return f"3DMassingShapefile_{year}_WGS84.shp", f"3DMassing_{year}_WGS84.shp"


def find_shp(year: str, names) -> str | None:
    """The release's shapefile among a zip's member names, if its .shp, .shx and .dbf are all there."""
    names = set(names)
    for shp in shp_names(year):
        if {shp, shp[:-4] + ".shx", shp[:-4] + ".dbf"} <= names:
            return shp
    return None


def _retry(fn: Callable[[], httpx.Response], sleep: Callable[[float], None]) -> httpx.Response:
    error = "no answer"
    for attempt in range(config.HEAD_ATTEMPTS):
        if attempt:
            sleep(config.HEAD_BACKOFF_S[attempt - 1])
        try:
            r = fn()
        except httpx.HTTPError as e:
            error = type(e).__name__
            continue
        if r.status_code == 200:
            return r
        error = f"HTTP {r.status_code}"
        if r.status_code < 500 and r.status_code != 429:
            break
    raise SourceUnavailable(error)


def _when(value: str) -> datetime:
    d = datetime.fromisoformat(value)  # CKAN writes no zone: it is UTC
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


def fetch_releases(client: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> list[ReleaseResource]:
    """Every shapefile release the catalogue lists, oldest first. Anything doubtful makes the whole answer unusable."""
    r = _retry(lambda: client.get(CKAN_PACKAGE_URL, follow_redirects=False,
                                  headers={"User-Agent": config.USER_AGENT}, timeout=config.TIMEOUT_S), sleep)
    try:
        data = r.json()
    except ValueError as e:
        raise SourceUnavailable("massing releases: not JSON") from e
    if not isinstance(data, dict) or data.get("success") is not True:
        raise SourceUnavailable("massing releases: CKAN answered without success")
    out: dict[str, ReleaseResource] = {}
    try:
        for res in data["result"]["resources"]:
            m = _NAME.match(res.get("name") or "")
            if not m:
                continue
            year = m.group(1)
            if year in out:
                raise SourceUnavailable(f"massing releases: {year} listed twice")
            parts = urlsplit(res["url"])
            if parts.scheme != "https" or parts.netloc != CKAN_HOST:
                raise SourceUnavailable(f"massing releases: {year} is not served over https from {CKAN_HOST}")
            size = res.get("size")
            if size is not None and not 0 < int(size) <= MAX_DOWNLOAD_BYTES:
                raise SourceUnavailable(f"massing releases: {year} has an implausible size ({size})")
            out[year] = ReleaseResource(year, res["id"], res["url"], _when(res["last_modified"]),
                                        int(size) if size is not None else None)
    except (KeyError, TypeError, ValueError) as e:
        raise SourceUnavailable(f"massing releases: unexpected answer ({type(e).__name__})") from e
    if not out:
        raise SourceUnavailable("massing releases: no shapefile releases listed")
    return [out[y] for y in sorted(out)]


def download_release(client: httpx.Client, r: ReleaseResource, dest: Path,
                     sleep: Callable[[float], None] = time.sleep, deadline: float | None = None,
                     clock: Callable[[], float] = time.monotonic) -> tuple[str, int]:
    """Download a release zip to dest, checked before it replaces any earlier copy. Returns (sha256, polygons).

    deadline is a clock() value: past it the download is abandoned, so a slow server cannot hold up the nightly build.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.stem}.tmp.zip")  # GDAL opens /vsizip/ only on a .zip name
    try:
        sha, n = _download_to(client, r, tmp, sleep, deadline, clock)
        os.replace(tmp, dest)
        return sha, n
    finally:
        tmp.unlink(missing_ok=True)


def _download_to(client, r: ReleaseResource, tmp: Path, sleep, deadline, clock) -> tuple[str, int]:
    def in_time():
        if deadline is not None and clock() > deadline:
            raise SourceUnavailable(f"{r.year} release download: took too long")

    error = "no answer"
    for attempt in range(config.HEAD_ATTEMPTS):
        if attempt:
            sleep(config.HEAD_BACKOFF_S[attempt - 1])
        in_time()
        digest, size = hashlib.sha256(), 0
        try:
            with client.stream("GET", r.url, follow_redirects=False, timeout=DOWNLOAD_TIMEOUT,
                               headers={"User-Agent": config.USER_AGENT}) as resp:
                if resp.status_code != 200:
                    error = f"HTTP {resp.status_code}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        break
                    continue
                limit = MAX_DOWNLOAD_BYTES if r.size is None else min(r.size, MAX_DOWNLOAD_BYTES)
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_bytes():
                        in_time()
                        size += len(chunk)
                        if size > limit:
                            raise SourceUnavailable(f"{r.year} release download: more than {limit} bytes")
                        f.write(chunk)
                        digest.update(chunk)
        except httpx.HTTPError as e:
            error = type(e).__name__
            continue
        return digest.hexdigest(), _check(r, tmp, size)
    raise SourceUnavailable(f"{r.year} release download: {error}")


def _check(r: ReleaseResource, tmp: Path, size: int) -> int:
    if r.size is not None and size != r.size:
        raise SourceUnavailable(f"{r.year} release download: {size} bytes, the catalogue says {r.size}")
    if not zipfile.is_zipfile(tmp):
        raise SourceUnavailable(f"{r.year} release download: not a zip")
    with zipfile.ZipFile(tmp) as z:
        shp = find_shp(r.year, z.namelist())
    if shp is None:
        raise SourceUnavailable(f"{r.year} release download: {shp_names(r.year)[0]} missing from the zip")
    try:
        n = int(pyogrio.read_info(f"/vsizip/{tmp}/{shp}")["features"])
    except Exception as e:  # GDAL raises its own error types for a damaged file
        # The GDAL message names the local path; it stays on the cause, out of the public event note.
        raise SourceUnavailable(f"{r.year} release download: unreadable shapefile") from e
    if n <= 0:
        raise SourceUnavailable(f"{r.year} release download: no polygons")
    return n
