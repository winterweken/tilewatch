import itertools

from tilewatch.verdicts import is_retrace, retrace_share, verdict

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


RETRACE = {("2023", "2025")}


def test_a_retrace_alone_is_redrawn_not_stale():
    pairs = all_pairs()
    pairs[("2023", "2025")] = c(added=38, reshaped=303, removed=133, height_changed=9)
    v = verdict("2021", YEARS, pairs, RETRACE)
    assert v["status"] == "redrawn"
    assert v["redrawn_in"] == [{"old": "2023", "new": "2025", "added": 38, "reshaped": 303, "removed": 133}]
    # What a re-trace counted says nothing about the ground: it stays out of the changes since.
    assert v["changed_in"] == [] and not any(v["since"].values())


def test_a_retrace_with_no_changes_in_the_tile_is_still_redrawn():
    assert verdict("2021", YEARS, all_pairs(), RETRACE)["status"] == "redrawn"
    assert verdict("2021", YEARS, all_pairs())["status"] == "unchanged"


def test_an_ordinary_change_is_stale_whatever_was_retraced():
    pairs = all_pairs()
    pairs[("2021", "2022")] = c(added=2)
    pairs[("2023", "2025")] = c(reshaped=300)
    v = verdict("2021", YEARS, pairs, RETRACE)
    assert v["status"] == "stale" and v["since"]["added"] == 2 and v["since"]["reshaped"] == 0
    assert [x["new"] for x in v["changed_in"]] == ["2022"] and [x["new"] for x in v["redrawn_in"]] == ["2025"]


def test_a_retrace_before_the_files_edition_does_not_count():
    assert verdict("2025", [*YEARS, "2026"], {**all_pairs(), ("2025", "2026"): c()}, RETRACE)["status"] == "unchanged"


def test_missing_wins_over_redrawn_and_current_is_untouched():
    pairs = all_pairs()
    del pairs[("2021", "2022")]
    assert verdict("2021", YEARS, pairs, RETRACE)["status"] == "unknown"
    assert verdict("2025", YEARS, all_pairs(), RETRACE)["status"] == "current"


def test_retrace_is_decided_by_the_share_of_old_footprints_redrawn():
    assert is_retrace({"polygons_old": 428184, "reshaped": 283965, "removed": 81948})      # 2025→2026: 85%
    assert is_retrace({"polygons_old": 398634, "reshaped": 40807, "removed": 3808})        # 2016→2017: 11%
    assert not is_retrace({"polygons_old": 420720, "reshaped": 233, "removed": 879})       # 2017→2018: 0.26%
    assert not is_retrace({"polygons_old": 100, "reshaped": 5, "removed": 0})              # exactly 5% is ordinary
    assert retrace_share({"polygons_old": 0, "reshaped": 0, "removed": 0}) is None
    assert not is_retrace({"polygons_old": 0, "reshaped": 0, "removed": 0})
