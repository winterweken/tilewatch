"""The City's building permits: active and cleared (since 2017), from the CKAN datastore, filtered by work type.

Only new buildings and additions are asked for. Everything read is trimmed: the City's values carry stray spaces. A
fetch is all or nothing: a failed request, an unexpected answer or a page short of the table's total makes the whole
table unavailable, so a partial list is never read as permits the City stopped listing.
"""
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal

import httpx

from tilewatch import config
from tilewatch.developments import height
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import CKAN_HOST, _retry

SOURCE = "permits"
SEARCH_URL = f"https://{CKAN_HOST}/api/3/action/datastore_search"
MAX_PAGES = 50
WORK_TYPES = frozenset({"New Building", "Addition(s)", "Addition"})
HOUSE_STRUCTURES = ("SFD", "2 Unit", "3+ Unit")
SMALL_RESIDENTIAL = "Small Residential Projects"
AREA_FIELDS = ("ASSEMBLY", "INSTITUTIONAL", "RESIDENTIAL", "BUSINESS_AND_PERSONAL_SERVICES", "MERCANTILE",
               "INDUSTRIAL")

__all__ = ["Permit", "SourceUnavailable", "fetch_permit_rows", "fetch_permits", "select"]


@dataclass(frozen=True)
class Permit:
    number: str
    table: Literal["active", "cleared"]
    permit_type: str
    structure_type: str
    work: str
    status: str
    geo_id: int | None
    street_num: str
    street_name: str
    street_type: str
    street_dir: str
    issued: date | None
    completed: date | None
    description: str
    height_text: str
    floor_area: float

    def as_record(self) -> dict:
        d = asdict(self)
        d["issued"] = self.issued.isoformat() if self.issued else None
        d["completed"] = self.completed.isoformat() if self.completed else None
        return d

    @classmethod
    def from_record(cls, d: dict) -> "Permit":
        def day(v):
            return date.fromisoformat(v) if v else None
        return cls(**{**d, "issued": day(d["issued"]), "completed": day(d["completed"])})


def _text(v) -> str:
    return " ".join(str(v).split()) if v is not None else ""


def _day(v) -> date | None:
    t = _text(v)
    if not t:
        return None
    try:
        return date.fromisoformat(t[:10])
    except ValueError:
        return None


def _num(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return x if x > 0 else 0.0


def _geo(v) -> int | None:
    t = _text(v)
    return int(t) if t.isdigit() else None


def _counted(r: dict) -> bool:
    if r["WORK"] not in WORK_TYPES:
        return False
    if r["STRUCTURE_TYPE"].startswith(HOUSE_STRUCTURES):
        return False
    pt = r["PERMIT_TYPE"]
    return "House" not in pt and pt != SMALL_RESIDENTIAL


def _states_height(text: str) -> bool:
    return height.parse(text).kind != "none"


def _permit(revisions: list[dict], table: str) -> Permit:
    """revisions: one permit number's rows, by REVISION_NUM ascending."""
    base = next((r for r in revisions if r["REVISION_NUM"] == "00"), revisions[0])
    newest = revisions[-1]
    stated = next((r["DESCRIPTION"] for r in reversed(revisions) if _states_height(r["DESCRIPTION"])), None)
    return Permit(
        number=base["PERMIT_NUM"], table=table, permit_type=base["PERMIT_TYPE"],
        structure_type=base["STRUCTURE_TYPE"], work=base["WORK"], status=base["STATUS"], geo_id=_geo(base["GEO_ID"]),
        street_num=base["STREET_NUM"], street_name=base["STREET_NAME"], street_type=base["STREET_TYPE"],
        street_dir=base["STREET_DIRECTION"], issued=_day(base["ISSUED_DATE"]),
        completed=_day(base["COMPLETED_DATE"]), description=base["DESCRIPTION"],
        height_text=stated if stated is not None else base["DESCRIPTION"],
        floor_area=round(sum(_num(newest.get(f)) for f in AREA_FIELDS), 2))


def _clean(r: dict) -> dict:
    return {k: (_text(v) if isinstance(v, str) or v is None else v) for k, v in r.items()}


def _grouped(rows: list[dict], table: str) -> dict[str, Permit]:
    by_num: dict[str, list[dict]] = {}
    for r in map(_clean, rows):
        if _counted(r) and r.get("PERMIT_NUM"):
            by_num.setdefault(r["PERMIT_NUM"], []).append(r)
    return {n: _permit(sorted(rs, key=lambda r: r["REVISION_NUM"]), table) for n, rs in by_num.items()}


def select(rows_active: list[dict], rows_cleared: list[dict]) -> dict[str, Permit]:
    """New buildings and additions that are not houses, one base permit per number; cleared beats active."""
    return {**_grouped(rows_active, "active"), **_grouped(rows_cleared, "cleared")}


def _page(client: httpx.Client, resource_id: str, offset: int, sleep) -> dict:
    params = {"resource_id": resource_id, "filters": json.dumps({"WORK": config.PERMIT_WORK_FILTER}),
              "limit": str(config.PERMITS_PAGE), "offset": str(offset)}
    r = _retry(lambda: client.get(SEARCH_URL, params=params, follow_redirects=False, timeout=config.TIMEOUT_S,
                                  headers={"User-Agent": config.USER_AGENT}), sleep)
    try:
        doc = r.json()
    except ValueError as e:
        raise SourceUnavailable("permits: answer is not JSON") from e
    result = doc.get("result") if isinstance(doc, dict) and doc.get("success") is True else None
    if not isinstance(result, dict) or not isinstance(result.get("records"), list) \
            or not isinstance(result.get("total"), int):
        raise SourceUnavailable("permits: unexpected answer")
    return result


def fetch_permit_rows(client: httpx.Client, resource_id: str, minimum: int,
                      sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Every filtered row of one table, values trimmed."""
    out: list[dict] = []
    try:
        for _ in range(MAX_PAGES):
            result = _page(client, resource_id, len(out), sleep)
            out.extend(_clean(r) for r in result["records"])
            if len(out) >= result["total"]:
                break
            if not result["records"]:
                raise SourceUnavailable(f"permits: {len(out)} of {result['total']} rows, then an empty page")
        else:
            raise SourceUnavailable(f"permits: still more rows after {MAX_PAGES} pages")
    except SourceUnavailable as e:
        raise SourceUnavailable(str(e) if str(e).startswith("permits") else f"permits: {e}") from e
    if len(out) < minimum:
        raise SourceUnavailable(f"permits: only {len(out)} rows (expected at least {minimum})")
    return out


def fetch_permits(client: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> dict[str, Permit]:
    active = fetch_permit_rows(client, config.PERMITS_ACTIVE_RESOURCE, config.MIN_ACTIVE_PERMIT_ROWS, sleep)
    cleared = fetch_permit_rows(client, config.PERMITS_CLEARED_RESOURCE, config.MIN_CLEARED_PERMIT_ROWS, sleep)
    return select(active, cleared)
