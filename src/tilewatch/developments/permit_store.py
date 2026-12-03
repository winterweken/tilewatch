"""The nightly permits step: fetch both tables, set each permit's stage, record events, keep the base record.

A failed fetch writes one source_unavailable event and touches nothing else. The first good fetch is a silent
baseline: one tracking_started event for permits. Only permits with a drawn stage produce events.
"""
import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from tilewatch import config, releases
from tilewatch.developments.permits import KNOWN_STATUSES, stage
from tilewatch.events import Event, diff_permits, iso
from tilewatch.observe import _finish, _start, write_event
from tilewatch.release_watch import _tx
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import _retry
from tilewatch.sources.permits import SEARCH_URL, SOURCE, Permit, fetch_permits

TORONTO = ZoneInfo("America/Toronto")
DRAWN = ("under_construction", "recently_built")
LABELS_SOURCE = "permit_labels"
LABELS_EVERY = timedelta(days=30)
LABELS_MAX_PAGES = 40
# Every WORK value in both tables on 2026-12-03. A value outside this list is shown on the methods page, so a renamed
# work type is seen instead of silently dropping out of the filter.
KNOWN_WORK = frozenset({
    "", "Accessory Building(s)", "Accessory Structure", "Addition", "Addition to Existing Building", "Addition(s)",
    "Addition/Alteration to Existing Building", "Air Conditioning: SFD/Semi/TH", "Alter: Add on /Ductwork",
    "Alter: Boiler/Furnace/AC Replacement", "Alteration to Existing Building", "Alternative Solution",
    "Back Water Valve (Sewer only)", "Backflow Prevention Devices (Water only)", "Balcony/Guard Repairs",
    "Boiler/Furnace: SFD/Semi/TH", "Building Permit", "Building Permit Related (DR)", "Building Permit Related(FS)",
    "Building Permit Related(MS)", "Building Permit Related(PS)", "Canopy", "Canopy w/o Enclosure", "Carport",
    "Ceilings (Add or Replace)", "Certified Portables", "Certified Tents", "Change of Use", "City Planning",
    "Communication Tower", "Crane Runway", "Deck", "Demolition", "Electromagnetic Locks", "Emergency Lighting",
    "Exterior Tank & Support", "Facilities and Real Estate", "Finishing Basements", "Fire Alarm", "Fire Damage",
    "Fire Doors Retrofit", "Fireplace/Wood Stoves", "Fixtures/Roof Drains: Other", "Fixtures/Roof Drains: SFD",
    "Garage", "Garage Repair/Reconstruction", "Green Roof", "HVAC", "HVAC: Group F > 230 Sq M",
    "HVAC: Group F up to 230 Sq M", "HVAC: Groups A & B", "HVAC: Groups D & E", "HVAC: Laboratories",
    "HVAC: Other Group C Buildings", "HVAC: Parking Garages", "HVAC: SFD/Semi/TH", "Heat/Ventilation: SFD/Semi/TH",
    "Heritage Preservation Service", "Holding Tank: Sewage System", "Inside and Outside Drains",
    "Install/Alter HVAC - only", "Install/Alter Plumbing & HVAC only", "Install/Alter Plumbing - only",
    "Interior Alterations", "Interior Demolition", "Laneway Intake Notification",
    "Legal services, Real Estate Section", "MGO 565 Remediation", "MGO Remediation",
    "Manholes/Catch Basins/Sumps/Interceptors", "Material Evaluation", "Multiple Projects",
    "Municipal Licensing and Standards", "New Building", "New Building - By Renovation", "New Building - Lead",
    "New Building Certified - Lead", "New Building-Certified", "New Laneway / Rear Yard Suite",
    "Non-Certified Portables", "Other", "Other Proposal", "Other Temporary Tents", "Other(BA)", "Other(DS)",
    "Other(FS)", "Other(MS)", "Other(PS)", "Other(SR)", "Other(TS)", "Partial Demolition",
    "Partial Permit - Foundation", "Partial Permit - Other", "Partial Permit - Shoring",
    "Partial Permit - Structural Framing", "Party Wall Admin Permits", "Pedestrian Bridge",
    "Piping: Other Buildings", "Piping: SFD/Semi", "Pool Fence Enclosure", "Porch", "Re-Roofing/Re-Cladding",
    "Rental Renovation", "Retaining Wall", "Sales Pavilions", "Satellite Dish", "Second Suite (New)",
    "Septic System: Sewage System", "Shoring", "Sign Building Permit Related", "Site Service", "Solar Collector",
    "Solar Domestic Hot Water (Res)", "Special Ventilation System", "Sprinklers", "Standpipes",
    "TS - ROW Management EYK", "TS - ROW Management NY", "TS - ROW Management SC", "TS - ROW Management TEY",
    "Temporary Structures", "Toronto Building", "Toronto Fire Services", "Toronto Public Health - ERT",
    "Toronto Water", "Trailers", "Underpinning", "Unknown", "Urban Forestry - Etobicoke York District District",
    "Urban Forestry - North York District", "Urban Forestry - Scarborough District",
    "Urban Forestry - Toronto and East York District", "Walk-Out Stair", "Window Replacement",
})


