"""HEAD requests to the City's tile file server: date, size and ETag of each .skp/.dwg, nothing downloaded."""
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from tilewatch import config

ABSENT = {301, 302, 303, 307, 308, 404, 410}


@dataclass
class FileObs:
    url: str
    status: int | None
    present: bool
    last_modified: datetime | None
    size: int | None
    etag: str | None
    error: str | None


def make_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=config.TIMEOUT_S)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        d = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    return d.astimezone(UTC) if d.tzinfo else d.replace(tzinfo=UTC)


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def head_file(client: httpx.Client, url: str, sleep: Callable[[float], None] = time.sleep) -> FileObs:
    """One file's headers. A redirect or 404 means absent (the server's answer for a missing year folder)."""
    error = None
    for attempt in range(config.HEAD_ATTEMPTS):
        if attempt:
            sleep(config.HEAD_BACKOFF_S[attempt - 1])
        try:
            r = client.head(url, follow_redirects=False, headers={"User-Agent": config.USER_AGENT},
                            timeout=config.TIMEOUT_S)
        except httpx.HTTPError as e:
            error = type(e).__name__
            continue
        if r.status_code == 200:
            return FileObs(url, 200, True, _date(r.headers.get("last-modified")),
                           _int(r.headers.get("content-length")), r.headers.get("etag"), None)
        if r.status_code in ABSENT:
            return FileObs(url, r.status_code, False, None, None, None, None)
        error = str(r.status_code)
        if r.status_code < 500 and r.status_code != 429:
            return FileObs(url, r.status_code, False, None, None, None, error)
    return FileObs(url, None if not error or not error.isdigit() else int(error), False, None, None, None, error)


def head_many(client: httpx.Client, urls: list[str], workers: int = config.HEAD_WORKERS,
              sleep: Callable[[float], None] = time.sleep) -> dict[str, FileObs]:
    """Every URL's observation, at most `workers` requests at a time."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(lambda u: head_file(client, u, sleep=sleep), urls)
        return dict(zip(urls, results, strict=True))
