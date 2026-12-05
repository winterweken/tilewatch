import fcntl
import json

import pytest

from tilewatch import cli
from tilewatch.config import Paths
from tilewatch.sources import SourceUnavailable


@pytest.fixture(autouse=True)
def offline_developments(monkeypatch):
    """Keep every CLI test off the City's servers: the applications, lots and developments steps are faked unless a
    test sets its own."""
    from tilewatch.developments.build import DevResult
    from tilewatch.developments.permit_store import PermitRunResult
    from tilewatch.developments.store import AppRunResult
    from tilewatch.dwellings import DwellingsResult
    from tilewatch.sources.lots import LotsResult

    monkeypatch.setattr(cli, "run_applications", lambda *a, **kw: AppRunResult(False, 0, 0, False))
    monkeypatch.setattr(cli, "run_permits", lambda *a, **kw: PermitRunResult(False, 0, 0, "offline"))
    monkeypatch.setattr(cli, "watch_labels", lambda *a, **kw: [])
    monkeypatch.setattr(cli, "refresh_address_points", lambda *a, **kw: LotsResult("failed", "offline"))
    monkeypatch.setattr(cli, "refresh_lots", lambda *a, **kw: LotsResult("failed", "offline"))
    monkeypatch.setattr(cli, "build_developments", lambda *a, **kw: DevResult("no_lots"))
    monkeypatch.setattr(cli, "build_dwellings", lambda *a, **kw: DwellingsResult("unchanged", 3743, 3560))


def test_lock_refuses_second_run(tmp_path, capsys):
    Paths(tmp_path).lock.touch()
    with open(Paths(tmp_path).lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = cli.main(["export", "--home", str(tmp_path), "--out", str(tmp_path / "out")])
    assert code == 75
    assert "another tilewatch run is in progress" in capsys.readouterr().err


def test_run_exits_zero_on_outage(tmp_path, monkeypatch):
    def down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    def ckan_down(client, **kw):
        raise SourceUnavailable("massing releases: HTTP 503")

    monkeypatch.setattr(cli, "fetch_index", down)
    monkeypatch.setattr(cli, "fetch_releases", ckan_down)
    code = cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")])
    assert code == 0
    events = json.loads((tmp_path / "out" / "events.json").read_text())
    assert sorted((e["kind"], e["subject"]) for e in events) == [("source_unavailable", "massing_releases"),
                                                                 ("source_unavailable", "tile_index")]


def test_cli_run_survives_release_failure(tmp_path, monkeypatch, index_geojson, capsys):
    from conftest import obs

    def ckan_down(client, **kw):
        raise SourceUnavailable("massing releases: HTTP 503")

    from tilewatch.sources.tile_index import TileRecord
    tiles = [TileRecord("52K", {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
                        "https://opendata.toronto.ca/city.planning/3d-massing/2025/SketchUp/52K.skp",
                        "https://opendata.toronto.ca/city.planning/3d-massing/2025/AutoCAD/52K.dwg")]
    monkeypatch.setattr(cli, "fetch_index", lambda client: tiles)
    monkeypatch.setattr(cli, "head_many", lambda client, urls: {u: obs(u) for u in urls})
    monkeypatch.setattr(cli, "fetch_releases", ckan_down)
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "tiles" / "52K.json").exists()
    assert "releases FAILED" in capsys.readouterr().out


def test_export_creates_home(tmp_path):
    home = tmp_path / "state"
    assert cli.main(["export", "--home", str(home), "--out", str(tmp_path / "out")]) == 0
    assert (home / "tilewatch.db").exists()


def test_cli_run_exports_even_when_the_release_step_crashes(tmp_path, monkeypatch, capsys):
    def index_down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    def crash(*a, **kw):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cli, "fetch_index", index_down)
    monkeypatch.setattr(cli, "run_releases", crash)
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "summary.json").exists()
    assert "releases FAILED" in capsys.readouterr().out


