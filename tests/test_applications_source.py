import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from tilewatch.sources import SourceUnavailable, applications
from tilewatch.sources.applications import Application, fetch_applications

FIX = Path(__file__).parent / "fixtures"
PAGES = [json.loads((FIX / f"applications_page{n}.json").read_text()) for n in (1, 2)]


def _client(pages=PAGES, fail_at=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("resultOffset", "0"))
        i = 0 if offset == 0 else 1
        calls.append(offset)
        if fail_at is not None and i == fail_at:
            return httpx.Response(500)
        return httpx.Response(200, json=pages[i])

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


@pytest.fixture(autouse=True)
def few(monkeypatch):
    monkeypatch.setattr(applications, "MIN_APPLICATIONS", 3)


def test_rows_are_grouped_by_folder_rsn():
    client, calls = _client()
    apps = fetch_applications(client)
    assert calls == [0, 4]
    assert len(apps) == 7
    a = apps[1680655]
    assert a.number == "06111098NNY10OZ" and len(a.points) == 2
    assert a.points == tuple(sorted(a.points))


def test_dates_and_empty_1900_dates():
    apps = fetch_applications(_client()[0])
    assert apps[2163689].submit_date == date(2024, 4, 25)
    assert apps[2163689].status_desc == "Under Review"
    assert apps[2170889].milestone_date is None
    assert apps[1680655].submit_date is None


def test_point_from_geometry_when_no_lon_lat():
    apps = fetch_applications(_client()[0])
    a = apps[2320760]
    assert a.points == ((pytest.approx(-79.36880270953338), pytest.approx(43.769767714155314)),)


def test_failed_second_page_is_unavailable():
    with pytest.raises(SourceUnavailable):
        fetch_applications(_client(fail_at=1)[0])


def test_too_few_rows_is_unavailable(monkeypatch):
    monkeypatch.setattr(applications, "MIN_APPLICATIONS", 100)
    with pytest.raises(SourceUnavailable):
        fetch_applications(_client()[0])


def test_record_round_trip():
    for a in fetch_applications(_client()[0]).values():
        assert Application.from_record(json.loads(json.dumps(a.as_record()))) == a


def test_endless_paging_is_unavailable(monkeypatch):
    monkeypatch.setattr(applications, "MAX_PAGES", 3)
    looping = [PAGES[0], {**PAGES[1], "exceededTransferLimit": True}]
    with pytest.raises(SourceUnavailable):
        fetch_applications(_client(pages=looping)[0])
