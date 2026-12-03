from datetime import date

from tilewatch.developments import status as s


def test_groups_from_the_lists():
    assert s.group(" Council Approved ", "OZ") == s.APPROVED
    assert s.group("TLAB Appeal", "SA") == s.APPEALED
    assert s.group("withdrawn", "OZ") == s.LEFT_OUT
    assert s.group("Something New", "OZ") == s.UNDER_REVIEW and not s.is_known("Something New")
    assert s.is_known("under review")
    assert s.group(None, "OZ") == s.UNDER_REVIEW


def test_cofa_types_unless_left_out():
    for t in ("MV", "CO", "TLAB"):
        assert s.group("Approved", t) == s.COFA
    assert s.group("Refused", "MV") == s.LEFT_OUT


def test_approvals_expire_after_seven_years():
    today = date(2026, 12, 3)
    assert s.is_open(s.APPROVED, date(2019, 12, 3), today)  # exactly 7 years: still shown
    assert not s.is_open(s.APPROVED, date(2019, 12, 2), today)
    assert not s.is_open(s.APPROVED, None, today)
    assert s.is_open(s.UNDER_REVIEW, date(2001, 1, 1), today) and s.is_open(s.APPEALED, None, today)
    assert s.is_open(s.COFA, date(2001, 1, 1), today)
    assert not s.is_open(s.LEFT_OUT, today, today)


def test_expiry_on_29_february():
    assert s.is_open(s.APPROVED, date(2020, 2, 29), date(2027, 2, 28))
    assert not s.is_open(s.APPROVED, date(2020, 2, 28), date(2027, 3, 1))


def test_site_status_precedence():
    assert s.site_status([s.APPROVED, s.APPEALED, s.COFA]) == s.APPEALED
    assert s.site_status([s.COFA, s.UNDER_REVIEW]) == s.UNDER_REVIEW
    assert s.site_status([s.COFA, s.APPROVED]) == s.APPROVED
    assert s.site_status([s.COFA]) == s.COFA


def test_labels_seen_in_the_live_data():
    # Found on the first real run (December 2026): both were falling through to "under review".
    assert s.group("Approved w/Conditions at Council", "OZ") == s.APPROVED
    assert s.group("Closed - Dormant", "MV") == s.LEFT_OUT
    assert s.is_known("Closed - Dormant") and s.is_known("Approved w/Conditions at Council")


def test_site_status_puts_physical_first():
    assert s.site_status([s.APPEALED, s.RECENTLY_BUILT]) == s.RECENTLY_BUILT
    assert s.site_status([s.RECENTLY_BUILT, s.UNDER_CONSTRUCTION, s.COFA]) == s.UNDER_CONSTRUCTION
