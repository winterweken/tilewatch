from datetime import UTC, datetime

import pytest

from conftest import obs, tile
from tilewatch import db
from tilewatch.observe import backfill, run_observe, served_in

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
D2021 = datetime(2021, 11, 19, 19, 51, 56, tzinfo=UTC)
D2020 = datetime(2020, 11, 24, 4, 17, 28, tzinfo=UTC)
D2019 = datetime(2019, 11, 19, 19, 15, 2, tzinfo=UTC)
SIZE = 20208647


def city(client, urls):
    out = {}
    for u in urls:
        year = int(u.split("/3d-massing/")[1][:4])
        if year in (2021, 2022, 2023, 2025):
            out[u] = obs(u, when=D2021, size=SIZE)
        elif year == 2020:
            out[u] = obs(u, when=D2020, size=SIZE + 1)
        elif year == 2019:
            out[u] = obs(u, when=D2019, size=SIZE + 2)
        else:
            out[u] = obs(u, present=False, status=302)
    return out


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    run_observe(c, None, NOW, fetch_index_fn=lambda cl: [tile("50G_NORTH3")], head_many_fn=city)
    return c


def test_backfill_stores_every_year_and_format(conn):
    n = backfill(conn, None, NOW, years=range(2016, 2028), head_many_fn=city)
    assert n == 12 * 2
    assert conn.execute("SELECT COUNT(*) FROM events WHERE kind != 'tracking_started'").fetchone()[0] == 0


def test_backfill_skips_absent_years(conn):
    backfill(conn, None, NOW, years=range(2016, 2028), head_many_fn=city)
    years = [r["folder_year"] for r in served_in(conn, "50G_NORTH3", "skp")]
    assert years == [2019, 2020, 2021, 2022, 2023, 2025]


def test_served_in_marks_identical_files(conn):
    backfill(conn, None, NOW, years=range(2016, 2028), head_many_fn=city)
    same = [r["folder_year"] for r in served_in(conn, "50G_NORTH3", "skp") if r["same_as_current"]]
    assert same == [2021, 2022, 2023, 2025]
    first = served_in(conn, "50G_NORTH3", "skp")[0]
    assert first == {"folder_year": 2019, "last_modified": "2019-11-19T19:15:02Z", "size": SIZE + 2,
                     "same_as_current": False}


def test_backfill_needs_an_index():
    with pytest.raises(RuntimeError, match="index"):
        backfill(db.connect(":memory:"), None, NOW, head_many_fn=city)


def test_files_without_dates_are_never_the_same():
    c = db.connect(":memory:")

    def undated(client, urls):
        return {u: obs(u, when=None, size=SIZE) for u in urls}

    run_observe(c, None, NOW, fetch_index_fn=lambda cl: [tile("52K")], head_many_fn=undated)
    backfill(c, None, NOW, years=range(2021, 2023), head_many_fn=undated)
    rows = served_in(c, "52K", "skp")
    assert [r["folder_year"] for r in rows] == [2021, 2022, 2025]
    assert not any(r["same_as_current"] for r in rows)
