"""The City's development applications map layer (ArcGIS feature service), one Application per FOLDERRSN.

An application can be several rows, one per property; they share FOLDERRSN and text and are merged into one
Application with several points. Any failed page makes the whole fetch unavailable: a partial list would read as
applications the City stopped listing.
"""
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import httpx

from tilewatch import config
from tilewatch.sources import SourceUnavailable

MIN_APPLICATIONS = config.MIN_APPLICATIONS
MAX_PAGES = 100  # about 200k rows: far above the layer's size, so a layer that never stops paging is an error
FIELDS = ("FOLDERRSN", "APPLICATION_NUMBER", "FOLDERTYPE", "FOLDERTYPE_DESC", "STATUS_DESC", "SUBMIT_DATE",
          "LATEST_MILESTONE", "LATEST_MILESTONE_DATE", "FOLDERDESCRIPTION", "FULL_ADDRESS", "AIC_URL", "LONGITUDE",
          "LATITUDE")
TORONTO = ZoneInfo("America/Toronto")
_EMPTY_BEFORE = datetime(1901, 1, 2, tzinfo=UTC)  # the layer writes 1900-01-01 for no date

__all__ = ["Application", "SourceUnavailable", "fetch_applications"]


@dataclass(frozen=True)
class Application:
    rsn: int
    number: str
    foldertype: str
    type_desc: str
    status_desc: str
    submit_date: date | None
    milestone: str | None
    milestone_date: date | None
    description: str
    address: str
    url: str | None
    points: tuple[tuple[float, float], ...]

    def as_record(self) -> dict:
        return {"rsn": self.rsn, "number": self.number, "foldertype": self.foldertype, "type_desc": self.type_desc,
                "status_desc": self.status_desc,
                "submit_date": self.submit_date.isoformat() if self.submit_date else None,
                "milestone": self.milestone,
                "milestone_date": self.milestone_date.isoformat() if self.milestone_date else None,
                "description": self.description, "address": self.address, "url": self.url,
                "points": [list(p) for p in self.points]}

    @classmethod
    def from_record(cls, d: dict) -> "Application":
        def day(v):
            return date.fromisoformat(v) if v else None
        return cls(rsn=int(d["rsn"]), number=d["number"], foldertype=d["foldertype"], type_desc=d["type_desc"],
                   status_desc=d["status_desc"], submit_date=day(d["submit_date"]), milestone=d["milestone"],
                   milestone_date=day(d["milestone_date"]), description=d["description"], address=d["address"],
                   url=d["url"], points=tuple(tuple(p) for p in d["points"]))


def _day(ms) -> date | None:
    if not isinstance(ms, int | float):
        return None
    t = datetime.fromtimestamp(ms / 1000, tz=UTC)
    return None if t < _EMPTY_BEFORE else t.astimezone(TORONTO).date()


def _text(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def _point(feature: dict) -> tuple[float, float] | None:
    a, g = feature.get("attributes") or {}, feature.get("geometry") or {}
    for x, y in ((a.get("LONGITUDE"), a.get("LATITUDE")), (g.get("x"), g.get("y"))):
        if isinstance(x, int | float) and isinstance(y, int | float) and -80 < x < -78 and 43 < y < 44.5:
            return (float(x), float(y))
    return None


def _page(client: httpx.Client, offset: int) -> dict:
    params = {"where": "1=1", "outFields": ",".join(FIELDS), "outSR": "4326", "f": "json",
              "orderByFields": "OBJECTID", "resultOffset": str(offset),
              "resultRecordCount": str(config.APPLICATIONS_PAGE)}
    try:
        r = client.get(config.APPLICATIONS_URL + "/query", params=params, timeout=config.TIMEOUT_S)
    except httpx.HTTPError as e:
        raise SourceUnavailable(f"applications: {type(e).__name__}") from e
    if r.status_code != 200:
        raise SourceUnavailable(f"applications: HTTP {r.status_code}")
    try:
        doc = r.json()
    except ValueError as e:
        raise SourceUnavailable("applications: answer is not JSON") from e
    if not isinstance(doc, dict) or "error" in doc or not isinstance(doc.get("features"), list):
        raise SourceUnavailable("applications: answer has no features")
    return doc


def fetch_applications(client: httpx.Client) -> dict[int, Application]:
    """Every row of the layer, open and closed, grouped by FOLDERRSN."""
    features, offset = [], 0
    for _ in range(MAX_PAGES):
        doc = _page(client, offset)
        features.extend(doc["features"])
        if not doc.get("exceededTransferLimit") or not doc["features"]:
            break
        offset += len(doc["features"])
    else:
        raise SourceUnavailable(f"applications: still more rows after {MAX_PAGES} pages")
    if len(features) < MIN_APPLICATIONS:
        raise SourceUnavailable(f"applications: only {len(features)} rows (expected at least {MIN_APPLICATIONS})")
    first: dict[int, dict] = {}
    points: dict[int, set] = {}
    for f in features:
        a = f.get("attributes") or {}
        rsn = a.get("FOLDERRSN")
        if not isinstance(rsn, int):
            raise SourceUnavailable("applications: a row has no FOLDERRSN")
        first.setdefault(rsn, a)
        p = _point(f)
        points.setdefault(rsn, set())
        if p:
            points[rsn].add(p)
    out = {}
    for rsn, a in first.items():
        out[rsn] = Application(
            rsn=rsn, number=_text(a.get("APPLICATION_NUMBER")), foldertype=_text(a.get("FOLDERTYPE")),
            type_desc=_text(a.get("FOLDERTYPE_DESC")), status_desc=_text(a.get("STATUS_DESC")),
            submit_date=_day(a.get("SUBMIT_DATE")), milestone=_text(a.get("LATEST_MILESTONE")) or None,
            milestone_date=_day(a.get("LATEST_MILESTONE_DATE")), description=_text(a.get("FOLDERDESCRIPTION")),
            address=_text(a.get("FULL_ADDRESS")), url=_text(a.get("AIC_URL")) or None,
            points=tuple(sorted(points[rsn])))
    return out
