"""Sites → blocks: status, height and its source, the massing cross-reference, and the developments tile file.

Applications and permits are both lot owners and merge into sites by shared lots (permits design: Sites). A recently
built permit whose own lot shows an added or reshaped footprint in a release published after its issue date leaves the
layer before the merge (permits design: In a massing release); what remains of its site is drawn as usual.
"""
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
from tilewatch.developments import height, permit_store, sites, status
from tilewatch.developments.placement import place
from tilewatch.developments.store import current_applications
from tilewatch.events import iso
from tilewatch.observe import latest_index
from tilewatch.publish import clear_leftovers, commit_pair, stage_json, stderr_tail
from tilewatch.release_watch import pair_changes
from tilewatch.releases import known_years, release_dates
from tilewatch.sources.address_points import AddressPoints, read_address_points
from tilewatch.sources.applications import Application
from tilewatch.sources.lots import Lots, read_lots
from tilewatch.sources.permits import Permit

DESCRIPTION_MAX = 300
STEM = "developments"
# Bump when the tippecanoe options or the feature properties change, so the next run rebuilds unchanged sites.
# 2: dots only to z12 and blocks only from z13, nothing dropped (v1 thinned the city-view dots to almost none).
# 3: permits (under construction, recently built) and the `permits` block property.
TILE_VERSION = 3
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
    permits: list[dict] = field(default_factory=list)
    built: bool = False   # holds a recently built permit (the "built since release" badge)
    coming: bool = False  # holds an open application that is not C of A, or a permit under construction


@dataclass
class SitesResult:
    sites: list[Site]
    not_placed: int = 0
    outside_grid: int = 0
    hidden_expired: int = 0
    unknown_labels: list[str] = field(default_factory=list)
    permits_not_placed: int = 0
    aged_out: int = 0
    in_release: int = 0
    moves: list[tuple[str, str, str]] = field(default_factory=list)  # (permit number, release year, address)
    unknown_permit_labels: dict[str, list[str]] = field(default_factory=lambda: {"work": [], "status": []})


def _newest_first(apps: list[Application]) -> list[Application]:
    return sorted(apps, key=lambda a: (a.submit_date or date.min, a.rsn), reverse=True)


def _height(apps: list[Application], groups: list[str]) -> tuple[float, str, str] | None:
    """From the newest application stating one; else None. C of A applications never set a height."""
    candidates = [a for a, g in zip(apps, groups, strict=True) if g != status.COFA]
    for a in _newest_first(candidates):
        h = height.parse(a.description)
        if h.kind == "stated":
            return h.metres, f"stated: {h.metres:g} m", a.number
        if h.kind == "storeys":
            return h.metres, f"from {h.storeys} storeys × {height.STOREY_M:g} m", a.number
    return None


def _summary(a: Application) -> dict:
    d = a.description
    return {"number": a.number, "type": a.type_desc, "status": a.status_desc,
            "submitted": a.submit_date.isoformat() if a.submit_date else None, "milestone": a.milestone,
            "milestone_date": a.milestone_date.isoformat() if a.milestone_date else None, "address": a.address,
            "description": _cut(d), "url": a.url}


def _cut(d: str) -> str:
    return d if len(d) <= DESCRIPTION_MAX else d[:DESCRIPTION_MAX] + "…"


def _permit_summary(p: Permit) -> dict:
    return {"number": p.number, "work": p.work, "structure": p.structure_type, "status": p.status,
            "issued": p.issued.isoformat() if p.issued else None,
            "completed": p.completed.isoformat() if p.completed else None, "address": permit_store.address(p),
            "description": _cut(p.description)}


def _newest_permits(ps: list[Permit]) -> list[Permit]:
    return sorted(ps, key=lambda p: (p.issued or date.min, p.number), reverse=True)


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

    def in_release(self, shape: shapely.Geometry, issued: date | None) -> str | None:
        """The earliest release published after `issued` with an added or reshaped footprint on the shape, from
        valid pairs only. A release still to be compared keeps the permit (None)."""
        c = self.crossref(shape, issued)
        if "pending" in c:
            return None
        return next((r["year"] for r in c["releases"] if r["added"] or r["reshaped"]), None)


def _points(lonlats: list) -> np.ndarray:
    if not lonlats:
        return np.array([], dtype=object)
    return np.array(shapely.get_parts(mercator({"type": "MultiPoint", "coordinates": lonlats})), dtype=object)


