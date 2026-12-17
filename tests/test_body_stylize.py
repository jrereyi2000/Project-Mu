from headshots.body import latents, stylize


def test_each_curve_increases_distance_and_keeps_order():
    distances = [stylize.CURVES[name]["distance"] for name in stylize.profile_names()]
    assert distances == sorted(distances)


def test_anime_max_reaches_pushed_ceilings():
    p = latents.draw("stylize-max", sex="female", age=20, curve="anime_max")
    assert p["stylization"]["gains"]["bust"] >= 2.4
    assert p["stylization"]["gains"]["waist"] <= 0.51
    assert p["stylization"]["gains"]["glute"] >= 2.9
    assert p["regions"]["waist_width"] in ("nano", "micro", "tiny", "very_narrow")
    assert p["regions"]["hip_width"] in ("very_wide", "huge", "colossal")
    assert p["regions"]["glute_size"] in ("very_large", "massive", "colossal")
    assert stylize.ORDER["bust_size"].index(p["regions"]["bust_size"]) >= \
        stylize.ORDER["bust_size"].index("L")


def test_natural_leaves_parts_alone():
    p = latents.draw("stylize-natural", sex="male", age=30, curve="natural")
    assert p["stylization"]["profile"] == "natural"
    assert p["stylization"]["gains"]["bust"] == 1.0


def test_unknown_curve_raises():
    try:
        stylize.apply({}, "nope")
    except ValueError:
        return
    raise AssertionError("unknown curve did not raise")


def test_continuity_flags_wide_hips_without_glutes():
    p = latents.draw("stylize-cont", sex="female", age=20, curve="anime")
    p["regions"]["glute_size"] = "small"
    assert "wide hips without glute mass" in stylize.continuity(p)
