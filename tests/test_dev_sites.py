import math
import time

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import box

from tilewatch.developments.sites import inscribed_rect, match_lots, merge
from tilewatch.sources.lots import Lots

X0, Y0 = -8838000.0, 5412000.0  # near Toronto City Hall, EPSG:3857
K = 1 / math.cos(math.radians(43.65))  # Web Mercator units per ground metre here


def lots(*geoms):
    return Lots(np.arange(1, len(geoms) + 1), np.array(geoms, dtype=object))


def pt(dx, dy):
    return shapely.Point(X0 + dx, Y0 + dy)


def test_smallest_containing_lot_wins():
    lt = lots(box(X0, Y0, X0 + 100, Y0 + 100), box(X0 + 10, Y0 + 10, X0 + 30, Y0 + 30))
    assert match_lots(np.array([pt(20, 20), pt(80, 80)]), lt).tolist() == [1, 0]


def test_point_within_10_m_joins_nearest_else_not_placed():
    lt = lots(box(X0, Y0, X0 + 50, Y0 + 50))
    near, far = pt(50 + 6 * K, 25), pt(50 + 15 * K, 25)
    assert match_lots(np.array([near, far]), lt).tolist() == [0, -1]


def test_merge_shared_lots_and_multi_lot_apps():
    assert merge({("a", 10): {1, 2}, ("a", 20): {2}, ("a", 30): {3}}) == [
        ({("a", 10), ("a", 20)}, {1, 2}), ({("a", 30)}, {3})]


def test_merge_applications_and_permits_together():
    got = merge({("a", 10): {1}, ("p", "24 1 BLD"): {1, 2}, ("p", "24 2 BLD"): {5}})
    assert got == [({("a", 10), ("p", "24 1 BLD")}, {1, 2}), ({("p", "24 2 BLD")}, {5})]


def _ok_within(rect, shape):
    return rect.within(shape.buffer(0.01))


def test_inscribed_rect_l_shape():
    shape = shapely.union_all([box(X0, Y0, X0 + 400, Y0 + 100), box(X0, Y0, X0 + 100, Y0 + 300)])
    r = inscribed_rect(shape)
    assert r.area >= 0.95 * 400 * 100 and _ok_within(r, shape)


def test_inscribed_rect_rotated():
    shape = affinity.rotate(box(X0, Y0, X0 + 500, Y0 + 200), 30, origin=(X0, Y0))
    r = inscribed_rect(shape)
    assert r.area >= 0.95 * 500 * 200 and _ok_within(r, shape)


def test_inscribed_rect_thin_falls_back():
    shape = box(X0, Y0, X0 + 60, Y0 + 1.5 * K)
    assert inscribed_rect(shape).equals(shapely.minimum_rotated_rectangle(shape))


def test_inscribed_rect_large_lot_is_bounded():
    side = 2000 * K
    shape = box(X0, Y0, X0 + side, Y0 + side)
    t = time.time()
    r = inscribed_rect(shape)
    assert time.time() - t < 2 and r.area >= 0.95 * side * side
