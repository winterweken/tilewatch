"""The footprint comparison of two massing releases (design: Methods, Footprint comparison).

Re-implemented from the post's method: in the shapefiles' native Web Mercator, every polygon of one release finds its
best match (highest intersection over union) among the other release's polygons, independently in each direction, so
splits and merges come out as "reshaped". Everything here is vectorised; nothing loops per polygon in Python.
"""
import math
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyogrio
import pyogrio.raw
import shapely

from tilewatch.sources.massing import find_shp, shp_names

SAME_IOU = 0.95
RESHAPED_IOU = 0.30
HEIGHT_DELTA_M = 0.5
OUTSIDE = "_outside"
# 2: v1 pairs were computed with swapped height fields. 3: pairs also store their changed footprints (pair_changes).
# A bump makes the nightly run recompute every pair.
METHOD_VERSION = 3
CHUNK = 200_000
# IoU is rounded before it is classified, so a ratio that is exactly 0.95 or 0.30 on paper is not lost to float noise.
IOU_DECIMALS = 9
R_EARTH = 6378137.0
COUNT_KEYS = ("polygons_old", "polygons_new", "same", "reshaped", "added", "removed", "height_changed", "max_zeroed",
              "src_relabel", "surf_zeroed", "msl_zeroed")
_NUMERIC = {"avg_height": "AVG_HEIGHT", "max_height": "MAX_HEIGHT", "surf_elev": "SURF_ELEV",
            "height_msl": "HEIGHT_MSL"}


@dataclass
class Release:
    year: str
    geoms: np.ndarray
    avg_height: np.ndarray
    max_height: np.ndarray
    surf_elev: np.ndarray
    height_msl: np.ndarray
    height_src: np.ndarray


@dataclass
class PairResult:
    new_class: np.ndarray  # "same" | "reshaped" | "added", one per new polygon
    new_best: np.ndarray  # index of the best-matching old polygon, -1 when none intersects
    old_removed: np.ndarray  # True where an old polygon has no new polygon at IoU >= 0.30


def _clean(year: str, geoms: np.ndarray, attrs: dict[str, np.ndarray]) -> Release:
    """Drop nulls, flatten Z, buffer(0) the invalid, drop the empty; attributes are filtered the same way."""
    keep = ~shapely.is_missing(geoms)
    geoms = shapely.force_2d(geoms[keep])
    attrs = {k: v[keep] for k, v in attrs.items()}
    bad = ~shapely.is_valid(geoms)
    if bad.any():
        geoms[bad] = shapely.buffer(geoms[bad], 0)
    keep = ~shapely.is_empty(geoms)
    attrs = {k: v[keep] for k, v in attrs.items()}
    return Release(year, geoms[keep], **attrs)


def from_polygons(year: str, geoms, avg_height=None, max_height=None, surf_elev=None, height_msl=None,
                  height_src=None) -> Release:
    """A release from in-memory polygons (tests and tools). Missing attributes are NaN or an empty label."""
    g = np.array(list(geoms) + [None], dtype=object)[:-1]  # object array even when the list is empty
    n = len(g)

    def num(v):
        return np.full(n, np.nan) if v is None else np.asarray(v, dtype=float)

    src = np.full(n, "", dtype=object) if height_src is None else np.array([str(s or "").strip() for s in height_src],
                                                                           dtype=object)
    return _clean(year, g, {"avg_height": num(avg_height), "max_height": num(max_height), "surf_elev": num(surf_elev),
                            "height_msl": num(height_msl), "height_src": src})


def load_release(year: str, zip_path: Path) -> Release:
    """Read one release's shapefile straight from its zip, in Web Mercator.

    Most releases are stored in EPSG:3857 already; 2016 is in lon/lat (EPSG:4326) and is projected with the same
    spherical formula as the tile outlines. Any other frame is refused rather than compared wrongly.
    """
    with zipfile.ZipFile(zip_path) as z:
        shp = find_shp(year, z.namelist())
    if shp is None:
        raise ValueError(f"{year} release: {shp_names(year)[0]} missing from {zip_path.name}")
    path = f"/vsizip/{zip_path}/{shp}"
    info = pyogrio.read_info(path)
    crs = info["crs"]
    if crs not in ("EPSG:3857", "EPSG:4326"):
        raise ValueError(f"{year} release: geometry in {crs}, expected EPSG:3857 or EPSG:4326")
    present = set(info["fields"])
    wanted = [f for f in (*_NUMERIC.values(), "HEIGHT_SRC") if f in present]
    meta, _fids, wkb, fields = pyogrio.raw.read(path, columns=wanted)
    data = dict(zip(meta["fields"], fields, strict=True))  # file order, not the order of `columns=`
    geoms = shapely.from_wkb(wkb, on_invalid="ignore")
    if crs == "EPSG:4326":
        geoms = shapely.transform(geoms, _to_mercator)
    n = len(geoms)
    attrs = {k: np.asarray(data[f], dtype=float) if f in data else np.full(n, np.nan) for k, f in _NUMERIC.items()}
    src = data.get("HEIGHT_SRC")
    attrs["height_src"] = (np.full(n, "", dtype=object) if src is None
                           else np.array([str(s or "").strip() for s in src], dtype=object))
    return _clean(year, geoms, attrs)


