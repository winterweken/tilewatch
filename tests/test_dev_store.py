import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from tilewatch import db
from tilewatch.developments.store import current_applications, run_applications
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.applications import Application

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def app(rsn, status="Under Review", number=None, ftype="OZ"):
    return Application(rsn=rsn, number=number or f"26 {rsn} STE 10 {ftype}", foldertype=ftype, type_desc="Rezoning",
                       status_desc=status, submit_date=date(2025, 1, 2), milestone=None, milestone_date=None,
                       description="A 10-storey building", address=f"{rsn} Front St W", url=None,
                       points=((-79.38, 43.65),))


def fetcher(apps):
    return lambda client: {a.rsn: a for a in apps}


def events(conn):
    return [(r["kind"], r["subject"]) for r in conn.execute("SELECT kind, subject FROM events ORDER BY id")]


@pytest.fixture
def conn():
    return db.connect(":memory:")


def test_first_fetch_is_a_silent_baseline(conn):
    r = run_applications(conn, None, NOW, fetch_fn=fetcher([app(1), app(2)]))
    assert r.ok and r.applications == 2 and r.changed
    assert events(conn) == [("tracking_started", "applications")]
    assert set(current_applications(conn)) == {1, 2}


def test_failed_fetch_writes_only_source_unavailable(conn):
    run_applications(conn, None, NOW, fetch_fn=fetcher([app(1)]))

    def down(client):
        raise SourceUnavailable("applications: HTTP 500")

    r = run_applications(conn, None, NOW + timedelta(days=1), fetch_fn=down)
    assert not r.ok and not r.changed
    assert events(conn)[-1] == ("source_unavailable", "applications") and len(events(conn)) == 2
    assert set(current_applications(conn)) == {1}
    assert conn.execute("SELECT ok FROM fetches WHERE source='applications' ORDER BY id DESC").fetchone()[0] == 0


def test_added_status_group_change_and_unlisted(conn):
    run_applications(conn, None, NOW, fetch_fn=fetcher([app(1), app(2, "Council Approved"), app(3)]))
    later = [app(1, "Council Approved"), app(2, "OMB Approved"), app(4)]
    r = run_applications(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher(later))
    kinds = [k for k, _ in events(conn)[1:]]
    assert kinds == ["application_added", "application_status_changed", "application_no_longer_listed"]
    assert r.events == 3 and r.changed
    assert set(current_applications(conn)) == {1, 2, 4}
    row = conn.execute("SELECT before, after FROM events WHERE kind='application_status_changed'").fetchone()
    assert json.loads(row["before"])["status"] == "Under Review"
    assert json.loads(row["after"])["status"] == "Council Approved"
    assert json.loads(row["after"])["at"] == "-79.380000,43.650000,17"
    # the within-group relabel is stored silently
    assert current_applications(conn)[2][0].status_desc == "OMB Approved"


def test_relisted_application_is_added_again(conn):
    run_applications(conn, None, NOW, fetch_fn=fetcher([app(1), app(2)]))
    run_applications(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher([app(1)]))
    run_applications(conn, None, NOW + timedelta(days=2), fetch_fn=fetcher([app(1), app(2)]))
    row = conn.execute("SELECT kind, note FROM events ORDER BY id DESC").fetchone()
    assert row["kind"] == "application_added" and row["note"] == "Listed again by the City."


def test_nothing_changed(conn):
    run_applications(conn, None, NOW, fetch_fn=fetcher([app(1)]))
    r = run_applications(conn, None, NOW + timedelta(days=1), fetch_fn=fetcher([app(1)]))
    assert r.ok and not r.changed and r.events == 0


def test_text_change_is_a_change_without_an_event(conn):
    run_applications(conn, None, NOW, fetch_fn=fetcher([app(1)]))
    r = run_applications(conn, None, NOW + timedelta(days=1),
                         fetch_fn=fetcher([replace(app(1), description="A 12-storey building")]))
    assert r.changed and r.events == 0