def _permit_lots(conn, lots: Lots, ap: AddressPoints | None, changes: "_Changes", result: SitesResult,
                 ) -> tuple[dict[str, Permit], dict[str, str], dict[tuple[str, int | str], set[int]]]:
    """The drawn permits, their stages and their lots, after the release exit. Fills the permit counts and moves."""
    drawn = {n: (p, st) for n, (p, st, moved) in permit_store.current_permits(conn).items() if moved is None}
    if ap is None:
        result.permits_not_placed = len(drawn)
        return {}, {}, {}
    placed, _ = place({n: p for n, (p, _) in drawn.items()}, ap)
    numbers = sorted(placed)
    matched = sites.match_lots(np.array([placed[n] for n in numbers], dtype=object), lots)
    out: dict[tuple[str, int | str], set[int]] = {}
    for n, lot in zip(numbers, matched, strict=True):
        if lot < 0:
            continue
        p, st = drawn[n]
        if st == status.RECENTLY_BUILT:
            year = changes.in_release(lots.geoms[int(lot)], p.issued)
            if year is not None:
                result.moves.append((n, year, permit_store.address(p)))
                continue
        out[("p", n)] = {int(lot)}
    moved = {n for n, _, _ in result.moves}
    result.permits_not_placed = len(drawn) - len(out) - len(moved)
    return ({n: drawn[n][0] for _, n in out}, {n: drawn[n][1] for _, n in out}, out)


def sites_from(conn, lots: Lots, ap: AddressPoints | None, today: date) -> SitesResult:
    listed = current_applications(conn)
    open_apps = {rsn: (a, g) for rsn, (a, g) in listed.items()
                 if status.is_shown(g, a.status_desc, a.submit_date, today)}
    result = SitesResult([])
    result.hidden_expired = sum(1 for a, g in listed.values()
                                if g != status.LEFT_OUT and status.is_expired(a.status_desc, a.submit_date, today))
    result.unknown_labels = sorted({a.status_desc for a, _ in open_apps.values() if not status.is_known(a.status_desc)})
    result.aged_out = permit_store.aged_out(conn)
    result.unknown_permit_labels = permit_store.unknown_labels(conn)

    owners, pts = [], []
    for rsn, (a, _) in sorted(open_apps.items()):
        for p in a.points:
            owners.append(rsn)
            pts.append(p)
    matched = sites.match_lots(_points(pts), lots)
    owner_lots: dict[tuple[str, int | str], set[int]] = {}
    for rsn, lot in zip(owners, matched, strict=True):
        if lot >= 0:
            owner_lots.setdefault(("a", rsn), set()).add(int(lot))
    result.not_placed = len(open_apps) - len(owner_lots)

    changes = _Changes(conn)
    permits, stages, permit_lots = _permit_lots(conn, lots, ap, changes, result)
    owner_lots.update(permit_lots)
    result.in_release = permit_store.in_release_count(conn) + len(result.moves)

    index = latest_index(conn) or {}
    outlines = {n: t.outline for n, t in index.items()}
    for i, (group_owners, lot_set) in enumerate(sites.merge(owner_lots), start=1):
        rsns = sorted(k for kind, k in group_owners if kind == "a")
        numbers = sorted(k for kind, k in group_owners if kind == "p")
        apps = [open_apps[r][0] for r in rsns]
        app_groups = [open_apps[r][1] for r in rsns]
        ps = _newest_permits([permits[n] for n in numbers])
        groups = app_groups + [stages[p.number] for p in ps]
        shape = shapely.union_all(lots.geoms[sorted(lot_set)])
        block = sites.inscribed_rect(shape)
        lon, lat = to_lonlat(shapely.get_coordinates(shapely.point_on_surface(block)))[0]
        tile = str(tile_of(np.array([block], dtype=object), outlines)[0])
        if tile == OUTSIDE:
            result.outside_grid += 1
        ground = float(block.area / sites._scale(shapely.centroid(block).y) ** 2)
        # Stated heights (permits, then applications) come before the floor-area estimate, then the default.
        h = (height.permit_stated_height(ps) or _height(apps, app_groups)
             or height.permit_floor_area_height(ps, ground) or (height.DEFAULT.metres, "not stated", ""))
        newest = _newest_first(apps)
        # The cross-reference counts from the newest application's submission; a permit-only site from its newest
        # permit's issue date.
        since = newest[0].submit_date if newest else ps[0].issued
        result.sites.append(Site(
            site_id=i, status=status.site_status(groups), cofa=all(g == status.COFA for g in groups), shape=shape,
            block=block, point_lonlat=(float(lon), float(lat)), tile=tile, height=h[0], height_src=h[1],
            height_from=h[2], apps=[_summary(a) for a in newest], crossref=changes.crossref(shape, since),
            permits=[_permit_summary(p) for p in ps],
            built=any(stages[p.number] == status.RECENTLY_BUILT for p in ps),
            coming=any(g != status.COFA for g in app_groups)
            or any(stages[p.number] == status.UNDER_CONSTRUCTION for p in ps)))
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
                      "permits": json.dumps(s.permits, separators=(",", ":")),
                      "crossref": json.dumps(s.crossref, separators=(",", ":"))}, {"minzoom": DOTS_MAX + 1})
    d = _line({"type": "Point", "coordinates": list(s.point_lonlat)},
              {"site_id": s.site_id, "status": s.status, "cofa": s.cofa}, {"maxzoom": DOTS_MAX})
    return b, d


