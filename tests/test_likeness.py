"""Tests for the likeness compiler (tools/likeness.py) and the fixed style."""

from __future__ import annotations
import json

import pytest

from headshots import style
from headshots import likeness_hair
from tools import likeness


# ---------------------------------------------------------------------------
# style
# ---------------------------------------------------------------------------

def test_style_has_no_orientation_or_aspect_words():
    text = style.build_prompt("A person.", garment="tee")
    for banned in ("landscape", "portrait orientation", "4:3", "3:4", "aspect"):
        assert banned not in text.lower()


def test_style_is_identical_between_the_two_garments():
    tee = style.build_prompt("A person.", garment="tee")
    jersey = style.build_prompt("A person.", garment="jersey",
                                slots={"TEAM": "Panthers", "PRIMARY": "Blue",
                                       "PRIMARY_HEX": "#0085CA",
                                       "SECONDARY": "Black",
                                       "SECONDARY_HEX": "#101820"})
    tail_tee = tee.split("\n\n")[2:]
    tail_jersey = jersey.split("\n\n")[2:]
    assert tail_tee == tail_jersey


def test_tee_garment_is_a_plain_white_crew_neck():
    text = style.build_prompt("A person.", garment="tee")
    assert "plain white crew-neck t-shirt" in text
    assert "jersey" not in text


def test_jersey_garment_still_needs_its_slots():
    with pytest.raises(ValueError):
        style.garment_text("jersey")


def test_unknown_garment_is_refused():
    with pytest.raises(ValueError):
        style.garment_text("cardigan")


def test_settings_line_records_call_settings():
    line = style.settings_line()
    for field in ("model=", "quality=max", "size=auto", "complexity=high"):
        assert field in line


# ---------------------------------------------------------------------------
# draw
# ---------------------------------------------------------------------------

def test_same_slug_same_person():
    first = likeness.draw("crawford", persona="man", age=27)
    second = likeness.draw("crawford", persona="man", age=27)
    assert first == second


def test_different_slugs_are_different_people():
    a = likeness.draw("crawford", persona="man", age=27)
    b = likeness.draw("franklin", persona="man", age=27)
    assert likeness.subject(a) != likeness.subject(b)


def test_hair_version_moves_hair_only():
    one = likeness.draw("tonya", persona="woman", age=43)
    two = likeness.draw("tonya", persona="woman", age=43, hair_version=2)
    assert one["hair"] != two["hair"]
    for field in ("tone", "undertone", "jaw", "nose", "eye_color", "build"):
        assert one[field] == two[field]


def test_pins_win_over_the_draw():
    meta = likeness.draw("tonya", persona="woman", age=43,
                         pins={"tone": "deep brown", "build": "soft",
                               "eye_color": "brown"})
    assert meta["tone"] == "deep brown"
    assert meta["build_key"] == "soft"
    assert meta["eye_color"] == "brown"


def test_unknown_pin_is_refused():
    with pytest.raises(ValueError):
        likeness.draw("x", pins={"hat": "fedora"})


def test_woman_has_no_facial_hair_and_she_pronouns():
    meta = likeness.draw("tonya", persona="woman", age=43)
    assert meta["facial"] == "clean-shaven"
    text = likeness.prompt(meta)
    assert "She is" in text
    assert "beard" not in text
    assert "stubble" not in text


def test_man_draws_facial_hair_within_the_table():
    values = {likeness.draw(f"man-{i}", persona="man", age=30)["facial"]
              for i in range(40)}
    assert values <= {p for p, _ in likeness.FACIAL_MAN}


def test_children_and_young_teens_have_no_beard():
    for age in (8, 12, 14):
        for index in range(6):
            meta = likeness.draw(f"kid-{age}-{index}", persona="man", age=age)
            assert meta["facial"] == "clean-shaven"
    for index in range(12):
        meta = likeness.draw(f"teen-{index}", persona="man", age=16)
        assert meta["facial"] in ("clean-shaven", "light stubble")


@pytest.mark.parametrize("age", [8, 15, 24, 43, 56, 72])
def test_every_age_band_produces_a_cue(age):
    meta = likeness.draw(f"age-{age}", persona="woman", age=age)
    assert meta["age_cue"]
    assert meta["age_cue"] != likeness.AGE_BANDS[-1][1] or age >= 70


def test_measurements_pick_the_build():
    meta = likeness.draw("lineman", persona="man", age=26, height_in=77,
                         weight_lb=320)
    assert meta["build_key"] == "heavy"


# ---------------------------------------------------------------------------
# anchors, block, prompt
# ---------------------------------------------------------------------------

def test_anchors_are_five_to_eight_and_have_no_clothing():
    for index in range(20):
        meta = likeness.draw(f"anchors-{index}", persona="woman", age=30)
        assert 5 <= len(meta["anchors"]) <= 8
        joined = " ".join(meta["anchors"]).lower()
        for prop in ("ring", "lanyard", "shirt", "blazer", "sneaker", "watch"):
            assert prop not in joined


def test_prompt_carries_the_fixed_style_and_the_tee():
    text = likeness.prompt(likeness.draw("tonya", persona="woman", age=43),
                           framing="headshot", background="white")
    assert "plain white crew-neck t-shirt" in text
    assert "head-and-shoulders crop" in text
    assert "85mm lens at f/5.6" in text
    assert "seamless pure white" in text
    assert "no logos" in text.lower()
    assert "landscape" not in text.lower()
    assert text.rstrip().endswith("Make it look as realistic as possible.")


def test_prompt_has_no_wardrobe_or_props():
    text = likeness.prompt(likeness.draw("sadie", persona="woman", age=24))
    for prop in ("lanyard", "signet", "notebook", "blazer", "sneaker", "heels"):
        assert prop not in text.lower()


