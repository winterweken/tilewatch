import json
from datetime import UTC, datetime, timedelta

import pytest

from conftest import obs, tile
from tilewatch import db
from tilewatch.observe import run_observe
from tilewatch.sources import SourceUnavailable

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)


def index_of(*tiles):
    return lambda client: list(tiles)


def heads(overrides=None):
    overrides = overrides or {}

    def fn(client, urls):
        return {u: overrides.get(u, obs(u)) for u in urls}

    return fn


def events(conn):
    return [(r["kind"], r["subject"]) for r in conn.execute("SELECT kind, subject FROM events ORDER BY id")]


@pytest.fixture
def conn():
    return db.connect(":memory:")


def test_first_run_is_silent_baseline(conn):
    r = run_observe(conn, None, NOW, fetch_index_fn=index_of(tile("52K"), tile("53K")), head_many_fn=heads())
    assert events(conn) == [("tracking_started", "tilewatch")]
    assert r.index_ok and r.files_ok == 4 and r.files_error == 0
    assert conn.execute("SELECT COUNT(*) FROM file_obs").fetchone()[0] == 4
    assert conn.execute("SELECT folder_year FROM file_obs LIMIT 1").fetchone()[0] == 2025


def test_second_run_detects_change(conn):
    t = tile("52K")
    run_observe(conn, None, NOW, fetch_index_fn=index_of(t), head_many_fn=heads())
    changed = {t.skp_url: obs(t.skp_url, when=NOW)}
    run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=index_of(t), head_many_fn=heads(changed))
    assert events(conn)[-1] == ("tile_file_changed", "52K")


def test_index_outage_writes_one_event_and_keeps_last_good(conn):
    run_observe(conn, None, NOW, fetch_index_fn=index_of(tile("52K")), head_many_fn=heads())

    def down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    called = []
    r = run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=down,
                    head_many_fn=lambda c, u: called.append(u) or {})
    assert not r.index_ok
    assert events(conn)[-1] == ("source_unavailable", "tile_index")
    assert called == []
    assert conn.execute("SELECT COUNT(*) FROM tiles").fetchone()[0] == 1


def test_all_heads_failing_is_one_source_unavailable(conn):
    t = tile("52K")
    run_observe(conn, None, NOW, fetch_index_fn=index_of(t), head_many_fn=heads())
    failing = {u: obs(u, present=False, error="500", status=500) for u in (t.skp_url, t.dwg_url)}
    r = run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=index_of(t), head_many_fn=heads(failing))
    assert r.files_error == 2
    assert events(conn)[-1] == ("source_unavailable", "tile_files")
    assert [k for k, _ in events(conn)].count("file_no_longer_served") == 0


def test_missing_tile_after_success_is_no_longer_listed(conn):
    run_observe(conn, None, NOW, fetch_index_fn=index_of(tile("52K"), tile("53K")), head_many_fn=heads())
    run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=index_of(tile("52K")), head_many_fn=heads())
    assert ("no_longer_listed", "53K") in events(conn)


def test_event_payload_is_json(conn):
    t = tile("52K")
    run_observe(conn, None, NOW, fetch_index_fn=index_of(t), head_many_fn=heads())
    run_observe(conn, None, NOW, fetch_index_fn=index_of(t), head_many_fn=heads({t.skp_url: obs(t.skp_url, size=9)}))
    row = conn.execute("SELECT at, before, after FROM events WHERE kind='tile_file_changed'").fetchone()
    assert row["at"] == "2026-11-29T09:00:00Z"
    assert json.loads(row["before"])["size"] == 100 and json.loads(row["after"])["size"] == 9


def test_crash_mid_run_rolls_back(conn):
    def boom(client, urls):
        raise RuntimeError("killed")

    with pytest.raises(RuntimeError):
        run_observe(conn, None, NOW, fetch_index_fn=index_of(tile("52K")), head_many_fn=boom)
    for table in ("fetches", "tiles", "file_obs", "events"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_mass_disappearance_is_an_outage_not_removals(conn):
    tiles = [tile(f"T{i}") for i in range(20)]
    run_observe(conn, None, NOW, fetch_index_fn=index_of(*tiles), head_many_fn=heads())
    everything_redirects = {u: obs(u, present=False, status=302) for t in tiles for u in (t.skp_url, t.dwg_url)}
    run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=index_of(*tiles),
                head_many_fn=heads(everything_redirects))
    kinds = [k for k, _ in events(conn)]
    assert kinds.count("file_no_longer_served") == 0
    assert kinds[-1] == "source_unavailable"
    # The day after, files are back: no "served again" flood either, since the suspect run is not a baseline.
    run_observe(conn, None, NOW + timedelta(days=2), fetch_index_fn=index_of(*tiles), head_many_fn=heads())
    assert [k for k, _ in events(conn)].count("file_served_again") == 0


def test_a_few_files_disappearing_are_real_events(conn):
    tiles = [tile(f"T{i}") for i in range(20)]
    run_observe(conn, None, NOW, fetch_index_fn=index_of(*tiles), head_many_fn=heads())
    gone = {tiles[0].skp_url: obs(tiles[0].skp_url, present=False, status=404)}
    run_observe(conn, None, NOW + timedelta(days=1), fetch_index_fn=index_of(*tiles), head_many_fn=heads(gone))
    assert ("file_no_longer_served", "T0") in events(conn)


def _night(conn, n, tiles, overrides=None):
    run_observe(conn, None, NOW + timedelta(days=n), fetch_index_fn=index_of(*tiles), head_many_fn=heads(overrides))


def test_mass_removal_is_accepted_on_the_third_night_in_a_row(conn):
    tiles = [tile(f"T{i}") for i in range(20)]
    _night(conn, 0, tiles)
    dwg_gone = {t.dwg_url: obs(t.dwg_url, present=False, status=404) for t in tiles}
    _night(conn, 1, tiles, dwg_gone)
    _night(conn, 2, tiles, dwg_gone)
    assert [k for k, _ in events(conn)].count("file_no_longer_served") == 0
    _night(conn, 3, tiles, dwg_gone)
    kinds = [k for k, _ in events(conn)]
    assert kinds.count("file_no_longer_served") == 20
    assert kinds.count("source_unavailable") == 2  # nights 1 and 2 only
    last = conn.execute("SELECT ok FROM fetches WHERE source='tile_files' ORDER BY id DESC LIMIT 1").fetchone()
    assert last["ok"] == 1
    # And it stays settled: night 4 says nothing new.
    _night(conn, 4, tiles, dwg_gone)
    assert [k for k, _ in events(conn)].count("file_no_longer_served") == 20
    assert [k for k, _ in events(conn)].count("source_unavailable") == 2


def test_a_night_with_the_files_back_restarts_the_count(conn):
    tiles = [tile(f"T{i}") for i in range(20)]
    _night(conn, 0, tiles)
    dwg_gone = {t.dwg_url: obs(t.dwg_url, present=False, status=404) for t in tiles}
    _night(conn, 1, tiles, dwg_gone)
    _night(conn, 2, tiles)
    _night(conn, 3, tiles, dwg_gone)
    _night(conn, 4, tiles, dwg_gone)
    assert [k for k, _ in events(conn)].count("file_no_longer_served") == 0