@dataclass
class PermitRunResult:
    ok: bool
    events: int
    permits: int
    error: str | None = None


def address(p: Permit) -> str:
    return " ".join(x for x in (p.street_num, p.street_name, p.street_type, p.street_dir) if x)


def _view(p: Permit, st: str | None) -> dict:
    return {"address": address(p), "status": p.status, "work": p.work, "stage": st}


def _stored(conn) -> dict[str, dict]:
    return {r["number"]: {"record": json.loads(r["record"]), "stage": r["stage"], "listed": r["listed"],
                          "built_once": r["built_once"]}
            for r in conn.execute("SELECT number, record, stage, listed, built_once FROM permits")}


def _release_year(conn) -> int | None:
    try:
        return int(releases.latest_release(conn))
    except (IndexError, ValueError):
        return None


def run_permits(conn: sqlite3.Connection, client, now: datetime,
                fetch_fn: Callable = fetch_permits) -> PermitRunResult:
    fetch_id = _start(conn, SOURCE, now)
    try:
        permits = fetch_fn(client)
    except SourceUnavailable as e:
        msg = str(e)

        def failed():
            write_event(conn, now, Event("source_unavailable", SOURCE, note=msg))
            _finish(conn, fetch_id, now, False, msg)

        _tx(conn, failed)
        return PermitRunResult(False, 0, 0, msg)
    today = now.astimezone(TORONTO).date()
    year = _release_year(conn)
    prev = _stored(conn)
    first = not prev
    cur = {}
    for n, p in permits.items():
        old = prev.get(n)
        cur[n] = (p, stage(p, today, year, bool(old and old["built_once"])))
    if first:
        events = [Event("tracking_started", SOURCE, note=f"Watching {len(cur)} permits.")]
    else:
        prev_views = {n: {"view": _view(Permit.from_record(o["record"]), o["stage"]), "stage": o["stage"],
                          "listed": o["listed"]} for n, o in prev.items()}
        events = diff_permits(prev_views, {n: (_view(p, st), st) for n, (p, st) in cur.items()})

    def write():
        for e in events:
            write_event(conn, now, e)
        for n, (p, st) in cur.items():
            conn.execute(
                "INSERT INTO permits (number, record, stage, built_once, listed, first_seen, last_seen) "
                "VALUES (?,?,?,?,1,?,?) ON CONFLICT(number) DO UPDATE SET record=excluded.record, "
                "stage=excluded.stage, built_once=MAX(built_once, excluded.built_once), listed=1, "
                "last_seen=excluded.last_seen",
                (n, json.dumps(p.as_record(), separators=(",", ":")), st, int(st == "recently_built"),
                 iso(now), iso(now)))
        for n in prev.keys() - cur.keys():
            conn.execute("UPDATE permits SET listed=0 WHERE number=?", (n,))
        _finish(conn, fetch_id, now, True)

    _tx(conn, write)
    return PermitRunResult(True, 0 if first else len(events), len(cur))


def current_permits(conn) -> dict[str, tuple[Permit, str, str | None]]:
    """Listed permits on the layer's stages: (permit, stage, the release year it moved into, if it did)."""
    return {r["number"]: (Permit.from_record(json.loads(r["record"])), r["stage"], r["in_release"])
            for r in conn.execute("SELECT number, record, stage, in_release FROM permits "
                                  "WHERE listed=1 AND stage IN (?, ?)", DRAWN)}


