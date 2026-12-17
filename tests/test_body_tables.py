import random

from headshots.body import tables


def test_every_weight_is_positive_and_has_a_fragment():
    for sex in ("female", "male"):
        for axis, values in tables.WEIGHTS[sex].items():
            for value, weight in values.items():
                assert weight > 0, f"{sex}.{axis}.{value} has no weight"
                assert tables.frag(axis, value)


def test_male_and_female_share_axes_but_not_bust():
    assert set(tables.WEIGHTS["female"]) - set(tables.WEIGHTS["male"]) == {"bust_size", "bust_shape",
        "bust_projection", "bust_fullness", "bust_placement"}
    assert set(tables.WEIGHTS["male"]) <= set(tables.WEIGHTS["female"])


def test_height_and_fat_bands_cover_14_to_80():
    assert tables.age_band(14) == "14-15"
    assert tables.age_band(80) == "55-80"
    assert set(tables.HEIGHT_MEAN) == set(tables.BODY_FAT_MEAN)


def test_weighted_draw_stays_in_table():
    rng = random.Random("tables")
    for _ in range(50):
        assert tables.draw("waist_width", "female", rng) in tables.WEIGHTS["female"]["waist_width"]


def test_bust_offset_climbs_monotonically():
    values = [tables.BUST_OFFSET[k] for k in tables.BUST_OFFSET]
    assert values == sorted(values) and len(set(values)) == len(values)
