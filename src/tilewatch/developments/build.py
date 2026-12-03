"""Sites → blocks: status, height and its source, the massing cross-reference, and the developments tile file."""
import hashlib
import itertools
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import shapely

from tilewatch.compare import METHOD_VERSION, OUTSIDE, mercator, tile_of, to_lonlat
from tilewatch.developments import height, sites, status
from tilewatch.developments.store import current_applications
from tilewatch.events import iso
from tilewatch.observe import latest_index
from tilewatch.publish import clear_leftovers, commit_pair, stage_json, stderr_tail
from tilewatch.release_watch import pair_changes
from tilewatch.releases import known_years, release_dates
from tilewatch.sources.applications import Application
from tilewatch.sources.lots import Lots, read_lots

DESCRIPTION_MAX = 300
STEM = "developments"
# Bump when the tippecanoe options or the feature properties change, so the next run rebuilds unchanged sites.
# 2: dots only to z12 and blocks only from z13, nothing dropped (v1 thinned the city-view dots to almost none).
TILE_VERSION = 2
MIN_ZOOM, MAX_ZOOM, MAX_TILE_BYTES = 10, 16, 100_000
# Dots to this zoom, blocks after it; the map's DEV_BLOCK_MIN is DOTS_MAX + 1. No dropping: a tile over the byte cap
# fails the build (the last good file stays) rather than silently leaving sites off the map.
DOTS_MAX = 12
TORONTO = ZoneInfo("America/Toronto")
CLASSES = ("added", "reshaped", "removed")


@dataclass
class Site:
    site_id: int
    status: str
    cofa: bool
    shape: shapely.Geometry
    block: shapely.Geometry
    point_lonlat: tuple[float, float]
    tile: str
    height: float
    height_src: str
    height_from: str
    apps: list[dict]
    crossref: dict


@dataclass
class SitesResult:
    sites: list[Site]
    not_placed: int = 0
    outside_grid: int = 0
    hidden_expired: int = 0
    unknown_labels: list[str] = field(default_factory=list)


def _newest_first(apps: list[Application]) -> list[Application]:
    return sorted(apps, key=lambda a: (a.submit_date or date.min, a.rsn), reverse=True)


def _height(apps: list[Application], groups: list[str]) -> tuple[float, str, str]:
    """From the newest application stating one. C of A applications never set a height (a site of only those is
    3.2 m, not stated)."""
    candidates = [a for a, g in zip(apps, groups, strict=True) if g != status.COFA]
    for a in _newest_first(candidates):
        h = height.parse(a.description)
        if h.kind == "stated":
            return h.metres, f"stated: {h.metres:g} m", a.number
        if h.kind == "storeys":
            return h.metres, f"from {h.storeys} storeys × {height.STOREY_M:g} m", a.number
    return height.DEFAULT.metres, "not stated", ""


def _summary(a: Application) -> dict:
    d = a.description
    return {"number": a.number, "type": a.type_desc, "status": a.status_desc,
            "submitted": a.submit_date.isoformat() if a.submit_date else None, "milestone": a.milestone,
            "milestone_date": a.milestone_date.isoformat() if a.milestone_date else None, "address": a.address,
            "description": d if len(d) <= DESCRIPTION_MAX else d[:DESCRIPTION_MAX] + "…", "url": a.url}


class _Changes:
    """The stored pair changes, queried by shape and filtered by the release's publish date.

    Only pairs that still describe the releases on disk count (current method, both releases' current file hashes),
    the same rule the export uses for verdicts. A site whose chain of later pairs has a gap is "pending", never "no
    changes"."""

    def __init__(self, conn):
        self.dates = release_dates(conn)
        self.chain = list(itertools.pairwise(known_years(conn)))
        self.valid = {(r["old"], r["new"]) for r in conn.execute(
            "SELECT p.old, p.new FROM pairs p JOIN releases a ON a.year = p.old JOIN releases b ON b.year = p.new "
            "WHERE p.method = ? AND p.old_sha256 = a.file_sha256 AND p.new_sha256 = b.file_sha256",
            (METHOD_VERSION,))}
        valid_new = {new for _, new in self.valid}
        rows = [r for r in pair_changes(conn, date.min) if r[0] in valid_new]
        self.years = np.array([y for y, _, _ in rows], dtype=object)
        self.classes = np.array([c for _, c, _ in rows], dtype=object)
        self.tree = shapely.STRtree(np.array([g for _, _, g in rows], dtype=object))

    def crossref(self, shape: shapely.Geometry, submitted: date | None) -> dict:
        after = submitted or date.min
        needed = [(a, b) for a, b in self.chain if self.dates.get(b, date.min) > after]
        if not needed:
            return {"checked_against": None, "releases": []}
        missing = [b for a, b in needed if (a, b) not in self.valid]
        if missing:
            return {"checked_against": None, "releases": [], "pending": missing[0]}
        hits = self.tree.query(shape, predicate="intersects") if len(self.years) else np.array([], dtype=int)
        by_year: dict[str, dict[str, int]] = {}
        for i in hits:
            y = self.years[i]
            if self.dates.get(y, date.min) > after:
                by_year.setdefault(y, dict.fromkeys(CLASSES, 0))[self.classes[i]] += 1
        return {"checked_against": needed[-1][1],
                "releases": [{"year": y, **by_year[y]} for y in sorted(by_year)]}


