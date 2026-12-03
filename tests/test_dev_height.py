from tilewatch.developments.height import DEFAULT, parse


def test_stated_metres_win():
    h = parse("11 storey (35m) condominium building ... 14,252.2 m2 of Gross Floor Area")
    assert (h.metres, h.kind, h.storeys) == (35.0, "stated", 11)
    assert parse("a height of 300 metres").metres == 300.0
    assert parse("55-storey mixed-use building (187 metres to the top of the mechancial penthouse)").metres == 187.0
    assert parse("a tower 92.5 m tall").metres == 92.5


def test_square_metres_never_count():
    for t in ("2,273 square metres of retail", "420.6 m2 of outdoor amenity", "150 m² of space", "80 sq m addition",
              "500 sq. m", "1,200 square meters"):
        assert parse(t) == DEFAULT, t


def test_part_height_set_aside():
    h = parse("a 30-storey tower with a 12 m podium")  # 12 / 30 < 2.5 m a storey
    assert (h.metres, h.kind) == (96.0, "storeys")


def test_storeys_forms():
    assert parse("65-storey").metres == 208.0
    assert parse("two towers of 40 and 65 storeys").storeys == 65
    assert parse("a (6) storey building").storeys == 6
    assert parse("9 sty addition").storeys == 9
    assert parse("a twelve-storey building").storeys == 12
    assert parse("a thirty-two storey tower").storeys == 32
    assert parse("a 150-storey tower") == DEFAULT  # over 120 ignored


def test_nothing_stated():
    assert parse("rear deck and minor variances") == DEFAULT and parse(None) == DEFAULT
    assert parse("") == DEFAULT


def test_tallest_of_a_list_of_storeys():
    # Final review: "45 and 38 storeys" read as 38.
    assert parse("Two towers of 45 and 38 storeys with a 6-storey podium").storeys == 45
    assert parse("towers of 29, 41 and 35-storeys").storeys == 41


# --- permits ---------------------------------------------------------------------------------------------------

from datetime import date

from tilewatch.developments.height import floor_area_height, permit_height
from tilewatch.sources.permits import Permit


def _p(n, work="New Building", text="Construct a building", area=0.0, issued=date(2024, 1, 1)):
    return Permit(number=n, table="active", permit_type="New Building", structure_type="Apartment Building", work=work,
                  status="Inspection", geo_id=None, street_num="10", street_name="FRONT", street_type="ST",
                  street_dir="W", issued=issued, completed=None, description=text, height_text=text, floor_area=area)


def test_floor_area_rounds_up():
    assert floor_area_height(1000, 300) == (12.8, 4)
    assert floor_area_height(0, 300) is None and floor_area_height(1000, 0) is None
    assert floor_area_height(1_000_000, 100) is None  # over 120 storeys


def test_floor_area_never_from_an_addition():
    assert permit_height([_p("a", work="Addition(s)", area=5000)], 500) is None


def test_largest_permit_not_the_sum():
    got = permit_height([_p("a", area=5000), _p("b", area=15000)], 1000)
    assert got == (48.0, "from 15,000 m² floor area over the block", "b")


def test_permit_description_wins():
    got = permit_height([_p("old", text="a 4-storey building", issued=date(2020, 1, 1)),
                         _p("new", text="Construct a 23-storey residential building", area=99999,
                            issued=date(2024, 1, 1))], 100)
    assert got == (73.6, "from 23 storeys × 3.2 m", "new")
    assert permit_height([_p("s", text="a tower 35 m tall")], 100) == (35.0, "stated: 35 m", "s")
    assert permit_height([_p("x")], 100) is None