def test_run_builds_massing_and_survives_its_failure(tmp_path, monkeypatch, capsys):
    from tilewatch.massing_tiles import MassingResult

    def index_down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    def ckan_down(client, **kw):
        raise SourceUnavailable("massing releases: HTTP 503")

    monkeypatch.setattr(cli, "fetch_index", index_down)
    monkeypatch.setattr(cli, "fetch_releases", ckan_down)

    monkeypatch.setattr(cli, "build_massing", lambda *a, **kw: MassingResult("built", "2025", None))
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert "massing built: 2025" in capsys.readouterr().out

    def crash(*a, **kw):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cli, "build_massing", crash)
    (tmp_path / "out" / "summary.json").unlink()  # so the assertion below proves the export ran after the crash
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    out = capsys.readouterr()
    assert "massing FAILED" in out.out
    assert "tilewatch: massing: RuntimeError: unexpected" in out.err
    assert (tmp_path / "out" / "summary.json").exists()


def test_cli_run_order(tmp_path, monkeypatch, capsys):
    from tilewatch.developments.build import DevResult
    from tilewatch.developments.store import AppRunResult
    from tilewatch.massing_tiles import MassingResult
    from tilewatch.sources.lots import LotsResult

    def index_down(client):
        raise SourceUnavailable("tile index: HTTP 503")

    def ckan_down(client, **kw):
        raise SourceUnavailable("massing releases: HTTP 503")

    seen = {}
    monkeypatch.setattr(cli, "fetch_index", index_down)
    monkeypatch.setattr(cli, "fetch_releases", ckan_down)
    monkeypatch.setattr(cli, "build_massing", lambda *a, **kw: MassingResult("unchanged", "2025"))
    monkeypatch.setattr(cli, "run_applications", lambda conn, client, now: AppRunResult(True, 3, 15483, True))

    def lots(conn, client, now, raw_dir):
        seen["lots_dir"] = raw_dir
        return LotsResult("current")

    def dev(conn, lots_path, address_path, work_parent, out_dir, now):
        seen["work_parent"] = work_parent
        seen["address_path"] = address_path
        return DevResult("built", 4210, None)

    def addresses(conn, client, now, raw_dir):
        seen["address_dir"] = raw_dir
        return LotsResult("downloaded")

    from tilewatch.developments.permit_store import PermitRunResult
    monkeypatch.setattr(cli, "run_permits", lambda conn, client, now: PermitRunResult(True, 2, 1456))
    monkeypatch.setattr(cli, "watch_labels", lambda conn, client, now: seen.setdefault("labels", True) and [])
    monkeypatch.setattr(cli, "refresh_address_points", addresses)
    monkeypatch.setattr(cli, "refresh_lots", lots)
    monkeypatch.setattr(cli, "build_developments", dev)
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    lines = ["releases FAILED", "massing unchanged: 2025", "applications ok: 15483 rows, 3 events",
             "permits ok: 1456 permits, 2 events", "address points downloaded", "lots current",
             "developments built: 4210 sites"]
    positions = [out.index(x) for x in lines]
    assert positions == sorted(positions)
    assert seen == {"lots_dir": tmp_path / "raw" / "lots", "address_dir": tmp_path / "raw" / "address_points",
                    "labels": True, "work_parent": tmp_path, "address_path": None}

    def crash(*a, **kw):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(cli, "build_developments", crash)
    (tmp_path / "out" / "summary.json").unlink()
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    res = capsys.readouterr()
    assert "developments FAILED: crashed" in res.out
    assert "tilewatch: developments: RuntimeError: unexpected" in res.err
    assert (tmp_path / "out" / "summary.json").exists()


def test_cli_run_reports_the_dwelling_layer(tmp_path, monkeypatch, capsys):
    def down(*a, **kw):
        raise SourceUnavailable("offline")

    monkeypatch.setattr(cli, "fetch_index", down)
    monkeypatch.setattr(cli, "fetch_releases", down)
    assert cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")]) == 0
    assert "dwellings unchanged: 3560 of 3743 areas" in capsys.readouterr().out
