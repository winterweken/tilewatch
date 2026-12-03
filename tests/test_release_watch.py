import json
from datetime import UTC, date, datetime, timedelta

import pytest
import shapely

from conftest import tile
from tilewatch import db
from tilewatch.compare import COUNT_KEYS, METHOD_VERSION, OUTSIDE
from tilewatch.release_watch import PairOutput, pair_changes, run_releases
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import ReleaseResource

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
SEED = {"2016": (2016, 11, 15), "2017": (2017, 11, 15), "2018": (2018, 11, 14), "2019": (2019, 11, 7),
        "2020": (2020, 11, 20), "2021": (2021, 11, 15), "2022": (2022, 11, 30), "2023": (2023, 12, 8),
        "2025": (2025, 12, 2)}


def res(year, size=90_000_000, when=None):
    y, m, d = SEED.get(year, (int(year), 12, 1))
    return ReleaseResource(year, f"id{year}", f"https://ckan0.cf.opendata.inter.prod-toronto.ca/{year}.zip",
                           when or datetime(y, m, d, 17, 0, tzinfo=UTC), size)


def catalogue(*extra, drop=(), change=None):
    rs = [res(y) for y in SEED if y not in drop] + [res(y) for y in extra]
    if change:
        rs = [change.get(r.year, r) for r in rs]
    return lambda client, **kw: sorted(rs, key=lambda r: r.year)


class Fakes:
    def __init__(self):
        self.downloads, self.pairs = [], []
        self.fail_download, self.fail_pair = set(), set()

    def download(self, client, r, dest, **kw):
        if r.year in self.fail_download:
            raise SourceUnavailable(f"{r.year} release download: HTTP 503")
        self.downloads.append(r.year)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(r.version)
        return f"sha-{r.version}", 3

    def compare(self, old_zip, new_zip, old, new, tiles):
        if (old, new) in self.fail_pair:
            raise RuntimeError("out of memory")
        self.pairs.append((old, new))
        counts = {t: dict.fromkeys(COUNT_KEYS, 0) for t in (*sorted(tiles), OUTSIDE)}
        counts[min(tiles)]["added"] = 1
        return PairOutput(counts, [("added", shapely.to_wkb(shapely.box(0, 0, 1, 1))),
                                   ("removed", shapely.to_wkb(shapely.box(5, 5, 6, 6)))])


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    fid = c.execute("INSERT INTO fetches (source, started_at, finished_at, ok) VALUES "
                    "('tile_index', '2026-12-03T09:00:00Z', '2026-12-03T09:00:01Z', 1)").lastrowid
    for name in ("52K", "53K"):
        t = tile(name)
        c.execute("INSERT INTO tiles VALUES (?,?,?,?,?)", (fid, name, json.dumps(t.outline), t.skp_url, t.dwg_url))
    return c


def run(conn, tmp_path, fakes, fetch, now=NOW):
    return run_releases(conn, None, now, tmp_path / "massing", fetch_fn=fetch, download_fn=fakes.download,
                        compare_pair_fn=fakes.compare)


def events(conn):
    return [(r["kind"], r["subject"]) for r in conn.execute("SELECT kind, subject FROM events ORDER BY id")]


def pairs(conn):
    return [(r["old"], r["new"]) for r in conn.execute("SELECT old, new FROM pairs ORDER BY old")]


