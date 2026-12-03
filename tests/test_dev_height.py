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
