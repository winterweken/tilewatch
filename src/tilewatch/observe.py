"""One watcher run: read the tile index, HEAD every current file, store it all and the events, atomically."""
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from tilewatch.events import Event, diff_file, diff_index, iso
from tilewatch.releases import folder_year
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.tile_files import FileObs, head_many
from tilewatch.sources.tile_index import TileRecord, fetch_index

FORMATS = ("skp", "dwg")
# More than this many current files flipping from served to absent in one run reads as an outage.
MASS_VANISH_MIN = 10
MASS_VANISH_SHARE = 0.10
# ...unless the same files were already held back as suspect on the nights before: then it is accepted as real.
MASS_VANISH_NIGHTS = 3
SUSPECT = "suspect: "


@dataclass
class RunResult:
    index_ok: bool
    files_ok: int
    files_error: int
    events: int


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def latest_index(conn: sqlite3.Connection) -> dict[str, TileRecord] | None:
    """The tiles of the newest successful index fetch, or None if there has never been one."""
    row = conn.execute("SELECT id FROM fetches WHERE source='tile_index' AND ok=1 ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    rows = conn.execute("SELECT name, outline, skp_url, dwg_url FROM tiles WHERE fetch_id=?", (row["id"],))
    return {r["name"]: TileRecord(r["name"], json.loads(r["outline"]), r["skp_url"], r["dwg_url"]) for r in rows}


def last_good_obs(conn: sqlite3.Connection, tile: str, fmt: str, source: str = "tile_files") -> FileObs | None:
    """The newest observation of a tile's current-link file that was not an error."""
    r = conn.execute(
        "SELECT fo.* FROM file_obs fo JOIN fetches f ON f.id = fo.fetch_id "
        "WHERE f.source=? AND fo.tile=? AND fo.format=? AND fo.error IS NULL "
        "ORDER BY fo.fetch_id DESC LIMIT 1", (source, tile, fmt)).fetchone()
    if r is None:
        return None
    return FileObs(r["url"], r["status"], bool(r["present"]), _parse(r["last_modified"]), r["size"], r["etag"],
                   r["error"])


def _start(conn, source: str, now: datetime) -> int:
    return conn.execute("INSERT INTO fetches (source, started_at) VALUES (?, ?)", (source, iso(now))).lastrowid


def _finish(conn, fetch_id: int, now: datetime, ok: bool, error: str | None = None) -> None:
    conn.execute("UPDATE fetches SET finished_at=?, ok=?, error=? WHERE id=?", (iso(now), int(ok), error, fetch_id))


def store_obs(conn, fetch_id: int, tile: str, fmt: str, o: FileObs) -> None:
    conn.execute(
        "INSERT INTO file_obs (fetch_id, tile, format, folder_year, url, status, present, last_modified, size, "
        "etag, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (fetch_id, tile, fmt, folder_year(o.url), o.url, o.status, int(o.present), iso(o.last_modified), o.size,
         o.etag, o.error))


def write_event(conn, now: datetime, e: Event) -> None:
    conn.execute(
        "INSERT INTO events (at, kind, subject, before, after, note) VALUES (?,?,?,?,?,?)",
        (iso(now), e.kind, e.subject, json.dumps(e.before) if e.before is not None else None,
         json.dumps(e.after) if e.after is not None else None, e.note))


