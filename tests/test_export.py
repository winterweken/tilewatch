import json
from datetime import UTC, datetime, timedelta

import pytest

from conftest import obs, tile
from tilewatch import db
from tilewatch.export import export
from tilewatch.observe import backfill, run_observe
from tilewatch.sources import SourceUnavailable

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
D2021 = datetime(2021, 11, 19, 19, 51, 56, tzinfo=UTC)
D2025 = datetime(2025, 12, 3, 12, 0, tzinfo=UTC)


def city(client, urls):
    out = {}
    for u in urls:
        if "/2024/" in u or "/2026/" in u:
            out[u] = obs(u, present=False, status=302)
        elif "52K" in u:
            out[u] = obs(u, when=D2025, size=5)
        else:
            out[u] = obs(u, when=D2021, size=7)
    return out


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    run_observe(c, None, NOW, fetch_index_fn=lambda cl: [tile("50G_NORTH3"), tile("52K")], head_many_fn=city)
    backfill(c, None, NOW, years=range(2021, 2027), head_many_fn=city)
    return c


def read(path):
    return json.loads(path.read_text())


def test_exports_all_files(conn, tmp_path):
    export(conn, tmp_path, NOW)
    for name in ("tiles.geojson", "events.json", "summary.json", "status.json",
                 "tiles/50G_NORTH3.json", "tiles/52K.json"):
        assert (tmp_path / name).exists(), name
    fc = read(tmp_path / "tiles.geojson")
    assert fc["type"] == "FeatureCollection" and len(fc["features"]) == 2
    props = {f["properties"]["name"]: f["properties"] for f in fc["features"]}["50G_NORTH3"]
    assert props["folder"] == 2025
    assert props["skp"]["edition"] == "2021"
    assert props["skp"]["last_modified"] == "2021-11-19T19:51:56Z"
    assert props["skp"]["served_in"] == [2021, 2022, 2023, 2025]


def test_tile_file_has_history_and_events(conn, tmp_path):
    export(conn, tmp_path, NOW)
    t = read(tmp_path / "tiles/50G_NORTH3.json")
    assert [h["folder_year"] for h in t["skp"]["history"]] == [2021, 2022, 2023, 2025]
    assert t["events"] == []


def test_summary_counts_editions(conn, tmp_path):
    export(conn, tmp_path, NOW)
    s = read(tmp_path / "summary.json")
    assert s["tiles"] == 2 and s["folder"] == 2025
    assert s["skp_by_edition"] == {"2021": 1, "2025": 1}
    assert s["generated_at"] == "2026-11-29T09:00:00Z"


def test_events_newest_first(conn, tmp_path):
    export(conn, tmp_path, NOW)
    ev = read(tmp_path / "events.json")
    assert ev[0]["kind"] == "tracking_started" and ev[0]["before"] is None


def test_status_fresh_then_stale_after_48h(conn, tmp_path):
    export(conn, tmp_path, NOW + timedelta(hours=47))
    assert read(tmp_path / "status.json")["stale_sources"] == []
    export(conn, tmp_path, NOW + timedelta(hours=49))
    st = read(tmp_path / "status.json")
    assert st["stale_sources"] == ["tile_index", "tile_files"]
    assert st["sources"]["tile_index"]["last_success"] == "2026-11-29T09:00:00Z"


def test_export_survives_index_outage(conn, tmp_path):
    def down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    later = NOW + timedelta(days=3)
    run_observe(conn, None, later, fetch_index_fn=down, head_many_fn=city)
    export(conn, tmp_path, later)
    assert len(read(tmp_path / "tiles.geojson")["features"]) == 2
    st = read(tmp_path / "status.json")
    assert "tile_index" in st["stale_sources"]
    assert st["sources"]["tile_index"]["last_attempt"] == "2026-12-02T09:00:00Z"


def test_export_before_any_index(tmp_path):
    export(db.connect(":memory:"), tmp_path, NOW)
    assert read(tmp_path / "tiles.geojson")["features"] == []
    assert read(tmp_path / "status.json")["stale_sources"] == ["tile_index", "tile_files"]


def test_writes_are_atomic(conn, tmp_path):
    export(conn, tmp_path, NOW)
    assert not list(tmp_path.rglob("*.tmp"))


def test_moved_link_not_described_by_the_old_files_check(conn, tmp_path):
    # The City repoints a tile to a 2026 folder and the new link's check fails: the old 2025 file's date, edition and
    # 'served' must not be shown against the new link.
    def timeouts(client, urls):
        return {u: obs(u, present=False, status=None, error="ConnectTimeout") for u in urls}

    later = NOW + timedelta(days=1)
    run_observe(conn, None, later, fetch_index_fn=lambda cl: [tile("50G_NORTH3", 2026), tile("52K")],
                head_many_fn=timeouts)
    export(conn, tmp_path, later)
    skp = read(tmp_path / "tiles/50G_NORTH3.json")["skp"]
    assert skp["url"].endswith("/2026/SketchUp/50G_NORTH3.skp")
    assert skp["checked"] is False
    assert skp["present"] is False
    assert skp["last_modified"] is None and skp["edition"] is None and skp["size"] is None
    assert skp["served_in"] == []
    assert all(not h["same_as_current"] for h in skp["history"])


def test_checked_link_is_marked_checked(conn, tmp_path):
    export(conn, tmp_path, NOW)
    assert read(tmp_path / "tiles/50G_NORTH3.json")["skp"]["checked"] is True
