"""The City's address points (CKAN "address-points-municipal-toronto-one-address-repository", EPSG:4326 GeoPackage,
about 208 MB, 525k points), refreshed monthly like the lot file. They place permits: by the permit's GEO_ID, which is
the point's ADDRESS_POINT_ID (78% of a 300-permit sample on 2026-12-03), else by street address.

The GeoPackage is read once and cached as `<file>.npz` beside it, so nightly runs read only the arrays.
"""
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx
import numpy as np
import pyogrio.raw
import shapely

from tilewatch import config
from tilewatch.compare import _to_mercator
from tilewatch.sources.lots import GpkgSource, LotsResult, current_path, refresh_gpkg
from tilewatch.sources.massing import CKAN_HOST

SOURCE = "address_points"
PACKAGE_URL = f"https://{CKAN_HOST}/api/3/action/package_show?id={config.ADDRESS_PACKAGE}"
MAX_BYTES = 800_000_000
MIN_ADDRESS_POINTS = 400_000
ID_FIELD = "ADDRESS_POINT_ID"
NUMBER_FIELD, NAME_FIELD, TYPE_FIELD, DIR_FIELD = "ADDRESS_NUMBER", "LINEAR_NAME", "LINEAR_NAME_TYPE", "LINEAR_NAME_DIR"
_FIRST_NUMBER = re.compile(r"^0*(\d+)")


@dataclass
class AddressPoints:
    ids: np.ndarray   # int64, ADDRESS_POINT_ID
    keys: np.ndarray  # object, address_key of the point
    xy: np.ndarray    # shapely points, EPSG:3857


def _spec() -> GpkgSource:
    return GpkgSource(SOURCE, "address_files", "address", PACKAGE_URL, config.ADDRESS_RESOURCE_NAME, MAX_BYTES,
                      MIN_ADDRESS_POINTS, config.ADDRESS_REFRESH_DAYS, config.ADDRESS_KEEP)


def refresh_address_points(conn, client: httpx.Client, now: datetime, raw_dir: Path,
                           sleep: Callable[[float], None] = time.sleep) -> LotsResult:
    return refresh_gpkg(conn, client, now, raw_dir, _spec(), sleep)


def current_address_path(conn) -> Path | None:
    return current_path(conn, _spec())


def _part(v) -> str:
    t = " ".join(str(v).split()).upper() if v is not None else ""
    return "" if t == "NONE" else t


def address_key(number, name, kind, direction) -> str:
    """'10 FRONT ST W': upper case, single spaces, leading zeros off, a number range reduced to its first number."""
    m = _FIRST_NUMBER.match(_part(number))
    parts = [m.group(1) if m else _part(number), _part(name), _part(kind), _part(direction)]
    return " ".join(p for p in parts if p)


def read_address_points(path: Path) -> AddressPoints:
    cache = path.with_name(path.name + ".npz")
    if cache.exists():
        with np.load(cache, allow_pickle=False) as z:
            return AddressPoints(z["ids"], z["keys"].astype(object), shapely.points(z["x"], z["y"]))
    cols = [ID_FIELD, NUMBER_FIELD, NAME_FIELD, TYPE_FIELD, DIR_FIELD]
    meta, _, wkb, fields = pyogrio.raw.read(str(path), columns=cols)
    f = dict(zip(meta["fields"], fields, strict=True))
    geoms = shapely.from_wkb(wkb)
    keep = ~shapely.is_missing(geoms) & ~shapely.is_empty(geoms)
    pts = shapely.get_point(shapely.force_2d(geoms[keep]), 0)
    pts = np.where(shapely.is_missing(pts), shapely.centroid(geoms[keep]), pts)
    xy = shapely.transform(pts, _to_mercator)
    ids = np.asarray(f[ID_FIELD])[keep].astype(np.int64)
    keys = np.array([address_key(*z) for z in zip(*(np.asarray(f[c])[keep] for c in cols[1:]), strict=True)],
                    dtype=object)
    x, y = shapely.get_x(xy), shapely.get_y(xy)
    tmp = cache.with_name(cache.stem + ".tmp.npz")
    np.savez(tmp, ids=ids, keys=keys.astype(str), x=x, y=y)
    tmp.replace(cache)
    return AddressPoints(ids, keys, xy)