def test_reference_images_are_labelled_and_pin_the_anchors():
    meta = likeness.draw("child", persona="man", age=9)
    text = likeness.prompt(
        meta, reference_labels=["image 1 is the subject's mother",
                                "image 2 is the subject's father"])
    assert "image 1 is the subject's mother" in text
    assert "Must survive every generation" in text
    assert meta["anchors"][0] in text


def test_block_has_the_template_fields():
    meta = likeness.draw("tonya", persona="woman", age=43)
    text = likeness.prompt(meta)
    rendered = likeness.block(meta, text)
    for field in ("Height / weight / build", "Face", "Skin tone / complexion",
                  "Hair", "Eyes", "Distinguishing features", "Visual anchors",
                  "Generation prompt", "Negative list", "References", "Settings",
                  "Approved reference image"):
        assert f"**{field}:**" in rendered
    # Wardrobe and posture are story material, not headshot material.
    assert "Wardrobe" not in rendered
    assert "Posture" not in rendered


def test_block_for_a_generated_person_passes_check():
    meta = likeness.draw("tonya", persona="woman", age=43)
    rendered = likeness.block(meta, likeness.prompt(meta))
    assert likeness.check(rendered) == []


def test_check_reports_the_real_problems():
    block = "\n".join([
        "## Appearance",
        "- **Visual anchors:** one; two",
        "- **Generation prompt:** \"landscape orientation, 4:3, a face\"",
    ])
    problems = " ".join(likeness.check(block))
    assert "visual anchors: 2" in problems
    assert "Negative list" in problems
    assert "orientation/aspect" in problems
    assert "fixed framing block" in problems


# ---------------------------------------------------------------------------
# hair tables and distributions
# ---------------------------------------------------------------------------

def test_hair_styles_respect_age_gates():
    for age in (8, 10, 12, 16):
        styles = {
            likeness.draw(f"kid-{age}-{index}", persona="woman", age=age)["hair"]
            .split(" (")[0]
            for index in range(80)
        }
        for style in styles:
            gate = likeness_hair.HAIR_AGE_GATE.get(style)
            if gate:
                assert gate[0] <= age <= gate[1], (age, style, gate)


def test_hair_tables_are_broad_enough_to_avoid_clones():
    styles = {likeness.draw(f"spread-{index}", persona="woman", age=30)["hair"]
              for index in range(200)}
    assert len(styles) > 40


def test_dist_counts_every_draw():
    counts = likeness.dist(30, persona="woman", age=30)
    assert sum(counts["tone"].values()) == 30
    assert sum(counts["hair"].values()) == 30
    assert sum(counts["mark"].values()) == 30


def test_weights_file_can_force_one_build(tmp_path, monkeypatch):
    monkeypatch.setattr(likeness, "BUILD_WEIGHTS",
                        {frame: dict(row)
                         for frame, row in likeness.BUILD_WEIGHTS.items()})
    spec = {name: (100 if name == "soft" else 0) for name in likeness.BUILDS}
    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"build": spec}))
    likeness.apply_weights(path)
    meta = likeness.draw("forced", persona="woman", age=40)
    assert meta["build_key"] == "soft"


def test_weights_file_can_flatten_a_table(tmp_path, monkeypatch):
    monkeypatch.setattr(likeness, "JAW", list(likeness.JAW))
    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"jaw": {"a wide jaw": 1}}))
    likeness.apply_weights(path)
    assert [value for value, _ in likeness.JAW] == ["a wide jaw"]


def test_weights_file_refuses_a_bad_table_or_length(tmp_path):
    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"hat": ["fedora"]}))
    with pytest.raises(ValueError):
        likeness.apply_weights(path)
    path.write_text(json.dumps({"tone": [1, 2, 3]}))
    with pytest.raises(ValueError):
        likeness.apply_weights(path)


# ---------------------------------------------------------------------------
# attractiveness
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,band", [("4", "plain"), ("6.5", "average"),
                                        ("8", "notable"), ("10", "model"),
                                        ("model", "model"), ("plain", "plain")])
def test_attractiveness_can_be_pinned(value, band):
    meta = likeness.draw("pinned", persona="woman", age=27,
                         pins={"attractiveness": value})
    assert meta["attr_band"] == band
    assert meta["attr_anchor"] == likeness.ATTR_ANCHORS["woman"][
        likeness.ATTR_BANDS.index(band)]


def test_attractiveness_pin_accepts_the_attr_alias():
    meta = likeness.draw("pinned", persona="man", age=30, pins={"attr": "8"})
    assert meta["attr_score"] == 8.0
    assert meta["attr_band"] == "notable"


def test_attractiveness_pin_refuses_a_bad_value():
    with pytest.raises(ValueError):
        likeness.draw("pinned", pins={"attractiveness": "gorgeous"})


def test_block_records_the_attractiveness_score():
    meta = likeness.draw("tonya", persona="woman", age=43, pins={"attr": "8"})
    rendered = likeness.block(meta, likeness.prompt(meta))
    assert "- **Attractiveness:** 8.0 / 10 (notable)" in rendered


def test_weights_can_move_the_attractiveness_distribution(tmp_path, monkeypatch):
    monkeypatch.setattr(likeness, "ATTR_MEAN", likelihood := likeness.ATTR_MEAN)
    monkeypatch.setattr(likeness, "ATTR_SD", likeness.ATTR_SD)
    path = tmp_path / "weights.json"
    path.write_text(json.dumps({"attractiveness": {"mean": 9.0, "sd": 0.5}}))
    likeness.apply_weights(path)
    assert likelihood == 5.5
    bands = [likeness.draw(f"beauty-{i}", persona="woman", age=27)["attr_band"]
             for i in range(40)]
    assert bands.count("notable") + bands.count("model") >= 30


# ---------------------------------------------------------------------------
# race
# ---------------------------------------------------------------------------

