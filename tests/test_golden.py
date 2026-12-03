"""The 2023→2025 comparison must reproduce the post's figures (design: Verification, Golden test).

Needs the real CKAN zips: set TILEWATCH_GOLDEN_DIR to a folder holding 2023.zip and 2025.zip.
"""
import json
import os
import resource
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import client_for
from tilewatch.compare import OUTSIDE, changed_geoms, compare, load_release, tile_counts
from tilewatch.sources.tile_index import fetch_index

GOLDEN = Path(os.environ.get("TILEWATCH_GOLDEN_DIR", "/nonexistent"))
FIXTURES = Path(__file__).parent / "fixtures"
pytestmark = [
    pytest.mark.golden,
    pytest.mark.skipif(not ((GOLDEN / "2023.zip").exists() and (GOLDEN / "2025.zip").exists()),
                       reason="TILEWATCH_GOLDEN_DIR with 2023.zip and 2025.zip not set"),
]


def _tiles():
    page = json.loads((FIXTURES / "tile_index_page1.geojson").read_text())
    records = fetch_index(client_for(lambda r: httpx.Response(200, json=page)))
    return {t.name: t.outline for t in records}


def test_2023_to_2025_reproduces_the_post():
    t0 = time.time()
    old, new = load_release("2023", GOLDEN / "2023.zip"), load_release("2025", GOLDEN / "2025.zip")
    r = compare(old, new)
    c = tile_counts(old, new, r, _tiles())
    stored = changed_geoms(old, new, r)
    assert {k: sum(1 for cls, _ in stored if cls == k) for k in ("added", "reshaped", "removed")} == {
        "added": 2149, "reshaped": 122, "removed": 365}
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
    print(f"\ngolden: {time.time() - t0:.1f} s, peak RSS {rss:.0f} MB, "
          f"{len(old.geoms)} → {len(new.geoms)} polygons")

    total = {k: sum(t[k] for t in c.values()) for k in ("added", "reshaped", "removed")}
    print("totals", total, "outside", {k: c[OUTSIDE][k] for k in total})
    assert total == {"added": 2149, "reshaped": 122, "removed": 365}

    assert c["48N"]["added"] == 991
    assert (c["50G_NORTH1"]["added"], c["50G_NORTH1"]["removed"]) == (38, 13)
    assert (c["51H_SOUTH"]["added"], c["51H_SOUTH"]["removed"]) == (62, 20)
    n3 = c["50G_NORTH3"]
    assert n3["polygons_old"] == n3["polygons_new"] == 517
    assert n3["added"] == n3["reshaped"] == n3["removed"] == 0
    assert n3["src_relabel"] == 289 and n3["surf_zeroed"] == 291

    changed = {t for t, v in c.items() if t != OUTSIDE and v["added"] + v["reshaped"] + v["removed"] > 0}
    editions = json.loads((FIXTURES / "skp_editions_2026-12-03.json").read_text())
    recut = {t for t in changed if editions[t] == "2025"}
    assert len(changed) == 63
    assert len(recut) == 59
    assert changed - recut == {"45J", "43H", "49N", "58K"}
