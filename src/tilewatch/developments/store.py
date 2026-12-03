"""The nightly applications step: fetch the City's layer, record events, keep the latest record per application.

A failed fetch writes one source_unavailable event and touches nothing else. The first good fetch is a silent
baseline: one tracking_started event for applications.
"""
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from tilewatch.developments import status
from tilewatch.events import Event, diff_applications, iso
from tilewatch.observe import _finish, _start, write_event
from tilewatch.release_watch import _tx
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.applications import Application, fetch_applications

SOURCE = "applications"


@dataclass
class AppRunResult:
    ok: bool
    events: int
    applications: int
    changed: bool


def _stored(conn) -> dict[int, dict]:
    return {r["rsn"]: {"record": json.loads(r["record"]), "status_group": r["status_group"], "listed": r["listed"]}
            for r in conn.execute("SELECT rsn, record, status_group, listed FROM applications")}


def current_applications(conn: sqlite3.Connection) -> dict[int, tuple[Application, str]]:
    """Listed applications with their status group."""
    return {r["rsn"]: (Application.from_record(json.loads(r["record"])), r["status_group"])
            for r in conn.execute("SELECT rsn, record, status_group FROM applications WHERE listed=1")}


def run_applications(conn: sqlite3.Connection, client, now: datetime,
                     fetch_fn: Callable = fetch_applications) -> AppRunResult:
    fetch_id = _start(conn, SOURCE, now)
    try:
        apps = fetch_fn(client)
    except SourceUnavailable as e:
        msg = str(e)

        def failed():
            write_event(conn, now, Event("source_unavailable", SOURCE, note=msg))
            _finish(conn, fetch_id, now, False, msg)

        _tx(conn, failed)
        return AppRunResult(False, 0, 0, False)
    cur = {rsn: (a, status.group(a.status_desc, a.foldertype)) for rsn, a in apps.items()}
    prev = _stored(conn)
    first = not prev
    events = ([Event("tracking_started", SOURCE, note=f"Watching {len(cur)} applications.")] if first
              else diff_applications(prev, cur))
    changed = first or prev.keys() != cur.keys() or any(
        not prev[r]["listed"] or prev[r]["status_group"] != g or prev[r]["record"] != a.as_record()
        for r, (a, g) in cur.items()) or any(p["listed"] and r not in cur for r, p in prev.items())

    def write():
        for e in events:
            write_event(conn, now, e)
        for rsn, (a, g) in cur.items():
            conn.execute(
                "INSERT INTO applications (rsn, record, status_group, listed, first_seen, last_seen) "
                "VALUES (?,?,?,1,?,?) ON CONFLICT(rsn) DO UPDATE SET record=excluded.record, "
                "status_group=excluded.status_group, listed=1, last_seen=excluded.last_seen",
                (rsn, json.dumps(a.as_record(), separators=(",", ":")), g, iso(now), iso(now)))
        gone = [r for r, p in prev.items() if p["listed"] and r not in cur]
        for r in gone:
            conn.execute("UPDATE applications SET listed=0 WHERE rsn=?", (r,))
        _finish(conn, fetch_id, now, True)

    _tx(conn, write)
    n_events = 0 if first else len(events)
    return AppRunResult(True, n_events, len(cur), changed)
