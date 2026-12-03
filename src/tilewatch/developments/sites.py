"""Sites from application and permit points and property lots: lot matching, merging, and the block rectangle.

Everything is in Web Mercator (EPSG:3857); distances given in ground metres are scaled by 1/cos(latitude).
"""
import math

import numpy as np
import shapely
from shapely import affinity

from tilewatch.compare import R_EARTH
from tilewatch.sources.lots import Lots

NEAR_M = 10.0
CELL_M = 1.0
MAX_CELLS = 250_000
MIN_SIDE_M = 2.0


def _scale(y: np.ndarray | float) -> np.ndarray | float:
    """Web Mercator units per ground metre at a Mercator y."""
    lat = 2 * np.arctan(np.exp(np.asarray(y) / R_EARTH)) - math.pi / 2
    return 1 / np.cos(lat)


def match_lots(points: np.ndarray, lots: Lots, near_m: float = NEAR_M) -> np.ndarray:
    """A lot index per point: the smallest lot containing it, else the nearest within near_m ground metres, else -1."""
    out = np.full(len(points), -1, dtype=np.int64)
    if not len(points) or not len(lots.geoms):
        return out
    tree = shapely.STRtree(lots.geoms)
    p_idx, l_idx = tree.query(points, predicate="intersects")
    if len(p_idx):
        area = shapely.area(lots.geoms[l_idx])
        order = np.lexsort((area, p_idx))  # by point, smallest lot first
        first = np.unique(p_idx[order], return_index=True)[1]
        out[p_idx[order][first]] = l_idx[order][first]
    rest = np.flatnonzero(out < 0)
    if len(rest):
        scale = _scale(shapely.get_y(points[rest]))
        (q, l2), dist = tree.query_nearest(points[rest], max_distance=near_m * float(np.max(scale)),
                                           return_distance=True, all_matches=False)
        ok = dist <= near_m * scale[q]
        out[rest[q[ok]]] = l2[ok]
    return out


Owner = tuple[str, int | str]  # ("a", rsn) for an application, ("p", number) for a permit


def merge(owner_lots: dict[Owner, set[int]]) -> list[tuple[set[Owner], set[int]]]:
    """Connected components of owners (applications and permits) that share lots: (owners, lot indexes), by smallest
    owner."""
    parent: dict[tuple, tuple] = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for owner, lot_set in owner_lots.items():
        find(("o", owner))
        for lot in lot_set:
            parent[find(("l", lot))] = find(("o", owner))
    groups: dict[tuple, tuple[set[Owner], set[int]]] = {}
    for node in list(parent):
        owners, lot_set = groups.setdefault(find(node), (set(), set()))
        (owners if node[0] == "o" else lot_set).add(node[1])
    return sorted((g for g in groups.values() if g[0]), key=lambda g: min(g[0]))


def _largest_rect(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """Largest all-True rectangle in a 2D mask (the histogram method): (row0, row1, col0, col1), end-exclusive."""
    rows, cols = mask.shape
    heights = np.zeros(cols, dtype=np.int64)
    best, found = 0, None
    for r in range(rows):
        heights = np.where(mask[r], heights + 1, 0)
        stack: list[int] = []
        for c in range(cols + 1):
            h = heights[c] if c < cols else 0
            while stack and heights[stack[-1]] >= h:
                top = stack.pop()
                left = stack[-1] + 1 if stack else 0
                area = heights[top] * (c - left)
                if area > best:
                    best, found = area, (r - heights[top] + 1, r + 1, left, c)
            if c < cols:
                stack.append(c)
    return found


def inscribed_rect(shape: shapely.Geometry) -> shapely.Geometry:
    """The largest rectangle inside the shape, aligned to the long side of its minimum rotated rectangle.

    The grid is CELL_M ground metres, coarser when needed to stay within MAX_CELLS; a cell counts when all four of
    its corners are inside. A result under MIN_SIDE_M on a side falls back to the minimum rotated rectangle.
    """
    with np.errstate(invalid="ignore", divide="ignore"):  # GEOS warns on axis-aligned input; the result is right
        mrr = shapely.minimum_rotated_rectangle(shape)
    ring = np.asarray(mrr.exterior.coords)[:4]
    sides = [ring[1] - ring[0], ring[2] - ring[1]]
    long_side = max(sides, key=lambda v: math.hypot(*v))
    angle = math.degrees(math.atan2(long_side[1], long_side[0]))
    origin = shapely.centroid(mrr)
    flat = affinity.rotate(shape, -angle, origin=origin)
    x0, y0, x1, y1 = flat.bounds
    k = float(_scale(origin.y))
    cell = max(CELL_M * k, math.sqrt((x1 - x0) * (y1 - y0) / MAX_CELLS))
    nx, ny = max(int((x1 - x0) / cell), 0), max(int((y1 - y0) / cell), 0)
    if nx == 0 or ny == 0:
        return mrr
    xs = x0 + np.arange(nx + 1) * cell
    ys = y0 + np.arange(ny + 1) * cell
    gx, gy = np.meshgrid(xs, ys)
    shapely.prepare(flat)
    corner = shapely.contains_xy(flat, gx, gy) | shapely.intersects_xy(flat.boundary, gx, gy)
    mask = corner[:-1, :-1] & corner[1:, :-1] & corner[:-1, 1:] & corner[1:, 1:]
    found = _largest_rect(mask)
    if found is None:
        return mrr
    r0, r1, c0, c1 = found
    if min(r1 - r0, c1 - c0) * cell < MIN_SIDE_M * k:
        return mrr
    rect = shapely.box(xs[c0], ys[r0], xs[c1], ys[r1])
    return affinity.rotate(rect, angle, origin=origin)
