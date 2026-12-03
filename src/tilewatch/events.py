"""Change events: pure comparisons of one observation with the last good one (design: Change detection)."""
from dataclasses import dataclass, field
from datetime import UTC, datetime

from tilewatch.sources.applications import Application
from tilewatch.sources.massing import ReleaseResource
from tilewatch.sources.tile_files import FileObs
from tilewatch.sources.tile_index import TileRecord

KINDS = ("tracking_started", "source_unavailable", "tile_added", "no_longer_listed",
         "tile_link_moved", "tile_file_changed", "file_no_longer_served", "file_served_again",
         "release_published", "release_replaced", "application_added", "application_status_changed",
         "application_no_longer_listed", "permit_issued", "permit_completed", "permit_no_longer_listed",
         "site_in_release")


@dataclass
class Event:
    kind: str
    subject: str
    before: dict | None = None
    after: dict | None = None
    note: str = field(default="")


def iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _links(t: TileRecord) -> dict:
    return {"skp_url": t.skp_url, "dwg_url": t.dwg_url}


def diff_index(prev: dict[str, TileRecord] | None, cur: dict[str, TileRecord]) -> list[Event]:
    """Tiles added, no longer listed, or whose download links moved. None for prev means a first run."""
    if prev is None:
        return []
    out = []
    for name in sorted(cur.keys() - prev.keys()):
        out.append(Event("tile_added", name, None, _links(cur[name])))
    for name in sorted(prev.keys() - cur.keys()):
        out.append(Event("no_longer_listed", name, _links(prev[name]), None,
                         "The City's tile index no longer lists this tile."))
    for name in sorted(prev.keys() & cur.keys()):
        a, b = _links(prev[name]), _links(cur[name])
        if a != b:
            out.append(Event("tile_link_moved", name, a, b))
    return out


def file_view(fmt: str, o: FileObs) -> dict:
    return {"format": fmt, "url": o.url, "present": o.present, "last_modified": iso(o.last_modified),
            "size": o.size, "etag": o.etag}


def _differs(a, b) -> bool:
    return a is not None and b is not None and a != b


def diff_file(tile: str, fmt: str, prev: FileObs | None, cur: FileObs) -> list[Event]:
    """Compare a file's new observation with its last good one. Errors and first sightings say nothing."""
    if cur.error is not None or prev is None or prev.error is not None:
        return []
    if prev.present and not cur.present:
        return [Event("file_no_longer_served", tile, file_view(fmt, prev), file_view(fmt, cur))]
    if not prev.present and cur.present:
        return [Event("file_served_again", tile, file_view(fmt, prev), file_view(fmt, cur))]
    if not cur.present:
        return []
    changed = (_differs(prev.last_modified, cur.last_modified) or _differs(prev.size, cur.size)
               or _differs(prev.etag, cur.etag))
    return [Event("tile_file_changed", tile, file_view(fmt, prev), file_view(fmt, cur))] if changed else []


def release_subject(year: str) -> str:
    return f"{year} release"


def _entry(last_modified: str, size: int | None) -> dict:
    return {"last_modified": last_modified, "size": size}


def diff_releases(prev: dict[str, dict] | None, cur: list[ReleaseResource]) -> list[Event]:
    """Releases published, replaced (catalogue date or size changed) or no longer listed. None for prev: first run.

    prev holds the stored rows by year (ckan_last_modified, size, listed). A download's own headers never count.
    """
    if prev is None:
        return []
    now = {r.year: r for r in cur}
    out = []
    for year in sorted(now):
        r = now[year]
        p = prev.get(year)
        if p is None or not p["listed"]:
            out.append(Event("release_published", release_subject(year), None,
                             {**_entry(iso(r.last_modified), r.size), "url": r.url},
                             "" if p is None else "Listed again by the City."))
    for year in sorted(set(prev) - set(now)):
        if prev[year]["listed"]:
            out.append(Event("no_longer_listed", release_subject(year), _entry(prev[year]["ckan_last_modified"],
                                                                                prev[year]["size"]), None,
                             "The City's catalogue no longer lists this release."))
    for year in sorted(now):
        r, p = now[year], prev.get(year)
        if p is not None and p["listed"] and (p["ckan_last_modified"] != iso(r.last_modified) or p["size"] != r.size):
            out.append(Event("release_replaced", release_subject(year), _entry(p["ckan_last_modified"], p["size"]),
                             _entry(iso(r.last_modified), r.size)))
    return out


def app_at(points) -> str | None:
    """A map link's place for an application: its first point, at street zoom."""
    if not points:
        return None
    lon, lat = points[0]
    return f"{lon:.6f},{lat:.6f},17"


def _app_view(record: dict, group: str) -> dict:
    return {"status": record["status_desc"], "group": group, "address": record["address"],
            "at": app_at(record["points"])}


def diff_applications(prev: dict[int, dict] | None, cur: dict[int, tuple[Application, str]]) -> list[Event]:
    """Applications added (or listed again), whose status group changed, or no longer listed. None: first run.

    prev maps rsn to the stored {"record", "status_group", "listed"}; cur maps rsn to (application, group). A label
    change within one group is not an event.
    """
    if prev is None:
        return []
    out = []
    for rsn in sorted(cur):
        a, g = cur[rsn]
        p = prev.get(rsn)
        if p is None or not p["listed"]:
            out.append(Event("application_added", a.number, None, _app_view(a.as_record(), g),
                             "" if p is None else "Listed again by the City."))
    for rsn in sorted(cur):
        a, g = cur[rsn]
        p = prev.get(rsn)
        if p is not None and p["listed"] and p["status_group"] != g:
            out.append(Event("application_status_changed", a.number, _app_view(p["record"], p["status_group"]),
                             _app_view(a.as_record(), g)))
    for rsn in sorted(prev.keys() - cur.keys()):
        p = prev[rsn]
        if p["listed"]:
            out.append(Event("application_no_longer_listed", p["record"]["number"],
                             _app_view(p["record"], p["status_group"]), None,
                             "The City's applications map no longer lists this application."))
    return out


DRAWN = ("under_construction", "recently_built")


def diff_permits(prev: dict[str, dict], cur: dict[str, tuple[dict, str | None]]) -> list[Event]:
    """Permits issued, completed, or no longer listed. Only permits with a drawn stage produce events.

    prev maps number to the stored {"view", "stage", "listed"}; cur maps number to (view, stage). A view is the
    small dict the changelog shows (address, status, work).
    """
    out = []
    for n in sorted(cur):
        view, st = cur[n]
        p = prev.get(n)
        before = p["stage"] if p is not None and p["listed"] else None
        if st == before or st not in DRAWN:
            continue
        kind = "permit_issued" if st == "under_construction" else "permit_completed"
        out.append(Event(kind, n, p["view"] if p is not None else None, view))
    for n in sorted(prev.keys() - cur.keys()):
        p = prev[n]
        if p["listed"] and p["stage"] in DRAWN:
            out.append(Event("permit_no_longer_listed", n, p["view"], None,
                             "Neither City permit table lists this permit any more."))
    return out
