"""The dwelling value layer: Census 2021 average value of dwellings by dissemination area, as dwellings.pmtiles.

The figure is Statistics Canada's "Average value of dwellings ($)" (census profile characteristic 1475): what owner
households said their home, land and building together, would sell for in May 2021. It is not land value and not an
assessment. StatCan suppresses it for small areas; those areas ship with a null value.

The boundaries are StatCan's 2021 cartographic DAs for census division 3520, the City of Toronto, cut once by
scripts/extract_toronto_das.py into data/toronto_das_2021.geojson. Both halves are fixed, so the layer is built once
and rebuilt only when LAYER_VERSION changes. A failed fetch or build never touches the last good file.
"""
import csv
import io
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from tilewatch.events import iso
from tilewatch.publish import clear_leftovers, commit_pair, stage_json, stderr_tail
from tilewatch.sources import SourceUnavailable
from tilewatch.sources.massing import _retry

AREAS = Path(__file__).parent / "data" / "toronto_das_2021.geojson"
# Every DA in Canada for one characteristic: about 8 MB, and StatCan takes close to a minute to answer.
VALUES_URL = ("https://api.statcan.gc.ca/census-recensement/profile/sdmx/rest/data/"
              "STC_CP,DF_DA/A5..1.1475.1")
CHARACTERISTIC = "1475"
TORONTO_CD = "3520"
# 3,560 of Toronto's 3,743 DAs carry a value; anything far short of that is a broken answer.
MIN_VALUES = 3000
FETCH_TIMEOUT = httpx.Timeout(20.0, read=180.0)
# Bump when the tippecanoe options or the feature properties change.
LAYER_VERSION = 1
MIN_ZOOM, MAX_ZOOM = 9, 14


@dataclass
class DwellingsResult:
    status: str  # "built" | "unchanged" | "failed"
    areas: int = 0
    with_value: int = 0
    error: str | None = None


def parse_values(text: str, min_values: int = MIN_VALUES) -> dict[str, int | None]:
    """Toronto's DAs from StatCan's SDMX CSV: DAUID → whole dollars, or None where the figure is suppressed."""
    rows = csv.DictReader(io.StringIO(text))
    if not rows.fieldnames or not {"ALT_GEO_CODE", "CHARACTERISTIC", "OBS_VALUE"} <= set(rows.fieldnames):
        raise SourceUnavailable("census answer is not the expected CSV")
    values: dict[str, int | None] = {}
    for r in rows:
        if r["CHARACTERISTIC"] != CHARACTERISTIC:
            raise SourceUnavailable(f"census answer has characteristic {r['CHARACTERISTIC']}, not {CHARACTERISTIC}")
        dauid = r["ALT_GEO_CODE"]
        if dauid.startswith(TORONTO_CD):
            values[dauid] = round(float(r["OBS_VALUE"])) if r["OBS_VALUE"] else None
    n = sum(v is not None for v in values.values())
    if n < min_values:
        raise SourceUnavailable(f"census answer has only {n} Toronto values")
    return values


def fetch_values(client: httpx.Client, sleep: Callable[[float], None] = time.sleep,
                 min_values: int = MIN_VALUES) -> dict[str, int | None]:
    r = _retry(lambda: client.get(VALUES_URL, timeout=FETCH_TIMEOUT,
                                  headers={"Accept": "application/vnd.sdmx.data+csv;version=1.0.0"}), sleep)
    return parse_values(r.text, min_values)


def features(fc: dict, values: dict[str, int | None]) -> Iterator[dict]:
    for f in fc["features"]:
        dauid = f["properties"]["dauid"]
        yield {"type": "Feature", "geometry": f["geometry"],
               "properties": {"dauid": dauid, "value": values.get(dauid)}}


def _current(sidecar: Path) -> dict | None:
    """The last build's sidecar if it was built with this LAYER_VERSION; a missing or corrupt sidecar is not."""
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == LAYER_VERSION else None


def build_dwellings(out_dir: Path, work_root: Path, now: datetime, fetch_fn: Callable[[], dict[str, int | None]],
                    run_fn=subprocess.run, areas: Path = AREAS) -> DwellingsResult:
    pmtiles, sidecar = out_dir / "dwellings.pmtiles", out_dir / "dwellings.json"
    clear_leftovers(out_dir, "dwellings")
    try:
        if pmtiles.exists() and (last := _current(sidecar)):
            return DwellingsResult("unchanged", last.get("areas", 0), last.get("with_value", 0))
        values = fetch_fn()
        fc = json.loads(areas.read_text())
        out_dir.mkdir(parents=True, exist_ok=True)
        work_root.mkdir(parents=True, exist_ok=True)
        # The work folder lives in the state dir, never in the published data dir.
        work = Path(tempfile.mkdtemp(prefix="dwellings-", dir=work_root))
        tmp_pmtiles = out_dir / "dwellings.tmp.pmtiles"
        try:
            lines, n, k = work / "dwellings.geojsonl", 0, 0
            with lines.open("w") as fh:
                for f in features(fc, values):
                    fh.write(json.dumps(f, separators=(",", ":")) + "\n")
                    n += 1
                    k += f["properties"]["value"] is not None
            cmd = ["tippecanoe", "-o", str(tmp_pmtiles), "-t", str(work), "-l", "dwellings", f"-Z{MIN_ZOOM}",
                   f"-z{MAX_ZOOM}", "--detect-shared-borders", "--no-tiny-polygon-reduction", "-P", "--force", "-q",
                   str(lines)]
            run_fn(cmd, check=True, capture_output=True)
            tmp_sidecar = stage_json(sidecar, {"census": "2021", "version": LAYER_VERSION, "areas": n,
                                               "with_value": k, "built_at": iso(now)})
            commit_pair(tmp_pmtiles, pmtiles, tmp_sidecar, sidecar)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            tmp_pmtiles.unlink(missing_ok=True)
            (out_dir / "dwellings.json.tmp").unlink(missing_ok=True)
        return DwellingsResult("built", n, k)
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return DwellingsResult("failed", error=f"{type(e).__name__}: {e}{stderr_tail(e)}")
