"""The 3D layer's tile file: the latest release's shapes and heights as massing.pmtiles (design: 3D massing).

Every shape also says in which releases something changed where it stands (`ch`), and a second layer holds the
footprints each release removed, so the map can colour the massing by what a release changed.

Rebuilt only when the release's sha256, TILE_VERSION or the stored release comparisons differ from what massing.json
records. A failed build never touches the last good file: tippecanoe writes to a temp name that is renamed into place
only on success.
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

import numpy as np
import shapely

from tilewatch import releases
from tilewatch.compare import METHOD_VERSION, MassingShapes, load_shapes, to_lonlat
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
# 5: shapes carry `ch` (the releases that changed them) and a `removed` layer holds what each release took away.
TILE_VERSION = 5
# How a change class is written in a shape's `ch`, after the release year: "2023a" is added in the 2023 release.
CHANGE_CODE = {"added": "a", "reshaped": "r"}
MIN_ZOOM, MAX_ZOOM, MAX_TILE_BYTES = 14, 16, 100_000


@dataclass
class MassingResult:
    status: str  # "built" | "unchanged" | "no_release" | "failed"
    year: str | None = None
    error: str | None = None


def _height(v: float) -> float | None:
    return None if math.isnan(v) else round(float(v), 1)


def features(shapes: MassingShapes, tags: np.ndarray | None = None) -> Iterator[dict]:
    """GeoJSON Features in lon/lat; heights rounded to 0.1 m, NaN as null. `tags` gives each shape's `ch`; a shape
    nothing changed has none."""
    geoms = shapely.transform(shapes.geoms, to_lonlat)
    tags = np.full(len(geoms), "", dtype=object) if tags is None else tags
    for g, h, avg, mx, src, ch in zip(geoms, shapes.height, shapes.avg_height, shapes.max_height, shapes.height_src,
                                      tags, strict=True):
        props = {"height": _height(h), "avg_height": _height(avg), "max_height": _height(mx), "height_src": str(src)}
        if ch:
            props["ch"] = ch
        yield {"type": "Feature", "geometry": json.loads(shapely.to_geojson(g)), "properties": props}


@dataclass
class PairChanges:
    """The stored footprint changes of one pair of releases that still describes the files on disk."""
    old: str
    new: str
    computed_at: str
    classes: np.ndarray  # "added" | "reshaped" | "removed"
    geoms: np.ndarray  # EPSG:3857


def valid_pairs(conn) -> list[tuple[str, str, str]]:
    """(old, new, computed_at) of every pair computed by the current method from the releases' current files, oldest
    first: the same rule the export uses for verdicts."""
    return [(r["old"], r["new"], r["computed_at"]) for r in conn.execute(
        "SELECT p.old, p.new, p.computed_at FROM pairs p JOIN releases a ON a.year = p.old "
        "JOIN releases b ON b.year = p.new WHERE p.method = ? AND p.old_sha256 = a.file_sha256 "
        "AND p.new_sha256 = b.file_sha256 ORDER BY p.new, p.old", (METHOD_VERSION,))]


def load_changes(conn) -> list[PairChanges]:
    out = []
    for old, new, at in valid_pairs(conn):
        rows = conn.execute("SELECT class, geom FROM pair_changes WHERE old=? AND new=? ORDER BY rowid",
                            (old, new)).fetchall()
        out.append(PairChanges(old, new, at, np.array([r["class"] for r in rows], dtype=object),
                               shapely.from_wkb(np.array([r["geom"] for r in rows], dtype=object))))
    return out


def change_tags(geoms: np.ndarray, changes: list[PairChanges]) -> np.ndarray:
    """Each shape's `ch`: for every release whose added or reshaped footprint holds a point inside the shape, the year
    and the class code, oldest first and comma-separated ("2019a,2026r"); "" when no release changed it.

    It goes by place, not by building: a shape standing where an earlier release added a footprint carries that year
    even if what stands there now was rebuilt later, in which case it carries the later year too."""
    n = len(geoms)
    if not n or not changes:
        return np.full(n, "", dtype=object)
    points = shapely.point_on_surface(geoms)
    per_pair = []
    for c in changes:
        tag = np.full(n, "", dtype=object)
        keep = np.isin(c.classes, list(CHANGE_CODE))
        if keep.any():
            classes = c.classes[keep]
            i, j = shapely.STRtree(c.geoms[keep]).query(points, predicate="within")
            # A point inside two changed footprints (overlaps happen) takes the added one over the reshaped one.
            order = np.argsort(classes[j], kind="stable")[::-1]
            codes = np.array([c.new + CHANGE_CODE[k] for k in classes], dtype=object)
            tag[i[order]] = codes[j[order]]
        per_pair.append(tag)
    return np.array([",".join(t for t in row if t) for row in zip(*per_pair, strict=True)] + [None], dtype=object)[:-1]


def removed_features(changes: list[PairChanges]) -> Iterator[dict]:
    """The footprints each release removed, in lon/lat, with the release year that no longer has them."""
    for c in changes:
        gone = c.geoms[c.classes == "removed"]
        for g in shapely.transform(gone, to_lonlat):
            yield {"type": "Feature", "geometry": json.loads(shapely.to_geojson(g)), "properties": {"year": c.new}}


def _is_current(sidecar: Path, sha: str, pairs: list[list[str]]) -> bool:
    """True when the last build recorded this sha, this TILE_VERSION and these release comparisons; a missing or
    corrupt sidecar is not."""
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return False
    return (isinstance(data, dict) and data.get("sha256") == sha and data.get("version") == TILE_VERSION
            and data.get("pairs") == pairs)


def _write_lines(path: Path, feats: Iterator[dict]) -> int:
    n = 0
    with path.open("w") as fh:
        for f in feats:
            fh.write(json.dumps(f, separators=(",", ":")) + "\n")
            n += 1
    return n


def _write_features(conn, year: str, zip_path: Path, lines: Path, removed: Path) -> tuple[int, bool, int]:
    """Write one GeoJSON line per shape, and one per removed footprint; returns the shape count, whether the shapes
    are roof faces, and the removed count. Holding the shapes only here keeps over a million geometries out of memory
    while tippecanoe runs."""
    shapes = load_shapes(year, zip_path)
    changes = load_changes(conn)
    n = _write_lines(lines, features(shapes, change_tags(shapes.geoms, changes)))
    return n, shapes.faces, _write_lines(removed, removed_features(changes))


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
        # A pair computed or recomputed since the last build changes what the shapes say about themselves.
        pairs = [list(p) for p in valid_pairs(conn)]
        if pmtiles.exists() and _is_current(sidecar, sha, pairs):
            return MassingResult("unchanged", year)
        out_dir.mkdir(parents=True, exist_ok=True)
        # The work folder lives in the state dir, never in the published data dir: a killed run must not leave a
        # 270 MB geojsonl where the site is served from.
        work = Path(tempfile.mkdtemp(prefix="massing-", dir=raw_dir.parent))
        try:
            lines, tmp_pmtiles = work / "massing.geojsonl", out_dir / "massing.tmp.pmtiles"
            gone = work / "removed.geojsonl"
            # the shapes are gone before tippecanoe starts
            n, faces, n_gone = _write_features(conn, year, zip_path, lines, gone)
            layers = ["-L", f"massing:{lines}"] + (["-L", f"removed:{gone}"] if n_gone else [])
            cmd = ["tippecanoe", "-o", str(tmp_pmtiles), "-t", str(work), f"-Z{MIN_ZOOM}",
                   f"-z{MAX_ZOOM}", f"--maximum-tile-bytes={MAX_TILE_BYTES}", "--drop-smallest-as-needed", "-P", "--force", "-q", *layers]
            run_fn(cmd, check=True, capture_output=True)
            tmp_sidecar = _stage_json(sidecar, {"year": year, "sha256": sha, "version": TILE_VERSION,
                                                     "buildings": n, "faces": faces, "pairs": pairs,
                                                     "changes": [{"old": a, "new": b} for a, b, _ in pairs],
                                                     "removed": n_gone, "built_at": iso(now)})
            _commit(tmp_pmtiles, pmtiles, tmp_sidecar, sidecar)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            (out_dir / "massing.tmp.pmtiles").unlink(missing_ok=True)
            (out_dir / "massing.json.tmp").unlink(missing_ok=True)
        return MassingResult("built", year)
    except Exception as e:  # noqa: BLE001 - a failed layer must not stop the nightly run
        return MassingResult("failed", year, f"{type(e).__name__}: {e}{_stderr(e)}")
