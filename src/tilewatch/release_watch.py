"""The nightly release step: the City's catalogue → events → downloads → consecutive pairs that are out of date.

It runs after the tile observation has committed and never undoes it. A catalogue or download failure writes one
source_unavailable; any other failure (a crash while comparing) is recorded on the fetch row only, and the pairs
already stored stay as they were. One fetches row with source 'massing_releases' per run, ok only if all went well.
"""
import hashlib
import itertools
import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import shapely

from tilewatch import config
from tilewatch.compare import METHOD_VERSION, Release, changed_geoms, compare, load_release, tile_counts
from tilewatch.events import Event, diff_releases, iso
from tilewatch.observe import _finish, _start, latest_index, write_event
from tilewatch.releases import RELEASES, release_dates
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import ReleaseResource, download_release, fetch_releases
from tilewatch.sources.tile_index import TileRecord

SOURCE = "massing_releases"


@dataclass
class ReleaseRunResult:
    ok: bool
    published: int
    replaced: int
    downloaded: int
    pairs_computed: int
    error: str | None


def tiles_hash(tiles: dict[str, TileRecord]) -> str:
    """Changes when any tile is added, dropped or re-outlined: the per-tile counts then need recomputing."""
    body = json.dumps([[n, tiles[n].outline] for n in sorted(tiles)], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass
class PairOutput:
    counts: dict[str, dict[str, int]]
    changes: list[tuple[str, bytes]]  # (class, WKB in EPSG:3857), from compare.changed_geoms


class _Comparer:
    """Loads each release at most once per run and keeps at most two in memory (walk the years in order)."""

    def __init__(self):
        self.loaded: dict[str, Release] = {}

    def _get(self, year: str, path: Path) -> Release:
        if year not in self.loaded:
            while len(self.loaded) >= 2:
                self.loaded.pop(min(self.loaded))
            self.loaded[year] = load_release(year, path)
        return self.loaded[year]

    def __call__(self, old_zip: Path, new_zip: Path, old: str, new: str, tiles: dict[str, dict]):
        a = self._get(old, old_zip)
        b = self._get(new, new_zip)
        r = compare(a, b)
        return PairOutput(tile_counts(a, b, r, tiles), changed_geoms(a, b, r))


def _tx(conn: sqlite3.Connection, fn: Callable[[], None]) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        fn()
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _store_catalogue(conn, now: datetime, cur: list[ReleaseResource]) -> list[Event]:
    rows = {r["year"]: dict(r) for r in conn.execute("SELECT * FROM releases")}
    events = diff_releases(rows or None, cur)

    def write():
        for e in events:
            write_event(conn, now, e)
        for r in cur:
            published = RELEASES[r.year] if r.year in RELEASES else r.last_modified.date()
            conn.execute(
                "INSERT INTO releases (year, published, resource_id, url, ckan_last_modified, size, listed, first_seen) "
                "VALUES (?,?,?,?,?,?,1,?) ON CONFLICT(year) DO UPDATE SET resource_id=excluded.resource_id, "
                "url=excluded.url, ckan_last_modified=excluded.ckan_last_modified, size=excluded.size, listed=1",
                (r.year, published.isoformat(), r.resource_id, r.url, iso(r.last_modified), r.size, iso(now)))
        listed = [r.year for r in cur]
        conn.execute(f"UPDATE releases SET listed=0 WHERE year NOT IN ({','.join('?' * len(listed))})", listed)

    _tx(conn, write)
    return events


def _detail(e: BaseException) -> str:
    """The private error text for the fetch row: the public message plus its cause, which may name local paths."""
    return f"{e} ({e.__cause__})" if e.__cause__ else str(e) or type(e).__name__


def run_releases(conn: sqlite3.Connection, client, now: datetime, raw_dir: Path,
                 fetch_fn: Callable = fetch_releases, download_fn: Callable = download_release,
                 compare_pair_fn: Callable | None = None, clock: Callable[[], float] = time.monotonic,
                 download_budget_s: float = config.DOWNLOAD_BUDGET_S) -> ReleaseRunResult:
    raw_dir = Path(raw_dir)
    compare_pair_fn = compare_pair_fn or _Comparer()
    fetch = _start(conn, SOURCE, now)
    errors: list[str] = []
    published = replaced = downloaded = computed = 0
    try:
        try:
            cur = fetch_fn(client)
        except SourceUnavailable as e:
            msg = str(e)

            def outage():
                _finish(conn, fetch, now, False, msg)
                write_event(conn, now, Event("source_unavailable", SOURCE, note=msg))

            _tx(conn, outage)
            return ReleaseRunResult(False, 0, 0, 0, 0, msg)

        events = _store_catalogue(conn, now, cur)
        published = sum(e.kind == "release_published" for e in events)
        replaced = sum(e.kind == "release_replaced" for e in events)
        downloaded = _download_changed(conn, client, now, raw_dir, cur, download_fn, clock, download_budget_s, errors)
        computed = _compute_pairs(conn, now, raw_dir, compare_pair_fn, errors)
    except Exception as e:  # noqa: BLE001 — nothing here may stop the export or the site build
        errors.append(f"{type(e).__name__}: {_detail(e)}")
    error = "; ".join(errors) or None
    _finish(conn, fetch, now, not errors, error)
    return ReleaseRunResult(not errors, published, replaced, downloaded, computed, error)


def _download_changed(conn, client, now, raw_dir: Path, cur: list[ReleaseResource], download_fn, clock,
                      budget_s: float, errors: list[str]) -> int:
    """Download every listed release whose catalogue entry changed. A City failure writes one public event per run;
    anything else (a full disk, our own time budget) is recorded on the fetch row only."""
    deadline = clock() + budget_s
    outage = False
    downloaded = 0
    for i, r in enumerate(cur):
        row = conn.execute("SELECT file_version FROM releases WHERE year=?", (r.year,)).fetchone()
        dest = raw_dir / f"{r.year}.zip"
        if row["file_version"] == r.version and dest.exists():
            continue
        if clock() > deadline:
            left = [x.year for x in cur[i:]]
            errors.append(f"download time budget spent; left for the next run: {', '.join(left)}")
            break
        try:
            sha, n = download_fn(client, r, dest, deadline=deadline)
        except SourceUnavailable as e:
            if not outage:  # one outage event per run, however many files failed; its note is the public message
                write_event(conn, now, Event("source_unavailable", SOURCE, note=str(e)))
                outage = True
            errors.append(_detail(e))
            continue
        except Exception as e:  # noqa: BLE001 — e.g. a full disk: ours, not the City's
            errors.append(f"{r.year} release download: {type(e).__name__}: {e}")
            continue
        conn.execute("UPDATE releases SET file_version=?, file_sha256=?, polygons=? WHERE year=?",
                     (r.version, sha, n, r.year))
        downloaded += 1
    return downloaded


def _compute_pairs(conn, now, raw_dir: Path, compare_pair_fn, errors: list[str]) -> int:
    tiles = latest_index(conn)
    if tiles is None:
        return 0
    computed = 0
    th = tiles_hash(tiles)
    outlines = {n: t.outline for n, t in tiles.items()}
    shas = {r["year"]: r["file_sha256"] for r in conn.execute("SELECT year, file_sha256 FROM releases")}
    # The chain is every release ever seen: one the City stops listing still sits between its neighbours.
    years = sorted(shas)
    for old, new in itertools.pairwise(years):
        old_zip, new_zip = raw_dir / f"{old}.zip", raw_dir / f"{new}.zip"
        if not (shas.get(old) and shas.get(new) and old_zip.exists() and new_zip.exists()):
            continue
        p = conn.execute("SELECT * FROM pairs WHERE old=? AND new=?", (old, new)).fetchone()
        if p and (p["method"], p["old_sha256"], p["new_sha256"], p["tiles_hash"]) == (
                METHOD_VERSION, shas[old], shas[new], th):
            continue
        try:
            out = compare_pair_fn(old_zip, new_zip, old, new, outlines)
            _tx(conn, lambda old=old, new=new, out=out: _store_pair(conn, now, old, new, shas, th, out))
        except Exception as e:  # noqa: BLE001 — a crash here must not stop the tile watch or the build
            errors.append(f"{old}→{new}: {e!r}")
            continue
        computed += 1
    return computed


def _store_pair(conn, now, old: str, new: str, shas: dict, th: str, out: PairOutput) -> None:
    counts = out.counts
    conn.execute("DELETE FROM pairs WHERE old=? AND new=?", (old, new))  # cascades to pair_tiles and pair_changes
    conn.execute("INSERT INTO pairs (old, new, method, old_sha256, new_sha256, tiles_hash, computed_at) "
                 "VALUES (?,?,?,?,?,?,?)", (old, new, METHOD_VERSION, shas[old], shas[new], th, iso(now)))
    for tile, c in counts.items():
        conn.execute(
            "INSERT INTO pair_tiles (old, new, tile, polygons_old, polygons_new, same, reshaped, added, removed, "
            "height_changed, max_zeroed, src_relabel, surf_zeroed, msl_zeroed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (old, new, tile, c["polygons_old"], c["polygons_new"], c["same"], c["reshaped"], c["added"],
             c["removed"], c["height_changed"], c["max_zeroed"], c["src_relabel"], c["surf_zeroed"],
             c["msl_zeroed"]))
    conn.executemany("INSERT INTO pair_changes (old, new, class, geom) VALUES (?,?,?,?)",
                     [(old, new, cls, wkb) for cls, wkb in out.changes])


def pair_changes(conn: sqlite3.Connection, published_after: date) -> list[tuple[str, str, shapely.Geometry]]:
    """(release year, class, EPSG:3857 geometry) for every stored change whose pair's newer release was published
    after the given date."""
    dates = release_dates(conn)
    rows = conn.execute("SELECT new, class, geom FROM pair_changes ORDER BY rowid").fetchall()
    return [(r["new"], r["class"], shapely.from_wkb(r["geom"])) for r in rows
            if r["new"] in dates and dates[r["new"]] > published_after]
