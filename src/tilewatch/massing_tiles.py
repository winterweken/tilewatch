"""The 3D layer's tile file: the latest release's shapes and heights as massing.pmtiles (design: 3D massing).

Rebuilt only when the release's sha256 or TILE_VERSION differs from what massing.json records. A failed build never touches the
last good file: tippecanoe writes to a temp name that is renamed into place only on success.
"""
import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import shapely

from tilewatch import releases
from tilewatch.compare import MassingShapes, load_shapes, to_lonlat
from tilewatch.events import iso
from tilewatch.publish import clear_leftovers
from tilewatch.publish import commit_pair as _commit
from tilewatch.publish import stage_json as _stage_json
from tilewatch.publish import stderr_tail as _stderr

PREV = "massing.prev.pmtiles"
# Bump when the tippecanoe options change, so the next nightly run rebuilds an unchanged release.
# 2: tiles start at z14 (z13 tiles were up to 360 KB and drawn nearly transparent) and are capped at 100 KB.
# 3: the 2026 layout is read as one footprint per building, not one feature per 3D face.
# 4: one feature per roof face for a faces-layout release, each with its own height.
TILE_VERSION = 4
MIN_ZOOM, MAX_ZOOM, MAX_TILE_BYTES = 14, 16, 100_000


@dataclass
class MassingResult:
    status: str  # "built" | "unchanged" | "no_release" | "failed"
    year: str | None = None
    error: str | None = None


def _height(v: float) -> float | None:
    return None if math.isnan(v) else round(float(v), 1)


def features(shapes: MassingShapes) -> Iterator[dict]:
    """GeoJSON Features in lon/lat; heights rounded to 0.1 m, NaN as null."""
    geoms = shapely.transform(shapes.geoms, to_lonlat)
    for g, h, avg, mx, src in zip(geoms, shapes.height, shapes.avg_height, shapes.max_height, shapes.height_src,
                                  strict=True):
        yield {"type": "Feature", "geometry": json.loads(shapely.to_geojson(g)),
               "properties": {"height": _height(h), "avg_height": _height(avg), "max_height": _height(mx),
                              "height_src": str(src)}}


def _is_current(sidecar: Path, sha: str) -> bool:
    """True when the last build recorded this sha and this TILE_VERSION; a missing or corrupt sidecar is not."""
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("sha256") == sha and data.get("version") == TILE_VERSION


def _write_features(year: str, zip_path: Path, lines: Path) -> tuple[int, bool]:
    """Write one GeoJSON line per shape; returns the count and whether they are roof faces. Holding the shapes only
    here keeps over a million geometries out of memory while tippecanoe runs."""
    shapes = load_shapes(year, zip_path)
    n = 0
    with lines.open("w") as fh:
        for f in features(shapes):
            fh.write(json.dumps(f, separators=(",", ":")) + "\n")
            n += 1
    return n, shapes.faces


def build_massing(conn, raw_dir: Path, out_dir: Path, now: datetime, run_fn=subprocess.run) -> MassingResult:
    year = releases.latest_release(conn)
    row = conn.execute("SELECT file_sha256 FROM releases WHERE year=?", (year,)).fetchone()
    zip_path = raw_dir / f"{year}.zip"
    if row is None or row["file_sha256"] is None or not zip_path.exists():
        return MassingResult("no_release", year)
    sha = row["file_sha256"]
    pmtiles, sidecar = out_dir / "massing.pmtiles", out_dir / "massing.json"
    clear_leftovers(out_dir, "massing")
    try:
        if pmtiles.exists() and _is_current(sidecar, sha):
            return MassingResult("unchanged", year)
        out_dir.mkdir(parents=True, exist_ok=True)
        # The work folder lives in the state dir, never in the published data dir: a killed run must not leave a
        # 270 MB geojsonl where the site is served from.
        work = Path(tempfile.mkdtemp(prefix="massing-", dir=raw_dir.parent))
        try:
            lines, tmp_pmtiles = work / "massing.geojsonl", out_dir / "massing.tmp.pmtiles"
            n, faces = _write_features(year, zip_path, lines)  # the shapes are gone before tippecanoe starts
            cmd = ["tippecanoe", "-o", str(tmp_pmtiles), "-t", str(work), "-l", "massing", f"-Z{MIN_ZOOM}",
                   f"-z{MAX_ZOOM}", f"--maximum-tile-bytes={MAX_TILE_BYTES}", "--drop-smallest-as-needed", "-P", "--force", "-q", str(lines)]
            run_fn(cmd, check=True, capture_output=True)
            tmp_sidecar = _stage_json(sidecar, {"year": year, "sha256": sha, "version": TILE_VERSION,
                                                     "buildings": n, "faces": faces,
                                                     "built_at": iso(now)})
            _commit(tmp_pmtiles, pmtiles, tmp_sidecar, sidecar)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            (out_dir / "massing.tmp.pmtiles").unlink(missing_ok=True)
            (out_dir / "massing.json.tmp").unlink(missing_ok=True)
        return MassingResult("built", year)
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return MassingResult("failed", year, f"{type(e).__name__}: {e}{_stderr(e)}")