def run_observe(conn: sqlite3.Connection, client, now: datetime,
                fetch_index_fn: Callable = fetch_index, head_many_fn: Callable = head_many) -> RunResult:
    """Index, then every current file. All of it lands in one transaction or none of it does."""
    first_run = conn.execute("SELECT 1 FROM events WHERE kind='tracking_started'").fetchone() is None
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = _run(conn, client, now, first_run, fetch_index_fn, head_many_fn)
        conn.execute("COMMIT")
        return result
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _run(conn, client, now, first_run, fetch_index_fn, head_many_fn) -> RunResult:
    events: list[Event] = []
    prev_index = None if first_run else latest_index(conn)
    index_fetch = _start(conn, "tile_index", now)
    try:
        tiles = fetch_index_fn(client)
    except SourceUnavailable as e:
        _finish(conn, index_fetch, now, False, str(e))
        write_event(conn, now, Event("source_unavailable", "tile_index", note=str(e)))
        return RunResult(False, 0, 0, 1)
    current = {t.name: t for t in tiles}
    for t in tiles:
        conn.execute("INSERT INTO tiles (fetch_id, name, outline, skp_url, dwg_url) VALUES (?,?,?,?,?)",
                     (index_fetch, t.name, json.dumps(t.outline), t.skp_url, t.dwg_url))
    _finish(conn, index_fetch, now, True)
    events += diff_index(prev_index, current)

    wanted = [(t.name, fmt, t.skp_url if fmt == "skp" else t.dwg_url) for t in tiles for fmt in FORMATS]
    observed = head_many_fn(client, [url for _, _, url in wanted])
    previous = {(name, fmt): (None if first_run else last_good_obs(conn, name, fmt)) for name, fmt, _ in wanted}
    vanished = [(name, fmt, url) for name, fmt, url in wanted
                if previous[(name, fmt)] is not None and previous[(name, fmt)].present
                and not observed[url].present and observed[url].error is None]
    suspect = len(vanished) > max(MASS_VANISH_MIN, MASS_VANISH_SHARE * len(wanted))
    accepted = suspect and all(_held_back_before(conn, name, fmt, url) for name, fmt, url in vanished)
    if accepted:
        suspect = False
    elif suspect:
        # The server answering "not here" for a large share at once is an outage or a move, not hundreds of removals.
        # Recorded as errors, so neither these events nor tomorrow's "served again" are produced.
        for _, _, url in vanished:
            o = observed[url]
            observed[url] = FileObs(o.url, o.status, False, None, None, None,
                                    f"{SUSPECT}{len(vanished)} files vanished at once")
    files_fetch = _start(conn, "tile_files", now)
    ok = err = 0
    for name, fmt, url in wanted:
        o = observed[url]
        prev = previous[(name, fmt)]
        store_obs(conn, files_fetch, name, fmt, o)
        if o.error is None:
            ok += 1
        else:
            err += 1
        file_events = diff_file(name, fmt, prev, o)
        if accepted:
            for e in file_events:
                e.note = f"Not served for {MASS_VANISH_NIGHTS} checks in a row, along with {len(vanished) - 1} other files."
        events += file_events
    if suspect:
        _finish(conn, files_fetch, now, False, f"{len(vanished)} files vanished at once")
        events.append(Event("source_unavailable", "tile_files",
                            note=f"{len(vanished)} files stopped being served at once; treated as an outage."))
    elif ok == 0 and err:
        _finish(conn, files_fetch, now, False, f"all {err} requests failed")
        events.append(Event("source_unavailable", "tile_files", note=f"All {err} file requests failed."))
    else:
        _finish(conn, files_fetch, now, True, f"{err} requests failed" if err else None)
    if first_run:
        events = [Event("tracking_started", "tilewatch", note=f"Watching {len(tiles)} tiles.")]
    for e in events:
        write_event(conn, now, e)
    return RunResult(True, ok, err, len(events))


def _held_back_before(conn, tile: str, fmt: str, url: str) -> bool:
    """Whether this link's checks on each of the previous MASS_VANISH_NIGHTS - 1 file runs were held back as suspect."""
    need = MASS_VANISH_NIGHTS - 1
    rows = conn.execute(
        "SELECT fo.url, fo.error FROM file_obs fo JOIN fetches f ON f.id = fo.fetch_id "
        "WHERE f.source='tile_files' AND fo.tile=? AND fo.format=? ORDER BY fo.fetch_id DESC LIMIT ?",
        (tile, fmt, need)).fetchall()
    return len(rows) == need and all(r["url"] == url and (r["error"] or "").startswith(SUSPECT) for r in rows)


def year_url(base_url: str, year: int) -> str:
    """The same tile file in another year's folder."""
    head, _, tail = base_url.partition("/3d-massing/")
    return f"{head}/3d-massing/{year}/{tail.split('/', 1)[1]}"


def backfill(conn: sqlite3.Connection, client, now: datetime, years: range | None = None,
             head_many_fn: Callable = head_many) -> int:
    """HEAD every tile in every year folder once, so 'served in' history exists from day one. No events."""
    tiles = latest_index(conn)
    if tiles is None:
        raise RuntimeError("no tile index yet: run `tilewatch run` first")
    years = years if years is not None else range(2016, now.year + 2)
    wanted = [(t.name, fmt, year_url(t.skp_url if fmt == "skp" else t.dwg_url, y))
              for t in tiles.values() for fmt in FORMATS for y in years]
    observed = head_many_fn(client, [u for _, _, u in wanted])
    conn.execute("BEGIN IMMEDIATE")
    try:
        fetch = _start(conn, "backfill", now)
        for name, fmt, url in wanted:
            store_obs(conn, fetch, name, fmt, observed[url])
        _finish(conn, fetch, now, True)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(wanted)


_LOOKUP = object()


def served_in(conn: sqlite3.Connection, tile: str, fmt: str, current: FileObs | None = _LOOKUP) -> list[dict]:
    """Each year folder that serves this tile's file, newest observation per year, oldest year first.
    `current` is the file to compare against (default: the last good check of the tile's link); None compares nothing."""
    if current is _LOOKUP:
        current = last_good_obs(conn, tile, fmt)
    rows = conn.execute(
        "SELECT fo.folder_year, fo.last_modified, fo.size, fo.present FROM file_obs fo "
        "JOIN fetches f ON f.id = fo.fetch_id "
        "WHERE fo.tile=? AND fo.format=? AND fo.error IS NULL AND fo.folder_year IS NOT NULL "
        "AND f.source IN ('backfill', 'tile_files') ORDER BY fo.fetch_id", (tile, fmt)).fetchall()
    latest = {r["folder_year"]: r for r in rows}
    out = []
    for year in sorted(latest):
        r = latest[year]
        if not r["present"]:
            continue
        same = (current is not None and current.present and current.last_modified is not None
                and r["size"] == current.size and r["last_modified"] == iso(current.last_modified))
        out.append({"folder_year": year, "last_modified": r["last_modified"], "size": r["size"],
                    "same_as_current": bool(same)})
    return out
