"""Sites → blocks: status, height and its source, the massing cross-reference, and the developments tile file."""
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import shapely

from tilewatch.compare import OUTSIDE, mercator, tile_of, to_lonlat
from tilewatch.developments import height, sites, status
from tilewatch.developments.store import current_applications
from tilewatch.observe import latest_index
from tilewatch.release_watch import pair_changes
from tilewatch.releases import latest_release, release_dates
from tilewatch.sources.applications import Application
from tilewatch.sources.lots import Lots

DESCRIPTION_MAX = 300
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
    """The stored pair changes, queried by shape and filtered by the release's publish date."""

    def __init__(self, conn):
        self.dates = release_dates(conn)
        rows = pair_changes(conn, date.min)
        self.years = np.array([y for y, _, _ in rows], dtype=object)
        self.classes = np.array([c for _, c, _ in rows], dtype=object)
        self.tree = shapely.STRtree(np.array([g for _, _, g in rows], dtype=object))
        self.latest = latest_release(conn)

    def crossref(self, shape: shapely.Geometry, submitted: date | None) -> dict:
        after = submitted or date.min
        latest_date = self.dates.get(self.latest)
        if latest_date is None or latest_date <= after:
            return {"checked_against": None, "releases": []}
        hits = self.tree.query(shape, predicate="intersects") if len(self.years) else np.array([], dtype=int)
        by_year: dict[str, dict[str, int]] = {}
        for i in hits:
            y = self.years[i]
            if self.dates.get(y, date.min) > after:
                by_year.setdefault(y, dict.fromkeys(CLASSES, 0))[self.classes[i]] += 1
        return {"checked_against": self.latest,
                "releases": [{"year": y, **by_year[y]} for y in sorted(by_year)]}


def sites_from(conn, lots: Lots, today: date) -> SitesResult:
    listed = current_applications(conn)
    open_apps = {rsn: (a, g) for rsn, (a, g) in listed.items() if status.is_open(g, a.submit_date, today)}
    result = SitesResult([])
    result.hidden_expired = sum(1 for a, g in listed.values()
                                if g == status.APPROVED and not status.is_open(g, a.submit_date, today))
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