def test_race_blends_a_comma_list():
    single = likeness.race_weights("black-american")
    half = likeness.race_weights("white-american")
    blend = likeness.race_weights("black-american,white-american")
    assert [round(a + b, 6) for a, b in zip(single, half)] == [
        round(2 * value, 6) for value in blend]


def test_unknown_race_is_refused():
    with pytest.raises(ValueError):
        likeness.draw("x", race="martian")


def test_asian_american_is_a_label_only_twin_of_east_asian():
    """The Asian American key keeps the same phenotype tables as East Asian so
    a batch can test whether the prompt label alone changes the rendering."""
    meta = likeness.draw("aa", persona="woman", age=30, race="asian-american")
    assert "a fictional Asian American woman" in likeness.prompt(meta)
    assert likeness.race_weights("asian-american") == likeness.race_weights("east-asian")
    assert likeness.race_textures("asian-american") == likeness.race_textures("east-asian")
    assert likeness.race_colors("asian-american") == likeness.race_colors("east-asian")
    assert likeness.race_label("white-american,asian-american") == (
        "white American and Asian American")


def test_race_moves_the_tone_distribution():
    tones = [likeness.draw(f"race-{i}", persona="man", age=30,
                           race="black-american")["tone"]
             for i in range(200)]
    deeper = sum(1 for tone in tones if tone in ("medium-deep brown", "deep brown"))
    assert deeper >= 120


def test_race_leaves_the_skull_and_build_alone():
    """Race leans the eye/nose/mouth ranges; it never reshapes the skull."""
    a = likeness.draw("same", persona="man", age=30, race="east-asian")
    b = likeness.draw("same", persona="man", age=30, race="black-american")
    for field in ("face_shape", "jaw", "brows", "cheekbones", "attr_score",
                  "build"):
        assert a[field] == b[field]


def test_race_is_named_in_the_prompt_by_default():
    meta = likeness.draw("tonya", persona="woman", age=43, race="black-american")
    assert "a fictional Black American woman" in likeness.prompt(meta)
    assert "a fictional Black American woman" in likeness.prompt(
        meta, race_in_prompt=True)
    assert "a fictional woman" in likeness.prompt(meta, race_in_prompt=False)
    assert "- **Race:** Black American" in likeness.block(meta, likeness.prompt(meta))


def test_no_race_block_line_when_race_is_not_set():
    meta = likeness.draw("tonya", persona="woman", age=43)
    assert "**Race:**" not in likeness.block(meta, likeness.prompt(meta))


# ---------------------------------------------------------------------------
# mixed people
# ---------------------------------------------------------------------------

def test_weighted_blend_pulls_toward_the_heavier_parent():
    even = likeness.race_weights("black-american,white-american")
    weighted = likeness.race_weights("black-american:3,white-american:1")
    black = likeness.race_weights("black-american")
    deep = 3  # index of "medium-deep brown"
    assert black[deep] > weighted[deep] > even[deep]


def test_texture_follows_the_race_mix_not_the_tone():
    """A mixed draw mixes straight and coily: tone alone cannot produce that."""
    textures = [
        likeness.draw(f"mix-{i}", persona="woman", age=30,
                      race="black-american,white-american")["texture"]
        for i in range(200)
    ]
    share = {name: textures.count(name) / len(textures)
             for name in likeness.HAIR_TEXTURES}
    assert 0.15 < share["straight"] < 0.55
    assert 0.15 < share["coily"] < 0.55


def test_a_single_race_texture_stays_skewed():
    coily = sum(
        1 for i in range(120)
        if likeness.draw(f"b-{i}", persona="woman", age=30,
                         race="black-american")["texture"] == "coily")
    straight = sum(
        1 for i in range(120)
        if likeness.draw(f"e-{i}", persona="woman", age=30,
                         race="east-asian")["texture"] == "straight")
    assert coily >= 60
    assert straight >= 90


def test_race_weight_must_be_positive():
    with pytest.raises(ValueError):
        likeness.race_weights("black-american:0")


def test_race_label_reads_a_weighted_blend():
    assert likeness.race_label("black-american:3,white-american:1") == (
        "Black American and white American")


# ---------------------------------------------------------------------------
# race-specific features
# ---------------------------------------------------------------------------

def test_east_asian_draws_monolids_and_no_blond():
    eyes, colours = [], []
    for index in range(300):
        meta = likeness.draw(f"ea-{index}", persona="woman", age=30,
                             race="east-asian")
        eyes.append(meta["eye_shape"])
        colours.append(meta["hair_color"])
    folded = sum(1 for eye in eyes if "monolid" in eye)
    assert folded >= 60
    assert "blond" not in colours and "dirty blond" not in colours


def test_the_face_is_named_so_a_tone_alone_is_never_the_only_signal():
    meta = likeness.draw("ea", persona="woman", age=30, race="east-asian")
    assert "fictional East Asian woman" in likeness.prompt(meta)


def test_east_asian_lips_are_not_drawn_full():
    mouths = [likeness.draw(f"lips-{i}", persona="woman", age=30,
                            race="east-asian")["mouth"] for i in range(200)]
    assert mouths.count("full lips") <= 20


def test_race_ranges_still_overlap():
    """No race is a lookup: light tones, deep tones and varied eyes all appear."""
    tones = {likeness.draw(f"ov-{i}", persona="man", age=30,
                           race="east-asian")["tone"] for i in range(300)}
    assert len(tones) >= 4
    eyes = {likeness.draw(f"o2-{i}", persona="man", age=30,
                          race="east-asian")["eye_shape"] for i in range(300)}
    assert len(eyes) >= 4


# ---------------------------------------------------------------------------
# re-rolling one feature
# ---------------------------------------------------------------------------

