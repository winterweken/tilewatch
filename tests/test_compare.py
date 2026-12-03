import numpy as np
import pytest
import shapely

from tilewatch.compare import (
    OUTSIDE,
    changed_geoms,
    compare,
    from_polygons,
    mercator,
    tile_counts,
)


def box(x0, y0, x1, y1):
    return shapely.box(x0, y0, x1, y1)


def rel(year, geoms, **attrs):
    return from_polygons(year, geoms, **attrs)


def classes(old, new):
    return list(compare(rel("a", old), rel("b", new)).new_class)


def test_identical_is_same():
    assert classes([box(0, 0, 10, 10)], [box(0, 0, 10, 10)]) == ["same"]


def test_shifted_is_reshaped():
    r = compare(rel("a", [box(0, 0, 10, 10)]), rel("b", [box(2.5, 0, 12.5, 10)]))  # IoU 7.5/12.5 = 0.6
    assert list(r.new_class) == ["reshaped"] and list(r.old_removed) == [False]


def test_new_building_is_added_and_demolished_is_removed():
    r = compare(rel("a", [box(0, 0, 10, 10), box(100, 0, 110, 10)]),
                rel("b", [box(0, 0, 10, 10), box(50, 0, 60, 10)]))
    assert list(r.new_class) == ["same", "added"]
    assert list(r.old_removed) == [False, True]
    assert list(r.new_best) == [0, -1]


def test_thresholds_are_inclusive():
    assert classes([box(0, 0, 1, 1)], [box(0, 0, 1, 0.95)]) == ["same"]  # IoU exactly 0.95
    r = compare(rel("a", [box(0, 0, 1, 1)]), rel("b", [box(0, 0, 1, 0.3)]))  # IoU exactly 0.30
    assert list(r.new_class) == ["reshaped"] and list(r.old_removed) == [False]
    r = compare(rel("a", [box(0, 0, 1, 1)]), rel("b", [box(0, 0, 1, 0.29)]))
    assert list(r.new_class) == ["added"] and list(r.old_removed) == [True]


def test_split_building_counts_halves_as_reshaped_not_same():
    r = compare(rel("a", [box(0, 0, 2, 1)]), rel("b", [box(0, 0, 1, 1), box(1, 0, 2, 1)]))
    assert list(r.new_class) == ["reshaped", "reshaped"]
    assert list(r.old_removed) == [False]


def test_invalid_polygon_is_repaired():
    bowtie = shapely.Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    assert not shapely.is_valid(bowtie)
    r = rel("a", [bowtie])
    assert len(r.geoms) == 1 and shapely.is_valid(r.geoms[0]) and not shapely.is_empty(r.geoms[0])


def test_null_and_empty_are_dropped():
    r = rel("a", [None, shapely.Polygon(), box(0, 0, 1, 1)], avg_height=[1.0, 2.0, 3.0])
    assert len(r.geoms) == 1 and list(r.avg_height) == [3.0]


def test_multipolygon_is_compared():
    mp = shapely.MultiPolygon([box(0, 0, 1, 1), box(5, 5, 6, 6)])
    assert classes([mp], [mp]) == ["same"]


def test_z_is_dropped():
    g = shapely.Polygon([(0, 0, 5), (1, 0, 5), (1, 1, 5), (0, 1, 5)])
    assert not shapely.has_z(rel("a", [g]).geoms[0])


def _tiles():
    return {
        "A": {"type": "Polygon", "coordinates": [[[-79.40, 43.65], [-79.39, 43.65], [-79.39, 43.66],
                                                  [-79.40, 43.66], [-79.40, 43.65]]]},
        "B": {"type": "Polygon", "coordinates": [[[-79.39, 43.65], [-79.38, 43.65], [-79.38, 43.66],
                                                  [-79.39, 43.66], [-79.39, 43.65]]]},
    }