def sites_from(conn, lots: Lots, today: date) -> SitesResult:
    listed = current_applications(conn)
    open_apps = {rsn: (a, g) for rsn, (a, g) in listed.items()
                 if status.is_shown(g, a.status_desc, a.submit_date, today)}
    result = SitesResult([])
    result.hidden_expired = sum(1 for a, g in listed.values()
                                if g != status.LEFT_OUT and status.is_expired(a.status_desc, a.submit_date, today))
    result.unknown_labels = sorted({a.status_desc for a, _ in open_apps.values() if not status.is_known(a.status_desc)})

    owners, pts = [], []
    for rsn, (a, _) in sorted(open_apps.items()):
        for p in a.points:
            owners.append(rsn)
            pts.append(p)
    xy = mercator({"type": "MultiPoint", "coordinates": pts}) if pts else None
    points = np.array(shapely.get_parts(xy), dtype=object) if xy is not None else np.array([], dtype=object)
    matched = sites.match_lots(points, lots)
    app_lots: dict[int, set[int]] = {}
    for rsn, lot in zip(owners, matched, strict=True):
        if lot >= 0:
            app_lots.setdefault(rsn, set()).add(int(lot))
    result.not_placed = len(open_apps) - len(app_lots)

    index = latest_index(conn) or {}
    outlines = {n: t.outline for n, t in index.items()}
    changes = _Changes(conn)
    for i, (rsns, lot_set) in enumerate(sites.merge(app_lots), start=1):
        apps = [open_apps[r][0] for r in rsns]
        groups = [open_apps[r][1] for r in rsns]
        cofa = all(g == status.COFA for g in groups)
        shape = shapely.union_all(lots.geoms[sorted(lot_set)])
        block = sites.inscribed_rect(shape)
        lon, lat = to_lonlat(shapely.get_coordinates(shapely.point_on_surface(block)))[0]
        tile = str(tile_of(np.array([block], dtype=object), outlines)[0])
        if tile == OUTSIDE:
            result.outside_grid += 1
        h, src, src_from = _height(apps, groups)
        newest = _newest_first(apps)
        result.sites.append(Site(
            site_id=i, status=status.site_status(groups), cofa=cofa, shape=shape, block=block,
            point_lonlat=(float(lon), float(lat)), tile=tile, height=h, height_src=src, height_from=src_from,
            apps=[_summary(a) for a in newest], crossref=changes.crossref(shape, newest[0].submit_date)))
    return result



@dataclass
class DevResult:
    status: str  # "built" | "unchanged" | "no_lots" | "failed"
    sites: int = 0
    error: str | None = None


def _line(geometry, properties: dict, zooms: dict) -> str:
    return json.dumps({"type": "Feature", "tippecanoe": zooms, "geometry": geometry, "properties": properties},
                      separators=(",", ":"), sort_keys=True)


def _features(s: Site) -> tuple[str, str]:
    """One block (polygon, everything the popup needs) and one dot (point, for the city view) per site."""
    block = json.loads(shapely.to_geojson(shapely.transform(s.block, to_lonlat)))
    b = _line(block, {"site_id": s.site_id, "status": s.status, "cofa": s.cofa, "height": s.height,
                      "height_src": s.height_src, "height_from": s.height_from,
                      "apps": json.dumps(s.apps, separators=(",", ":")),
                      "crossref": json.dumps(s.crossref, separators=(",", ":"))}, {"minzoom": DOTS_MAX + 1})
    d = _line({"type": "Point", "coordinates": list(s.point_lonlat)},
              {"site_id": s.site_id, "status": s.status, "cofa": s.cofa}, {"maxzoom": DOTS_MAX})
    return b, d


def _entry(s: Site) -> dict:
    lon, lat = s.point_lonlat
    return {"site_id": s.site_id, "status": s.status, "cofa": s.cofa, "height": s.height,
            "height_src": s.height_src, "numbers": [a["number"] for a in s.apps],
            "address": s.apps[0]["address"] if s.apps else "", "at": f"{lon:.6f},{lat:.6f},17",
            "crossref": s.crossref}