def test_rerolling_the_jaw_moves_nothing_else():
    base = likeness.draw("same", persona="woman", age=30, race="east-asian")
    jaw = likeness.draw("same", persona="woman", age=30, race="east-asian",
                        field_versions={"jaw": 2})
    assert jaw["jaw"] != base["jaw"]
    for field in ("face_shape", "nose", "mouth", "brows", "eye_shape",
                  "eye_color", "cheekbones", "skin", "tone", "hair", "build"):
        assert jaw[field] == base[field]


def test_rerolling_the_nose_moves_nothing_else():
    base = likeness.draw("same", persona="woman", age=30)
    nose = likeness.draw("same", persona="woman", age=30,
                         field_versions={"nose": 3})
    assert nose["nose"] != base["nose"]
    assert nose["jaw"] == base["jaw"]


def test_reroll_all_moves_every_stream():
    versions = likeness._field_versions(["all=2"])
    assert set(versions) == set(likeness.FIELD_GROUPS["all"])
    assert set(versions.values()) == {2}


def test_reroll_face_moves_every_face_feature():
    versions = likeness._field_versions(["face=2"])
    assert set(versions) == set(likeness.FACE_FIELDS)


def test_reroll_refuses_an_unknown_field():
    with pytest.raises(SystemExit):
        likeness._field_versions(["ear_shape=2"])


def test_suggest_lists_a_field():
    jaws = dict(likeness.suggest("jaw"))
    assert "a strong, squared jawline" in jaws
    assert sum(jaws.values()) > 0


def test_suggest_shows_the_race_lean():
    eyes = dict(likeness.suggest("eye_shape", race="east-asian"))
    assert eyes.get("monolid", 0) > 0
    assert eyes.get("hooded monolid", 0) > 0


# ---------------------------------------------------------------------------
# height and build
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,inches", [
    ("6'1", 73), ('6\'1"', 73), ("6-1", 73), ("6 1", 73), ("73", 73),
    ("73in", 73), ("188cm", 74), ("6'11\"", 83), ("5'10", 70),
])
def test_height_forms(raw, inches):
    assert likeness.parse_height(raw) == inches


def test_height_alone_is_recorded_and_leaves_the_build_drawn():
    meta = likeness.draw("h", persona="woman", age=24)
    meta["height"] = "5'7"
    assert "- **Height / weight / build:** 5'7 ·" in likeness.block(
        meta, likeness.prompt(meta))


def test_height_and_weight_choose_the_build():
    light = likeness.draw("h", persona="woman", age=24, height_in=67,
                          weight_lb=125)
    heavy = likeness.draw("h", persona="man", age=24, height_in=77,
                          weight_lb=320)
    assert light["build_key"] in ("slim", "lean", "athletic")
    assert heavy["build_key"] == "heavy"


def test_a_womans_build_is_not_described_with_a_man_s_neck():
    for index in range(40):
        meta = likeness.draw(f"w-{index}", persona="woman", age=30)
        assert "thick neck" not in meta["build"]
        assert "very broad shoulders" not in meta["build"]


# ---------------------------------------------------------------------------
# BMI is not one scale
# ---------------------------------------------------------------------------

def test_the_same_body_fat_reads_differently_by_frame():
    man = likeness.draw("b", persona="man", age=30, body_fat=30)
    woman = likeness.draw("b", persona="woman", age=30, body_fat=30)
    assert man["build_key"] == "soft"
    assert woman["build_key"] == "average"


def test_body_fat_bands_are_ordered_and_higher_for_a_woman():
    man, woman = likeness.BODY_FAT_BANDS["man"], likeness.BODY_FAT_BANDS["woman"]
    assert list(man) == sorted(man) and list(woman) == sorted(woman)
    assert all(w > m for w, m in zip(woman, man))


def test_women_are_drawn_softer_than_men():
    def soft_share(persona):
        keys = [likeness.draw(f"{persona}-{i}", persona=persona, age=30)["build_key"]
                for i in range(200)]
        return sum(1 for key in keys if key in ("soft", "heavy", "obese")) / len(keys)
    assert soft_share("woman") > soft_share("man")


def test_suggest_build_is_per_frame():
    women = dict(likeness.suggest("build", persona="woman"))
    men = dict(likeness.suggest("build", persona="man"))
    assert women["soft"] > men["soft"]


# ---------------------------------------------------------------------------
# several features at once
# ---------------------------------------------------------------------------

def test_reroll_takes_several_flags_and_comma_lists():
    merged = likeness._field_versions(["hair=2", "jaw=3"])
    assert merged["jaw"] == 3
    assert all(merged[name] == 2 for name in likeness.HAIR_FIELDS)
    both = likeness._field_versions(["hair,face=2"])
    assert all(both[name] == 2 for name in likeness.HAIR_FIELDS)
    assert set(likeness.FACE_FIELDS) <= set(both)


def test_keep_eyes_holds_them_while_the_face_moves():
    versions = likeness._field_versions(["hair,face=2"], ["eyes"])
    assert versions["hair_style"] == 2
    assert versions["eye_shape"] == 1 and versions["eye_color"] == 1
    assert versions["jaw"] == 2


def test_keep_is_applied_after_reroll_whatever_the_order():
    versions = likeness._field_versions(["face=3"], ["eyes"])
    assert versions["jaw"] == 3
    assert versions["eye_shape"] == 1


def test_reroll_hair_and_face_with_eyes_kept_end_to_end():
    base = likeness.draw("keep", persona="woman", age=30)
    moved = likeness.draw(
        "keep", persona="woman", age=30,
        field_versions=likeness._field_versions(["hair,face=2"], ["eyes"]))
    assert (moved["eye_shape"], moved["eye_color"]) == (
        base["eye_shape"], base["eye_color"])
    assert moved["hair"] != base["hair"]
    assert moved["tone"] == base["tone"]
    assert any(moved[field] != base[field]
               for field in ("jaw", "nose", "mouth", "brows", "face_shape",
                             "cheekbones"))