def test_height_findings_only_on_same():
    x0, y0, _, _ = shapely.bounds(mercator(_tiles()["A"]))
    sq = [box(x0 + 10 * k, y0 + 10, x0 + 10 * k + 5, y0 + 15) for k in range(5)]
    moved = box(x0 + 500, y0 + 10, x0 + 505, y0 + 15)
    old = rel("a", sq + [moved], avg_height=[10, 10, 10, 10, 10, 10], max_height=[12, 12, 12, 12, 12, 12],
              height_src=["Lidar-Derived"] * 6, surf_elev=[168.5] * 6, height_msl=[180.0] * 6)
    new = rel("b", sq + [box(x0 + 502.5, y0 + 10, x0 + 507.5, y0 + 15)],
              avg_height=[10.4, 10.6, 10, 10, 10, 50], max_height=[12, 12, 0, 12, 12, 0],
              height_src=["Lidar-Derived", "Lidar-Derived", "Lidar-Derived", "Site Plan", "Lidar-Derived",
                          "Site Plan"],
              surf_elev=[168.5, 168.5, 168.5, 168.5, 0, 0], height_msl=[180.0, 180.0, 180.0, 180.0, 0, 0])
    r = compare(old, new)
    a = tile_counts(old, new, r, _tiles())["A"]
    assert a["same"] == 5 and a["reshaped"] == 1
    assert a["height_changed"] == 1  # 10 → 10.6 only; 10 → 10.4 is within 0.5 m, the reshaped one never counts
    assert a["max_zeroed"] == 1 and a["src_relabel"] == 1 and a["surf_zeroed"] == 1 and a["msl_zeroed"] == 1


def test_point_on_shared_edge_goes_to_one_tile():
    x_edge = shapely.bounds(mercator(_tiles()["B"]))[0]
    y0 = shapely.bounds(mercator(_tiles()["A"]))[1]
    b = box(x_edge - 5, y0 + 10, x_edge + 5, y0 + 20)
    old, new = rel("a", [b]), rel("b", [b])
    c = tile_counts(old, new, compare(old, new), _tiles())
    assert c["A"]["polygons_new"] == 1 and c["B"]["polygons_new"] == 0 and c[OUTSIDE]["polygons_new"] == 0


def test_outside_grid_key_and_every_tile_listed():
    old, new = rel("a", []), rel("b", [box(0, 0, 10, 10)])
    c = tile_counts(old, new, compare(old, new), _tiles())
    assert set(c) == {"A", "B", OUTSIDE}
    assert c[OUTSIDE]["added"] == 1 and c["A"]["added"] == 0
    assert set(c["A"]) == {"polygons_old", "polygons_new", "same", "reshaped", "added", "removed", "height_changed",
                           "max_zeroed", "src_relabel", "surf_zeroed", "msl_zeroed"}


def test_removed_counts_in_the_old_polygons_tile():
    x0, y0, _, _ = shapely.bounds(mercator(_tiles()["A"]))
    old, new = rel("a", [box(x0 + 10, y0 + 10, x0 + 20, y0 + 20)]), rel("b", [])
    c = tile_counts(old, new, compare(old, new), _tiles())
    assert c["A"]["removed"] == 1 and c["A"]["polygons_old"] == 1


def test_mercator_known_point():
    g = mercator({"type": "Point", "coordinates": [-79.3832, 43.6532]})
    assert shapely.get_x(g) == pytest.approx(-8836897.4, abs=0.5)
    assert shapely.get_y(g) == pytest.approx(5411930.0, abs=0.5)


def test_many_pairs_are_chunked_consistently():
    xs = np.arange(1000) * 3.0
    a = list(shapely.box(xs, 0, xs + 2, 2))
    b = list(shapely.box(xs + 0.5, 0, xs + 2.5, 2))  # IoU 1.5/2.5 = 0.6 each
    r = compare(rel("a", a), rel("b", b), chunk=7)
    assert set(r.new_class) == {"reshaped"} and not r.old_removed.any()