def _entry(s: Site) -> dict:
    lon, lat = s.point_lonlat
    return {"site_id": s.site_id, "status": s.status, "cofa": s.cofa, "height": s.height,
            "height_src": s.height_src, "numbers": [a["number"] for a in s.apps],
            "permits": [p["number"] for p in s.permits], "built": s.built, "coming": s.coming,
            "address": (s.apps or s.permits)[0]["address"] if (s.apps or s.permits) else "",
            "at": f"{lon:.6f},{lat:.6f},17", "crossref": s.crossref}


def _sidecar(r: SitesResult, sha: str, built_at: str) -> dict:
    by_status = dict.fromkeys((status.UNDER_CONSTRUCTION, status.RECENTLY_BUILT, status.UNDER_REVIEW,
                               status.APPROVED, status.APPEALED, status.COFA), 0)
    for s in r.sites:
        by_status[s.status] += 1
    return {"version": TILE_VERSION, "content_sha256": sha, "built_at": built_at, "sites": len(r.sites),
            "by_status": by_status, "with_massing_changes": sum(1 for s in r.sites if s.crossref["releases"]),
            "not_placed": r.not_placed, "outside_grid": r.outside_grid, "hidden_expired": r.hidden_expired,
            "unknown_labels": r.unknown_labels, "status_lists": status.lists(),
            "built_since_release": sum(1 for s in r.sites if s.built), "in_release": r.in_release,
            "aged_out": r.aged_out, "permits_not_placed": r.permits_not_placed,
            "unknown_permit_labels": r.unknown_permit_labels,
            "cofa_types": sorted(status.COFA_TYPES)}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def build_developments(conn, lots_path: Path | None, address_path: Path | None, work_parent: Path, out_dir: Path,
                       now: datetime, run_fn=subprocess.run, read_fn=read_lots,
                       read_addr_fn=read_address_points) -> DevResult:
    """developments.pmtiles (layers `blocks` and `dots`), developments.json and developments.sites.json, committed
    together. Rebuilt only when the features' hash or TILE_VERSION differ from the sidecar, or a file is missing.

    Without an address point file the permits are left off and counted as not placed; applications still build.
    Permits that moved into a release are recorded after a good or unchanged build (the move is a fact either way)."""
    if lots_path is None:
        return DevResult("no_lots")
    pmtiles, sidecar, sites_json = out_dir / f"{STEM}.pmtiles", out_dir / f"{STEM}.json", out_dir / f"{STEM}.sites.json"
    clear_leftovers(out_dir, STEM)
    try:
        ap = read_addr_fn(address_path) if address_path is not None else None
        r = sites_from(conn, read_fn(lots_path), ap, now.astimezone(TORONTO).date())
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
            permit_store.mark_in_release(conn, now, r.moves)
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
        permit_store.mark_in_release(conn, now, r.moves)
        return DevResult("built", len(r.sites))
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return DevResult("failed", 0, f"{type(e).__name__}: {e}{stderr_tail(e)}")


def tile_sites(conn, out_dir: Path) -> dict[str, list[dict]]:
    """The last build's sites grouped by tile (no geometry), or {} before the first build. `conn` is unused today;
    it keeps the export's call shape the same as the other readers."""
    data = _read_json(out_dir / f"{STEM}.sites.json")
    return data if isinstance(data, dict) else {}