def test_keep_refuses_an_unknown_name():
    with pytest.raises(SystemExit):
        likeness._field_versions([], ["eyebrows"])


# ---------------------------------------------------------------------------
# body composition drives the face
# ---------------------------------------------------------------------------

def test_body_fat_drives_the_build():
    thin = likeness.draw("b", persona="man", age=30, body_fat=5)
    huge = likeness.draw("b", persona="man", age=30, body_fat=45)
    assert thin["build_key"] == "very-thin"
    assert huge["build_key"] == "obese"


def test_body_fat_changes_the_cheek_and_jaw_phrase():
    thin = likeness.draw("b", persona="woman", age=30, body_fat=12)
    heavy = likeness.draw("b", persona="woman", age=30, body_fat=45)
    assert thin["cheekbones"] != heavy["cheekbones"]
    assert "hollow" in thin["cheekbones"] or "prominent" in thin["cheekbones"]
    assert "full" in heavy["cheekbones"]


def test_body_fat_leans_the_face_shape():
    def round_share(body_fat):
        shapes = [likeness.draw(f"r-{body_fat}-{i}", persona="man", age=30,
                                body_fat=body_fat)["face_shape"]
                  for i in range(200)]
        return sum(1 for shape in shapes if shape in ("round", "square")) / 200
    assert round_share(45) > round_share(8) + 0.2


def test_body_fat_is_recorded_in_the_block():
    meta = likeness.draw("b", persona="man", age=30, body_fat=24)
    assert "- **Body fat:** ~24% (chooses a build)" not in likeness.block(
        meta, likeness.prompt(meta))
    assert "- **Body fat:** ~24%" in likeness.block(meta, likeness.prompt(meta))


def test_measurements_give_a_body_fat():
    meta = likeness.draw("b", persona="man", age=30, height_in=70,
                         weight_lb=190)
    assert 20 <= meta["body_fat"] <= 27
    assert meta["build_key"] == "average"


def test_very_thin_ends_at_ten_percent_for_a_woman():
    assert likeness.body_fat_band(9.9, "woman") == 0
    assert likeness.body_fat_band(10.0, "woman") == 1
    assert likeness.draw("v", persona="woman", age=30,
                         body_fat=9)["build_key"] == "very-thin"
    assert likeness.draw("v", persona="woman", age=30,
                         body_fat=14)["build_key"] == "slim"


# ---------------------------------------------------------------------------
# hair as four choices
# ---------------------------------------------------------------------------

def test_style_length_classifier():
    assert likeness.style_length("a buzz cut") == "cropped"
    assert likeness.style_length("long box braids") == "long"
    assert likeness.style_length("a blunt chin-length bob") == "medium"
    assert likeness.style_length("a high ponytail") == "long"
    assert likeness.style_length("a short curly crop") == "short"


def test_hair_length_pin_filters_the_style():
    for index in range(25):
        meta = likeness.draw(f"len-{index}", persona="woman", age=30,
                             pins={"hair_length": "long"})
        assert meta["hair_length"] == "long"


def test_hair_colour_pin_is_free_text():
    meta = likeness.draw("c", persona="woman", age=30,
                         pins={"hair_color": "platinum blond"})
    assert "(platinum blond hair)" in meta["hair"]


def test_hair_style_pin_is_used_verbatim_and_sets_the_length():
    meta = likeness.draw("s", persona="woman", age=30,
                         pins={"hair_style": "a slicked-back pixie"})
    assert meta["hair_style"] == "a slicked-back pixie"
    assert meta["hair_length"] == "short"


def test_rerolling_the_colour_leaves_style_and_length():
    base = likeness.draw("h", persona="woman", age=30)
    for version in range(2, 6):
        other = likeness.draw("h", persona="woman", age=30,
                              field_versions={"hair_color": version})
        assert other["hair_style"] == base["hair_style"]
        assert other["hair_length"] == base["hair_length"]
        assert other["texture"] == base["texture"]
        if other["hair_color"] != base["hair_color"]:
            return
    raise AssertionError("colour never moved")


def test_rerolling_the_style_leaves_the_colour():
    base = likeness.draw("h", persona="woman", age=30)
    for version in range(2, 8):
        other = likeness.draw("h", persona="woman", age=30,
                              field_versions={"hair_style": version})
        assert other["hair_color"] == base["hair_color"]
        if other["hair_style"] != base["hair_style"]:
            return
    raise AssertionError("style never moved")


def test_hair_fields_reroll_as_a_group():
    versions = likeness._field_versions(["hair=2"])
    assert set(versions) == set(likeness.HAIR_FIELDS)


# ---------------------------------------------------------------------------
# garment and backdrop
# ---------------------------------------------------------------------------

def test_the_backdrop_can_be_swapped():
    for key, needle in (("white", "pure white (#FFFFFF)"),
                        ("grey", "medium grey (#B4B4B4)"),
                        ("transparent", "fully transparent (alpha channel)")):
        text = style.build_prompt("A person.", garment="tee", background=key)
        assert needle in text


def test_an_unknown_backdrop_is_refused():
    with pytest.raises(ValueError):
        style.build_prompt("A person.", background="beige")


def test_a_mid_toned_tee_exists_for_white_on_white_tools():
    assert "heather-grey crew-neck t-shirt" in style.garment_text("tee-grey")
    meta = likeness.draw("g", persona="woman", age=30)
    text = likeness.prompt(meta, garment="tee-grey", background="grey",
                           framing="headshot")
    assert "heather-grey crew-neck" in text
    assert "medium grey (#B4B4B4)" in text


def test_the_default_backdrop_is_transparent():
    meta = likeness.draw("g", persona="woman", age=30)
    text = likeness.prompt(meta)
    assert "fully transparent (alpha channel)" in text
    assert "pure white (#FFFFFF) studio backdrop" not in text


