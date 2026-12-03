"""Data files the site is built from (web/public/data). Every file is replaced atomically."""
import json
import os
import sqlite3
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from tilewatch import config
from tilewatch.events import iso
from tilewatch.observe import last_good_obs, latest_index, served_in
from tilewatch.releases import edition_of, folder_year, release_dates

SOURCES = ("tile_index", "tile_files")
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


def _file_view(conn, tile: str, fmt: str, url: str, dates) -> tuple[dict, list[dict]]:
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
    return view, history


def _status(conn, now: datetime) -> dict:
    sources, stale = {}, []
    for s in SOURCES:
        ok = conn.execute("SELECT MAX(finished_at) FROM fetches WHERE source=? AND ok=1", (s,)).fetchone()[0]
        tried = conn.execute("SELECT MAX(started_at) FROM fetches WHERE source=?", (s,)).fetchone()[0]
        sources[s] = {"last_success": ok, "last_attempt": tried}
        if ok is None or datetime.fromisoformat(ok) < now - timedelta(hours=config.STALE_AFTER_HOURS):
            stale.append(s)
    return {"generated_at": iso(now), "sources": sources, "stale_sources": stale}


def export(conn: sqlite3.Connection, out_dir: Path, now: datetime) -> None:
    out_dir = Path(out_dir)
    tiles = latest_index(conn) or {}
    dates = release_dates(conn)
    features, skp_ed, dwg_ed, folders = [], Counter(), Counter(), Counter()
    for name in sorted(tiles):
        t = tiles[name]
        skp, skp_hist = _file_view(conn, name, "skp", t.skp_url, dates)
        dwg, dwg_hist = _file_view(conn, name, "dwg", t.dwg_url, dates)
        folder = folder_year(t.skp_url)
        folders[folder] += 1
        skp_ed[skp["edition"] or "unknown"] += 1
        dwg_ed[dwg["edition"] or "unknown"] += 1
        rows = conn.execute("SELECT * FROM events WHERE subject=? ORDER BY id DESC LIMIT ?",
                            (name, MAX_TILE_EVENTS)).fetchall()
        events = [_event(r) for r in rows]
        features.append({"type": "Feature", "geometry": t.outline,
                         "properties": {"name": name, "folder": folder, "skp": skp, "dwg": dwg,
                                        "event_count": len(events)}})
        _write(out_dir / "tiles" / f"{name}.json",
               {"name": name, "folder": folder, "skp": {**skp, "history": skp_hist},
                "dwg": {**dwg, "history": dwg_hist}, "events": events})
    _write(out_dir / "tiles.geojson", {"type": "FeatureCollection", "features": features})
    rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (MAX_EVENTS,)).fetchall()
    _write(out_dir / "events.json", [_event(r) for r in rows])
    _write(out_dir / "summary.json", {
        "generated_at": iso(now),
        "folder": folders.most_common(1)[0][0] if folders else None,
        "tiles": len(tiles),
        "skp_by_edition": dict(sorted(skp_ed.items())),
        "dwg_by_edition": dict(sorted(dwg_ed.items())),
    })
    _write(out_dir / "status.json", _status(conn, now))
