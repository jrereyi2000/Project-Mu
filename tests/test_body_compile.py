from headshots.body import compile as compiler
from headshots.body import latents, stylize, tables


def test_every_prompt_has_fixed_recipe_and_exact_fragments():
    p = latents.draw("compile-smoke", sex="female", age=20, curve="anime_max")
    text = compiler.compile_profile(p)
    for fixed in (tables.text("pose"), tables.text("framing"),
                  tables.text("camera"), tables.text("lighting"),
                  tables.text("background"), tables.text("exclusions")):
        assert " ".join(fixed.split()) in text
    cup = p["measurements"]["cup"]
    if cup in compiler.HUGE_CUPS:
        assert "extremely large chest" in text.lower()
    else:
        assert tables.frag("bust_size", cup).lower() in text.lower()
    assert tables.frag("glute_projection", p["regions"]["glute_projection"]).lower() in text.lower()
    assert tables.frag("undergarment", "female") in text
    assert "transparent" in text and "barefoot" in text


def test_male_prompt_has_no_bra_and_no_bust_fragments():
    p = latents.draw("compile-male", sex="male", age=25, curve="natural")
    text = compiler.compile_profile(p)
    assert "no shirt" in text.lower()
    assert "bra" not in text.lower()
    assert p["regions"].get("bust_size") is None


def test_teens_and_older_adults_get_versioned_age_cues():
    teen = latents.draw("compile-teen", sex="female", age=15)
    old = latents.draw("compile-old", sex="male", age=72)
    assert "mid-teens" in compiler.compile_profile(teen)
    assert "older adult" in compiler.compile_profile(old)


def test_prompt_hash_is_stable():
    p = latents.draw("compile-hash", sex="female", age=20, curve="glam")
    one = compiler.compile_profile(p)
    two = compiler.compile_profile(p)
    assert one == two
    assert compiler.prompt_hash(one) == compiler.prompt_hash(two)


def test_head_manifest_pins_face_and_hair():
    p = latents.draw("compile-head", sex="female", age=20)
    p["head_ref"] = {"skin_tone": "medium tan", "undertone": "warm",
                     "hair": "long, wavy, dark brown hair", "ancestry": "Black American"}
    text = compiler.compile_profile(p)
    assert "Same face, identity" in text
    assert "medium tan" in text
    assert "long, wavy, dark brown hair" in text


def test_curve_profiles_reach_the_ceilings():
    base = latents.draw("curve", sex="female", age=20, curve="natural")
    top = latents.draw("curve", sex="female", age=20, curve="anime_max")
    assert stylize.ORDER["bust_size"].index(top["regions"]["bust_size"]) > \
        stylize.ORDER["bust_size"].index(base["regions"]["bust_size"])
    assert top["regions"]["waist_width"] in ("nano", "micro", "tiny", "very_narrow", "narrow")
    assert top["regions"]["hip_width"] in ("very_wide", "huge", "colossal")
    assert top["regions"]["glute_size"] in ("very_large", "massive", "colossal")
