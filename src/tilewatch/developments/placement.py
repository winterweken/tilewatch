"""Where a permit is drawn (permits design: Placement): the address point whose ADDRESS_POINT_ID is the permit's
GEO_ID, else the point with the same street address, else not placed.

If at least MIN_CHECKED permits carry a GEO_ID and fewer than half of them match, the ID column has changed meaning:
that fails loudly instead of quietly placing everything by address.
"""
import shapely

from tilewatch.sources.address_points import AddressPoints, address_key
from tilewatch.sources.permits import Permit

MIN_CHECKED = 20


class PlacementError(Exception):
    pass


def place(permits: dict[str, Permit], ap: AddressPoints) -> tuple[dict[str, shapely.Point], list[str]]:
    by_id = {int(i): n for n, i in enumerate(ap.ids)}
    by_key: dict[str, int] = {}
    for n, k in enumerate(ap.keys):
        by_key.setdefault(k, n)
    placed: dict[str, shapely.Point] = {}
    missing: list[str] = []
    with_id = matched = 0
    for number, p in permits.items():
        i = None
        if p.geo_id is not None:
            with_id += 1
            i = by_id.get(p.geo_id)
            matched += i is not None
        if i is None:
            i = by_key.get(address_key(p.street_num, p.street_name, p.street_type, p.street_dir))
        if i is None:
            missing.append(number)
        else:
            placed[number] = ap.xy[i]
    if with_id >= MIN_CHECKED and matched * 2 < with_id:
        raise PlacementError(f"only {matched} of {with_id} permit GEO_IDs match an address point")
    return placed, sorted(missing)