def compare(old: Release, new: Release, chunk: int = CHUNK) -> PairResult:
    n_new, n_old = len(new.geoms), len(old.geoms)
    i_new, j_old = shapely.STRtree(old.geoms).query(new.geoms, predicate="intersects")
    a_new, a_old = shapely.area(new.geoms), shapely.area(old.geoms)
    iou = np.empty(len(i_new))
    for s in range(0, len(i_new), chunk):
        i, j = i_new[s:s + chunk], j_old[s:s + chunk]
        inter = shapely.area(shapely.intersection(new.geoms[i], old.geoms[j]))
        iou[s:s + chunk] = inter / (a_new[i] + a_old[j] - inter)
    iou = np.round(iou, IOU_DECIMALS)

    best_iou_new = np.zeros(n_new)
    np.maximum.at(best_iou_new, i_new, iou)
    new_best = np.full(n_new, -1, dtype=np.int64)
    if len(i_new):
        order = np.lexsort((-iou, i_new))  # by new polygon, best IoU first (ties: lowest old index)
        first = np.unique(i_new[order], return_index=True)[1]
        new_best[i_new[order][first]] = j_old[order][first]
    new_class = np.where(best_iou_new >= SAME_IOU, "same",
                         np.where(best_iou_new >= RESHAPED_IOU, "reshaped", "added")).astype(object)

    best_iou_old = np.zeros(n_old)
    np.maximum.at(best_iou_old, j_old, iou)
    return PairResult(new_class, new_best, best_iou_old < RESHAPED_IOU)


def changed_geoms(old: Release, new: Release, r: PairResult) -> list[tuple[str, bytes]]:
    """The pair's changed footprints as (class, WKB in EPSG:3857): added and reshaped from the newer release, in its
    order, then removed from the older one."""
    out = [(str(c), bytes(w)) for c, w in zip(r.new_class, shapely.to_wkb(new.geoms), strict=True) if c != "same"]
    out += [("removed", bytes(w)) for w in shapely.to_wkb(old.geoms[r.old_removed])]
    return out


def _to_mercator(coords: np.ndarray) -> np.ndarray:
    lon, lat = np.radians(coords[:, 0]), np.radians(coords[:, 1])
    return np.column_stack([R_EARTH * lon, R_EARTH * np.log(np.tan(math.pi / 4 + lat / 2))])


def to_lonlat(coords: np.ndarray) -> np.ndarray:
    """Inverse of _to_mercator (spherical Web Mercator)."""
    lon = np.degrees(coords[:, 0] / R_EARTH)
    lat = np.degrees(2 * np.arctan(np.exp(coords[:, 1] / R_EARTH)) - math.pi / 2)
    return np.column_stack([lon, lat])


def mercator(outline: dict) -> shapely.Geometry:
    """A GeoJSON geometry in lon/lat (EPSG:4326) as EPSG:3857, the releases' own frame."""
    return shapely.transform(shapely.geometry.shape(outline), _to_mercator)


def tile_of(geoms: np.ndarray, tiles: dict[str, dict]) -> np.ndarray:
    """Each polygon's tile: the one holding its point_on_surface (edge points go to the lowest name), else OUTSIDE."""
    names = sorted(tiles)
    out = np.full(len(geoms), OUTSIDE, dtype=object)
    if not len(geoms) or not names:
        return out
    polys = np.array([mercator(tiles[n]) for n in names], dtype=object)
    p_idx, t_idx = shapely.STRtree(polys).query(shapely.point_on_surface(geoms), predicate="intersects")
    first = np.full(len(geoms), len(names), dtype=np.int64)
    np.minimum.at(first, p_idx, t_idx)
    hit = first < len(names)
    out[hit] = np.array(names, dtype=object)[first[hit]]
    return out


def _zeroed(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    """A value that was there (not NaN, not 0) and is now exactly 0."""
    return ~np.isnan(before) & (before != 0) & (after == 0)


def tile_counts(old: Release, new: Release, r: PairResult, tiles: dict[str, dict]) -> dict[str, dict[str, int]]:
    """Counts per tile (every tile, plus OUTSIDE). Old-side counts go by the old polygon's tile, the rest by the new."""
    t_old, t_new = tile_of(old.geoms, tiles), tile_of(new.geoms, tiles)
    same = r.new_class == "same"
    b = np.where(same, r.new_best, 0)

    def on_same(cond: np.ndarray) -> np.ndarray:
        return same & cond

    flags_new = {"same": same, "reshaped": r.new_class == "reshaped", "added": r.new_class == "added"}
    none = np.zeros(len(new.geoms), dtype=bool)
    attrs = ("height_changed", "max_zeroed", "src_relabel", "surf_zeroed", "msl_zeroed")
    flags_new.update(dict.fromkeys(attrs, none))
    if len(old.geoms):  # attribute findings compare a "same" polygon with its best old partner
        with np.errstate(invalid="ignore"):
            flags_new.update({
                "height_changed": on_same(np.abs(new.avg_height - old.avg_height[b]) > HEIGHT_DELTA_M),
                "max_zeroed": on_same((old.max_height[b] > 0) & (new.max_height == 0)),
                # A field one release does not carry (2016 has none) is missing, not a relabel or a zeroing.
                "src_relabel": on_same((old.height_src[b] != "") & (new.height_src != "")
                                       & (new.height_src != old.height_src[b])),
                "surf_zeroed": on_same(_zeroed(old.surf_elev[b], new.surf_elev)),
                "msl_zeroed": on_same(_zeroed(old.height_msl[b], new.height_msl)),
            })
    counts = {t: dict.fromkeys(COUNT_KEYS, 0) for t in (*sorted(tiles), OUTSIDE)}
    for t, n in zip(*np.unique(t_old, return_counts=True), strict=True):
        counts[t]["polygons_old"] = int(n)
    for t, n in zip(*np.unique(t_old[r.old_removed], return_counts=True), strict=True):
        counts[t]["removed"] = int(n)
    for t, n in zip(*np.unique(t_new, return_counts=True), strict=True):
        counts[t]["polygons_new"] = int(n)
    for key, flag in flags_new.items():
        for t, n in zip(*np.unique(t_new[flag], return_counts=True), strict=True):
            counts[t][key] = int(n)
    return counts
