from datetime import UTC, datetime

import httpx

from conftest import client_for
from tilewatch.sources.tile_files import head_file, head_many

URL = "https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/50G_NORTH3.skp"
HEADERS = {
    "Last-Modified": "Fri, 19 Nov 2021 19:51:56 GMT",
    "Content-Length": "20208647",
    "ETag": '"1345c07-5d1299b7bcf00"',
}


def no_sleep(_s):
    pass


def test_present_file_reads_headers():
    c = client_for(lambda r: httpx.Response(200, headers=HEADERS))
    obs = head_file(c, URL, sleep=no_sleep)
    assert obs.present and obs.error is None and obs.status == 200
    assert obs.last_modified == datetime(2021, 11, 19, 19, 51, 56, tzinfo=UTC)
    assert obs.size == 20208647
    assert obs.etag == '"1345c07-5d1299b7bcf00"'


def test_uses_head_and_does_not_follow_redirects():
    seen = []

    def handler(r):
        seen.append(r)
        return httpx.Response(302, headers={"Location": "https://opendata.toronto.ca/notfound.html"})

    obs = head_file(client_for(handler), URL, sleep=no_sleep)
    assert [r.method for r in seen] == ["HEAD"]
    assert obs.present is False and obs.error is None and obs.status == 302


def test_404_is_absent():
    obs = head_file(client_for(lambda r: httpx.Response(404)), URL, sleep=no_sleep)
    assert obs.present is False and obs.error is None


def test_500_retries_then_errors():
    calls = []

    def handler(r):
        calls.append(r)
        return httpx.Response(500)

    waits = []
    obs = head_file(client_for(handler), URL, sleep=waits.append)
    assert len(calls) == 3
    assert waits == [1.0, 2.0]
    assert obs.present is False and obs.error == "500"


def test_timeout_errors_after_retries():
    def handler(r):
        raise httpx.ConnectTimeout("slow", request=r)

    obs = head_file(client_for(handler), URL, sleep=no_sleep)
    assert obs.present is False and obs.error == "ConnectTimeout"


def test_missing_last_modified_is_none():
    c = client_for(lambda r: httpx.Response(200, headers={"Content-Length": "10"}))
    obs = head_file(c, URL, sleep=no_sleep)
    assert obs.present and obs.last_modified is None and obs.size == 10


def test_malformed_last_modified_is_none():
    c = client_for(lambda r: httpx.Response(200, headers={"Last-Modified": "yesterday-ish"}))
    obs = head_file(c, URL, sleep=no_sleep)
    assert obs.present and obs.last_modified is None


def test_sends_user_agent():
    seen = []

    def handler(r):
        seen.append(r.headers["user-agent"])
        return httpx.Response(200, headers=HEADERS)

    head_file(client_for(handler), URL, sleep=no_sleep)
    assert seen == ["tilewatch/1.0"]


def test_head_many_returns_every_url():
    urls = [URL.replace("50G_NORTH3", f"T{i}") for i in range(10)]
    c = client_for(lambda r: httpx.Response(200, headers=HEADERS))
    out = head_many(c, urls, sleep=no_sleep)
    assert set(out) == set(urls)
    assert all(o.present for o in out.values())
