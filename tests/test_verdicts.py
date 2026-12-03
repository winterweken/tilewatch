import itertools

from tilewatch.verdicts import verdict

YEARS = ["2019", "2020", "2021", "2022", "2023", "2025"]


def c(added=0, reshaped=0, removed=0, **extra):
    base = {"added": added, "reshaped": reshaped, "removed": removed, "height_changed": 0, "max_zeroed": 0,
            "src_relabel": 0, "surf_zeroed": 0, "msl_zeroed": 0}
    return {**base, **extra}


def all_pairs(**over):
    p = {(a, b): c() for a, b in itertools.pairwise(YEARS)}
    p.update(over)
    return p


def test_current():
    v = verdict("2025", YEARS, all_pairs())
    assert v["status"] == "current" and v["edition"] == "2025" and v["latest"] == "2025"
    assert v["changed_in"] == [] and v["missing"] == []


def test_unchanged_since_2021():
    v = verdict("2021", YEARS, all_pairs())
    assert v["status"] == "unchanged" and v["since"]["added"] == 0


def test_stale_counts_pairs_after_edition_only():
    pairs = all_pairs()
    pairs[("2019", "2020")] = c(added=5)
    pairs[("2022", "2023")] = c(added=38, removed=13)
    v = verdict("2021", YEARS, pairs)
    assert v["status"] == "stale"
    assert v["changed_in"] == [{"old": "2022", "new": "2023", "added": 38, "reshaped": 0, "removed": 13}]
    assert (v["since"]["added"], v["since"]["removed"]) == (38, 13)
    assert verdict("2019", YEARS, pairs)["since"]["added"] == 43


def test_missing_pair_is_unknown_not_unchanged():
    pairs = all_pairs()
    del pairs[("2019", "2020")]
    v = verdict("2019", YEARS, pairs)
    assert v["status"] == "unknown" and v["missing"] == [["2019", "2020"]]
    assert verdict("2021", YEARS, pairs)["status"] == "unchanged"


def test_stale_wins_over_missing():
    pairs = all_pairs()
    del pairs[("2019", "2020")]
    pairs[("2023", "2025")] = c(reshaped=1)
    assert verdict("2019", YEARS, pairs)["status"] == "stale"


def test_new_latest_release_makes_old_current_file_judged():
    years = [*YEARS, "2026"]
    pairs = all_pairs()
    pairs[("2025", "2026")] = c(added=2)
    v = verdict("2025", years, pairs)
    assert v["status"] == "stale" and v["latest"] == "2026"


def test_heights_never_set_verdict():
    pairs = all_pairs()
    pairs[("2023", "2025")] = c(src_relabel=289, surf_zeroed=291, height_changed=3, max_zeroed=4)
    v = verdict("2021", YEARS, pairs)
    assert v["status"] == "unchanged"
    assert v["since"]["src_relabel"] == 289 and v["since"]["height_changed"] == 3


def test_no_date_is_unknown():
    assert verdict(None, YEARS, all_pairs())["status"] == "unknown"


def test_pre_2016_needs_every_pair():
    v = verdict("pre-2016", YEARS, all_pairs())
    assert v["status"] == "unchanged"
    pairs = all_pairs()
    pairs[("2019", "2020")] = c(removed=1)
    assert verdict("pre-2016", YEARS, pairs)["status"] == "stale"
