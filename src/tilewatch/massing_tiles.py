"""The 3D layer's tile file: the latest release's footprints and heights as massing.pmtiles (design: 3D massing).

Rebuilt only when the release's sha256 or TILE_VERSION differs from what massing.json records. A failed build never touches the
last good file: tippecanoe writes to a temp name that is renamed into place only on success.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import shapely

from tilewatch import releases
from tilewatch.compare import R_EARTH, Release, load_release
from tilewatch.events import iso

STDERR_MAX = 500
PREV = "massing.prev.pmtiles"
# Bump when the tippecanoe options change, so the next nightly run rebuilds an unchanged release.
# 2: tiles start at z14 (z13 tiles were up to 360 KB and drawn nearly transparent) and are capped at 100 KB.
TILE_VERSION = 2
MIN_ZOOM, MAX_ZOOM, MAX_TILE_BYTES = 14, 16, 100_000


@dataclass
class MassingResult:
    status: str  # "built" | "unchanged" | "no_release" | "failed"
    year: str | None = None
    error: str | None = None


def _to_lonlat(coords: np.ndarray) -> np.ndarray:
    """Inverse of compare._to_mercator (spherical Web Mercator)."""
    lon = np.degrees(coords[:, 0] / R_EARTH)
    lat = np.degrees(2 * np.arctan(np.exp(coords[:, 1] / R_EARTH)) - math.pi / 2)
    return np.column_stack([lon, lat])


def _height(v: float) -> float | None:
    return None if math.isnan(v) else round(float(v), 1)


def features(release: Release) -> Iterator[dict]:
    """GeoJSON Features in lon/lat; heights rounded to 0.1 m, NaN as null."""
    geoms = shapely.transform(release.geoms, _to_lonlat)
    for g, avg, mx, src in zip(geoms, release.avg_height, release.max_height, release.height_src, strict=True):
        yield {"type": "Feature", "geometry": json.loads(shapely.to_geojson(g)),
               "properties": {"avg_height": _height(avg), "max_height": _height(mx), "height_src": str(src)}}


def _stage_json(path: Path, data) -> Path:
    """Write data next to path under a temp name; the caller renames it into place."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    return tmp


def _commit(tmp_pmtiles: Path, pmtiles: Path, tmp_sidecar: Path, sidecar: Path) -> None:
    """Put the new tiles and sidecar in place as a pair. If either rename fails, the previous pair is put back,
    so the site never ships new geometry with old metadata (or tiles with no sidecar)."""
    prev = pmtiles.with_name(PREV)
    had_prev = pmtiles.exists()
    if had_prev:
        os.replace(pmtiles, prev)
    try:
        os.replace(tmp_pmtiles, pmtiles)
        os.replace(tmp_sidecar, sidecar)
    except BaseException:
        if had_prev:
            os.replace(prev, pmtiles)
        else:
            pmtiles.unlink(missing_ok=True)
        raise
    prev.unlink(missing_ok=True)


def _is_current(sidecar: Path, sha: str) -> bool:
    """True when the last build recorded this sha and this TILE_VERSION; a missing or corrupt sidecar is not."""
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("sha256") == sha and data.get("version") == TILE_VERSION


def _stderr(e: BaseException) -> str:
    err = getattr(e, "stderr", None)
    if not err:
        return ""
    text = err.decode(errors="replace") if isinstance(err, bytes) else str(err)
    return " | " + text.strip()[:STDERR_MAX]


def _clear_leftovers(out_dir: Path) -> None:
    """Remove what a killed earlier run (timeout, OOM) may have left in the public data dir."""
    if not out_dir.is_dir():
        return
    for p in out_dir.glob("massing-*"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    for name in ("massing.tmp.pmtiles", "massing.pmtiles.tmp"):
        (out_dir / name).unlink(missing_ok=True)
    # A run killed mid-commit leaves the previous tiles under PREV: put them back if nothing replaced them.
    prev, pmtiles = out_dir / PREV, out_dir / "massing.pmtiles"
    if prev.exists():
        if pmtiles.exists():
            prev.unlink()
        else:
            os.replace(prev, pmtiles)


def build_massing(conn, raw_dir: Path, out_dir: Path, now: datetime, run_fn=subprocess.run) -> MassingResult:
    year = releases.latest_release(conn)
    row = conn.execute("SELECT file_sha256 FROM releases WHERE year=?", (year,)).fetchone()
    zip_path = raw_dir / f"{year}.zip"
    if row is None or row["file_sha256"] is None or not zip_path.exists():
        return MassingResult("no_release", year)
    sha = row["file_sha256"]
    pmtiles, sidecar = out_dir / "massing.pmtiles", out_dir / "massing.json"
    _clear_leftovers(out_dir)
    try:
        if pmtiles.exists() and _is_current(sidecar, sha):
            return MassingResult("unchanged", year)
        out_dir.mkdir(parents=True, exist_ok=True)
        # The work folder lives in the state dir, never in the published data dir: a killed run must not leave a
        # 270 MB geojsonl where the site is served from.
        work = Path(tempfile.mkdtemp(prefix="massing-", dir=raw_dir.parent))
        try:
            lines, tmp_pmtiles = work / "massing.geojsonl", out_dir / "massing.tmp.pmtiles"
            n = 0
            with lines.open("w") as fh:
                for f in features(load_release(year, zip_path)):
                    fh.write(json.dumps(f, separators=(",", ":")) + "\n")
                    n += 1
            cmd = ["tippecanoe", "-o", str(tmp_pmtiles), "-t", str(work), "-l", "massing", f"-Z{MIN_ZOOM}",
                   f"-z{MAX_ZOOM}", f"--maximum-tile-bytes={MAX_TILE_BYTES}", "--drop-smallest-as-needed", "-P", "--force", "-q", str(lines)]
            run_fn(cmd, check=True, capture_output=True)
            tmp_sidecar = _stage_json(sidecar, {"year": year, "sha256": sha, "version": TILE_VERSION,
                                                     "buildings": n, "built_at": iso(now)})
            _commit(tmp_pmtiles, pmtiles, tmp_sidecar, sidecar)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            (out_dir / "massing.tmp.pmtiles").unlink(missing_ok=True)
            (out_dir / "massing.json.tmp").unlink(missing_ok=True)
        return MassingResult("built", year)
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return MassingResult("failed", year, f"{type(e).__name__}: {e}{_stderr(e)}")
