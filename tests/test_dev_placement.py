from datetime import date

import numpy as np
import pytest
import shapely

from tilewatch.developments.placement import PlacementError, place
from tilewatch.sources.address_points import AddressPoints, address_key
from tilewatch.sources.permits import Permit


def permit(n, geo_id=None, num="10", name="FRONT", kind="ST", direction="W"):
    return Permit(number=n, table="active", permit_type="New Building", structure_type="Apartment Building",
                  work="New Building", status="Inspection", geo_id=geo_id, street_num=num, street_name=name,
                  street_type=kind, street_dir=direction, issued=date(2024, 1, 1), completed=None,
                  description="", height_text="", floor_area=0.0)


def points(rows):
    """rows: (id, key, x, y) in EPSG:3857."""
    return AddressPoints(np.array([r[0] for r in rows], dtype=np.int64), np.array([r[1] for r in rows], dtype=object),
                         shapely.points([r[2] for r in rows], [r[3] for r in rows]))


AP = points([(1, "10 FRONT ST W", 100.0, 200.0), (2, "5 KING ST E", 300.0, 400.0)])


def test_places_by_geo_id_then_address():
    got, missing = place({"a": permit("a", geo_id=2), "b": permit("b", geo_id=999)}, AP)
    assert got["a"].equals(shapely.Point(300, 400))   # by id, though its address says Front St
    assert got["b"].equals(shapely.Point(100, 200))   # id unknown, address matches
    assert missing == []


def test_address_match_ignores_case_and_spacing():
    got, _ = place({"a": permit("a", num="010", name=" front ", kind="St", direction="w")}, AP)
    assert got["a"].equals(shapely.Point(100, 200))
    assert address_key("10-12", "Front", "St", "None") == "10 FRONT ST"


def test_unplaced_listed():
    got, missing = place({"a": permit("a", num="99", name="NOWHERE"), "b": permit("b", geo_id=1)}, AP)
    assert set(got) == {"b"} and missing == ["a"]


def test_mismatched_id_column_fails_loudly():
    ps = {str(i): permit(str(i), geo_id=(1 if i < 5 else 1000 + i), num="99", name="NOWHERE") for i in range(30)}
    with pytest.raises(PlacementError):
        place(ps, AP)
    few = {str(i): permit(str(i), geo_id=1000 + i) for i in range(19)}  # under 20 with an id: no check
    assert len(place(few, AP)[0]) == 19
