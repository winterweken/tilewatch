"""Live check against the City: run, backfill, export, then compare with the post's figures.

Usage: uv run python scripts/smoke_live.py --home /tmp/tw-smoke
"""
import argparse
import json
import sys
from pathlib import Path

from tilewatch import cli

EXPECTED_TILES = 165
EXPECTED_2021_SKP = 91  # "The 2025 tile is from 2021": 91 of 165 SketchUp tiles are November 2021 files


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--home", required=True, type=Path)
    a = p.parse_args()
    out = a.home / "data"
    for argv in (["run", "--home", str(a.home), "--out", str(out)],
                 ["backfill", "--home", str(a.home)],
                 ["export", "--home", str(a.home), "--out", str(out)]):
        if cli.main(argv) != 0:
            print(f"FAILED: tilewatch {argv[0]}")
            return 1
    summary = json.loads((out / "summary.json").read_text())
    tile = json.loads((out / "tiles" / "50G_NORTH3.json").read_text())
    n2021 = summary["skp_by_edition"].get("2021", 0)
    problems = []
    if summary["tiles"] != EXPECTED_TILES:
        problems.append(f"{summary['tiles']} tiles, expected {EXPECTED_TILES}")
    if tile["skp"]["edition"] != "2021":
        problems.append(f"50G_NORTH3 SketchUp edition {tile['skp']['edition']}, expected 2021")
    if n2021 != EXPECTED_2021_SKP:
        problems.append(f"{n2021} SketchUp files from the 2021 edition, expected {EXPECTED_2021_SKP}")
    print("SketchUp by edition:", summary["skp_by_edition"])
    print("AutoCAD by edition:", summary["dwg_by_edition"])
    print("50G_NORTH3 SketchUp served in:", tile["skp"]["served_in"])
    if problems:
        print("MISMATCH: " + "; ".join(problems))
        return 1
    print(f"{summary['tiles']} tiles, {n2021} SketchUp files from the 2021 edition: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