def aged_out(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM permits WHERE listed=1 AND stage='aged_out'").fetchone()[0]


def in_release_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM permits WHERE in_release IS NOT NULL").fetchone()[0]


def mark_in_release(conn, now: datetime, moves: list[tuple[str, str, str]]) -> int:
    """Record each (number, year, address) move once. Returns how many were new.

    A move writes one site_in_release event only when the release was published on or after the day Tilewatch first
    saw the permit: a release older than that is not news (the first build after deploy would otherwise announce
    releases back to 2017)."""
    done = 0
    published = releases.release_dates(conn)

    def write():
        nonlocal done
        for number, year, addr in moves:
            cur = conn.execute("UPDATE permits SET in_release=? WHERE number=? AND in_release IS NULL",
                               (year, number))
            if not cur.rowcount:
                continue
            done += 1
            seen = conn.execute("SELECT first_seen FROM permits WHERE number=?", (number,)).fetchone()["first_seen"]
            day = published.get(year)
            if day is not None and day.isoformat() >= seen[:10]:
                write_event(conn, now, Event("site_in_release", number, None,
                                                 {"year": year, "address": addr},
                                                 f"A footprint on this lot appears in the {year} massing release."))

    _tx(conn, write)
    return done


def _labels_due(conn, now: datetime) -> bool:
    row = conn.execute("SELECT MAX(started_at) AS t FROM fetches WHERE source=? AND ok=1", (LABELS_SOURCE,)).fetchone()
    return row["t"] is None or now - datetime.fromisoformat(row["t"]) >= LABELS_EVERY


def _work_values(client: httpx.Client, resource_id: str, sleep) -> set[str]:
    out: set[str] = set()
    seen = 0
    for _ in range(LABELS_MAX_PAGES):
        params = {"resource_id": resource_id, "fields": "WORK", "limit": str(config.PERMITS_PAGE),
                  "offset": str(seen)}
        r = _retry(lambda p=params: client.get(SEARCH_URL, params=p, follow_redirects=False,
                                               timeout=config.TIMEOUT_S,
                                               headers={"User-Agent": config.USER_AGENT}), sleep)
        result = r.json()["result"]
        out |= {" ".join(str(x.get("WORK") or "").split()) for x in result["records"]}
        seen += len(result["records"])
        if not result["records"] or seen >= result["total"]:
            return out
    raise SourceUnavailable("permit labels: too many pages")


def watch_labels(conn, client: httpx.Client, now: datetime,
                 sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """Once every 30 days, every WORK value in both tables, stored. Returns the values new to the store that are not
    known. A failure is recorded as a failed fetch and nothing else."""
    if not _labels_due(conn, now):
        return []
    fetch_id = _start(conn, LABELS_SOURCE, now)
    try:
        values = (_work_values(client, config.PERMITS_ACTIVE_RESOURCE, sleep)
                  | _work_values(client, config.PERMITS_CLEARED_RESOURCE, sleep))
    except (SourceUnavailable, ValueError, KeyError, TypeError, httpx.HTTPError) as e:
        _finish(conn, fetch_id, now, False, f"{type(e).__name__}: {e}")
        return []
    known = {r["value"] for r in conn.execute("SELECT value FROM permit_labels WHERE kind='work'")}
    new = sorted(v for v in values - known if v not in KNOWN_WORK)

    def write():
        for v in values - known:
            conn.execute("INSERT OR IGNORE INTO permit_labels (kind, value, first_seen) VALUES ('work', ?, ?)",
                         (v, iso(now)))
        _finish(conn, fetch_id, now, True)

    _tx(conn, write)
    return new


def unknown_labels(conn) -> dict[str, list[str]]:
    work = sorted(r["value"] for r in conn.execute("SELECT value FROM permit_labels WHERE kind='work'")
                  if r["value"] not in KNOWN_WORK)
    statuses = {json.loads(r["record"])["status"] for r in conn.execute("SELECT record FROM permits WHERE listed=1")}
    return {"work": work, "status": sorted(s for s in statuses if s not in KNOWN_STATUSES)}
