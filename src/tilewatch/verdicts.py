"""One file's verdict, from the edition it was cut from and its tile's footprint changes since (design: Tile verdict).

Only footprints decide: an old date alone is never stale, and height or attribute findings are reported beside the
verdict, never in it. A comparison that hasn't run makes the verdict "unknown", never "unchanged".
"""
import itertools

FOOTPRINT = ("added", "reshaped", "removed")
SINCE = (*FOOTPRINT, "height_changed", "max_zeroed", "src_relabel", "surf_zeroed", "msl_zeroed")


def verdict(edition: str | None, years: list[str], pairs: dict[tuple[str, str], dict[str, int]]) -> dict:
    latest = years[-1] if years else None
    out = {"status": "unknown", "edition": edition, "latest": latest, "changed_in": [],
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
        for k in SINCE:
            out["since"][k] += counts[k]
        if any(counts[k] for k in FOOTPRINT):
            out["changed_in"].append({"old": a, "new": b, **{k: counts[k] for k in FOOTPRINT}})
    out["status"] = "stale" if out["changed_in"] else "unknown" if out["missing"] else "unchanged"
    return out
