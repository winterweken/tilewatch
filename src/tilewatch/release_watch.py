"""The nightly release step: the City's catalogue → events → downloads → consecutive pairs that are out of date.

It runs after the tile observation has committed and never undoes it. A catalogue or download failure writes one
source_unavailable; any other failure (a crash while comparing) is recorded on the fetch row only, and the pairs
already stored stay as they were. One fetches row with source 'massing_releases' per run, ok only if all went well.
"""
import hashlib
import itertools
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tilewatch.compare import METHOD_VERSION, Release, compare, load_release, tile_counts
from tilewatch.events import Event, diff_releases, iso
from tilewatch.observe import _finish, _start, latest_index, write_event
from tilewatch.releases import RELEASES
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
        return tile_counts(a, b, compare(a, b), tiles)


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


def run_releases(conn: sqlite3.Connection, client, now: datetime, raw_dir: Path,
                 fetch_fn: Callable = fetch_releases, download_fn: Callable = download_release,
                 compare_pair_fn: Callable | None = None) -> ReleaseRunResult:
    raw_dir = Path(raw_dir)
    compare_pair_fn = compare_pair_fn or _Comparer()
    fetch = _start(conn, SOURCE, now)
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
    errors: list[str] = []

    downloaded = 0
    for r in cur:
        row = conn.execute("SELECT file_version FROM releases WHERE year=?", (r.year,)).fetchone()
        dest = raw_dir / f"{r.year}.zip"
        if row["file_version"] == r.version and dest.exists():
            continue
        try:
            sha, n = download_fn(client, r, dest)
        except SourceUnavailable as e:
            if not errors:  # one outage event per run, however many files failed
                write_event(conn, now, Event("source_unavailable", SOURCE, note=str(e)))
            errors.append(str(e))
            continue
        conn.execute("UPDATE releases SET file_version=?, file_sha256=?, polygons=? WHERE year=?",
                     (r.version, sha, n, r.year))
        downloaded += 1

    computed = 0
    tiles = latest_index(conn)
    if tiles is not None:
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
                counts = compare_pair_fn(old_zip, new_zip, old, new, outlines)
                _tx(conn, lambda old=old, new=new, counts=counts: _store_pair(conn, now, old, new, shas, th, counts))
            except Exception as e:  # noqa: BLE001 — a crash here must not stop the tile watch or the build
                errors.append(f"{old}→{new}: {e!r}")
                continue
            computed += 1

    error = "; ".join(errors) or None
    _finish(conn, fetch, now, not errors, error)
    return ReleaseRunResult(not errors, published, replaced, downloaded, computed, error)


def _store_pair(conn, now, old: str, new: str, shas: dict, th: str, counts: dict[str, dict[str, int]]) -> None:
    conn.execute("DELETE FROM pairs WHERE old=? AND new=?", (old, new))
    conn.execute("INSERT INTO pairs (old, new, method, old_sha256, new_sha256, tiles_hash, computed_at) "
                 "VALUES (?,?,?,?,?,?,?)", (old, new, METHOD_VERSION, shas[old], shas[new], th, iso(now)))
    for tile, c in counts.items():
        conn.execute(
            "INSERT INTO pair_tiles (old, new, tile, polygons_old, polygons_new, same, reshaped, added, removed, "
            "height_changed, max_zeroed, src_relabel, surf_zeroed, msl_zeroed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (old, new, tile, c["polygons_old"], c["polygons_new"], c["same"], c["reshaped"], c["added"],
             c["removed"], c["height_changed"], c["max_zeroed"], c["src_relabel"], c["surf_zeroed"],
             c["msl_zeroed"]))
