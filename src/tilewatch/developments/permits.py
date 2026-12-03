"""A permit's stage on the development layer (permits design: Stage).

Under construction: in the active table, issued (Inspection, Permit Issued, Revision Issued), issued within
ISSUED_YEARS. Recently built: in the cleared table, exactly "Closed", issued no more than BUILT_WITHIN_YEARS before
completion, and completed on or after 1 January of the latest release's year, or already recently built on an earlier
run. A recently built permit completed more than AGE_OUT_YEARS ago is "aged_out". A conditional permit is never recently
built.
"""
from datetime import date
from typing import Literal

from tilewatch.developments.status import _years_before
from tilewatch.sources.permits import Permit

ISSUED_YEARS = 6
BUILT_WITHIN_YEARS = 10
AGE_OUT_YEARS = 5
ACTIVE_STATUSES = frozenset({"Inspection", "Permit Issued", "Revision Issued"})
CLOSED = "Closed"
# A conditional permit closes when the full permit replaces it, not when the building is finished: it can show work
# under way, never a finished building (final review, from the live run).
CONDITIONAL = "Conditional Permit"
# Every status seen on new-building and addition permits on 2026-12-03 (both tables); others are listed as unknown.
KNOWN_STATUSES = frozenset({
    "Abandoned", "Application Acceptable", "Application On Hold", "Application Received", "Application Withdrawn",
    "Examiner's Notice Sent", "Extension Granted", "Forwarded for Issuance", "Inspection", "Issuance Pending",
    "Not Accepted", "Not Started", "Order Complied", "Order Issued", "Pending Cancellation", "Permit Issued",
    "Permit Revoked", "Plan Review Complete", "Ready for Issuance", "Refusal Notice", "Response Received", "Revised",
    "Revision Issued", "Revocation Pending", "Revoked", "Under Review", "VIOLATION", "Work Not Started",
    "Closed", "Cancelled", "Closed - Dormant", "Notice Sent",
})

Stage = Literal["under_construction", "recently_built", "aged_out"]


def stage(p: Permit, today: date, release_year: int | None, was_built: bool) -> Stage | None:
    if p.issued is None:
        return None
    if p.table == "active":
        if p.status in ACTIVE_STATUSES and p.issued >= _years_before(today, ISSUED_YEARS):
            return "under_construction"
        return None
    if p.status != CLOSED or p.completed is None or p.permit_type == CONDITIONAL:
        return None
    if p.issued < _years_before(p.completed, BUILT_WITHIN_YEARS):
        return None
    entered = was_built or (release_year is not None and p.completed >= date(release_year, 1, 1))
    if not entered:
        return None
    if p.completed < _years_before(today, AGE_OUT_YEARS):
        return "aged_out"
    return "recently_built"
