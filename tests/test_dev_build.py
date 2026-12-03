import json
import math
from datetime import date

import numpy as np
import pytest
import shapely
from shapely.geometry import box

from tilewatch import db
from tilewatch.compare import OUTSIDE, to_lonlat
from tilewatch.developments.build import sites_from
from tilewatch.sources.applications import Application
from tilewatch.sources.lots import Lots

TODAY = date(2026, 12, 3)
X0, Y0 = -8838000.0, 5412000.0
K = 1 / math.cos(math.radians(43.65))


def lonlat(dx, dy):
    x, y = to_lonlat(np.array([[X0 + dx, Y0 + dy]]))[0]
    return (float(x), float(y))


def app(rsn, at=(20, 20), status="Under Review", submitted=date(2025, 1, 2), text="A 10-storey building",
        ftype="OZ", number=None):
    return Application(rsn=rsn, number=number or f"N{rsn}", foldertype=ftype, type_desc="Rezoning",
                       status_desc=status, submit_date=submitted, milestone="Report", milestone_date=date(2025, 6, 1),
                       description=text, address=f"{rsn} Front St W", url=None, points=(lonlat(*at),))


def store(conn, *apps):
    from tilewatch.developments import status
    for a in apps:
        conn.execute("INSERT INTO applications (rsn, record, status_group, listed, first_seen, last_seen) "
                     "VALUES (?,?,?,1,'x','x')",
                     (a.rsn, json.dumps(a.as_record()), status.group(a.status_desc, a.foldertype)))


LOTS = Lots(np.array([1, 2]), np.array([box(X0, Y0, X0 + 60, Y0 + 40), box(X0 + 200, Y0, X0 + 260, Y0 + 40)],
                                       dtype=object))


@pytest.fixture
def conn():
    return db.connect(":memory:")


def test_height_from_newest_open_application(conn):
    store(conn, app(1, text="11 storey (35m)", submitted=date(2023, 1, 1)),
          app(2, text="revised: a height of 50 metres", submitted=date(2025, 1, 1)),
          app(3, text="landscaping only", submitted=date(2026, 1, 1)))
    r = sites_from(conn, LOTS, TODAY)
    assert len(r.sites) == 1
    s = r.sites[0]
    assert (s.height, s.height_src, s.height_from) == (50.0, "stated: 50 m", "N2")
    assert [a["number"] for a in s.apps] == ["N3", "N2", "N1"]


def test_storeys_source_label(conn):
    store(conn, app(1, text="a 55-storey tower"))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert (s.height, s.height_src) == (176.0, "from 55 storeys × 3.2 m")


def test_expired_approval_not_drawn_and_counted(conn):
    store(conn, app(1, status="Council Approved", submitted=date(2015, 1, 1)))
    r = sites_from(conn, LOTS, TODAY)
    assert r.sites == [] and r.hidden_expired == 1


def test_cofa_only_site(conn):
    store(conn, app(1, status="Approved", ftype="MV", text="a 4-storey addition"))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.cofa and s.status == "cofa" and (s.height, s.height_src) == (3.2, "not stated")


def test_status_and_merge_and_not_placed(conn):
    store(conn, app(1, status="TLAB Appeal"), app(2, status="Council Approved", at=(30, 30)),
          app(3, at=(220, 20)), app(4, at=(900, 900)))
    r = sites_from(conn, LOTS, TODAY)
    assert [s.status for s in r.sites] == ["appealed", "under_review"]
    assert r.not_placed == 1
    assert r.sites[0].site_id == 1 and r.sites[1].site_id == 2


def test_block_and_point_and_tile(conn):
    store(conn, app(1))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.block.area >= 0.9 * 60 * 40 and s.tile == OUTSIDE
    lon, lat = s.point_lonlat
    assert -79.5 < lon < -79.3 and 43.6 < lat < 43.7


def _pair(conn, old, new, published, cls, geom):
    conn.execute("INSERT OR IGNORE INTO releases (year, published, resource_id, url, ckan_last_modified, listed, "
                 "first_seen) VALUES (?,?,?,?,?,1,'x')", (new, published, "r", "u", published))
    conn.execute("INSERT OR IGNORE INTO pairs VALUES (?,?,3,'a','b','t','x')", (old, new))
    conn.execute("INSERT INTO pair_changes VALUES (?,?,?,?)", (old, new, cls, shapely.to_wkb(geom)))


def test_crossref_after_submit_only(conn):
    inside = box(X0 + 5, Y0 + 5, X0 + 15, Y0 + 15)
    _pair(conn, "2022", "2023", "2023-12-08", "added", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "added", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "removed", inside)
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))  # elsewhere
    store(conn, app(1, submitted=date(2024, 5, 1)))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert s.crossref == {"checked_against": "2025",
                          "releases": [{"year": "2025", "added": 1, "reshaped": 0, "removed": 1}]}


def test_crossref_no_changes_and_no_newer_release(conn):
    _pair(conn, "2023", "2025", "2025-12-02", "added", box(X0 + 500, Y0, X0 + 510, Y0 + 10))
    store(conn, app(1, submitted=date(2024, 5, 1)), app(2, at=(220, 20), submitted=date(2026, 1, 1)))
    a, b = sites_from(conn, LOTS, TODAY).sites
    assert a.crossref == {"checked_against": "2025", "releases": []}
    assert b.crossref == {"checked_against": None, "releases": []}


def test_unlisted_application_not_drawn(conn):
    store(conn, app(1))
    conn.execute("UPDATE applications SET listed=0")
    assert sites_from(conn, LOTS, TODAY).sites == []


def test_description_is_cut(conn):
    store(conn, app(1, text="x" * 400))
    d = sites_from(conn, LOTS, TODAY).sites[0].apps[0]["description"]
    assert len(d) == 301 and d.endswith("…")


def test_unknown_labels_listed(conn):
    store(conn, app(1, status="Brand New Label"))
    assert sites_from(conn, LOTS, TODAY).unknown_labels == ["Brand New Label"]



def test_minor_variance_never_sets_a_mixed_sites_height(conn):
    store(conn, app(1, text="a 40-storey tower", submitted=date(2024, 1, 1)),
          app(2, ftype="MV", status="Under Review", text="a 3-storey rear addition", submitted=date(2026, 1, 1)))
    s = sites_from(conn, LOTS, TODAY).sites[0]
    assert not s.cofa and (s.height, s.height_from) == (128.0, "N1")