def test_first_catalogue_is_silent(conn, tmp_path):
    f = Fakes()
    r = run(conn, tmp_path, f, catalogue())
    assert r.ok and r.published == 0 and r.downloaded == 9 and r.pairs_computed == 8
    assert events(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 9
    assert conn.execute("SELECT published FROM releases WHERE year='2025'").fetchone()[0] == "2025-12-02"
    assert pairs(conn)[-1] == ("2023", "2025") and len(pairs(conn)) == 8
    assert conn.execute("SELECT COUNT(*) FROM pair_tiles WHERE old='2023'").fetchone()[0] == 3  # 52K, 53K, outside
    assert conn.execute("SELECT method FROM pairs LIMIT 1").fetchone()[0] == METHOD_VERSION
    last = conn.execute("SELECT ok FROM fetches WHERE source='massing_releases'").fetchone()
    assert last["ok"] == 1


def test_new_release_is_published(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    f.downloads.clear(), f.pairs.clear()
    r = run(conn, tmp_path, f, catalogue("2026"), now=NOW + timedelta(days=1))
    assert events(conn) == [("release_published", "2026 release")]
    assert f.downloads == ["2026"] and f.pairs == [("2025", "2026")]
    assert r.published == 1 and r.pairs_computed == 1
    assert conn.execute("SELECT published FROM releases WHERE year='2026'").fetchone()[0] == "2026-12-01"


def test_reupload_with_same_catalogue_entry_is_silent(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    f.downloads.clear(), f.pairs.clear()
    r = run(conn, tmp_path, f, catalogue(), now=NOW + timedelta(days=1))
    assert events(conn) == [] and f.downloads == [] and f.pairs == []
    assert r.ok and r.downloaded == 0 and r.pairs_computed == 0


def test_changed_catalogue_entry_is_replaced(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    f.downloads.clear(), f.pairs.clear()
    run(conn, tmp_path, f, catalogue(change={"2023": res("2023", size=95_000_000)}), now=NOW + timedelta(days=1))
    assert events(conn) == [("release_replaced", "2023 release")]
    assert f.downloads == ["2023"]
    assert f.pairs == [("2022", "2023"), ("2023", "2025")]
    assert conn.execute("SELECT published FROM releases WHERE year='2023'").fetchone()[0] == "2023-12-08"


def test_missing_release_is_no_longer_listed_and_breaks_no_pair_across_it(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    f.pairs.clear()
    run(conn, tmp_path, f, catalogue(drop=("2022",)), now=NOW + timedelta(days=1))
    assert events(conn) == [("no_longer_listed", "2022 release")]
    assert f.pairs == []
    assert ("2021", "2023") not in pairs(conn)
    assert ("2021", "2022") in pairs(conn) and ("2022", "2023") in pairs(conn)
    assert conn.execute("SELECT listed FROM releases WHERE year='2022'").fetchone()[0] == 0


def test_failed_download_keeps_going(conn, tmp_path):
    f = Fakes()
    f.fail_download = {"2019"}
    r = run(conn, tmp_path, f, catalogue())
    assert events(conn) == [("source_unavailable", "massing_releases")]
    assert not r.ok
    assert ("2018", "2019") not in pairs(conn) and ("2019", "2020") not in pairs(conn)
    assert ("2023", "2025") in pairs(conn)
    assert conn.execute("SELECT ok FROM fetches WHERE source='massing_releases'").fetchone()[0] == 0


def test_compare_crash_is_isolated(conn, tmp_path):
    f = Fakes()
    f.fail_pair = {("2021", "2022")}
    r = run(conn, tmp_path, f, catalogue())
    assert events(conn) == []
    assert not r.ok and "out of memory" in r.error
    assert len(pairs(conn)) == 7 and ("2021", "2022") not in pairs(conn)
    row = conn.execute("SELECT ok, error FROM fetches WHERE source='massing_releases'").fetchone()
    assert row["ok"] == 0 and "out of memory" in row["error"]
    assert conn.execute("SELECT COUNT(*) FROM pair_tiles WHERE old='2021'").fetchone()[0] == 0


def test_catalogue_outage_is_one_event(conn, tmp_path):
    def down(client, **kw):
        raise SourceUnavailable("massing releases: HTTP 503")

    r = run(conn, tmp_path, Fakes(), down)
    assert not r.ok and events(conn) == [("source_unavailable", "massing_releases")]


def test_tile_index_change_recomputes_pairs(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    f.pairs.clear()
    fid = conn.execute("INSERT INTO fetches (source, started_at, finished_at, ok) VALUES "
                       "('tile_index', '2026-12-04T09:00:00Z', '2026-12-04T09:00:01Z', 1)").lastrowid
    t = tile("52K")
    conn.execute("INSERT INTO tiles VALUES (?,?,?,?,?)", (fid, "52K", json.dumps(t.outline), t.skp_url, t.dwg_url))
    run(conn, tmp_path, f, catalogue(), now=NOW + timedelta(days=1))
    assert len(f.pairs) == 8
    assert conn.execute("SELECT COUNT(*) FROM pair_tiles WHERE old='2023'").fetchone()[0] == 2  # 52K, outside


def test_no_tile_index_skips_pairs(tmp_path):
    c = db.connect(":memory:")
    f = Fakes()
    r = run(c, tmp_path, f, catalogue())
    assert r.ok and r.downloaded == 9 and f.pairs == [] and pairs(c) == []


def test_an_unexpected_download_error_is_recorded_not_raised(conn, tmp_path):
    f = Fakes()

    def disk_full(client, r, dest, **kw):
        if r.year == "2019":
            raise OSError(28, "No space left on device")
        return f.download(client, r, dest, **kw)

    r = run_releases(conn, None, NOW, tmp_path / "massing", fetch_fn=catalogue(), download_fn=disk_full,
                     compare_pair_fn=f.compare)
    assert not r.ok and "No space left" in r.error
    assert events(conn) == []  # an internal failure is not a City outage
    assert ("2023", "2025") in pairs(conn)
    row = conn.execute("SELECT ok, finished_at, error FROM fetches WHERE source='massing_releases'").fetchone()
    assert row["ok"] == 0 and row["finished_at"] and "No space left" in row["error"]


def test_a_malformed_catalogue_is_recorded_not_raised(conn, tmp_path):
    def broken(client, **kw):
        raise AttributeError("'str' object has no attribute 'get'")

    r = run(conn, tmp_path, Fakes(), broken)
    assert not r.ok and "AttributeError" in r.error
    row = conn.execute("SELECT ok, finished_at FROM fetches WHERE source='massing_releases'").fetchone()
    assert row["ok"] == 0 and row["finished_at"]


def test_the_public_outage_note_never_carries_the_server_path(conn, tmp_path):
    f = Fakes()

    def unreadable(client, r, dest, **kw):
        if r.year == "2019":
            raise SourceUnavailable("2019 release download: unreadable shapefile") from RuntimeError(
                "/vsizip//var/lib/tilewatch/raw/massing/2019.tmp.zip/x.shp: not recognized")
        return f.download(client, r, dest, **kw)

    run_releases(conn, None, NOW, tmp_path / "massing", fetch_fn=catalogue(), download_fn=unreadable,
                 compare_pair_fn=f.compare)
    note = conn.execute("SELECT note FROM events WHERE kind='source_unavailable'").fetchone()[0]
    assert note == "2019 release download: unreadable shapefile"
    assert "/var/lib" in conn.execute("SELECT error FROM fetches WHERE source='massing_releases'").fetchone()[0]


def test_downloads_stop_when_the_time_budget_is_spent(conn, tmp_path):
    f = Fakes()
    clock = [0.0]

    def slow(client, r, dest, deadline=None, **kw):
        clock[0] += 400  # each download takes 400 s
        return f.download(client, r, dest)

    r = run_releases(conn, None, NOW, tmp_path / "massing", fetch_fn=catalogue(), download_fn=slow,
                     compare_pair_fn=f.compare, clock=lambda: clock[0], download_budget_s=1000)
    assert f.downloads == ["2016", "2017", "2018"]
    assert not r.ok and "time" in r.error and r.downloaded == 3
    assert events(conn) == []  # our own budget, not a City outage
    assert pairs(conn) == [("2016", "2017"), ("2017", "2018")]


def test_the_deadline_reaches_the_downloader(conn, tmp_path):
    seen = []
    f = Fakes()

    def spy(client, r, dest, deadline=None, **kw):
        seen.append(deadline)
        return f.download(client, r, dest)

    run_releases(conn, None, NOW, tmp_path / "massing", fetch_fn=catalogue(), download_fn=spy,
                 compare_pair_fn=f.compare, clock=lambda: 50.0, download_budget_s=1000)
    assert set(seen) == {1050.0}


def test_store_pair_writes_changes_and_replaces_them(conn, tmp_path):
    f = Fakes()
    run(conn, tmp_path, f, catalogue())
    n = conn.execute("SELECT COUNT(*) FROM pair_changes WHERE old='2023' AND new='2025'").fetchone()[0]
    assert n == 2
    conn.execute("UPDATE pairs SET method = method - 1")  # an older method: every pair is recomputed
    f.pairs.clear()
    run(conn, tmp_path, f, catalogue(), now=NOW + timedelta(days=1))
    assert len(f.pairs) == 8
    assert conn.execute("SELECT COUNT(*) FROM pair_changes WHERE old='2023' AND new='2025'").fetchone()[0] == 2


def test_pair_changes_after_date(conn, tmp_path):
    run(conn, tmp_path, Fakes(), catalogue())
    rows = pair_changes(conn, date(2024, 1, 1))
    assert {y for y, _, _ in rows} == {"2025"}
    assert sorted(c for _, c, _ in rows) == ["added", "removed"]
    assert rows[0][2].geom_type == "Polygon"
    assert len(pair_changes(conn, date(2000, 1, 1))) == 16  # 8 pairs x 2
