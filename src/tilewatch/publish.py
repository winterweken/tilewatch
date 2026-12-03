"""Putting a tile file and its JSON companions into the public data dir as one unit.

The tile file is built under `<stem>.tmp.pmtiles` and each JSON file is staged under `<name>.tmp`; `commit_pair` swaps
them all in, or puts every previous file back if any rename fails, so the site never ships new tiles with old metadata.
"""
import json
import os
import shutil
from pathlib import Path

STDERR_MAX = 500


def prev_name(path: Path) -> Path:
    """Where the file being replaced waits during a commit: massing.pmtiles → massing.prev.pmtiles."""
    return path.with_name(f"{path.stem}.prev{path.suffix}")


def stage_json(path: Path, data) -> Path:
    """Write data next to path under a temp name; the caller renames it into place."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")))
    return tmp


def commit_pair(tmp_pmtiles: Path, pmtiles: Path, tmp_sidecar: Path, sidecar: Path,
                extra: tuple[tuple[Path, Path], ...] = ()) -> None:
    """Put the new tiles, any extra (tmp, dest) JSON files and the sidecar in place, the sidecar last. If a rename
    fails, the previous files are put back (or the new ones removed on a first build) and the error is raised. The
    sidecar is never moved aside: until its own rename succeeds the old one stays where it is."""
    prev, had_prev = prev_name(pmtiles), pmtiles.exists()
    backups = {}
    for _, dest in extra:
        if dest.exists():
            backups[dest] = prev_name(dest)
            shutil.copy2(dest, backups[dest])
    if had_prev:
        os.replace(pmtiles, prev)
    replaced: list[Path] = []
    try:
        os.replace(tmp_pmtiles, pmtiles)
        for tmp, dest in extra:
            os.replace(tmp, dest)
            replaced.append(dest)
        os.replace(tmp_sidecar, sidecar)
    except BaseException:
        if had_prev:
            os.replace(prev, pmtiles)
        else:
            pmtiles.unlink(missing_ok=True)
        for dest in replaced:
            if dest in backups:
                os.replace(backups[dest], dest)
            else:
                dest.unlink(missing_ok=True)
        raise
    finally:
        for b in backups.values():
            b.unlink(missing_ok=True)
    prev.unlink(missing_ok=True)


def clear_leftovers(out_dir: Path, stem: str) -> None:
    """Remove what a killed earlier run (timeout, OOM) may have left in the public data dir for this tile file."""
    if not out_dir.is_dir():
        return
    for p in out_dir.glob(f"{stem}-*"):
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    for p in [out_dir / f"{stem}.tmp.pmtiles", *out_dir.glob(f"{stem}.*.tmp"), *out_dir.glob(f"{stem}.tmp")]:
        p.unlink(missing_ok=True)
    # A run killed mid-commit leaves the previous files under their prev names: put them back if nothing replaced them.
    for prev in out_dir.glob(f"{stem}*.prev.*"):
        dest = prev.with_name(prev.name.replace(".prev.", ".", 1))
        if dest.exists():
            prev.unlink()
        else:
            os.replace(prev, dest)


def stderr_tail(e: BaseException) -> str:
    """The start of a failed command's stderr, for the one-line error the nightly run prints."""
    err = getattr(e, "stderr", None)
    if not err:
        return ""
    text = err.decode(errors="replace") if isinstance(err, bytes) else str(err)
    return " | " + text.strip()[:STDERR_MAX]
