"""One file's verdict, from the edition it was cut from and its tile's footprint changes since (design: Tile verdict).

Only footprints decide: an old date alone is never stale, and height or attribute findings are reported beside the
verdict, never in it. A comparison that hasn't run makes the verdict "unknown", never "unchanged".

A release that re-traces the city changes nearly every footprint without anything being built, so its comparison cannot
say what changed on the ground. Such a pair never makes a file stale on its own: a file with no change in an ordinary
pair but a re-trace since its edition is "redrawn", which is neither stale nor unchanged.
"""
import itertools
from collections.abc import Collection, Mapping

FOOTPRINT = ("added", "reshaped", "removed")
SINCE = (*FOOTPRINT, "height_changed", "max_zeroed", "src_relabel", "surf_zeroed", "msl_zeroed")
# A pair is a re-trace when more than this share of the older release's footprints was reshaped or removed city-wide.
# Ordinary pairs run from 0.01% to 0.3%; 2016→2017 (a different product) is 11% and 2025→2026 is 85%.
RETRACE_SHARE = 0.05


def retrace_share(totals: Mapping[str, int]) -> float | None:
    """The share of a pair's older footprints that the newer release reshaped or removed; None with nothing to compare."""
    old = totals.get("polygons_old", 0)
    return (totals["reshaped"] + totals["removed"]) / old if old else None


def is_retrace(totals: Mapping[str, int]) -> bool:
    share = retrace_share(totals)
    return share is not None and share > RETRACE_SHARE


def verdict(edition: str | None, years: list[str], pairs: dict[tuple[str, str], dict[str, int]],
            redrawn: Collection[tuple[str, str]] = ()) -> dict:
    """`redrawn` names the pairs that are city-wide re-traces. Their counts stay out of `since` and `changed_in`, which
    describe what changed on the ground, and are listed in `redrawn_in` instead."""
    latest = years[-1] if years else None
    out = {"status": "unknown", "edition": edition, "latest": latest, "changed_in": [], "redrawn_in": [],
           "since": dict.fromkeys(SINCE, 0), "missing": []}
    if edition is None:
        return out
    if edition == latest:
        out["status"] = "current"
        return out
    needed = [(a, b) for a, b in itertools.pairwise(years) if edition == "pre-2016" or a >= edition]
    for a, b in needed:
        counts = pairs.get((a, b))
        if counts is None:
            out["missing"].append([a, b])
            continue
        if (a, b) in redrawn:
            out["redrawn_in"].append({"old": a, "new": b, **{k: counts[k] for k in FOOTPRINT}})
            continue
        for k in SINCE:
            out["since"][k] += counts[k]
        if any(counts[k] for k in FOOTPRINT):
            out["changed_in"].append({"old": a, "new": b, **{k: counts[k] for k in FOOTPRINT}})
    out["status"] = ("stale" if out["changed_in"] else "unknown" if out["missing"]
                     else "redrawn" if out["redrawn_in"] else "unchanged")
    return out
