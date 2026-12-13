"""The footprint comparison of two massing releases (design: Methods, Footprint comparison).

Re-implemented from the post's method: in the shapefiles' native Web Mercator, every polygon of one release finds its
best match (highest intersection over union) among the other release's polygons, independently in each direction, so
splits and merges come out as "reshaped". Everything here is vectorised; nothing loops per polygon in Python.

Two layouts exist. To 2025 a release has one footprint per building. From 2026 it has 3D faces (PolygonZ), many per
building, grouped by `buildingid`: those faces are merged into one footprint per building as they are read, so a pair
always compares buildings with buildings.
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
# 4: the 2026 layout's faces are merged into one footprint per building before comparing.
# A bump makes the nightly run recompute every pair.
METHOD_VERSION = 4
CHUNK = 200_000
# IoU is rounded before it is classified, so a ratio that is exactly 0.95 or 0.30 on paper is not lost to float noise.
IOU_DECIMALS = 9
R_EARTH = 6378137.0
COUNT_KEYS = ("polygons_old", "polygons_new", "same", "reshaped", "added", "removed", "height_changed", "max_zeroed",
              "src_relabel", "surf_zeroed", "msl_zeroed")
_NUMERIC = {"avg_height": "AVG_HEIGHT", "max_height": "MAX_HEIGHT", "surf_elev": "SURF_ELEV",
            "height_msl": "HEIGHT_MSL"}
# The 2026 layout: faces grouped by building, each with its ground elevation and its height above it.
PARTS_ID, PARTS_BASE, PARTS_HEIGHT = "buildingid", "baseelev", "bldgheight"
# A face whose 2D outline is smaller than this (square EPSG:3857 units) is a wall seen from above, not footprint.
FACE_MIN_AREA = 0.05
# Faces of one building are unioned on this grid: detailed models' faces don't always meet exactly.
GRID = 0.01
PARTS_BATCH = 250_000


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
class MassingShapes:
    """What the map's 3D layer draws: one shape per roof face (2026 layout) or per building (earlier releases)."""
    year: str
    faces: bool  # True: one shape per roof face; False: one per building
    geoms: np.ndarray  # 2D polygons, EPSG:3857
    height: np.ndarray  # top of this shape above the building's ground, m; NaN unknown; never negative
    avg_height: np.ndarray  # the building's, as load_release gives it
    max_height: np.ndarray
    height_src: np.ndarray  # object array of str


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


def _open(year: str, zip_path: Path) -> tuple[str, set[str], int, str]:
    """Locate a release's shapefile in its zip and check its frame: (GDAL path, field names, features, CRS)."""
    with zipfile.ZipFile(zip_path) as z:
        shp = find_shp(year, z.namelist())
    if shp is None:
        raise ValueError(f"{year} release: {shp_names(year)[0]} missing from {zip_path.name}")
    path = f"/vsizip/{zip_path}/{shp}"
    info = pyogrio.read_info(path)
    crs = info["crs"]
    if crs not in ("EPSG:3857", "EPSG:4326"):
        raise ValueError(f"{year} release: geometry in {crs}, expected EPSG:3857 or EPSG:4326")
    return path, set(info["fields"]), int(info["features"]), crs


def load_release(year: str, zip_path: Path) -> Release:
    """Read one release's shapefile straight from its zip, in Web Mercator.

    Most releases are stored in EPSG:3857 already; 2016 is in lon/lat (EPSG:4326) and is projected with the same
    spherical formula as the tile outlines. Any other frame is refused rather than compared wrongly.
    """
    path, present, n, crs = _open(year, zip_path)
    if PARTS_ID in present:
        return _load_parts(year, path, present, n, crs)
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


def _union(geoms: np.ndarray) -> shapely.Geometry:
    try:
        return shapely.union_all(geoms, grid_size=GRID)
    except shapely.errors.GEOSException:  # clean each face first
        return shapely.union_all(shapely.make_valid(shapely.set_precision(geoms, GRID)), grid_size=GRID)


