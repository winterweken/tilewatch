"""Data files the site is built from (web/public/data). Every file is replaced atomically."""
import json
import os
import sqlite3
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from tilewatch import config
from tilewatch.compare import COUNT_KEYS, METHOD_VERSION, OUTSIDE
from tilewatch.developments.build import tile_sites
from tilewatch.events import iso
from tilewatch.observe import last_good_obs, latest_index, served_in
from tilewatch.releases import edition_of, folder_year, known_years, latest_release, release_dates
from tilewatch.verdicts import FOOTPRINT, is_retrace, retrace_share, verdict

SOURCES = ("tile_index", "tile_files", "massing_releases", "applications", "lots")
VERDICTS = ("current", "unchanged", "redrawn", "stale", "unknown")
MAX_EVENTS = 500
MAX_TILE_EVENTS = 50


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    os.replace(tmp, path)


def _event(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "at": r["at"], "kind": r["kind"], "subject": r["subject"],
            "before": json.loads(r["before"]) if r["before"] else None,
            "after": json.loads(r["after"]) if r["after"] else None, "note": r["note"]}


def _file_view(conn, tile: str, fmt: str, url: str, dates, years: list[str],
               tile_pairs: dict, redrawn: set) -> tuple[dict, list[dict], dict]:
    o = last_good_obs(conn, tile, fmt)
    if o is not None and o.url != url:
        o = None  # the last good check was of an older link: it says nothing about the file at this one
    history = served_in(conn, tile, fmt, current=o)
    view = {
        "url": url,
        "checked": o is not None,
        "present": bool(o and o.present),
        "last_modified": iso(o.last_modified) if o else None,
        "size": o.size if o else None,
        "edition": edition_of(o.last_modified, dates) if o else None,
        "served_in": [h["folder_year"] for h in history if h["same_as_current"]],
    }
    v = verdict(view["edition"] if view["present"] else None, years, tile_pairs, redrawn)
    view["verdict"] = v["status"]
    view["changes_since"] = ({k: v["since"][k] for k in FOOTPRINT}
                             if v["status"] in ("stale", "unchanged") else None)
    return view, history, v


def _pair_counts(conn) -> dict[str, dict[tuple[str, str], dict[str, int]]]:
    """Every per-tile count that still describes the releases on disk, by tile, then by (old, new).

    A pair cut from an earlier copy of either release (the City replaced it and the recompute hasn't succeeded) or by an
    older method is left out, so the files that need it read "not known yet" rather than a verdict from stale counts.
    """
    out: dict[str, dict[tuple[str, str], dict[str, int]]] = {}
    rows = conn.execute(
        "SELECT pt.* FROM pair_tiles pt JOIN pairs p ON p.old = pt.old AND p.new = pt.new "
        "JOIN releases a ON a.year = p.old JOIN releases b ON b.year = p.new "
        "WHERE p.method = ? AND p.old_sha256 = a.file_sha256 AND p.new_sha256 = b.file_sha256 "
        "ORDER BY pt.old, pt.new", (METHOD_VERSION,))
    for r in rows:
        out.setdefault(r["tile"], {})[(r["old"], r["new"])] = {k: r[k] for k in COUNT_KEYS}
    return out


def _pair_totals(by_tile: dict) -> list[dict]:
    totals: dict[tuple[str, str], dict] = {}
    for tile, pairs in by_tile.items():
        for key, c in pairs.items():
            t = totals.setdefault(key, {"old": key[0], "new": key[1], **dict.fromkeys(FOOTPRINT, 0), "polygons_old": 0,
                                        "tiles_changed": 0, "outside_grid": dict.fromkeys(FOOTPRINT, 0)})
            for k in (*FOOTPRINT, "polygons_old"):
                t[k] += c[k]
            if tile == OUTSIDE:
                t["outside_grid"] = {k: c[k] for k in FOOTPRINT}
            elif any(c[k] for k in FOOTPRINT):
                t["tiles_changed"] += 1
    # A city-wide re-trace is marked, with the share that marks it: it never makes a file stale (see verdicts).
    for t in totals.values():
        share = retrace_share(t)
        t["redrawn_share"] = None if share is None else round(share, 4)
        t["redrawn"] = is_retrace(t)
    return [totals[k] for k in sorted(totals)]


