"""A block's height from an application's description (main design: Block height, rules 1, 2 and 4).

1. Metres stated for the building ("a height of 300 metres", "N-storey (232 metres", "35 m tall"); square metres
   never count. With storeys also stated, under 2.5 m a storey means the metres are a part's height: set aside.
2. Else the largest storey count x 3.2 m; counts over 120 are ignored.
3. Else 3.2 m, not stated.
"""
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from tilewatch.sources.permits import Permit

STOREY_M = 3.2
MAX_STOREYS = 120
PART_M_PER_STOREY = 2.5


@dataclass(frozen=True)
class Height:
    metres: float
    kind: Literal["stated", "storeys", "none"]
    storeys: int | None


DEFAULT = Height(STOREY_M, "none", None)

_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
          "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}
_WORD = re.compile(r"\b(?:(" + "|".join(_TENS) + r")(?:[- ](one|two|three|four|five|six|seven|eight|nine))?|("
                   + "|".join(_UNITS[1:]) + r"))\b")
_N = r"(\d+(?:\.\d+)?)"
_UNIT = r"\s*(?:metres|meters|metre|meter|m)(?![a-z0-9²])"
_STOREY = r"(?:storeys|storey|stories|story|sty)\b"
_ABOUT = r"(?:approximately |approx\.? |about |up to |roughly )?"
_STATED = [
    re.compile(r"height of " + _ABOUT + _N + _UNIT),
    re.compile(_STOREY + r"\s*\(\s*" + _ABOUT + _N + _UNIT),
    # "55-storey mixed-use building (187 metres to the top of the mechanical penthouse)"
    re.compile(r"\(\s*" + _ABOUT + _N + _UNIT + r"\s*(?:to the top|tall|high|in height|including)"),
    re.compile(_N + _UNIT + r"\s*(?:tall|high|in height)\b"),
]
_STOREYS = re.compile(r"\(?(\d{1,4})\)?\s*-?\s*" + _STOREY)
# "45 and 38 storeys", "29, 41 and 35-storeys": every number in the list counts, so the tallest tower wins.
_STOREY_LIST = re.compile(r"((?:\d{1,4}\s*(?:,|and|&)\s*)+\d{1,4})\s*-?\s*" + _STOREY)


def _words_to_digits(text: str) -> str:
    def sub(m: re.Match) -> str:
        if m.group(3):
            return str(_UNITS.index(m.group(3)))
        return str(_TENS[m.group(1)] + (_UNITS.index(m.group(2)) if m.group(2) else 0))
    return _WORD.sub(sub, text)


def parse(text: str | None) -> Height:
    if not text:
        return DEFAULT
    t = _words_to_digits(re.sub(r"(?<=\d),(?=\d{3})", "", text.casefold()))
    found = [*_STOREYS.findall(t), *(n for lst in _STOREY_LIST.findall(t) for n in re.findall(r"\d+", lst))]
    counts = [int(n) for n in found if 0 < int(n) <= MAX_STOREYS]
    storeys = max(counts) if counts else None
    stated = [float(m) for p in _STATED for m in p.findall(t) if float(m) > 0]
    if stated:
        metres = max(stated)
        if storeys is None or metres / storeys >= PART_M_PER_STOREY:
            return Height(round(metres, 1), "stated", storeys)
    if storeys is not None:
        return Height(round(storeys * STOREY_M, 1), "storeys", storeys)
    return DEFAULT


def floor_area_height(area_m2: float, ground_m2: float) -> tuple[float, int] | None:
    """Permits design, Block height rule 2: floor area over the block's footprint, rounded up to whole storeys."""
    if area_m2 <= 0 or ground_m2 <= 0:
        return None
    storeys = math.ceil(area_m2 / ground_m2)
    if storeys > MAX_STOREYS:
        return None
    return round(storeys * STOREY_M, 1), storeys


NEW_BUILDING = "New Building"


def permit_height(permits: "list[Permit]", ground_m2: float) -> tuple[float, str, str] | None:
    """(metres, label, permit number): a stated height or storeys, else the floor-area estimate; else None."""
    return permit_stated_height(permits) or permit_floor_area_height(permits, ground_m2)


def permit_stated_height(permits: "list[Permit]") -> tuple[float, str, str] | None:
    """A stated height or storeys from the newest permit giving one; else None."""
    for p in sorted(permits, key=lambda p: (p.issued is not None, p.issued, p.number), reverse=True):
        h = parse(p.height_text)
        if h.kind == "stated":
            return h.metres, f"stated: {h.metres:g} m", p.number
        if h.kind == "storeys":
            return h.metres, f"from {h.storeys} storeys × {STOREY_M:g} m", p.number
    return None


def permit_floor_area_height(permits: "list[Permit]", ground_m2: float) -> tuple[float, str, str] | None:
    """The largest new-building permit's floor area over the block (one permit's, never a sum; never an
    addition's); else None."""
    new = [p for p in permits if p.work == NEW_BUILDING and p.floor_area > 0]
    if not new:
        return None
    big = max(new, key=lambda p: (p.floor_area, p.number))
    got = floor_area_height(big.floor_area, ground_m2)
    if got is None:
        return None
    return got[0], f"from {big.floor_area:,.0f} m² floor area over the block", big.number