# ---------------------------------------------------------------------------
# framing
# ---------------------------------------------------------------------------

def test_the_figure_is_gone():
    meta = likeness.draw("f", persona="woman", age=31)
    assert "figure_shape" not in meta
    assert "figure" not in likeness.block(meta, likeness.prompt(meta)).lower()


def test_a_woman_defaults_to_the_neck_crop_with_no_garment():
    text = likeness.prompt(likeness.draw("w", persona="woman", age=31))
    assert "head-and-neck crop" in text
    assert "t-shirt" not in text
    assert "No clothing, collar, shoulders, chest or arms" in text


def test_a_man_still_defaults_to_the_headshot():
    text = likeness.prompt(likeness.draw("m", persona="man", age=31))
    assert "head-and-shoulders crop" in text
    assert "crew-neck t-shirt" in text


def test_the_neck_crop_can_be_asked_for_on_anyone():
    text = likeness.prompt(likeness.draw("m", persona="man", age=31),
                           framing="neck")
    assert "head-and-neck crop" in text
    assert "t-shirt" not in text


def test_the_block_records_the_default_framing():
    import subprocess, sys
    out = subprocess.run(
        [sys.executable, "-m", "tools.likeness", "draft", "--slug", "w",
         "--persona", "woman", "--age", "31"],
        capture_output=True, text=True, cwd=".")
    assert "framing=neck" in out.stdout


def test_a_neck_crop_block_passes_check():
    meta = likeness.draw("w", persona="woman", age=31)
    rendered = likeness.block(meta, likeness.prompt(meta))
    assert likeness.check(rendered) == []


def test_a_collarbone_reference_crop_has_no_garment():
    meta = likeness.draw("w", persona="woman", age=20)
    text = likeness.prompt(meta, framing="collarbone")
    assert "head, neck and collarbone reference crop" in text
    assert "collarbones are visible" in text
    assert "t-shirt" not in text
    assert "No clothing, collar, shoulders, chest or arms" in text
    rendered = likeness.block(meta, text)
    assert likeness.check(rendered) == []


def test_an_unknown_framing_is_refused():
    with pytest.raises(ValueError):
        style.build_prompt("A person.", framing="waist-up")


# ---------------------------------------------------------------------------
# batching over a subset
# ---------------------------------------------------------------------------

def _run(*args):
    import subprocess, sys
    return subprocess.run([sys.executable, "-m", "tools.likeness", *args],
                          capture_output=True, text=True, cwd=".")


def test_vary_samples_only_the_named_features(tmp_path):
    out = tmp_path / "batch.txt"
    result = _run("prompt", "--slug", "v", "--persona", "woman", "--age", "30",
                  "--race", "black-american", "--pin", "build=average",
                  "--variants", "4", "--vary", "hair_style", "--out", str(out))
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    blocks = ["===== " + chunk for chunk in text.split("===== ")[1:]]
    assert len(blocks) == 4
    # the face and the pinned build hold; only the hair style may move
    bodies = [block.split("\n", 1)[1] for block in blocks]
    faces = {body.split(" She is ")[0] for body in bodies}
    builds = {body.split("Build: ")[1].split(".")[0] for body in bodies}
    hairs = {body.split("undertone, ")[1].split(". Build:")[0] for body in bodies}
    assert len(faces) == 1
    assert builds == {"average build, ordinary shoulders"}
    assert len(hairs) >= 2


def test_the_batch_honours_race_on_every_variant(tmp_path):
    out = tmp_path / "batch.txt"
    _run("prompt", "--slug", "v", "--persona", "woman", "--age", "30",
         "--race", "black-american", "--variants", "3", "--vary", "jaw",
         "--out", str(out))
    text = out.read_text()
    assert text.count("Black American woman") == 3


def test_a_batch_without_vary_is_a_new_person_each_time(tmp_path):
    out = tmp_path / "batch.txt"
    _run("prompt", "--slug", "v", "--persona", "man", "--age", "30",
         "--variants", "3", "--out", str(out))
    blocks = ["===== " + chunk for chunk in out.read_text().split("===== ")[1:]]
    faces = {block.split("\n", 1)[1].split(" He is ")[0] for block in blocks}
    assert len(faces) == 3
    assert "new person" in out.read_text()


def test_the_header_names_the_vary_list_and_the_pins(tmp_path):
    out = tmp_path / "batch.txt"
    _run("prompt", "--slug", "v", "--persona", "woman", "--age", "30",
         "--pin", "tone=deep brown", "--variants", "2", "--vary", "hair",
         "--out", str(out))
    header = out.read_text().splitlines()[0]
    assert "1/2" in header and "vary " in header
    assert "tone=deep brown" in header


def test_draft_can_write_to_a_file(tmp_path):
    out = tmp_path / "block.md"
    result = _run("draft", "--slug", "v", "--persona", "woman", "--age", "30",
                  "--out", str(out))
    assert result.returncode == 0, result.stderr
    assert "## Appearance" in out.read_text()


# ---------------------------------------------------------------------------
# --only: a subset as the whole pool
# ---------------------------------------------------------------------------

def test_only_restricts_the_draw_to_the_subset():
    seen = set()
    for index in range(40):
        meta = likeness.draw(f"p-{index}", persona="woman", age=30,
                             pools={"eye_shape": ["hooded", "deep-set"]})
        seen.add(meta["eye_shape"])
    assert seen <= {"hooded", "deep-set"}
    assert len(seen) == 2


def test_only_takes_a_value_the_table_does_not_carry():
    meta = likeness.draw("p", persona="woman", age=30,
                         pools={"jaw": ["a narrow, angular jaw"]})
    assert meta["jaw"] == "a narrow, angular jaw"


