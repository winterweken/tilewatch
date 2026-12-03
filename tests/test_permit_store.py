from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from tilewatch import db
from tilewatch.developments import permit_store
from tilewatch.developments.permit_store import (
    current_permits,
    mark_in_release,
    run_permits,
    unknown_labels,
    watch_labels,
)
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.permits import Permit

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def permit(number="24 100000 BLD", table="active", status="Inspection", issued=date(2024, 2, 1), completed=None,
           **kw):
    p = Permit(number=number, table=table, permit_type="New Building", structure_type="Apartment Building",
               work="New Building", status=status, geo_id=1, street_num="10", street_name="FRONT", street_type="ST",
               street_dir="W", issued=issued, completed=completed, description="", height_text="", floor_area=0.0)
    return replace(p, **kw)


def built(number="22 100000 BLD", completed=date(2025, 6, 1)):
    return permit(number, table="cleared", status="Closed", issued=date(2022, 3, 1), completed=completed)


def fetcher(*ps):
    return lambda client: {p.number: p for p in ps}


def events(conn):
    return [(r["kind"], r["subject"]) for r in conn.execute("SELECT kind, subject FROM events ORDER BY id")]


def add_release(conn, year, published):
    conn.execute("INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, first_seen) "
                 "VALUES (?,?,?,?,?,?)", (year, published, "r", "u", published, "2026-12-01T00:00:00Z"))


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    add_release(c, "2025", "2025-12-02")
    return c


def test_first_fetch_is_a_silent_baseline(conn):
    r = run_permits(conn, None, NOW, fetch_fn=fetcher(permit(), built()))
    assert r.ok and r.permits == 2 and r.events == 0
    assert events(conn) == [("tracking_started", "permits")]
    assert {n: s for n, (_, s, _) in current_permits(conn).items()} == {
        "24 100000 BLD": "under_construction", "22 100000 BLD": "recently_built"}


def test_failed_fetch_writes_only_source_unavailable(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(permit()))

    def down(client):
        raise SourceUnavailable("permits: HTTP 500")

    r = run_permits(conn, None, NOW + timedelta(days=1), fetch_fn=down)
    assert not r.ok and r.error == "permits: HTTP 500"
    assert events(conn)[-1] == ("source_unavailable", "permits") and len(events(conn)) == 2
    assert set(current_permits(conn)) == {"24 100000 BLD"}


def test_issued_and_completed_events(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(permit(status="Under Review", issued=None)))
    run_permits(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher(permit()))
    later = permit(table="cleared", status="Closed", completed=date(2026, 11, 30))
    run_permits(conn, None, NOW + timedelta(days=2), fetch_fn=fetcher(later))
    assert events(conn)[1:] == [("permit_issued", "24 100000 BLD"), ("permit_completed", "24 100000 BLD")]
    row = conn.execute("SELECT after FROM events WHERE kind='permit_issued'").fetchone()
    assert '"address": "10 FRONT ST W"' in row["after"]


def test_vanished_permit_is_no_longer_listed_never_completed(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(permit(), permit("24 200000 BLD")))
    r = run_permits(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher(permit("24 200000 BLD")))
    assert r.events == 1
    assert events(conn)[-1] == ("permit_no_longer_listed", "24 100000 BLD")
    assert set(current_permits(conn)) == {"24 200000 BLD"}


def test_undrawn_permit_writes_no_events(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(permit("24 300000 BLD")))
    quiet = permit(status="Under Review", issued=None)
    run_permits(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher(quiet, permit("24 300000 BLD")))
    run_permits(conn, None, NOW + timedelta(days=2), fetch_fn=fetcher(permit("24 300000 BLD")))
    assert events(conn) == [("tracking_started", "permits")]


def test_built_once_survives_a_new_release_year(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(built()))
    add_release(conn, "2026", "2026-12-01")
    run_permits(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher(built()))
    assert current_permits(conn)["22 100000 BLD"][1] == "recently_built"
    fresh = built("22 900000 BLD")  # never seen before the 2026 release: completed before 2026, so not drawn
    run_permits(conn, None, NOW + timedelta(days=2), fetch_fn=fetcher(built(), fresh))
    assert "22 900000 BLD" not in current_permits(conn)


def test_aged_out_is_not_current_and_writes_nothing(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(built()))
    run_permits(conn, None, datetime(2030, 6, 2, 9, tzinfo=UTC), fetch_fn=fetcher(built()))
    assert current_permits(conn) == {}
    assert permit_store.aged_out(conn) == 1
    assert events(conn) == [("tracking_started", "permits")]


def test_mark_in_release_writes_once(conn):
    run_permits(conn, None, NOW, fetch_fn=fetcher(built()))
    add_release(conn, "2027", "2027-12-01")  # published after the permit was first seen: news
    later = datetime(2027, 12, 2, 9, 0, tzinfo=UTC)
    mark_in_release(conn, later, [("22 100000 BLD", "2027", "10 FRONT ST W")])
    mark_in_release(conn, later, [("22 100000 BLD", "2027", "10 FRONT ST W")])
    assert events(conn)[-1] == ("site_in_release", "22 100000 BLD")
    assert [k for k, _ in events(conn)].count("site_in_release") == 1
    assert current_permits(conn)["22 100000 BLD"][2] == "2027"
    assert permit_store.in_release_count(conn) == 1


def test_move_into_a_release_older_than_tracking_is_silent(conn):
    # Final review: the first build after deploy wrote 40 "now in the 2017…2025 massing release" events dated that
    # night. A release published before Tilewatch first saw the permit is not news: recorded, counted, no event.
    run_permits(conn, None, NOW, fetch_fn=fetcher(built()))
    assert mark_in_release(conn, NOW, [("22 100000 BLD", "2025", "10 FRONT ST W")]) == 1
    assert "site_in_release" not in [k for k, _ in events(conn)]
    assert current_permits(conn)["22 100000 BLD"][2] == "2025"
    assert permit_store.in_release_count(conn) == 1


def _labels_client(values, fail=False):
    calls = []

    def handler(request):
        calls.append(request.url.params["resource_id"])
        if fail:
            return httpx.Response(500)
        recs = [{"WORK": v} for v in values]
        return httpx.Response(200, json={"success": True, "result": {"total": len(recs), "records": recs}})

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_watch_labels_monthly(conn):
    client, calls = _labels_client(["New Building", "Addition(s) ", "Brand New Kind"])
    assert watch_labels(conn, client, NOW, sleep=lambda s: None) == ["Brand New Kind"]
    assert len(calls) == 2
    watch_labels(conn, client, NOW + timedelta(days=10), sleep=lambda s: None)
    assert len(calls) == 2  # not due again for 30 days
    watch_labels(conn, client, NOW + timedelta(days=31), sleep=lambda s: None)
    assert len(calls) == 4


def test_watch_labels_failure_is_quiet(conn):
    client, _ = _labels_client([], fail=True)
    assert watch_labels(conn, client, NOW, sleep=lambda s: None) == []
    assert events(conn) == []


def test_unknown_labels(conn):
    client, _ = _labels_client(["Demolition", "Something Else"])
    watch_labels(conn, client, NOW, sleep=lambda s: None)
    run_permits(conn, None, NOW, fetch_fn=fetcher(permit(status="Pending Something")))
    assert unknown_labels(conn) == {"work": ["Something Else"], "status": ["Pending Something"]}
