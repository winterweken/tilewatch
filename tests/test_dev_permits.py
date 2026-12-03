from dataclasses import replace
from datetime import date

import pytest

from tilewatch.developments import permits as dp
from tilewatch.developments.permits import stage
from tilewatch.sources.permits import Permit

TODAY = date(2026, 12, 3)


def permit(table="active", status="Inspection", issued=date(2024, 2, 1), completed=None, **kw):
    p = Permit(number="24 100000 BLD", table=table, permit_type="New Building", structure_type="Apartment Building",
               work="New Building", status=status, geo_id=1, street_num="10", street_name="FRONT", street_type="ST",
               street_dir="W", issued=issued, completed=completed, description="", height_text="", floor_area=0.0)
    return replace(p, **kw)


def built(completed=date(2025, 6, 1), issued=date(2022, 3, 1), status="Closed"):
    return permit(table="cleared", status=status, issued=issued, completed=completed)


@pytest.mark.parametrize("st", ["Inspection", "Permit Issued", "Revision Issued"])
def test_issued_active_is_under_construction(st):
    assert stage(permit(status=st), TODAY, 2025, False) == "under_construction"


@pytest.mark.parametrize("st", ["Under Review", "Examiner's Notice Sent", "Refusal Notice", "Revocation Pending",
                                "Response Received"])
def test_unissued_active_is_not_drawn(st):
    assert stage(permit(status=st), TODAY, 2025, False) is None


def test_issued_window_edge():
    assert stage(permit(issued=date(2020, 12, 3)), TODAY, 2025, False) == "under_construction"
    assert stage(permit(issued=date(2020, 12, 2)), TODAY, 2025, False) is None


def test_no_issued_date_is_not_drawn():
    assert stage(permit(issued=None), TODAY, 2025, False) is None
    assert stage(built(issued=None), TODAY, 2025, False) is None


@pytest.mark.parametrize("st", ["Closed - Dormant", "Cancelled"])
def test_closed_for_another_reason_is_not_built(st):
    assert stage(built(status=st), TODAY, 2025, False) is None


def test_completed_before_release_year_is_not_built():
    assert stage(built(completed=date(2024, 12, 31)), TODAY, 2025, False) is None


def test_completed_in_release_year_is_built():
    assert stage(built(completed=date(2025, 1, 1)), TODAY, 2025, False) == "recently_built"


def test_no_release_year_means_nothing_is_recently_built():
    assert stage(built(), TODAY, None, False) is None


def test_issued_more_than_10_years_before_completion_is_not_built():
    assert stage(built(issued=date(2015, 6, 1), completed=date(2025, 6, 1)), TODAY, 2025, False) == "recently_built"
    assert stage(built(issued=date(2015, 5, 31), completed=date(2025, 6, 1)), TODAY, 2025, False) is None


def test_already_built_stays_after_the_cutoff_moves():
    assert stage(built(completed=date(2025, 6, 1)), TODAY, 2026, True) == "recently_built"
    assert stage(built(completed=date(2025, 6, 1)), TODAY, 2026, False) is None


def test_ages_out_after_5_years():
    assert stage(built(completed=date(2021, 12, 3), issued=date(2019, 1, 1)), TODAY, 2021, True) == "recently_built"
    assert stage(built(completed=date(2021, 12, 2), issued=date(2019, 1, 1)), TODAY, 2021, True) == "aged_out"


def test_known_statuses_cover_both_tables():
    assert {"Inspection", "Closed", "Closed - Dormant", "Under Review"} <= dp.KNOWN_STATUSES


def test_closed_conditional_permit_is_never_built():
    # Final review: a conditional permit closes when the full permit replaces it, not when the building is finished
    # (1 Delisle Ave, a 44-storey tower, read as built 3.5 months after issue).
    assert stage(replace(built(), permit_type="Conditional Permit"), TODAY, 2025, False) is None
    assert stage(replace(built(), permit_type="Conditional Permit"), TODAY, 2025, True) is None
    assert stage(permit(permit_type="Conditional Permit"), TODAY, 2025, False) == "under_construction"