def _zip_release(tmp_path, year, name, geoms, crs, fields=None):
    import zipfile

    import pyogrio.raw

    folder = tmp_path / f"src{year}"
    folder.mkdir()
    fields = fields or {}
    pyogrio.raw.write(str(folder / f"{name}.shp"), shapely.to_wkb(np.array(geoms, dtype=object)),
                      [np.asarray(v) for v in fields.values()], fields=list(fields), geometry_type="Polygon",
                      crs=crs, driver="ESRI Shapefile")
    out = tmp_path / f"{year}.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in folder.iterdir():
            z.write(f, f.name)
    return out


def test_load_release_reprojects_a_lonlat_release(tmp_path):
    from tilewatch.compare import load_release

    lonlat = shapely.box(-79.40, 43.65, -79.39, 43.66)
    z = _zip_release(tmp_path, "2016", "3DMassing_2016_WGS84", [lonlat], "EPSG:4326", {"Elevation": [1.0]})
    r = load_release("2016", z)
    assert shapely.bounds(r.geoms[0]) == pytest.approx(shapely.bounds(mercator(shapely.geometry.mapping(lonlat))))
    assert np.isnan(r.avg_height[0]) and r.height_src[0] == ""


def test_load_release_reads_the_newer_name_in_web_mercator(tmp_path):
    from tilewatch.compare import load_release

    z = _zip_release(tmp_path, "2025", "3DMassingShapefile_2025_WGS84", [box(0, 0, 10, 10)], "EPSG:3857",
                     {"AVG_HEIGHT": [4.5], "HEIGHT_SRC": [" Site Plan "]})
    r = load_release("2025", z)
    assert shapely.bounds(r.geoms[0]).tolist() == [0, 0, 10, 10]
    assert r.avg_height[0] == 4.5 and r.height_src[0] == "Site Plan"


def test_load_release_refuses_an_unknown_frame(tmp_path):
    from tilewatch.compare import load_release

    z = _zip_release(tmp_path, "2030", "3DMassing_2030_WGS84", [box(0, 0, 10, 10)], "EPSG:2019")
    with pytest.raises(ValueError, match="EPSG:2019"):
        load_release("2030", z)


def test_a_release_without_attribute_fields_reports_no_attribute_findings():
    x0, y0, _, _ = shapely.bounds(mercator(_tiles()["A"]))
    sq = [box(x0 + 10 * k, y0 + 10, x0 + 10 * k + 5, y0 + 15) for k in range(3)]
    old = rel("2016", sq)  # 2016 carries no height fields: NaN heights, empty labels
    new = rel("2017", sq, avg_height=[10, 10, 10], max_height=[0, 0, 0], height_src=["Lidar-Derived"] * 3,
              surf_elev=[0, 0, 0], height_msl=[0, 0, 0])
    a = tile_counts(old, new, compare(old, new), _tiles())["A"]
    assert a["same"] == 3
    assert [a[k] for k in ("height_changed", "max_zeroed", "src_relabel", "surf_zeroed", "msl_zeroed")] == [0] * 5


def test_fields_are_read_by_name_not_position(tmp_path):
    from tilewatch.compare import load_release

    z = _zip_release(tmp_path, "2025", "3DMassingShapefile_2025_WGS84", [box(0, 0, 10, 10)], "EPSG:3857",
                     {"MAX_HEIGHT": [10.0], "AVG_HEIGHT": [20.0], "HEIGHT_MSL": [30.0], "SURF_ELEV": [40.0]})
    r = load_release("2025", z)
    assert (r.avg_height[0], r.max_height[0], r.height_msl[0], r.surf_elev[0]) == (20, 10, 30, 40)


def test_changed_geoms_classes():
    old = rel("a", [box(0, 0, 10, 10), box(100, 0, 110, 10), box(200, 0, 210, 10)])
    new = rel("b", [box(0, 0, 10, 10), box(102.5, 0, 112.5, 10), box(50, 0, 60, 10)])
    r = compare(old, new)
    out = changed_geoms(old, new, r)
    assert [c for c, _ in out] == ["reshaped", "added", "removed"]
    assert shapely.from_wkb(out[1][1]).equals(box(50, 0, 60, 10))
    assert shapely.from_wkb(out[2][1]).equals(box(200, 0, 210, 10))
