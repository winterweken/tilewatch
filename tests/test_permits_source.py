import copy
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from tilewatch import config
from tilewatch.sources import SourceUnavailable, permits
from tilewatch.sources.permits import Permit, fetch_permit_rows, fetch_permits, select

FIX = Path(__file__).parent / "fixtures"
ACTIVE = json.loads((FIX / "permits_active.json").read_text())
CLEARED = json.loads((FIX / "permits_cleared.json").read_text())


def rows(doc):
    return copy.deepcopy(doc["result"]["records"])


def row(**kw):
    base = {"PERMIT_NUM": "24 100000 BLD", "REVISION_NUM": "00", "PERMIT_TYPE": "New Building",
            "STRUCTURE_TYPE": "Apartment Building", "WORK": "New Building", "STREET_NUM": "10",
            "STREET_NAME": "FRONT", "STREET_TYPE": "ST", "STREET_DIRECTION": "W", "GEO_ID": "123",
            "ISSUED_DATE": "2024-02-01", "COMPLETED_DATE": None, "STATUS": "Inspection",
            "DESCRIPTION": "Construct a building", "ASSEMBLY": 0, "INSTITUTIONAL": 0, "RESIDENTIAL": 0,
            "BUSINESS_AND_PERSONAL_SERVICES": 0, "MERCANTILE": 0, "INDUSTRIAL": 0}
    base.update(kw)
    return base


def test_select_trims_work_and_drops_houses():
    got = select(rows(ACTIVE), [])
    assert got["06 128715 BLD"].work == "Addition(s)"          # "Addition(s) " in the City's data
    assert "10 179040 BLD" not in got                          # SFD - Detached
    assert "06 131943 BLD" not in got                          # an addition to a house
    assert got["25 125355 BLD"].status == "Under Review"       # trailing space trimmed
    assert select([row(PERMIT_TYPE="Small Residential Projects")], []) == {}
    assert select([row(PERMIT_TYPE="New Houses")], []) == {}
    assert select([row(WORK="Interior Alterations")], []) == {}


def test_base_permit_is_revision_00_else_lowest():
    p = select(rows(ACTIVE), [])["12 162633 BLD"]
    assert p.status == "Inspection" and p.issued == date(2012, 7, 9)
    only_later = select([row(REVISION_NUM="03", STATUS="Permit Issued"), row(REVISION_NUM="02")], [])
    assert only_later["24 100000 BLD"].status == "Inspection"


def test_cleared_beats_active_for_the_same_number():
    a = [row(STATUS="Inspection")]
    c = [row(STATUS="Closed", COMPLETED_DATE="2025-06-24")]
    p = select(a, c)["24 100000 BLD"]
    assert p.table == "cleared" and p.status == "Closed" and p.completed == date(2025, 6, 24)


def test_height_text_from_newest_revision_that_states_one():
    rs = [row(DESCRIPTION="Construct a building"), row(REVISION_NUM="01", DESCRIPTION="Revise to a 12-storey tower"),
          row(REVISION_NUM="02", DESCRIPTION="Change the parking ramp")]
    p = select(rs, [])["24 100000 BLD"]
    assert p.description == "Construct a building"
    assert p.height_text == "Revise to a 12-storey tower"
    assert select([row()], [])["24 100000 BLD"].height_text == "Construct a building"


def test_floor_area_sums_uses_on_newest_revision():
    p = select(rows(ACTIVE), [])["20 187227 BLD"]
    assert p.floor_area == pytest.approx(3164.65 + 15903.17 + 165.38 + 421.63 + 85.04)
    rs = [row(RESIDENTIAL=100), row(REVISION_NUM="01", RESIDENTIAL=250.5, MERCANTILE="10")]
    assert select(rs, [])["24 100000 BLD"].floor_area == pytest.approx(260.5)


def test_dates_parse_with_or_without_a_time():
    p = select([], [row(STATUS="Closed", ISSUED_DATE="2022-03-21T00:00:00", COMPLETED_DATE="2026-06-08")])
    assert p["24 100000 BLD"].issued == date(2022, 3, 21)
    assert p["24 100000 BLD"].completed == date(2026, 6, 8)
    assert select([row(ISSUED_DATE="")], [])["24 100000 BLD"].issued is None


def test_record_round_trip():
    p = select(rows(ACTIVE), rows(CLEARED))["20 187227 BLD"]
    assert Permit.from_record(p.as_record()) == p
    assert p.geo_id == 870167 and select([row(GEO_ID=" ")], [])["24 100000 BLD"].geo_id is None


# --- fetching --------------------------------------------------------------------------------------------------


def _client(records, page=3, total=None, mangle=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params
        calls.append(int(q.get("offset", "0")))
        assert json.loads(q["filters"]) == {"WORK": config.PERMIT_WORK_FILTER}
        off = int(q.get("offset", "0"))
        doc = {"success": True, "result": {"total": len(records) if total is None else total,
                                           "records": records[off:off + page]}}
        if mangle:
            return mangle(doc, off)
        return httpx.Response(200, json=doc)

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


@pytest.fixture
def small_pages(monkeypatch):
    monkeypatch.setattr(config, "PERMITS_PAGE", 3)


def test_pages_until_total(small_pages):
    records = rows(ACTIVE)
    client, calls = _client(records)
    got = fetch_permit_rows(client, "r", minimum=1, sleep=lambda s: None)
    assert len(got) == len(records) and calls == [0, 3, 6]
    assert got[1]["WORK"] == "Addition(s)"  # trimmed


@pytest.mark.parametrize("answer", ["success_false", "html", "short_page", "too_few_rows"])
def test_bad_answer_is_unavailable(small_pages, answer):
    records = rows(ACTIVE)
    minimum = 1
    if answer == "success_false":
        client, _ = _client(records, mangle=lambda d, o: httpx.Response(200, json={"success": False, "error": {}}))
    elif answer == "html":
        client, _ = _client(records, mangle=lambda d, o: httpx.Response(200, text="<html>busy</html>"))
    elif answer == "short_page":
        client, _ = _client(records, total=20)
    else:
        client, _ = _client(records)
        minimum = 100
    with pytest.raises(SourceUnavailable):
        fetch_permit_rows(client, "r", minimum=minimum, sleep=lambda s: None)


def test_server_error_is_unavailable(small_pages):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(SourceUnavailable):
        fetch_permit_rows(client, "r", minimum=1, sleep=lambda s: None)


def test_fetch_permits_reads_both_tables(small_pages, monkeypatch):
    monkeypatch.setattr(config, "MIN_ACTIVE_PERMIT_ROWS", 1)
    monkeypatch.setattr(config, "MIN_CLEARED_PERMIT_ROWS", 1)
    tables = {config.PERMITS_ACTIVE_RESOURCE: rows(ACTIVE), config.PERMITS_CLEARED_RESOURCE: rows(CLEARED)}

    def handler(request):
        q = request.url.params
        recs, off = tables[q["resource_id"]], int(q.get("offset", "0"))
        return httpx.Response(200, json={"success": True, "result": {"total": len(recs), "records": recs[off:off + 3]}})

    got = fetch_permits(httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    assert got["00 129703 CMB"].table == "cleared"
    assert "00 128454 CMB" not in got  # a house in both tables
    assert permits.SOURCE == "permits"