def test_only_covers_hair_style_and_colour():
    for index in range(10):
        meta = likeness.draw(f"p-{index}", persona="woman", age=30, pools={
            "hair_color": ["copper red"],
            "hair_style": ["a high puff", "a buzz cut"],
        })
        assert meta["hair_color"] == "copper red"
        assert meta["hair_style"] in ("a high puff", "a buzz cut")


def test_only_narrows_a_weighted_table_to_its_own_weights():
    tones = {likeness.draw(f"t-{i}", persona="man", age=30,
                           pools={"tone": ["light", "deep brown"]})["tone"]
             for i in range(60)}
    assert tones <= {"light", "deep brown"}


def test_only_refuses_an_unknown_field():
    with pytest.raises(ValueError):
        likeness.draw("p", pools={"moustache": ["handlebar"]})


def test_pools_are_parsed_from_the_cli_form():
    assert likeness._pools(["eye_shape=hooded|deep-set"]) == {
        "eye_shape": [("hooded", None), ("deep-set", None)]}
    assert likeness._pools(["jaw=a soft, rounded jawline|a wide jaw"]) == {
        "jaw": [("a soft, rounded jawline", None), ("a wide jaw", None)]}
    assert likeness._pools(["eye_shape=hooded:3|deep-set"]) == {
        "eye_shape": [("hooded", 3.0), ("deep-set", None)]}


def test_only_works_with_a_batch(tmp_path):
    out = tmp_path / "b.txt"
    result = _run("prompt", "--slug", "p", "--persona", "woman", "--age", "30",
                  "--only", "eye_shape=hooded|deep-set", "--variants", "4",
                  "--out", str(out))
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    assert "almond-shaped" not in text
    assert text.count("hooded") + text.count("deep-set") >= 4


# ---------------------------------------------------------------------------
# a pool of races
# ---------------------------------------------------------------------------

def test_a_pipe_race_pool_picks_one_race_per_draw():
    seen = {likeness.draw(f"rp-{i}", persona="woman", age=30,
                          race="black-american|white-american")["race"]
            for i in range(40)}
    assert seen <= {"black-american", "white-american"}
    assert len(seen) == 2


def test_the_pool_carries_the_picked_race_into_the_prompt():
    text = likeness.prompt(likeness.draw("rp", persona="woman", age=30,
                                         race="black-american|white-american"))
    assert "Black American woman" in text or "white American woman" in text


def test_a_race_pool_can_be_weighted():
    counts = {"black-american": 0, "white-american": 0}
    for i in range(100):
        meta = likeness.draw(f"rw-{i}", persona="woman", age=30,
                             race="black-american|white-american:9")
        counts[meta["race"]] += 1
    assert counts["white-american"] > 70


def test_a_pool_entry_can_be_a_blend():
    seen = {likeness.draw(f"rb-{i}", persona="woman", age=30,
                          race="black-american,white-american|east-asian")["race"]
            for i in range(40)}
    assert seen == {"black-american,white-american", "east-asian"}


def test_race_can_be_rerolled_in_a_pool():
    seen = {likeness.draw("rr", persona="woman", age=30,
                          race="black-american|white-american",
                          field_versions={"race": v})["race"]
            for v in range(1, 8)}
    assert len(seen) == 2


def test_only_still_works_with_a_race():
    """--only on tone narrows the race's own mix rather than replacing it."""
    tones = {likeness.draw(f"ot-{i}", persona="woman", age=30,
                           race="black-american",
                           pools={"tone": ["deep brown"]})["tone"]
             for i in range(20)}
    assert tones == {"deep brown"}


def test_a_blended_entry_carries_its_label_into_the_prompt():
    for index in range(20):
        meta = likeness.draw(f"rb-{index}", persona="woman", age=30,
                             race="black-american,white-american|east-asian")
        if meta["race"] == "black-american,white-american":
            assert "Black American and white American" in likeness.prompt(meta)
            return
    raise AssertionError("blend never drawn")


def test_pool_entries_can_be_weighted_with_at():
    counts = {"black-american": 0, "east-asian": 0}
    for index in range(120):
        meta = likeness.draw(f"rw-{index}", persona="woman", age=30,
                             race="black-american@3|east-asian")
        counts[meta["race"]] += 1
    assert counts["black-american"] > counts["east-asian"] * 1.5


def test_only_takes_weights_for_any_field():
    counts = {"hooded": 0, "deep-set": 0}
    for index in range(200):
        meta = likeness.draw(f"ow-{index}", persona="woman", age=30,
                             pools={"eye_shape": [("hooded", 3.0),
                                                  ("deep-set", 1.0)]})
        counts[meta["eye_shape"]] += 1
    assert counts["hooded"] > counts["deep-set"] * 2


def test_only_weights_work_on_hair_style_and_build_too():
    styles = {}
    for index in range(60):
        meta = likeness.draw(f"ow-{index}", persona="woman", age=30, pools={
            "hair_style": [("a high puff", 4.0), ("a buzz cut", 1.0)]})
        styles[meta["hair_style"]] = styles.get(meta["hair_style"], 0) + 1
    assert styles.get("a high puff", 0) > styles.get("a buzz cut", 0)


def test_a_pool_without_weights_keeps_the_table_weights():
    """No :N means the table's own weights are used, not uniform."""
    counts = {}
    for index in range(120):
        meta = likeness.draw(f"tw-{index}", persona="man", age=30,
                             pools={"jaw": ["an ordinary jawline",
                                            "a strong, squared jawline"]})
        counts[meta["jaw"]] = counts.get(meta["jaw"], 0) + 1
    # table weights are 34 vs 26
    assert counts["an ordinary jawline"] > counts["a strong, squared jawline"]


# ---------------------------------------------------------------------------
# per-persona backdrop defaults
# ---------------------------------------------------------------------------

def test_backdrop_defaults_by_persona():
    woman = likeness.prompt(likeness.draw("b", persona="woman", age=30))
    man = likeness.prompt(likeness.draw("b", persona="man", age=30))
    assert "fully transparent (alpha channel)" in woman
    assert "medium grey (#B4B4B4) studio backdrop" in man


