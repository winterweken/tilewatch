"""Change events: pure comparisons of one observation with the last good one (design: Change detection)."""
from dataclasses import dataclass, field
from datetime import UTC, datetime

from tilewatch.sources.tile_files import FileObs
from tilewatch.sources.tile_index import TileRecord

KINDS = ("tracking_started", "source_unavailable", "tile_added", "no_longer_listed",
         "tile_link_moved", "tile_file_changed", "file_no_longer_served", "file_served_again")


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