def _sidecar(r: SitesResult, sha: str, built_at: str) -> dict:
    by_status = dict.fromkeys((status.UNDER_REVIEW, status.APPROVED, status.APPEALED, status.COFA), 0)
    for s in r.sites:
        by_status[s.status] += 1
    return {"version": TILE_VERSION, "content_sha256": sha, "built_at": built_at, "sites": len(r.sites),
            "by_status": by_status, "with_massing_changes": sum(1 for s in r.sites if s.crossref["releases"]),
            "not_placed": r.not_placed, "outside_grid": r.outside_grid, "hidden_expired": r.hidden_expired,
            "unknown_labels": r.unknown_labels, "status_lists": status.lists(),
            "cofa_types": sorted(status.COFA_TYPES)}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def build_developments(conn, lots_path: Path | None, work_parent: Path, out_dir: Path, now: datetime,
                       run_fn=subprocess.run, read_fn=read_lots) -> DevResult:
    """developments.pmtiles (layers `blocks` and `dots`), developments.json and developments.sites.json, committed
    together. Rebuilt only when the features' hash or TILE_VERSION differ from the sidecar, or a file is missing."""
    if lots_path is None:
        return DevResult("no_lots")
    pmtiles, sidecar, sites_json = out_dir / f"{STEM}.pmtiles", out_dir / f"{STEM}.json", out_dir / f"{STEM}.sites.json"
    clear_leftovers(out_dir, STEM)
    try:
        r = sites_from(conn, read_fn(lots_path), now.astimezone(TORONTO).date())
        blocks, dots = zip(*(_features(s) for s in r.sites), strict=True) if r.sites else ((), ())
        blocks, dots = sorted(blocks), sorted(dots)
        # Each site's tile is in the hash too: a tile-index change can move a site without changing its block.
        tiles = sorted(f"{x.site_id}:{x.tile}" for x in r.sites)
        sha = hashlib.sha256("\n".join([*blocks, "--", *dots, "--", *tiles]).encode()).hexdigest()
        old = _read_json(sidecar)
        if (isinstance(old, dict) and old.get("version") == TILE_VERSION and old.get("content_sha256") == sha
                and pmtiles.exists() and sites_json.exists()):
            side = _sidecar(r, sha, old.get("built_at", iso(now)))
            if side != old:  # same blocks, new counts (say an application that was not placed)
                commit_side = stage_json(sidecar, side)
                commit_side.replace(sidecar)
            return DevResult("unchanged", len(r.sites))
        out_dir.mkdir(parents=True, exist_ok=True)
        work_parent.mkdir(parents=True, exist_ok=True)
        # The work folder lives in the state dir, never in the published data dir.
        work = Path(tempfile.mkdtemp(prefix=f"{STEM}-", dir=work_parent))
        tmp_pmtiles = out_dir / f"{STEM}.tmp.pmtiles"
        try:
            files = {"blocks": work / "blocks.geojsonl", "dots": work / "dots.geojsonl"}
            files["blocks"].write_text("".join(b + "\n" for b in blocks))
            files["dots"].write_text("".join(d + "\n" for d in dots))
            cmd = ["tippecanoe", "-o", str(tmp_pmtiles), "-t", str(work), f"-Z{MIN_ZOOM}", f"-z{MAX_ZOOM}",
                   f"--maximum-tile-bytes={MAX_TILE_BYTES}", "-r1", "-P", "--force", "-q"]
            for name, f in files.items():
                cmd += ["-L", f"{name}:{f}"]
            run_fn(cmd, check=True, capture_output=True)
            by_tile: dict[str, list[dict]] = {}
            for s in r.sites:
                by_tile.setdefault(s.tile, []).append(_entry(s))
            tmp_sites = stage_json(sites_json, by_tile)
            tmp_side = stage_json(sidecar, _sidecar(r, sha, iso(now)))
            commit_pair(tmp_pmtiles, pmtiles, tmp_side, sidecar, extra=((tmp_sites, sites_json),))
        finally:
            shutil.rmtree(work, ignore_errors=True)
            for p in (tmp_pmtiles, sidecar.with_name(sidecar.name + ".tmp"),
                      sites_json.with_name(sites_json.name + ".tmp")):
                p.unlink(missing_ok=True)
        return DevResult("built", len(r.sites))
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return DevResult("failed", 0, f"{type(e).__name__}: {e}{stderr_tail(e)}")


def tile_sites(conn, out_dir: Path) -> dict[str, list[dict]]:
    """The last build's sites grouped by tile (no geometry), or {} before the first build. `conn` is unused today;
    it keeps the export's call shape the same as the other readers."""
    data = _read_json(out_dir / f"{STEM}.sites.json")
    return data if isinstance(data, dict) else {}