def test_an_explicit_backdrop_still_wins():
    for persona in ("man", "woman"):
        meta = likeness.draw("b", persona=persona, age=30)
        assert "pure white (#FFFFFF)" in likeness.prompt(meta, background="white")
        assert "medium grey (#B4B4B4)" in likeness.prompt(meta, background="grey")


def test_the_block_records_the_persona_backdrop():
    for persona, expected in (("woman", "background=transparent"),
                              ("man", "background=grey")):
        out = _run("draft", "--slug", "b", "--persona", persona, "--age", "30")
        assert expected in out.stdout


# ---------------------------------------------------------------------------
# named pools for hair styles
# ---------------------------------------------------------------------------

def test_the_pools_file_defines_hair_style_pools():
    pools = likeness.load_pools()
    assert "hair_style" in pools
    assert {"braids", "twists", "locs", "natural", "bobs", "ponytails", "updos",
            "men-short", "men-fades"} <= set(pools["hair_style"])


def test_every_pool_entry_is_a_real_hair_style():
    from headshots import likeness_hair as hair
    every = {style for per in hair.HAIR_STYLES.values()
             for styles in per.values() for style in styles}
    for name, entries in likeness.load_pools()["hair_style"].items():
        for entry in entries:
            value = entry if isinstance(entry, str) else entry[0]
            assert value in every, (name, value)


def test_braids_twists_locs_and_natural_pools_are_drawable_for_women():
    """Every braid/twist/loc/natural pool entry must be in a woman's coily or
    curly style list, not just the men's lists."""
    from headshots import likeness_hair as hair
    women = {style for texture in ("coily", "curly")
             for style in hair.HAIR_STYLES[texture]["woman"]}
    pools = likeness.load_pools()["hair_style"]
    for pool in ("braids", "twists", "locs", "natural"):
        for entry in pools[pool]:
            value = entry if isinstance(entry, str) else entry[0]
            assert value in women, (pool, value)


def test_only_expands_a_pool_reference():
    items = likeness._pools(["hair_style=@bobs"])
    values = [value for value, _ in items["hair_style"]]
    assert "a blunt chin-length bob" in values
    assert len(values) == len(likeness.load_pools()["hair_style"]["bobs"])


def test_a_pool_reference_can_be_weighted_and_merged():
    assert likeness._pools(["hair_style=@bobs:2"])["hair_style"][0][1] == 2.0
    merged = likeness._pools(["hair_style=@bobs|@locs"])
    assert len(merged["hair_style"]) == (
        len(likeness.load_pools()["hair_style"]["bobs"])
        + len(likeness.load_pools()["hair_style"]["locs"]))


def test_an_unknown_pool_is_refused():
    with pytest.raises(SystemExit):
        likeness._pools(["hair_style=@curls"])
    with pytest.raises(SystemExit):
        likeness._pools(["jaw=@bobs"])


def test_only_a_pool_batches_within_the_pool(tmp_path):
    out = tmp_path / "b.txt"
    result = _run("prompt", "--slug", "p", "--persona", "woman", "--age", "30",
                  "--only", "hair_style=@bobs", "--variants", "5",
                  "--out", str(out))
    assert result.returncode == 0, result.stderr
    text = out.read_text()
    allowed = likeness.load_pools()["hair_style"]["bobs"]
    for block in text.split("===== ")[1:]:
        assert any(style in block for style in allowed)


def test_the_pools_command_lists_them():
    out = _run("pools", "--field", "hair_style")
    assert out.returncode == 0
    assert "@bobs" in out.stdout and "a blunt chin-length bob" in out.stdout


# ---------------------------------------------------------------------------
# audit fixes
# ---------------------------------------------------------------------------

def test_a_trailing_colon_weight_on_a_blend_weights_the_whole_blend():
    assert likeness.race_pool("black-american,white-american:15") == [
        ("black-american,white-american", 15.0)]
    # per-key weights inside a blend still mean what they meant
    assert likeness.race_pool("black-american:3,white-american:1") == [
        ("black-american:3,white-american:1", 1.0)]


def test_an_unknown_value_in_a_mixed_subset_still_draws():
    seen = set()
    for index in range(60):
        seen.add(likeness.draw(f"bp-{index}", persona="woman", age=20,
                               pools={"nose": ["a straight nose",
                                               "a button nose"]})["nose"])
    assert seen == {"a straight nose", "a button nose"}


def test_the_prompt_now_speaks_skin_texture_and_marks():
    meta = likeness.draw("m", persona="woman", age=20,
                         pins={"skin": "clear, even skin",
                               "mark": "freckles"})
    text = likeness.prompt(meta)
    assert "clear, even skin" in text
    assert "freckles" in text


def test_a_restricted_hair_colour_pool_is_not_overridden_by_dye():
    for index in range(30):
        meta = likeness.draw(f"hc-{index}", persona="woman", age=20,
                             pools={"hair_color": ["black"]})
        assert meta["hair_color"] == "black"


def test_hair_style_pool_keeps_its_weights_when_some_styles_match_the_cell():
    """A weighted subset must keep the weights even when it intersects the crop."""
    # two styles that exist and two that do not: whichever texture/length is
    # drawn, at least one of the matching pair carries a real weight.
    pool = [("long curls in a loose braid", 100),
            ("a high puff", 1),
            ("a buzz cut", 1),
            ("long box braids", 1)]
    seen = set()
    for index in range(80):
        seen.add(likeness.draw(f"hp-{index}", persona="woman", age=20,
                               pools={"hair_style": pool})["hair_style"])
    # the heavy style must be able to win (with the old code every matched
    # pool entry was uniform, so weight 100 vs 1 was flattened)
    assert "long curls in a loose braid" in seen