def _status(conn, now: datetime) -> dict:
    sources, stale = {}, []
    for s in SOURCES:
        ok = conn.execute("SELECT MAX(finished_at) FROM fetches WHERE source=? AND ok=1", (s,)).fetchone()[0]
        tried = conn.execute("SELECT MAX(started_at) FROM fetches WHERE source=?", (s,)).fetchone()[0]
        sources[s] = {"last_success": ok, "last_attempt": tried}
        hours = config.STALE_AFTER_HOURS_BY_SOURCE.get(s, config.STALE_AFTER_HOURS)
        if ok is None or datetime.fromisoformat(ok) < now - timedelta(hours=hours):
            stale.append(s)
    return {"generated_at": iso(now), "sources": sources, "stale_sources": stale}


def export(conn: sqlite3.Connection, out_dir: Path, now: datetime) -> None:
    out_dir = Path(out_dir)
    tiles = latest_index(conn) or {}
    dates = release_dates(conn)
    years = known_years(conn)
    by_tile = _pair_counts(conn)
    pair_totals = _pair_totals(by_tile)
    redrawn = {(t["old"], t["new"]) for t in pair_totals if t["redrawn"]}
    sites_by_tile = tile_sites(conn, out_dir)
    coming_tiles = coming_sites = built_tiles = built_sites = 0
    features, skp_ed, dwg_ed, folders = [], Counter(), Counter(), Counter()
    skp_v, dwg_v = Counter(dict.fromkeys(VERDICTS, 0)), Counter(dict.fromkeys(VERDICTS, 0))
    for name in sorted(tiles):
        t = tiles[name]
        tile_pairs = by_tile.get(name, {})
        skp, skp_hist, skp_verdict = _file_view(conn, name, "skp", t.skp_url, dates, years, tile_pairs, redrawn)
        dwg, dwg_hist, dwg_verdict = _file_view(conn, name, "dwg", t.dwg_url, dates, years, tile_pairs, redrawn)
        skp_v[skp["verdict"]] += 1
        dwg_v[dwg["verdict"]] += 1
        folder = folder_year(t.skp_url)
        folders[folder] += 1
        skp_ed[skp["edition"] or "unknown"] += 1
        dwg_ed[dwg["edition"] or "unknown"] += 1
        rows = conn.execute("SELECT * FROM events WHERE subject=? ORDER BY id DESC LIMIT ?",
                            (name, MAX_TILE_EVENTS)).fetchall()
        events = [_event(r) for r in rows]
        sites = sites_by_tile.get(name, [])
        # "Changes coming": an open application that is not C of A, or a permit under construction (a sites file from
        # before permits has no `coming`: its non-C of A sites count). "Built since release": a recently built permit.
        coming = sum(1 for x in sites if x.get("coming", not x.get("cofa")))
        built = sum(1 for x in sites if x.get("built"))
        coming_tiles += coming > 0
        coming_sites += coming
        built_tiles += built > 0
        built_sites += built
        features.append({"type": "Feature", "geometry": t.outline,
                         "properties": {"name": name, "folder": folder, "skp": skp, "dwg": dwg,
                                        "event_count": len(events), "coming": coming,
                                        "built": built,
                                        # Footprints added, reshaped or removed in the tile, by the release that did it.
                                        "changes": {b: sum(c[k] for k in FOOTPRINT)
                                                    for (_, b), c in sorted(tile_pairs.items())}}})
        _write(out_dir / "tiles" / f"{name}.json",
               {"name": name, "folder": folder,
                "skp": {**skp, "history": skp_hist, "verdict": skp_verdict},
                "dwg": {**dwg, "history": dwg_hist, "verdict": dwg_verdict}, "events": events,
                "pairs": [{"old": a, "new": b, **c} for (a, b), c in sorted(tile_pairs.items())],
                "sites": sites})
    _write(out_dir / "tiles.geojson", {"type": "FeatureCollection", "features": features})
    rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (MAX_EVENTS,)).fetchall()
    _write(out_dir / "events.json", [_event(r) for r in rows])
    _write(out_dir / "summary.json", {
        "generated_at": iso(now),
        "folder": folders.most_common(1)[0][0] if folders else None,
        "tiles": len(tiles),
        "skp_by_edition": dict(sorted(skp_ed.items())),
        "dwg_by_edition": dict(sorted(dwg_ed.items())),
        "latest_release": latest_release(conn),
        "releases": [{"year": y, "published": dates[y].isoformat()} for y in years],
        "skp_by_verdict": {k: skp_v[k] for k in VERDICTS},
        "dwg_by_verdict": {k: dwg_v[k] for k in VERDICTS},
        "pairs": pair_totals,
        "developments": {"coming_tiles": coming_tiles, "coming_sites": coming_sites, "built_tiles": built_tiles,
                         "built_sites": built_sites},
    })
    _write(out_dir / "status.json", _status(conn, now))
