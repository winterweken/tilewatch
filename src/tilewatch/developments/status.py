"""Status groups for planning applications, from the trimmed STATUS_DESC (main design: Development lifecycle).

The City's own STATUS_GROUP is not used. An open label not in any list counts as under review.
"""
from collections.abc import Iterable
from datetime import date

UNDER_REVIEW, APPROVED, APPEALED, COFA, LEFT_OUT = "under_review", "approved", "appealed", "cofa", "left_out"
# Permit stages (permits design): physical first in the site status.
UNDER_CONSTRUCTION, RECENTLY_BUILT = "under_construction", "recently_built"
EXPIRY_YEARS = 7
COFA_TYPES = frozenset({"MV", "CO", "TLAB"})

_LISTS = {
    UNDER_REVIEW: ("Under Review", "Application Received", "Accepted", "In Process", "In Progress",
                   "Hearing Scheduled", "Tentatively Scheduled", "Hearing Rescheduled", "Postponed", "Deferred",
                   "Notice Prepared", "Prepare Notice", "Inactive", "Amend Drft Plan App"),
    APPROVED: ("Council Approved", "OMB Approved", "Approved", "Approved with Conditions", "NOAC Issued",
               "Draft Plan Approved", "Final Approval Completed", "Conditional Consent", "OMB Partially Approved",
               "Decision Issued", "Await Expiry Date", "Approved w/Conditions at Council"),
    APPEALED: ("OMB Appeal", "TLAB Appeal", "Appeal Received", "Appeal Received by TLAB", "Appeal Received by C of A",
               "Appeal Decision Pending", "Appealed", "Review of Decision Requested", "Motion Decision",
               "Appeal Dismissed"),
    LEFT_OUT: ("Refused", "OMB Refused", "Closed", "Closed - Dormant", "Withdrawn", "Application Withdrawn"),
}
_BY_LABEL = {label.casefold(): g for g, labels in _LISTS.items() for label in labels}


def lists() -> dict[str, list[str]]:
    """The status lists by group, for the methods page (written into developments.json)."""
    return {g: list(labels) for g, labels in _LISTS.items()}


# Highest first: the site takes the status of its highest-ranked open application.
RANK = {UNDER_CONSTRUCTION: 5, RECENTLY_BUILT: 4, APPEALED: 3, UNDER_REVIEW: 2, APPROVED: 1, COFA: 0}


def _key(status_desc: str | None) -> str:
    return " ".join((status_desc or "").split()).casefold()


def is_known(status_desc: str | None) -> bool:
    return _key(status_desc) in _BY_LABEL


def group(status_desc: str | None, foldertype: str | None) -> str:
    g = _BY_LABEL.get(_key(status_desc), UNDER_REVIEW)
    if g != LEFT_OUT and (foldertype or "").strip().upper() in COFA_TYPES:
        return COFA
    return g


def _years_before(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 February in a year without one
        return d.replace(year=d.year - years, day=28)


def is_open(g: str, submit_date: date | None, today: date) -> bool:
    """Drawn and counted: not left out, and an approval no older than EXPIRY_YEARS (undated approvals are hidden)."""
    if g == LEFT_OUT:
        return False
    if g == APPROVED:
        return submit_date is not None and submit_date >= _years_before(today, EXPIRY_YEARS)
    return True


def is_expired(status_desc: str | None, submit_date: date | None, today: date) -> bool:
    """An approval past EXPIRY_YEARS, judged on the label itself, so a Committee of Adjustment approval expires too."""
    return group(status_desc, None) == APPROVED and not is_open(APPROVED, submit_date, today)


def is_shown(g: str, status_desc: str | None, submit_date: date | None, today: date) -> bool:
    """Drawn and counted: open in its group, and not an expired approval of any type."""
    return is_open(g, submit_date, today) and not is_expired(status_desc, submit_date, today)


def site_status(groups: Iterable[str]) -> str:
    return max(groups, key=RANK.__getitem__)