def _read_parts(year: str, path: str, present: set[str], n: int, crs: str):
    """Read the 2026 layout: its roof faces, and the heights of the buildings they belong to.

    Returns `faces` (2D polygons in EPSG:3857), `inv` (each face's index into the buildings), `top` (each face's
    `baseelev + bldgheight`, NaN when unmeasured) and, per building, `ground`, `roof` and `highest`. Ground is the
    lowest `baseelev`, `roof` is the faces' tops averaged over their footprint area and `highest` the highest top.
    Read in batches, so a release of millions of faces never sits in memory as 3D geometry.
    """
    missing = {PARTS_BASE, PARTS_HEIGHT} - present
    if missing:
        raise ValueError(f"{year} release: building parts without {', '.join(sorted(missing))}")
    ids, tops, bases, areas, faces, face_ids = [], [], [], [], [], []
    for skip in range(0, max(n, 1), PARTS_BATCH):
        meta, _fids, wkb, fields = pyogrio.raw.read(path, columns=[PARTS_ID, PARTS_BASE, PARTS_HEIGHT],
                                                    force_2d=True, skip_features=skip, max_features=PARTS_BATCH)
        data = dict(zip(meta["fields"], fields, strict=True))
        bid = np.asarray(data[PARTS_ID]).astype(np.int64)
        base = np.asarray(data[PARTS_BASE], dtype=float)  # a missing value stays NaN, never a real zero
        top = base + np.asarray(data[PARTS_HEIGHT], dtype=float)
        geoms = shapely.from_wkb(wkb, on_invalid="ignore")
        if crs == "EPSG:4326":
            geoms = shapely.transform(geoms, _to_mercator)
        ok = ~shapely.is_missing(geoms)
        bad = ok & ~shapely.is_valid(geoms)
        if bad.any():
            geoms[bad] = shapely.buffer(geoms[bad], 0)
        area = np.where(ok, shapely.area(geoms), 0.0)
        face = area > FACE_MIN_AREA
        ids.append(bid)
        tops.append(top)
        bases.append(base)
        areas.append(np.where(face, area, 0.0))
        faces.append(geoms[face])
        face_ids.append(bid[face])
    bid, top, base, area = (np.concatenate(a) for a in (ids, tops, bases, areas))
    faces, face_ids = np.concatenate(faces), np.concatenate(face_ids)

    buildings, inv = np.unique(face_ids, return_inverse=True)  # only buildings with footprint
    k = len(buildings)
    if k == 0:
        nan = np.full(0, np.nan)
        return np.empty(0, dtype=object), inv, nan, nan, nan, nan
    # Heights use only the measurements a face has; a building with none keeps NaN, like the footprint layout.
    face_area = area[area > 0]
    face_top = top[area > 0]
    known = np.isfinite(face_top)
    weight = np.bincount(inv[known], weights=face_area[known], minlength=k)
    roof = np.bincount(inv[known], weights=face_top[known] * face_area[known], minlength=k)
    roof = np.divide(roof, weight, out=np.full(k, np.nan), where=weight > 0)
    # Ground and highest point count every part of the building, walls included.
    where = np.searchsorted(buildings, bid)
    on = (where < k) & (buildings[np.minimum(where, k - 1)] == bid)
    ground = np.full(k, np.inf)
    has_base = on & np.isfinite(base)
    np.minimum.at(ground, where[has_base], base[has_base])
    ground[np.isinf(ground)] = np.nan
    highest = np.full(k, -np.inf)
    has_top = on & np.isfinite(top)
    np.maximum.at(highest, where[has_top], top[has_top])
    highest[np.isinf(highest)] = np.nan
    return faces, inv, face_top, ground, roof, highest


def _load_parts(year: str, path: str, present: set[str], n: int, crs: str) -> Release:
    """The 2026 layout: one footprint per `buildingid`, the union of its faces' 2D outlines.

    Heights: `surf_elev` is the ground, `height_msl` the roof, `avg_height` the roof above ground and `max_height` the
    highest face above ground. The layout has no `HEIGHT_SRC`.
    """
    faces, inv, _top, ground, roof, highest = _read_parts(year, path, present, n, crs)
    k = len(ground)
    if k == 0:
        nan = np.full(0, np.nan)
        return _clean(year, faces, {"avg_height": nan, "max_height": nan, "surf_elev": nan, "height_msl": nan,
                                    "height_src": np.full(0, "", dtype=object)})
    footprints = np.empty(k, dtype=object)
    order = np.argsort(inv, kind="stable")
    starts = np.flatnonzero(np.r_[True, np.diff(inv[order]) != 0])
    ends = np.r_[starts[1:], len(order)]
    for b, (s, e) in enumerate(zip(starts, ends, strict=True)):
        group = faces[order[s:e]]
        footprints[b] = group[0] if e - s == 1 else _union(group)
    attrs = {"avg_height": roof - ground, "max_height": highest - ground, "surf_elev": ground, "height_msl": roof,
             "height_src": np.full(k, "", dtype=object)}
    return _clean(year, footprints, attrs)


def load_shapes(year: str, zip_path: Path) -> MassingShapes:
    """A release as the shapes the map's 3D layer draws, in Web Mercator.

    The 2026 layout gives one shape per roof face, each as high as its own top above the building's ground (walls are
    not shapes); an unmeasured face stays NaN and a top below ground is 0. Earlier releases give one shape per
    building, as `load_release` reads it, as high as its average height.
    """
    path, present, n, crs = _open(year, zip_path)
    if PARTS_ID not in present:
        r = load_release(year, zip_path)
        return MassingShapes(year, False, r.geoms, r.avg_height, r.avg_height, r.max_height, r.height_src)
    faces, inv, top, ground, roof, highest = _read_parts(year, path, present, n, crs)
    keep = ~shapely.is_empty(faces)  # an empty face has nothing to draw, as _clean drops an empty footprint
    with np.errstate(invalid="ignore"):
        height = np.maximum(top - ground[inv], 0)  # NaN stays NaN
    avg, high = (roof - ground)[inv], (highest - ground)[inv]
    return MassingShapes(year, True, faces[keep], height[keep], avg[keep], high[keep],
                         np.full(int(keep.sum()), "", dtype=object))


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
