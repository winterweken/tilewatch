import fcntl
import json

from tilewatch import cli
from tilewatch.config import Paths
from tilewatch.sources import SourceUnavailable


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

    monkeypatch.setattr(cli, "fetch_index", down)
    code = cli.main(["run", "--home", str(tmp_path), "--out", str(tmp_path / "out")])
    assert code == 0
    events = json.loads((tmp_path / "out" / "events.json").read_text())
    assert [e["kind"] for e in events] == ["source_unavailable"]


def test_export_creates_home(tmp_path):
    home = tmp_path / "state"
    assert cli.main(["export", "--home", str(home), "--out", str(tmp_path / "out")]) == 0
    assert (home / "tilewatch.db").exists()
