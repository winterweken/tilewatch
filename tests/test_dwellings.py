import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from tilewatch import dwellings
from tilewatch.dwellings import build_dwellings, features, fetch_values, parse_values
from tilewatch.sources import SourceUnavailable

NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
HEADER = ("DATAFLOW,FREQ,TIME_PERIOD,REF_AREA,GENDER,CHARACTERISTIC,STATISTIC,OBS_VALUE,DECIMALS,FLAG,TOPIC,NOTE,"
          "RELEASE_DATE,GEO_LEVEL,ALT_GEO_CODE,GEO_DESC,PROV_TERR,DATA_QUALITY_FLAG,TNR_LF,TNR_SF,CI_LOW,CI_HIGH")


def _row(dauid, value, characteristic="1475"):
    return (f"STC_CP:DF_DA(1.3),A5,2021,2021S0512{dauid},1,{characteristic},1,{value},0,,10,66,2022-09-21,13,"
            f"{dauid},2021S0512{dauid},35,00000,1.8,2.0,,")


def _csv(*rows):
    return "\n".join([HEADER, *rows]) + "\n"


def test_parse_keeps_toronto_rows_and_reads_blanks_as_suppressed():
    text = _csv(_row("35200002", "1052000"), _row("35200003", ""), _row("35210001", "900000"),
                _row("12030078", "198000"))
    assert parse_values(text, min_values=1) == {"35200002": 1052000, "35200003": None}


def test_parse_refuses_another_characteristic():
    with pytest.raises(SourceUnavailable, match="characteristic"):
        parse_values(_csv(_row("35200002", "1052000", characteristic="1474")), min_values=1)


def test_parse_refuses_a_short_answer():
    with pytest.raises(SourceUnavailable, match="1 Toronto values"):
        parse_values(_csv(_row("35200002", "1052000"), _row("35200003", "")), min_values=2)


def test_parse_refuses_a_page_that_is_not_the_csv():
    with pytest.raises(SourceUnavailable):
        parse_values("<!DOCTYPE html><html>blocked</html>", min_values=1)


def test_fetch_asks_for_csv_and_retries_server_errors():
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(503)
        return httpx.Response(200, text=_csv(_row("35200002", "1052000")))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert fetch_values(client, sleep=lambda s: None, min_values=1) == {"35200002": 1052000}
    assert len(seen) == 2
    assert "csv" in seen[-1].headers["accept"]
    assert seen[-1].url.path.endswith("/STC_CP,DF_DA/A5..1.1475.1")


def _areas(tmp_path):
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"dauid": d},
         "geometry": {"type": "Polygon", "coordinates": [[[-79.4, 43.7], [-79.39, 43.7], [-79.39, 43.71], [-79.4, 43.7]]]}}
        for d in ("35200002", "35200003", "35200004")]}
    p = tmp_path / "das.geojson"
    p.write_text(json.dumps(fc))
    return p


def test_features_carry_the_value_or_null():
    fc = {"features": [{"type": "Feature", "properties": {"dauid": "35200002"}, "geometry": {"type": "Point"}},
                       {"type": "Feature", "properties": {"dauid": "35200003"}, "geometry": {"type": "Point"}},
                       {"type": "Feature", "properties": {"dauid": "35200004"}, "geometry": {"type": "Point"}}]}
    got = list(features(fc, {"35200002": 1052000, "35200003": None}))
    assert [f["properties"] for f in got] == [{"dauid": "35200002", "value": 1052000},
                                              {"dauid": "35200003", "value": None},
                                              {"dauid": "35200004", "value": None}]


def test_the_shipped_boundaries_are_torontos_das():
    fc = json.loads(dwellings.AREAS.read_text())
    ids = [f["properties"]["dauid"] for f in fc["features"]]
    assert len(ids) == len(set(ids)) > 3500
    assert all(i.startswith("3520") for i in ids)


class Fake:
    def __init__(self, fail=None):
        self.calls, self.argv, self.fail, self.lines = 0, None, fail, None

    def __call__(self, cmd, **kw):
        self.calls += 1
        self.argv = cmd
        if self.fail:
            raise self.fail
        self.lines = [json.loads(x) for x in Path(cmd[-1]).read_text().splitlines()]
        Path(cmd[cmd.index("-o") + 1]).write_bytes(f"pmtiles{self.calls}".encode())


VALUES = {"35200002": 1052000, "35200003": None}


def _build(tmp_path, fake, fetch=lambda: VALUES):
    return build_dwellings(tmp_path / "out", tmp_path, NOW, fetch_fn=fetch, run_fn=fake, areas=_areas(tmp_path))


def test_builds_once_then_leaves_it(tmp_path):
    fake, out = Fake(), tmp_path / "out"
    r = _build(tmp_path, fake)
    assert r.status == "built" and r.areas == 3 and r.with_value == 1
    assert (out / "dwellings.pmtiles").read_bytes() == b"pmtiles1"
    assert json.loads((out / "dwellings.json").read_text()) == {
        "census": "2021", "version": dwellings.LAYER_VERSION, "areas": 3, "with_value": 1,
        "built_at": "2026-12-05T09:00:00Z"}
    assert fake.argv[fake.argv.index("-l") + 1] == "dwellings"
    assert [f["properties"]["value"] for f in fake.lines] == [1052000, None, None]

    def no_fetch():
        raise AssertionError("an unchanged layer must not ask StatCan again")

    again = _build(tmp_path, fake, fetch=no_fetch)
    assert (again.status, again.areas, again.with_value) == ("unchanged", 3, 1)
    assert fake.calls == 1


def test_rebuilds_when_the_layer_version_changes(tmp_path):
    fake, out = Fake(), tmp_path / "out"
    _build(tmp_path, fake)
    side = json.loads((out / "dwellings.json").read_text())
    side["version"] = dwellings.LAYER_VERSION - 1
    (out / "dwellings.json").write_text(json.dumps(side))
    assert _build(tmp_path, fake).status == "built" and fake.calls == 2


def test_a_failed_fetch_keeps_the_last_good_file(tmp_path):
    fake, out = Fake(), tmp_path / "out"
    _build(tmp_path, fake)
    (out / "dwellings.json").write_text("{}")  # force a rebuild

    def down():
        raise SourceUnavailable("HTTP 403")

    r = _build(tmp_path, fake, fetch=down)
    assert r.status == "failed" and "HTTP 403" in r.error
    assert (out / "dwellings.pmtiles").read_bytes() == b"pmtiles1"


def test_a_failed_tippecanoe_leaves_nothing_behind(tmp_path):
    out = tmp_path / "out"
    boom = subprocess.CalledProcessError(1, "tippecanoe", stderr=b"bad")
    r = _build(tmp_path, Fake(fail=boom))
    assert r.status == "failed"
    assert not (out / "dwellings.pmtiles").exists() and not (out / "dwellings.json").exists()
    assert not list(out.glob("*.tmp*")) and not list(tmp_path.glob("dwellings-*"))
