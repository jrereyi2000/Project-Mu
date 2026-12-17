"""Pure seasonal portrait planner and context builder
(SEASONAL_PORTRAIT_PLAN.md §2.1, §2.2, §2.4, §2.5, §4, U2).

Everything here is synthetic and offline: dicts / JSON fixtures under tmp_path,
no live DB, no network, no GPU, no file writes from the modules under test.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from headshots.portraits import season_context as sc
from headshots.portraits import season_policy as sp


# --- synthetic fixtures --------------------------------------------------------------------------
def player(**overrides):
    base = {
        "pgid": 1325,
        "name": "Jalen Coker",
        "position": "WR",
        "team": "CAR",
        "jersey": 18,
        "age": 27,
        "overall": 84,
        "popularity": 58,
        "status": "Signed",
        "person_kind": "generated",
        "base": "data/portraits/pg1325/normalized.png",
        "appearance": {"portrait_id": 6001},
    }
    base.update(overrides)
    return base


def snapshot(players=None, teams=None):
    return {
        "players": list(players if players is not None else [player()]),
        "teams": teams if teams is not None else [{"team_index": 0, "abbr": "CAR"}],
        "meta": {"reader_version": 9},
    }


def persona(sociability=3, confidence=4, traits=(), **sliders):
    values = {"temperament": 5, "sociability": sociability, "confidence": confidence,
              "openness": 5, "warmth": 5, "drive": 5}
    values.update(sliders)
    return {"sliders": values, "traits": list(traits)}


def make_context(season=2035, personality=None, base_lookup=None, **overrides):
    p = player(**overrides)
    return sc.build_context(p, season=season, personality=personality, base_lookup=base_lookup)


def state(**overrides):
    base = {
        "hair_texture": "coily",
        "hair_length": "short",
        "hair_style": "short locs",
        "hair_color": "black",
        "facial_hair": "short_beard",
        "jewelry": [],
        "age": 27,
        "hairline": "normal",
        "age_up_done": False,
        "team": "CAR",
        "jersey_number": 18,
        "base_age": 27,
    }
    base.update(overrides)
    return base


def prior_manifest(**overrides):
    base = {
        "schema_version": 1,
        "kind": "season_portrait",
        "season": 2034,
        "team": {"abbr": "CAR", "jersey_number": 18},
        "appearance_after": {
            "hair_texture": "coily",
            "hair_length": "short",
            "hair_style": "short locs",
            "hair_color": "black",
            "facial_hair": "short_beard",
            "jewelry": [],
            "age": 26,
            "age_up_done": False,
        },
        "base_age": 22,
    }
    base.update(overrides)
    return base


def find_seed(predicate, *, build_ctx=None, prior_fn=None, season=2035, config=None, limit=400):
    """Search synthetic player keys until predicate(plan) is true."""
    for i in range(limit):
        ctx = build_ctx(i) if build_ctx else make_context(pgid=10000 + i, season=season)
        prior = prior_fn(i) if prior_fn else state()
        plan = sp.plan_player(ctx, prior, season=season, config=config)
        if predicate(plan):
            return i, ctx, prior, plan
    raise AssertionError("no seed satisfied the predicate within limit")


# --- determinism / seed --------------------------------------------------------------------------
def test_seed_formula_exact_and_varies_with_season_player_config():
    season = 2035
    key = "pg1325"
    cfg = sp.normalize_config()
    cfg_hash = sp.config_hash(cfg)
    expected = int.from_bytes(
        hashlib.sha256(f"portrait-season:{sp.PLAN_VERSION}:{season}:{key}:{cfg_hash}".encode()).digest()[:8],
        "big",
    )
    assert sp.player_seed(season, key) == expected
    assert sp.player_seed(season + 1, key) != expected
    assert sp.player_seed(season, "pg9999") != expected
    assert sp.player_seed(season, key, {"age_up_age": 31}) != expected


def test_config_hash_and_normalize_config():
    cfg = sp.normalize_config()
    assert cfg["age_up_age"] == 32
    assert cfg["p_hair_change"] == pytest.approx(0.06)
    assert cfg["p_facial_hair"] == pytest.approx(0.06)
    assert cfg["p_jewelry_reroll"] == pytest.approx(0.04)
    assert cfg["p_jewelry_skip"] == pytest.approx(0.70)
    assert cfg["hair_min_seasons_between_changes"] == 3
    assert cfg["facial_hair_min_seasons_between_changes"] == 2
    assert cfg["jewelry_tier3_min_swagger"] == pytest.approx(0.75)
    assert cfg["style_gate_enabled"] is True
    assert "QB" in cfg["style_gate_positions"] and "WR" in cfg["style_gate_positions"]
    for blocked_pos in ("C", "G", "T", "OT", "OG", "IOL", "K", "P", "LS"):
        assert blocked_pos in cfg["style_gate_excluded_positions"]
    assert cfg["player_overrides"] == {}
    assert sp.config_hash() == sp.config_hash(sp.normalize_config())
    assert sp.config_hash({"no_hair_change": True}) != sp.config_hash()
    assert sp.normalize_config({"age_up_age": 30})["age_up_age"] == 30
    assert sp.normalize_config({"age_up_age": 31})["age_up_age"] == 31
    for bad in (29, 33, True, "x"):
        with pytest.raises(ValueError):
            sp.normalize_config({"age_up_age": bad})
    with pytest.raises(ValueError):
        sp.normalize_config({"p_hair_change": 1.5})


def test_plan_idempotent_byte_identical_and_inputs_unmutated():
    ctx = make_context(personality=persona(4, 5, ["SPOTLIGHT_SEEKER"]))
    prior = state(age=31, team="CAR", jersey_number=18)
    ctx_copy = copy.deepcopy(ctx)
    prior_copy = copy.deepcopy(prior)
    cfg = {"p_hair_change": 0.9}
    cfg_copy = copy.deepcopy(cfg)
    first = sp.plan_player(ctx, prior, season=2036, config=cfg)
    second = sp.plan_player(ctx, prior, season=2036, config=cfg)
    assert sp.canonical_json(first) == sp.canonical_json(second)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert ctx == ctx_copy and prior == prior_copy and cfg == cfg_copy
    for key in ("season", "player_key", "seed", "plan_version", "config_hash", "state_source",
                "appearance_before", "appearance_after", "plan", "passes", "prompts", "route_order",
                "unchanged", "carry_forward", "needs_base", "blocked", "needs_data", "reasons",
                "evidence", "canonical", "canonical_anchor"):
        assert key in first
    assert set(first["plan"]) == {"jersey", "hair", "facial_hair", "jewelry", "age_up"}
    assert first["seed"] == sp.player_seed(2036, ctx["player_key"], cfg)
    assert first["route_order"] == ["comfyui", "antigravity"]
    assert first["route_policy"]["base"] == ["codex", "antigravity"]
    assert all(first["route_policy"][k] == ["comfyui", "antigravity"]
               for k in ("jersey", "hair", "facial_hair", "jewelry", "age_up"))
    assert first["context_hash"] == ctx["context_hash"]


# --- context builder -----------------------------------------------------------------------------
def test_context_fail_soft_reasons_and_neutral_persona():
    bare = {"pgid": 7, "name": "No Persona"}
    ctx = sc.build_context(bare, season=2035)
    assert ctx["player_key"] == "pg7"
    assert ctx["personality"]["swagger"] == sc.NEUTRAL_SWAGGER
    assert ctx["personality"]["source"] == "neutral_missing"
    assert "persona_missing" in ctx["reasons"]
    assert "overall_missing" in ctx["reasons"] and ctx["overall"] is None
    assert "popularity_missing" in ctx["reasons"] and ctx["popularity"] is None
    assert "team_missing" in ctx["reasons"] and "jersey_missing" in ctx["reasons"]
    assert "age_missing" in ctx["reasons"]
    assert ctx["blocked"] is True and ctx["needs_data"] is True
    assert ctx["needs_base"] is True and "base_missing" in ctx["reasons"]
    # player_id and name slug keys
    assert sc.build_context({"player_id": 42, "name": "X", "age": 25, "team": "CAR",
                             "jersey": 1}, season=2035)["player_key"] == "mu42"
    assert sc.build_context({"name": "Jo Smith", "age": 25, "team": "CAR", "jersey": 1},
                            season=2035)["player_key"] == "jo-smith"
    assert sc.build_context({"position": "QB"}, season=2035)["blocked"] is True


def test_swagger_formula_trait_bonus_clamp_and_neutral():
    assert sc.compute_swagger(persona(3, 4)) == pytest.approx(7 / 12, abs=1e-5)
    assert sc.compute_swagger(persona(3, 4, ["SPOTLIGHT_SEEKER"])) == pytest.approx(7 / 12 + 0.10, abs=1e-5)
    assert sc.compute_swagger(persona(3, 4, ["DIVA"])) == pytest.approx(7 / 12 + 0.10, abs=1e-5)
    assert sc.compute_swagger(persona(3, 4, ["HYPE_MAN"])) == pytest.approx(7 / 12 + 0.08, abs=1e-5)
    assert sc.compute_swagger(persona(3, 4, ["FLAMBOYANT"])) == pytest.approx(7 / 12 + 0.10, abs=1e-5)
    assert sc.compute_swagger(persona(10, 10, ["DIVA", "SPOTLIGHT_SEEKER"])) == 1.0
    assert sc.compute_swagger(persona(0, 0)) == 0.0
    assert sc.compute_swagger(None) == 0.35
    assert sc.compute_swagger({"traits": ["DIVA"]}) == 0.35


def test_snapshot_shapes_loader_context_hash_and_no_writes(tmp_path):
    snap = snapshot(
        players=[
            player(pgid=1, name="A One", team_index=0, team=None, person_kind=None,
                   position="QB", age=24, jersey=7, overall=80, popularity=70),
            player(pgid=2, name="B Two", person_kind="real_photo"),
            player(pgid=3, name="George Crawford", person_kind="canonical_cast", position="QB"),
            {"player_id": 55, "name": "C Three", "position": "CB", "team": "PHI",
             "jersey": 3, "age": 29, "overall": 75, "popularity": 40},
            {"name": "D Four", "position": "K", "team": "CAR", "jersey": 5, "age": 30,
             "person_kind": "cfb_fictional"},
            {"name": "E Five", "position": "K", "team": "CAR", "jersey": 5, "age": 31,
             "person_kind": "real_veteran"},
        ],
        teams=[{"team_index": 0, "abbr": "CAR"}],
    )
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(snap), encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())
    loaded = sc.load_snapshot(path)
    assert isinstance(loaded, dict) and len(loaded["players"]) == 6
    ctxs = sc.build_contexts(path, season=2035)
    assert len(ctxs) == 6
    assert ctxs[0]["team"] == "CAR" and ctxs[0]["position_group"] == "QB"
    assert ctxs[1]["person_kind"] == "real_photo" and ctxs[1]["release_eligible"] is False
    assert ctxs[2]["person_kind"] == "canonical_cast" and ctxs[2]["canonical"] is True
    assert ctxs[2]["canonical_slug"] == "crawford"
    assert ctxs[3]["player_key"] == "mu55"
    assert ctxs[4]["person_kind"] == "cfb_fictional" and ctxs[4]["release_eligible"] is True
    assert ctxs[4]["player_key"] == "d-four"
    assert ctxs[4]["position_group"] == "SPECIALISTS"
    # Accepts a plain list of players and a dict directly.
    assert len(sc.build_contexts(list(snap["players"]), season=2035)) == 6
    assert len(sc.build_contexts(snap, season=2035)) == 6
    # context_hash is sha256 of canonical JSON without context_hash.
    record = {k: v for k, v in ctxs[0].items() if k != "context_hash"}
    assert ctxs[0]["context_hash"] == hashlib.sha256(sc.canonical_json(record).encode()).hexdigest()
    # real_veteran default when kind explicit; release_eligible false
    assert ctxs[4]["person_kind"] == "cfb_fictional"
    # No files were written by any read.
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_base_lookup_and_personality_rows(tmp_path):
    snap = snapshot(players=[player(pgid=1325), player(pgid=2001, name="Two", base=None)])
    ctxs = sc.build_contexts(
        snap, season=2035,
        base_lookup={"pg1325": {"path": "data/portraits/pg1325/normalized.png",
                                 "source_kind": "generated"}},
        personality={"pg1325": persona(2, 6, ["SPOTLIGHT_SEEKER"])},
    )
    assert ctxs[0]["base"] == "data/portraits/pg1325/normalized.png"
    assert ctxs[0]["base_source_kind"] == "generated"
    assert ctxs[0]["personality"]["swagger"] == pytest.approx(8 / 12 + 0.10, abs=1e-5)
    assert "persona_missing" not in ctxs[0]["reasons"]
    assert ctxs[1]["base"] is None and ctxs[1]["needs_base"] is True
    assert "persona_missing" in ctxs[1]["reasons"]
    # callable lookup
    ctx = sc.build_context(player(pgid=5), season=2035,
                           base_lookup=lambda key, p: f"base/{key}.png")
    assert ctx["base"] == "base/pg5.png"
    # JSON persona rows file: list + DB column shape
    rows = [
        {"player_key": "pg1325", "sliders": persona(2, 6)["sliders"], "traits": ["HYPE_MAN"]},
        {"pgid": 2001, "persona_sliders": persona(8, 8)["sliders"],
         "persona_traits": [{"trait_id": "DIVA", "active": True},
                            {"trait_id": "LOYAL", "active": False}]},
    ]
    pfile = tmp_path / "personas.json"
    pfile.write_text(json.dumps(rows), encoding="utf-8")
    loaded = sc.load_personality_rows(pfile)
    assert loaded["pg1325"]["source"] == "persona"
    assert loaded[2001]["traits"] == ["DIVA"]
    assert loaded["pg2001"]["swagger"] == 1.0
    ctxs2 = sc.build_contexts(snap, season=2035, personality=pfile)
    assert ctxs2[0]["personality"]["traits"] == ["HYPE_MAN"]
    assert ctxs2[1]["personality"]["source"] == "persona"
    # Mapping keyed by player_key, and player-carried personality
    loaded_map = sc.load_personality_rows({"pg1325": persona(3, 4, ["DIVA"])})
    assert loaded_map["pg1325"]["traits"] == ["DIVA"]
    carried = sc.build_context(player(pgid=9, personality=persona(1, 1)), season=2035)
    assert carried["personality"]["swagger"] == pytest.approx(2 / 12, abs=1e-5)


# --- hair rules ----------------------------------------------------------------------------------
def test_hair_texture_invariant_and_max_one_length_step():
    config = {"p_hair_change": 1.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    lengths = sp.HAIR_LENGTHS
    style_by_texture_length = {}
    for texture in sp.HAIR_TEXTURES:
        for style in sp.STYLES_BY_TEXTURE[texture]:
            style_by_texture_length.setdefault((texture, sp.hair_length_of(style, "short")), style)
    transitions = set()
    for texture in sp.HAIR_TEXTURES:
        for length in lengths:
            for nxt in sp.LENGTH_TRANSITIONS.get(length, ()):
                transitions.add((length, nxt))
    saw_hair_change = False
    for texture in sp.HAIR_TEXTURES:
        style = style_by_texture_length.get((texture, "short"), "short locs")
        for i in range(20):
            ctx = make_context(pgid=3000 + i, age=25)
            prior = state(hair_texture=texture, hair_length="short", hair_style=style,
                          facial_hair="clean", age=25)
            plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
            before = plan["appearance_before"]
            after = plan["appearance_after"]
            assert after["hair_texture"] == before["hair_texture"] == texture
            if after["hair_length"] != before["hair_length"]:
                saw_hair_change = True
                assert (before["hair_length"], after["hair_length"]) in transitions
            assert after["hair_style"]
    assert saw_hair_change
    # buzz -> long impossible in one season: every buzz start stays buzz/cropped/bald.
    for i in range(120):
        ctx = make_context(pgid=4000 + i, age=25)
        prior = state(hair_texture="coily", hair_length="buzz", hair_style="a buzz cut",
                      facial_hair="clean", age=25)
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        assert plan["appearance_after"]["hair_length"] in ("buzz", "cropped", "bald")
        assert plan["appearance_after"]["hair_length"] != "long"
        if plan["appearance_after"]["hair_length"] == "cropped":
            assert plan["passes"][0]["kind"] == "hair" or plan["plan"]["hair"]["rule"] in (
                "HAIR_LENGTH_STEP", "HAIR_SHAVE")


def test_hair_holds_by_default_and_prob_zero_toggle():
    config = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    for i in range(25):
        ctx = make_context(pgid=5000 + i, age=25)
        prior = state(hair_texture="coily", hair_length="short", hair_style="short locs",
                      facial_hair="short_beard", age=25)
        plan = sp.plan_player(ctx, prior, season=2035, config=config)
        assert plan["plan"]["hair"]["action"] == "keep"
        assert plan["plan"]["hair"]["rule"] == "HOLD"
        assert plan["plan"]["facial_hair"]["action"] == "keep"
        assert plan["plan"]["facial_hair"]["rule"] == "HOLD"
        # No hair or facial pass fired; jewelry empty stays empty.
        kinds = [p["kind"] for p in plan["passes"]]
        assert "hair" not in kinds and "facial_hair" not in kinds and "jewelry" not in kinds


def test_style_family_lock_locs_twists_braids():
    config = {"p_hair_change": 1.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    saw_family_style_change = False
    saw_shave = False
    for family, style in (("locs", "short locs"), ("twists", "short twists"), ("braids", "cornrows")):
        for i in range(80):
            ctx = make_context(pgid=6000 + i, age=24)
            prior = state(hair_texture="coily", hair_length="short", hair_style=style,
                          facial_hair="clean", age=24)
            plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
            after = plan["appearance_after"]
            assert after["hair_texture"] == "coily"
            if plan["plan"]["hair"]["action"] == "style_change":
                assert sp.style_family(after["hair_style"]) == family
                assert after["hair_length"] == "short"
                saw_family_style_change = True
            if plan["plan"]["hair"]["rule"] == "HAIR_SHAVE":
                assert after["hair_length"] in ("buzz", "cropped")
                assert sp.style_family(after["hair_style"]) is None
                saw_shave = True
            assert sp.style_family(after["hair_style"]) in (family, None)
    assert saw_family_style_change


def test_hair_age_gate_respected_and_no_forced_balding_under_22():
    config = {"p_hair_change": 1.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    for i in range(100):
        ctx = make_context(pgid=7000 + i, age=19)
        prior = state(hair_texture="straight", hair_length="short", hair_style="short crew cut",
                      facial_hair="clean", age=19)
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        after = plan["appearance_after"]
        assert sp.style_allowed_at_age(after["hair_style"], 19)
        assert after["hair_length"] != "bald"
    # Inferred state under 22 never draws a bald style.
    for i in range(60):
        ctx = make_context(pgid=7100 + i, age=18)
        inferred = sp.initial_state(ctx, None)
        assert inferred["hair_length"] != "bald"


# --- facial-hair rules ---------------------------------------------------------------------------
def test_facial_hair_one_step_and_full_beard_not_clean():
    config = {"p_hair_change": 0.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 0.0}
    saw_up = saw_down = False
    for start in sp.FACIAL_STATES:
        for i in range(40):
            ctx = make_context(pgid=8000 + i, age=27)
            prior = state(facial_hair=start, age=27)
            plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
            after = plan["appearance_after"]["facial_hair"]
            diff = sp.FACIAL_RANK[after] - sp.FACIAL_RANK[start]
            assert abs(diff) <= 1
            assert after != "full_beard" or start in ("full_beard", "short_beard")
            if start == "full_beard":
                assert after in ("full_beard", "short_beard")
                assert after != "clean"
            if start == "clean":
                assert after in ("clean", "stubble")
            if diff > 0:
                saw_up = True
            if diff < 0:
                saw_down = True
    assert saw_up and saw_down


def test_facial_and_hair_draws_are_independent_streams():
    config = {"p_hair_change": 1.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 0.0}
    ctx = make_context(pgid=9001, age=27, personality=persona(3, 4))
    base_prior = state(hair_texture="coily", hair_length="short", hair_style="short locs",
                       facial_hair="stubble", jewelry=["thin silver chain"], age=27)
    other_prior = copy.deepcopy(base_prior)
    other_prior["hair_length"] = "medium"
    other_prior["hair_style"] = "locs pulled back"
    first = sp.plan_player(ctx, base_prior, season=2035, config=config)
    second = sp.plan_player(ctx, other_prior, season=2035, config=config)
    assert first["plan"]["facial_hair"]["action"] == second["plan"]["facial_hair"]["action"]
    assert first["appearance_after"]["facial_hair"] == second["appearance_after"]["facial_hair"]
    assert first["plan"]["jewelry"]["gate"]["draws"] == second["plan"]["jewelry"]["gate"]["draws"]
    assert first["plan"]["jewelry"]["action"] == second["plan"]["jewelry"]["action"]
    # Both hair and facial draw from their own sub-streams: across seeds both can change together/apart.
    combos = set()
    mid_config = {"p_hair_change": 0.5, "p_facial_hair": 0.5, "p_jewelry_reroll": 0.0}
    for i in range(200):
        ctx_i = make_context(pgid=9100 + i, age=27)
        plan = sp.plan_player(ctx_i, base_prior, season=2035 + i, config=mid_config)
        combos.add((plan["plan"]["hair"]["action"] != "keep",
                    plan["plan"]["facial_hair"]["action"] != "keep"))
    assert (True, False) in combos and (False, True) in combos


def test_facial_age_gate_under_18():
    ctx = make_context(age=16)
    prior = state(facial_hair="full_beard", age=16)
    plan = sp.plan_player(ctx, prior, season=2035)
    assert plan["appearance_after"]["facial_hair"] == "clean"
    assert plan["plan"]["facial_hair"]["action"] == "step_down"
    assert plan["plan"]["facial_hair"]["rule"] == "FACIAL_AGE_GATE"
    assert any(p["kind"] == "facial_hair" for p in plan["passes"])
    inferred = sp.initial_state(make_context(pgid=77, age=16), None)
    assert inferred["facial_hair"] == "clean"


def test_facial_grey_only_ageup_or_33():
    config = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    for i in range(40):
        ctx = make_context(pgid=9200 + i, age=27)
        prior = state(facial_hair="full_beard", age=27, facial_hair_grey=False)
        plan = sp.plan_player(ctx, prior, season=2035, config=config)
        assert not plan["appearance_after"].get("facial_hair_grey")
    aged = 0
    for i in range(80):
        ctx = make_context(pgid=9300 + i, age=35)
        prior = state(facial_hair="full_beard", age=34, facial_hair_grey=False,
                      age_up_done=True)
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        if plan["appearance_after"].get("facial_hair_grey"):
            aged += 1
            assert plan["plan"]["facial_hair"]["rule"] == "FACIAL_GREY_AGE"
            assert plan["plan"]["facial_hair"]["action"] == "grey"
    assert aged > 0
    # Age-up pass may set grey; flag is only present via age-up/33+.
    for i in range(80):
        ctx = make_context(pgid=9400 + i, age=32)
        prior = state(facial_hair="full_beard", age=31, facial_hair_grey=False, base_age=25)
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        if plan["appearance_after"].get("facial_hair_grey"):
            assert plan["plan"]["age_up"]["action"] == "full"


# --- canonical anchors ---------------------------------------------------------------------------
def test_canonical_anchors_override_hair_and_facial_hair():
    crawford = dict(player(pgid=700, name="George Crawford", position="QB",
                           person_kind="canonical_cast", age=19))
    ctx19 = sc.build_context(crawford, season=2035)
    assert ctx19["canonical_slug"] == "crawford"
    prior19 = state(hair_texture="straight", hair_length="short", hair_style="short crew cut",
                    facial_hair="goatee", age=19)
    plan19 = sp.plan_player(ctx19, prior19, season=2035,
                            config={"p_hair_change": 1.0, "p_facial_hair": 1.0})
    assert plan19["plan"]["hair"]["action"] == "keep"
    assert plan19["plan"]["hair"]["rule"] == "CANONICAL_ANCHOR"
    assert plan19["appearance_after"]["hair_texture"] == "wavy"
    assert plan19["appearance_after"]["facial_hair"] == "clean"
    assert plan19["plan"]["facial_hair"]["rule"] == "CANONICAL_ANCHOR"
    # From the twenties, the bible's goatee anchor wins over a clean prior state.
    crawford22 = dict(crawford, age=22)
    ctx22 = sc.build_context(crawford22, season=2038)
    prior22 = state(hair_texture="wavy", hair_length="cropped",
                    hair_style="close-cropped brushed waves with a squared edge-up",
                    facial_hair="clean", age=22)
    plan22 = sp.plan_player(ctx22, prior22, season=2038,
                            config={"p_hair_change": 1.0, "p_facial_hair": 1.0})
    assert plan22["appearance_after"]["facial_hair"] == "goatee"
    assert plan22["plan"]["facial_hair"]["from"] == "clean"
    # lock_canonical_anchors disabled lets random rules run.
    plan_loose = sp.plan_player(ctx22, prior22, season=2038,
                                config={"lock_canonical_anchors": False, "p_facial_hair": 0.0})
    assert plan_loose["plan"]["facial_hair"]["rule"] != "CANONICAL_ANCHOR"


# --- jewelry -------------------------------------------------------------------------------------
BRAND_TOKENS = [
    "nike", "adidas", "gucci", "louis vuitton", "rolex", "cartier", "patek",
    "tiffany", "chanel", "hermes", "versace", "dior", "puma", "jordan", "gatorade",
    "johnny dang", "johnny", "dang",
]


def test_jewelry_pools_metal_neutral_tiers_and_no_brand_tokens():
    assert set(sp.JEWELRY_TIERS) == {0, 1, 2, 3}
    assert sp.JEWELRY_TIERS[0] == []
    rendered = {}
    for tier, entries in sp.JEWELRY_TIERS.items():
        for entry in entries:
            assert entry["tier"] == tier
            for variant in entry["templates"].values():
                rendered[variant] = tier
                assert sp.jewelry_tier_of(variant) == tier
    # Metal is not a tier: silver and gold variants share the same tier.
    assert sp.jewelry_tier_of("thin silver chain") == sp.jewelry_tier_of("thin gold chain") == 1
    assert sp.jewelry_tier_of("thick silver chain") == sp.jewelry_tier_of("thick gold chain") == 3
    assert sp.jewelry_tier_of("silver chain with small pendant") == \
        sp.jewelry_tier_of("gold chain with small pendant") == 2
    # Tier = size/complexity/quality progression.
    assert sp.jewelry_tier_of("black wristband") == 1
    assert sp.jewelry_tier_of("arm sleeve") == 2
    assert sp.jewelry_tier_of("layered silver and gold chains") == 3
    assert sp.jewelry_tier_of("silver medallion pendant") == 3
    assert sp.jewelry_tier_of("silver statement custom pendant piece") == 3
    data_text = sp.canonical_json(sp.JEWELRY_TIERS).lower()
    for token in BRAND_TOKENS:
        assert token not in data_text, f"brand token {token!r} leaked into jewelry pool data"


def test_jewelry_personality_primary_gate_high_swagger_low_ovr_and_capped_star():
    # High personality (swagger 0.75), low overall, modest popularity, showoff WR -> can reach tier 3.
    high_persona = persona(4, 5)  # (4+5)/12 = 0.75
    ctx_high = make_context(pgid=50, age=27, position="WR", overall=62, popularity=35,
                            personality=high_persona)
    plan_high = sp.plan_player(ctx_high, state(jewelry=[]), season=2035,
                               config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    gate_high = plan_high["plan"]["jewelry"]["gate"]
    assert gate_high["swagger"] == pytest.approx(0.75)
    assert gate_high["swagger_source"] == "persona"
    assert gate_high["personality_cap"] == 3
    assert gate_high["allowed_max_tier"] == 3
    # The secondary weights are recorded separately and never become the primary reason.
    assert gate_high["secondary_position_weight"] == 1.0
    assert gate_high["secondary_overall_weight"] == 0.75
    assert gate_high["secondary_popularity_weight"] == 0.75
    assert gate_high["secondary_score"] == pytest.approx(1.0 * 0.75 * 0.75)
    assert gate_high["secondary_ceil_cap"] == 3

    # From a tier-2 current piece the player can reach a tier-3 statement piece in one season.
    found = False
    for i in range(200):
        ctx = make_context(pgid=60 + i, age=27, position="WR", overall=62, popularity=35,
                           personality=high_persona)
        prior = state(jewelry=["medium silver chain"], age=27)
        plan = sp.plan_player(ctx, prior, season=2035 + i,
                              config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
        if plan["plan"]["jewelry"]["to"] and \
                sp.jewelry_tier_of_items(plan["plan"]["jewelry"]["to"]) == 3:
            found = True
            assert plan["plan"]["jewelry"]["gate"]["allowed_max_tier"] == 3
            assert plan["plan"]["jewelry"]["gate"]["personality_cap"] == 3
            break
    assert found

    # Low personality (swagger 0.333), high OVR 95, popularity 95, QB star -> capped at tier 1.
    low_persona = persona(2, 2)  # 4/12 = 0.333
    ctx_low = make_context(pgid=70, age=27, position="QB", overall=95, popularity=95,
                           personality=low_persona)
    plan_low = sp.plan_player(ctx_low, state(jewelry=[]), season=2035,
                              config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    gate_low = plan_low["plan"]["jewelry"]["gate"]
    assert gate_low["swagger"] == pytest.approx(4 / 12, abs=1e-5)
    assert gate_low["personality_cap"] == 1
    assert gate_low["allowed_max_tier"] == 1
    for i in range(80):
        ctx = make_context(pgid=70 + i, age=27, position="QB", overall=95, popularity=95,
                           personality=low_persona)
        plan = sp.plan_player(ctx, state(jewelry=[], age=27), season=2035 + i,
                              config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
        gate = plan["plan"]["jewelry"]["gate"]
        assert gate["allowed_max_tier"] == 1
        assert plan["plan"]["jewelry"]["tier"] <= 1
        for item in plan["plan"]["jewelry"]["to"]:
            assert sp.jewelry_tier_of(item) <= 1


def test_jewelry_secondary_weights_recorded_and_soft_cap_bounded():
    # High personality (cap 3) stays able to reach tier 3 even in a conservative spot with low stats;
    # the secondary weights are recorded separately as secondary_* and never override personality.
    high_ctx = make_context(pgid=80, age=27, position="DT", overall=65, popularity=30,
                            personality=persona(4, 5))
    high_plan = sp.plan_player(high_ctx, state(jewelry=[]), season=2035,
                               config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    high_gate = high_plan["plan"]["jewelry"]["gate"]
    assert high_gate["personality_cap"] == 3
    assert high_gate["secondary_position_weight"] == 0.65
    assert high_gate["secondary_overall_weight"] == 0.75
    assert high_gate["secondary_popularity_weight"] == 0.75
    assert high_gate["secondary_score"] == pytest.approx(0.65 * 0.75 * 0.75)
    assert high_gate["secondary_score"] < 0.40
    assert high_gate["secondary_ceil_cap"] == 3
    assert high_gate["allowed_max_tier"] == 3
    # Mid personality (cap 2) can have the ceiling softened by at most one tier on a low secondary score.
    mid_ctx = make_context(pgid=81, age=27, position="DT", overall=65, popularity=30,
                           personality=persona(2, 4))  # 6/12 = 0.50 -> cap 2
    mid_plan = sp.plan_player(mid_ctx, state(jewelry=[]), season=2035,
                              config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    mid_gate = mid_plan["plan"]["jewelry"]["gate"]
    assert mid_gate["personality_cap"] == 2
    assert mid_gate["secondary_score"] < 0.40
    assert mid_gate["secondary_ceil_cap"] == 1
    assert mid_gate["allowed_max_tier"] == 1


def test_jewelry_missing_persona_neutral_cap():
    ctx = sc.build_context(player(pgid=85, age=27), season=2035)
    assert "persona_missing" in ctx["reasons"]
    plan = sp.plan_player(ctx, state(jewelry=[], age=27), season=2035,
                          config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    gate = plan["plan"]["jewelry"]["gate"]
    assert gate["swagger"] == 0.35
    assert gate["swagger_source"] == "neutral_missing"
    assert gate["personality_cap"] == 1
    assert gate["allowed_max_tier"] == 1


def test_jewelry_metal_is_free_seeded_draw_and_items_are_1_to_2():
    ctx = make_context(pgid=90, age=27, position="WR", overall=90, popularity=90,
                       personality=persona(5, 6))
    metals = set()
    saw_items = False
    for i in range(120):
        ctx_i = make_context(pgid=90 + i, age=27, position="WR", overall=90, popularity=90,
                             personality=persona(5, 6))
        plan = sp.plan_player(ctx_i, state(jewelry=[], age=27), season=2035 + i,
                              config={"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0,
                                      "p_jewelry_jump": 1.0})
        items = plan["plan"]["jewelry"]["to"]
        if items:
            saw_items = True
            assert 1 <= len(items) <= 2
            assert plan["plan"]["jewelry"]["tier"] == sp.jewelry_tier_of_items(items)
            if items[0] == "thin silver chain":
                metals.add("silver")
            if items[0] == "thin gold chain":
                metals.add("gold")
            for item in items:
                assert "no brand" not in item.lower()
    assert saw_items
    assert metals == {"silver", "gold"}


def test_jewelry_step_down_over_cap_and_tier_jump_cap():
    low_persona = persona(1, 2)  # swagger 0.25 -> cap 1
    ctx = make_context(pgid=95, age=27, position="QB", overall=92, popularity=90,
                       personality=low_persona)
    prior = state(jewelry=["thick silver chain"], age=27)
    plan = sp.plan_player(ctx, prior, season=2035, config={"p_jewelry_reroll": 0.0})
    assert plan["plan"]["jewelry"]["action"] == "step_down"
    assert plan["plan"]["jewelry"]["rule"] == "JEWELRY_STEP_DOWN"
    assert sp.jewelry_tier_of_items(plan["plan"]["jewelry"]["to"]) <= 1
    assert any(p["kind"] == "jewelry" for p in plan["passes"])

    high_persona = persona(6, 7)  # swagger 1.0
    config = {"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0, "p_jewelry_jump": 1.0}
    for current_items, current_tier in (([], 0), (["thin silver chain"], 1),
                                        (["medium silver chain"], 2)):
        for i in range(80):
            ctx_i = make_context(pgid=100 + i, age=27, position="WR", overall=90, popularity=90,
                                 personality=high_persona)
            plan = sp.plan_player(ctx_i, state(jewelry=current_items, age=27), season=2035 + i,
                                  config=config)
            new_tier = plan["plan"]["jewelry"]["tier"]
            assert new_tier <= current_tier + sp.MAX_TIER_JUMP
            assert new_tier == sp.jewelry_tier_of_items(plan["plan"]["jewelry"]["to"])


def test_jewelry_canonical_only_when_recorded_and_no_jewelry_toggle():
    crawford = player(pgid=710, name="George Crawford", position="QB", person_kind="canonical_cast", age=25)
    ctx = sc.build_context(crawford, season=2035, personality=persona(8, 8))
    plan = sp.plan_player(ctx, state(jewelry=["thick gold chain"], age=25), season=2035,
                          config={"p_jewelry_reroll": 1.0})
    assert plan["plan"]["jewelry"]["to"] == []
    assert plan["plan"]["jewelry"]["gate"]["canonical_override"] is True
    assert plan["plan"]["jewelry"]["rule"] == "CANONICAL_ANCHOR_JEWELRY"
    # Explicitly recorded by the bible/JR config -> allowed.
    plan_cfg = sp.plan_player(ctx, state(jewelry=[], age=25), season=2035,
                              config={"canonical_jewelry": {"crawford": ["thin gold chain"]}})
    assert plan_cfg["plan"]["jewelry"]["to"] == ["thin gold chain"]
    assert plan_cfg["plan"]["jewelry"]["rule"] == "CANONICAL_JEWELRY_CONFIGURED"

    # no_jewelry toggle: empty stays empty with no pass; worn jewelry is cleared.
    normal_ctx = make_context(pgid=96, age=27, personality=persona(5, 6))
    plan_empty = sp.plan_player(normal_ctx, state(jewelry=[], age=27), season=2035,
                                config={"no_jewelry": True, "p_jewelry_reroll": 1.0})
    assert plan_empty["plan"]["jewelry"]["to"] == []
    assert not any(p["kind"] == "jewelry" for p in plan_empty["passes"])
    plan_worn = sp.plan_player(normal_ctx, state(jewelry=["thin silver chain"], age=27),
                               season=2035, config={"no_jewelry": True, "p_jewelry_reroll": 1.0})
    assert plan_worn["plan"]["jewelry"]["to"] == []
    assert plan_worn["plan"]["jewelry"]["action"] == "clear"
    assert plan_worn["plan"]["jewelry"]["rule"] == "JEWELRY_DISABLED"


# --- age-up --------------------------------------------------------------------------------------
def test_age_up_fires_once_from_base_with_total_delta_and_no_chain():
    ctx = make_context(pgid=200, age=32)
    prior = state(age=31, base_age=22, age_up_done=False)
    plan = sp.plan_player(ctx, prior, season=2035, config={"p_hair_change": 0.0,
                                                           "p_facial_hair": 0.0,
                                                           "p_jewelry_reroll": 0.0})
    age_up = plan["plan"]["age_up"]
    assert age_up["action"] == "full"
    assert age_up["rule"] == "AGE_UP_FULL"
    assert age_up["from_age"] == 31 and age_up["to_age"] == 32
    assert age_up["threshold_age"] == 32
    assert age_up["reason"] == "threshold_crossed"
    assert age_up["from_base"] is True
    assert age_up["base_age"] == 22
    assert age_up["target_age"] == 32
    assert age_up["total_delta"] == 10  # 32 - 22 from the immutable base, not 32 - 31
    assert age_up["prompt_template"] == "03_age_face.txt"
    assert age_up["base_reference"] == ctx["base"]
    assert plan["passes"] and plan["passes"][-1]["kind"] == "age_up"
    assert plan["appearance_after"]["age_up_done"] is True
    assert plan["appearance_after"]["age"] == 32

    # Next season: same player is already aged -> no second age-up, no age_up pass.
    next_ctx = make_context(pgid=200, age=33)
    next_prior = dict(plan["appearance_after"], team="CAR", jersey_number=18, base_age=22)
    plan2 = sp.plan_player(next_ctx, next_prior, season=2036,
                           config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                   "p_jewelry_reroll": 0.0})
    assert plan2["plan"]["age_up"]["action"] == "none"
    assert plan2["plan"]["age_up"]["rule"] == "AGE_UP_DONE"
    assert plan2["plan"]["age_up"]["reason"] == "already_aged"
    assert not any(p["kind"] == "age_up" for p in plan2["passes"])


def test_age_up_threshold_default_32_configurable_30_31_32_no_22_30_bands():
    # Default 32: ages 22 and 30 do not fire.
    for age in (22, 30, 31):
        ctx = make_context(pgid=210, age=age)
        prior = state(age=age - 1, base_age=22, age_up_done=False)
        plan = sp.plan_player(ctx, prior, season=2035,
                              config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                      "p_jewelry_reroll": 0.0})
        assert plan["plan"]["age_up"]["action"] == "none"
        assert plan["plan"]["age_up"]["reason"] == "below_threshold"
        assert plan["plan"]["age_up"]["threshold_age"] == 32
    for threshold in (30, 31, 32):
        ctx = make_context(pgid=211, age=threshold)
        prior = state(age=threshold - 1, base_age=22, age_up_done=False)
        plan = sp.plan_player(ctx, prior, season=2035,
                              config={"age_up_age": threshold, "p_hair_change": 0.0,
                                      "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0})
        assert plan["plan"]["age_up"]["action"] == "full"
        assert plan["plan"]["age_up"]["threshold_age"] == threshold


def test_age_up_entry_at_age_is_first_base_not_generated_edit():
    ctx = make_context(pgid=220, age=34)
    plan = sp.plan_player(ctx, None, season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0})
    age_up = plan["plan"]["age_up"]
    assert age_up["action"] == "none"
    assert age_up["rule"] == "AGE_UP_ENTRY"
    assert age_up["reason"] == "entry_at_age"
    assert not any(p["kind"] == "age_up" for p in plan["passes"])
    assert plan["appearance_after"]["age_up_done"] is True
    # Next season it stays done (no generated age edit from the entry base).
    next_plan = sp.plan_player(make_context(pgid=220, age=35),
                               dict(plan["appearance_after"], team="CAR", jersey_number=18),
                               season=2036, config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                                    "p_jewelry_reroll": 0.0})
    assert next_plan["plan"]["age_up"]["action"] == "none"
    assert next_plan["plan"]["age_up"]["rule"] == "AGE_UP_DONE"
    # Entry below threshold is not done yet.
    young = sp.plan_player(make_context(pgid=221, age=22), None, season=2035,
                           config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                   "p_jewelry_reroll": 0.0})
    assert young["plan"]["age_up"]["reason"] == "below_threshold"
    assert young["appearance_after"]["age_up_done"] is False


def test_age_up_canonical_uses_approved_30s_sheet():
    crawford = dict(player(pgid=720, name="George Crawford", position="QB",
                           person_kind="canonical_cast", age=32))
    ctx = sc.build_context(crawford, season=2035)
    prior = state(hair_texture="wavy", hair_length="cropped",
                  hair_style="close-cropped brushed waves with a squared edge-up",
                  facial_hair="goatee", age=31, age_up_done=False, base_age=22)
    plan = sp.plan_player(ctx, prior, season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0})
    age_up = plan["plan"]["age_up"]
    assert age_up["action"] == "canonical_sheet"
    assert age_up["rule"] == "AGE_UP_CANONICAL_SHEET"
    assert age_up["sheet"].endswith("crawford_base_30s.webp")
    assert age_up["sheet_label"] == "30s"
    age_pass = [p for p in plan["passes"] if p["kind"] == "age_up"]
    assert len(age_pass) == 1 and age_pass[0]["action"] == "canonical_sheet"
    prompt = [p for p in plan["prompts"] if p["kind"] == "age_up"][0]
    assert prompt["template"] == "canonical_sheet_stage"
    assert prompt["sheet"].endswith("crawford_base_30s.webp")
    assert plan["appearance_after"]["age_up_done"] is True


def test_age_up_greying_receding_only_on_age_up():
    config = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0}
    saw_effect = False
    for i in range(80):
        ctx = make_context(pgid=230 + i, age=32)
        prior = state(hair_texture="wavy", hair_length="short", hair_style="short wavy hair",
                      facial_hair="full_beard", age=31, base_age=25, age_up_done=False)
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        effects = plan["plan"]["age_up"].get("effects", {})
        if effects.get("hairline") == "receding" or effects.get("hair_grey"):
            saw_effect = True
        if not effects.get("hair_grey"):
            assert "hair_grey" not in plan["appearance_after"]
    assert saw_effect


# --- jersey --------------------------------------------------------------------------------------
def test_jersey_change_on_trade_or_number_change_and_no_pass_same():
    ctx = make_context(pgid=300, age=25, team="PHI", jersey=11)
    prior = state(team="CAR", jersey_number=18, age=24)
    plan = sp.plan_player(ctx, prior, season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0})
    jersey = plan["plan"]["jersey"]
    assert jersey["changed"] is True
    assert jersey["from_team"] == "CAR" and jersey["to_team"] == "PHI"
    assert jersey["number"] == 11
    assert jersey["rule"] == "JERSEY_CHANGE"
    assert plan["passes"][0]["kind"] == "jersey"
    assert plan["passes"][0]["from_team"] == "CAR" and plan["passes"][0]["to_team"] == "PHI"

    # Same team and number -> changed false and no jersey pass.
    ctx_same = make_context(pgid=300, age=25, team="CAR", jersey=18)
    plan_same = sp.plan_player(ctx_same, state(team="CAR", jersey_number=18, age=24), season=2035,
                               config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                       "p_jewelry_reroll": 0.0})
    assert plan_same["plan"]["jersey"]["changed"] is False
    assert not any(p["kind"] == "jersey" for p in plan_same["passes"])

    # Number-only change.
    plan_num = sp.plan_player(make_context(pgid=300, age=25, team="CAR", jersey=88),
                              state(team="CAR", jersey_number=18, age=24), season=2035,
                              config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                      "p_jewelry_reroll": 0.0})
    assert plan_num["plan"]["jersey"]["changed"] is True
    assert plan_num["plan"]["jersey"]["reason"] == "number_changed"
    assert any(p["kind"] == "jersey" for p in plan_num["passes"])

    # Prior season manifest team object works too.
    manifest = prior_manifest(team={"abbr": "CAR", "jersey_number": 18})
    plan_manifest = sp.plan_player(ctx, manifest, season=2035,
                                   config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                           "p_jewelry_reroll": 0.0})
    assert plan_manifest["plan"]["jersey"]["changed"] is True


def test_jersey_entry_base_flag_and_lock_in_other_pass_prompts():
    ctx_flag = make_context(pgid=310, age=25, team="CAR", jersey=18, base_jersey_differs=True)
    plan_flag = sp.plan_player(ctx_flag, None, season=2035,
                               config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                       "p_jewelry_reroll": 0.0})
    assert plan_flag["plan"]["jersey"]["changed"] is True
    assert plan_flag["plan"]["jersey"]["reason"] == "entry_base_differs"
    assert plan_flag["passes"][0]["kind"] == "jersey"
    # No base mismatch flag -> no jersey pass on entry.
    ctx_ok = make_context(pgid=311, age=25, team="CAR", jersey=18)
    plan_ok = sp.plan_player(ctx_ok, None, season=2035,
                             config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                     "p_jewelry_reroll": 0.0})
    assert plan_ok["plan"]["jersey"]["changed"] is False
    # When another pass fires and jersey did not change, prompts still lock the current jersey.
    found = False
    for i in range(200):
        ctx = make_context(pgid=320 + i, age=25, team="CAR", jersey=18)
        plan = sp.plan_player(ctx, state(team="CAR", jersey_number=18, age=24), season=2035 + i,
                              config={"p_hair_change": 1.0, "p_facial_hair": 0.0,
                                      "p_jewelry_reroll": 0.0})
        if plan["passes"] and not any(p["kind"] == "jersey" for p in plan["passes"]):
            found = True
            assert plan["plan"]["jersey"]["changed"] is False
            for prompt in plan["prompts"]:
                assert prompt["lock_jersey"] == {"team": "CAR", "number": 18}
            break
    assert found


# --- carry-forward, toggles, populations, ordering ----------------------------------------------
def test_carry_forward_no_pass_updates_age_no_generation():
    ctx = make_context(pgid=400, age=28, team="CAR", jersey=18)
    prior = state(age=27, team="CAR", jersey_number=18)
    plan = sp.plan_player(ctx, prior, season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0})
    assert plan["unchanged"] is True
    assert plan["carry_forward"] is True
    assert plan["passes"] == [] and plan["prompts"] == []
    assert plan["appearance_after"]["age"] == 28
    assert plan["appearance_before"]["age"] == 27
    before = dict(plan["appearance_before"])
    after = dict(plan["appearance_after"])
    before["age"] = after["age"]
    assert after == before
    assert "carry_forward" in plan["reasons"]


def test_no_toggles_freeze_dimensions():
    ctx = make_context(pgid=410, age=25, team="CAR", jersey=18,
                       personality=persona(8, 8))
    prior = state(team="CAR", jersey_number=18, age=24, jewelry=[])
    plan = sp.plan_player(ctx, prior, season=2035,
                          config={"no_hair_change": True, "no_facial_hair_change": True,
                                  "no_jewelry": True, "p_hair_change": 1.0,
                                  "p_facial_hair": 1.0, "p_jewelry_reroll": 1.0,
                                  "p_jewelry_skip": 0.0})
    assert plan["plan"]["hair"]["rule"] == "HOLD"
    assert plan["plan"]["hair"]["reason"] == "hair_change_disabled"
    assert plan["plan"]["facial_hair"]["rule"] == "HOLD"
    assert plan["plan"]["facial_hair"]["reason"] == "facial_hair_change_disabled"
    assert plan["plan"]["jewelry"]["to"] == []
    assert plan["passes"] == [] and plan["unchanged"] is True


def test_every_population_kind_plans_and_release_eligibility():
    cases = [
        ("generated", True, False, None),
        ("cfb_fictional", True, False, None),
        ("canonical_cast", True, True, "crawford"),
        ("real_photo", False, False, None),
        ("real_veteran", False, False, None),
    ]
    for idx, (kind, release, canonical, slug) in enumerate(cases):
        overrides = dict(pgid=500 + idx, name="George Crawford" if slug else f"Player {idx}",
                         person_kind=kind, age=25, team="CAR", jersey=18)
        ctx = make_context(**overrides)
        assert ctx["person_kind"] == kind
        assert ctx["release_eligible"] is release
        plan = sp.plan_player(ctx, state(age=24), season=2035,
                              config={"p_hair_change": 0.3, "p_facial_hair": 0.3,
                                      "p_jewelry_reroll": 0.5})
        assert plan["blocked"] is False
        assert plan["release_eligible"] is release
        assert plan["canonical"] is canonical
        if canonical:
            assert plan["canonical_anchor"]["slug"] == "crawford"
        else:
            assert plan["canonical_anchor"] is None


def test_context_missing_critical_fields_marks_plan_blocked():
    ctx = sc.build_context({"pgid": 9, "name": "No Data"}, season=2035)
    assert ctx["blocked"] is True and ctx["needs_data"] is True
    plan = sp.plan_player(ctx, None, season=2035)
    assert plan["blocked"] is True
    assert plan["needs_data"] is True
    assert plan["passes"] == []
    assert plan["plan"]["jersey"]["rule"] == "BLOCKED"
    assert plan["plan"]["hair"]["rule"] == "BLOCKED"
    assert plan["plan"]["age_up"]["rule"] == "BLOCKED"
    assert "blocked_needs_data" in plan["reasons"]


def test_needs_base_flag_without_base_and_cleared_with_lookup():
    ctx = sc.build_context(player(pgid=600, base=None), season=2035)
    assert ctx["needs_base"] is True and "base_missing" in ctx["reasons"]
    plan = sp.plan_player(ctx, state(age=26), season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0})
    assert plan["needs_base"] is True
    assert "needs_base" in plan["reasons"]
    ctx2 = sc.build_context(player(pgid=600), season=2035,
                            base_lookup={"pg600": "/tmp/base.png"})
    assert ctx2["needs_base"] is False
    plan2 = sp.plan_player(ctx2, state(age=26), season=2035,
                           config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                   "p_jewelry_reroll": 0.0})
    assert plan2["needs_base"] is False


def test_pass_order_and_prompt_specs_and_no_brand_tokens():
    config = {"p_hair_change": 1.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 1.0,
              "p_jewelry_skip": 0.0, "p_jewelry_jump": 1.0}
    order = ["jersey", "hair", "facial_hair", "jewelry", "age_up"]
    multi = None
    for i in range(500):
        ctx = make_context(pgid=700 + i, age=32, team="PHI", jersey=11,
                           position="WR", overall=90, popularity=90,
                           personality=persona(6, 7))
        prior = state(age=31, team="CAR", jersey_number=18, base_age=22,
                      hair_texture="coily", hair_length="short", hair_style="short locs",
                      facial_hair="stubble", jewelry=[])
        plan = sp.plan_player(ctx, prior, season=2035 + i, config=config)
        kinds = [p["kind"] for p in plan["passes"]]
        assert kinds == sorted(kinds, key=order.index)
        if len(kinds) >= 4:
            multi = plan
            break
    assert multi is not None
    assert [p["order"] for p in multi["passes"]] == list(range(1, len(multi["passes"]) + 1))
    assert len(multi["prompts"]) == len(multi["passes"])
    prompts_text = sp.canonical_json(multi["prompts"]).lower()
    for token in BRAND_TOKENS:
        assert token not in prompts_text, f"brand token {token!r} leaked into prompt specs"
    age_prompts = [p for p in multi["prompts"] if p["kind"] == "age_up"]
    assert age_prompts and age_prompts[0]["template"] == "03_age_face.txt"
    assert age_prompts[0]["from_base"] is True
    assert age_prompts[0]["target_age"] == 32
    assert age_prompts[0]["total_delta"] == 10
    jersey_prompts = [p for p in multi["prompts"] if p["kind"] == "jersey"]
    assert jersey_prompts and jersey_prompts[0]["mode"] == "head_only_donor_plate_splice"


# --- Amendment A: Q-Pop eligibility gate (JR M-5292 / M-5304) -----------------------------------
def test_eligibility_gate_defaults_and_config_validation():
    cfg = sp.normalize_config()
    assert cfg["eligible_statuses"] == ["Signed"]
    assert cfg["min_overall"] == 75
    assert cfg["opponent_schedule_filter"] is False
    assert sp.DEFAULT_CONFIG["eligible_statuses"] == ["Signed"]
    assert sp.DEFAULT_CONFIG["min_overall"] == 75
    assert sp.DEFAULT_CONFIG["opponent_schedule_filter"] is False
    assert sp.normalize_config({"eligible_statuses": ["signed", "PracticeSquad"]})["eligible_statuses"] == [
        "Signed", "PracticeSquad"]
    assert sp.normalize_config({"min_overall": None})["min_overall"] is None
    assert sp.normalize_config({"min_overall": 72})["min_overall"] == 72
    assert sp.normalize_config({"opponent_schedule_filter": True})["opponent_schedule_filter"] is True
    assert sp.normalize_config({"eligible_teams": "CAR, phi"})["eligible_teams"] == ["CAR", "PHI"]
    for bad in ([""], [3]):
        with pytest.raises(ValueError):
            sp.normalize_config({"eligible_statuses": bad})
    for bad in (True, "x", -1, 101):
        with pytest.raises(ValueError):
            sp.normalize_config({"min_overall": bad})
    # Context carries status and the canonical token is normalized.
    ctx = sc.build_context(player(status="signed"), season=2035)
    assert ctx["status"] == "Signed"
    contract_player = player()
    contract_player.pop("status")
    contract_player["contract_status"] = "PracticeSquad"
    assert sc.build_context(contract_player, season=2035)["status"] == "PracticeSquad"


def test_eligibility_defaults_count_the_real_2026_capture_fixture():
    # Real-data fixture derived from the checked 2026 off-season capture (FATWINDOW3/snapshot.json;
    # status + overall only, no names) -- audit-c5 N-10. Counts are counted from the fixture rows.
    fixture_path = Path(__file__).resolve().parent / "fixtures" / "seasonal_portrait_capture_2026.json"
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    raw_rows = fixture["rows"]
    assert len(raw_rows) == fixture["players"] == 3238
    players = [{"status": status, "overall": overall, "team": "CAR", "player_key": f"cap{i}"}
               for i, (status, overall) in enumerate(raw_rows)]
    status_counts = {}
    for row in raw_rows:
        status_counts[row[0]] = status_counts.get(row[0], 0) + 1
    assert status_counts["Signed"] == 1552
    assert status_counts["Expiring"] == 870  # N-8 pending JR: excluded by the Signed-only default
    assert status_counts["Draft"] == 389 and status_counts["FreeAgent"] == 387
    # Default gate (Signed + overall >= 75, no opponent filter) counts from the real rows.
    defaults = [p for p in players if sp.evaluate_eligibility(p)["eligible"]]
    assert len(defaults) == 562
    assert all(p["status"] == "Signed" for p in defaults)
    # Non-Signed players are ineligible even at OVR 90 (Expiring is still pending JR).
    for p in players:
        if p["status"] != "Signed":
            gate = sp.evaluate_eligibility(p)
            assert gate["eligible"] is False
            assert gate["status_ok"] is False and "status_not_eligible" in gate["reasons"]
    # Threshold sweep over the real Signed rows.
    for threshold, expected in ((70, 953), (72, 789), (75, 562), (78, 408), (80, 321)):
        count = sum(1 for p in players
                    if sp.evaluate_eligibility(p, {"min_overall": threshold})["eligible"])
        assert count == expected, threshold
    # Expiring >=75 count (266) is recorded for the pending N-8 decision, not included by default.
    expiring_75 = sum(1 for p in players if p["status"] == "Expiring"
                      and isinstance(p["overall"], (int, float)) and p["overall"] >= 75)
    assert expiring_75 == 266
    # Disabling the threshold keeps Signed players only; widening statuses adds the pending status.
    assert sum(1 for p in players if sp.evaluate_eligibility(
        p, {"min_overall": None})["eligible"]) == 1552
    assert sum(1 for p in players if sp.evaluate_eligibility(
        p, {"eligible_statuses": ["Signed", "PracticeSquad"]})["eligible"]) == 562
    # Missing fields fail closed with recorded reasons.
    missing_status = sp.evaluate_eligibility({"overall": 90, "team": "CAR"})
    assert missing_status["eligible"] is False and "status_missing" in missing_status["reasons"]
    missing_overall = sp.evaluate_eligibility({"status": "Signed", "team": "CAR"})
    assert missing_overall["eligible"] is False and "overall_missing" in missing_overall["reasons"]


def test_eligibility_threshold_sweep_on_synthetic_distribution():
    # Kept synthetic sweep in addition to the real capture fixture above.
    signed_bands = [(80, 386), (78, 125), (75, 271), (72, 313), (70, 215), (60, 728)]
    players = [{"status": "Signed", "overall": ovr, "team": "CAR", "player_key": f"syn{idx}_{i}"}
               for idx, (ovr, count) in enumerate(signed_bands) for i in range(count)]
    assert len(players) == 2038
    for threshold, expected in ((70, 1310), (72, 1095), (75, 782), (78, 511), (80, 386)):
        count = sum(1 for p in players
                    if sp.evaluate_eligibility(p, {"min_overall": threshold})["eligible"])
        assert count == expected, threshold


def test_eligibility_optional_team_schedule_filter_off_by_default_and_fallbacks():
    teams = [{"team_index": 0, "abbr": "CAR"}, {"team_index": 1, "abbr": "PHI"},
             {"team_index": 2, "abbr": "DAL"}]
    games = [
        {"calendar_year": 2035, "home_team_index": 0, "away_team_index": 1},
        {"calendar_year": 2034, "home_team_index": 0, "away_team_index": 2},
    ]
    snapshot_with_schedule = {
        "players": [
            player(pgid=1, team="CAR", status="Signed", overall=80, jersey=9),
            player(pgid=2, team="PHI", status="Signed", overall=80, jersey=1),
            player(pgid=3, team="DAL", status="Signed", overall=80, jersey=4),
        ],
        "teams": teams, "games": games, "user_team": "CAR",
    }
    ctxs = sc.build_contexts(snapshot_with_schedule, season=2035)
    by_team = {ctx["team"]: ctx for ctx in ctxs}
    assert by_team["CAR"]["season_user_team"] == "CAR"
    assert by_team["CAR"]["season_schedule_available"] is True
    assert by_team["CAR"]["season_opponents"] == ["PHI"]
    # Default: opponent filter is OFF, so all three teams are eligible.
    for ctx in ctxs:
        gate = sp.evaluate_eligibility(ctx)
        assert gate["eligible"] is True and gate["opponent_schedule_filter"] is False
        assert gate["team_filter_source"] == "disabled"
    # Opt-in filter: user team + its 2035 opponents only (DAL faced only in 2034).
    enabled = {"opponent_schedule_filter": True}
    assert sp.evaluate_eligibility(by_team["CAR"], enabled)["eligible"] is True
    assert sp.evaluate_eligibility(by_team["PHI"], enabled)["eligible"] is True
    dal_gate = sp.evaluate_eligibility(by_team["DAL"], enabled)
    assert dal_gate["eligible"] is False and dal_gate["team_ok"] is False
    assert dal_gate["team_filter_source"] == "user_schedule"
    assert dal_gate["allowed_teams"] == ["CAR", "PHI"]
    # No user team (CPU-only season): all-teams fallback.
    cpu_ctxs = sc.build_contexts({**snapshot_with_schedule, "user_team": None}, season=2035)
    for ctx in cpu_ctxs:
        gate = sp.evaluate_eligibility(ctx, enabled)
        assert gate["eligible"] is True
        assert gate["team_filter_source"] == "all_teams_fallback_no_user_team"
    # User team exists but no schedule: all-teams fallback.
    no_sched_ctxs = sc.build_contexts({**snapshot_with_schedule, "games": []}, season=2035)
    for ctx in no_sched_ctxs:
        gate = sp.evaluate_eligibility(ctx, enabled)
        assert gate["eligible"] is True
        assert gate["team_filter_source"] == "all_teams_fallback_no_schedule"
    # Explicit config overrides: opponent_teams and eligible_teams.
    ctx_dal = by_team["DAL"]
    assert sp.evaluate_eligibility(ctx_dal, {
        "opponent_schedule_filter": True, "user_team": "CAR", "opponent_teams": ["DAL"]})["eligible"] is True
    assert sp.evaluate_eligibility(ctx_dal, {
        "opponent_schedule_filter": True, "eligible_teams": ["CAR", "PHI"]})["eligible"] is False
    assert sp.evaluate_eligibility(ctx_dal, {
        "opponent_schedule_filter": True, "eligible_teams": ["DAL"]})["eligible"] is True
    # enable a user team from config when snapshot has schedule: opponents still resolve for snapshot user
    assert sp.evaluate_eligibility(by_team["PHI"], {
        "opponent_schedule_filter": True, "user_team": "CAR"})["eligible"] is True


# --- Amendment B: Q-Comfy per-pass route policy (JR M-5300) ------------------------------------
def test_route_policy_defaults_base_codex_edits_comfyui_and_overrides():
    policy = sp.normalize_route_policy()
    assert policy["base"] == ["codex", "antigravity"]
    for kind in ("jersey", "hair", "facial_hair", "jewelry", "age_up"):
        assert policy[kind] == ["comfyui", "antigravity"]
    assert sp.route_order_for("base") == ["codex", "antigravity"]
    assert sp.route_order_for("hair") == ["comfyui", "antigravity"]
    assert sp.route_order_for("jersey") == ["comfyui", "antigravity"]
    assert sp.ROUTE_ORDER == ("comfyui", "antigravity")
    # Config override: group alias edits + specific kind + string comma form.
    custom = sp.normalize_config({"route_policy": {
        "base": ["codex"], "edits": "comfyui", "jewelry": ["comfyui", "antigravity"]}})
    assert custom["route_policy"]["base"] == ["codex"]
    assert custom["route_policy"]["hair"] == ["comfyui"]
    assert custom["route_policy"]["jewelry"] == ["comfyui", "antigravity"]
    # Paid/unknown routes refused; empty lists refused.
    for bad in ({"base": ["openai"]}, {"hair": ["gemini"]}, {"edits": ["paid"]},
                {"base": "none"}, {"hair": []}, {"unknown_kind": ["comfyui"]}):
        with pytest.raises(ValueError):
            sp.normalize_route_policy(bad)
    # Plan prompt specs carry per-pass route orders (all edits -> comfyui/antigravity; base helper codex).
    ctx = make_context(pgid=321, age=32, team="PHI", jersey=11)
    prior = state(age=31, base_age=22, team="CAR", jersey_number=18, facial_hair="stubble")
    plan = sp.plan_player(ctx, prior, season=2035, config={
        "p_hair_change": 1.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0})
    assert plan["route_order"] == ["comfyui", "antigravity"]
    assert plan["route_policy"]["base"] == ["codex", "antigravity"]
    for prompt in plan["prompts"]:
        assert prompt["route_order"] == ["comfyui", "antigravity"]
    assert sp.route_order_for("base", {"base": ["codex"]}) == ["codex"]


def test_age_up_first_season_entry_and_next_season_after_migrated_state():
    # Migrated base state at 31 in the first season (no prior approved season) does not fire yet;
    # the next season (a prior approved season exists) turning 32 fires full with delta >= 1.
    migrated_prior = state(age=31, hair_texture="straight", hair_length="short",
                           hair_style="a short crew cut", facial_hair="clean", jewelry=[],
                           base_age=31, age_up_done=False)
    cfg = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
           "no_jewelry": True, "min_overall": 75}
    first = sp.plan_player(make_context(pgid=810, age=31), migrated_prior, season=2035,
                           config=cfg, has_prior_season=False)
    assert first["plan"]["age_up"]["action"] == "none"
    assert first["plan"]["age_up"]["reason"] == "below_threshold"
    next_prior = dict(first["appearance_after"], team="CAR", jersey_number=18, base_age=31,
                      hair_texture="straight", hair_length="short", hair_style="a short crew cut",
                      facial_hair="clean", jewelry=[])
    second = sp.plan_player(make_context(pgid=810, age=32), next_prior, season=2036,
                            config=cfg, has_prior_season=True)
    age_up = second["plan"]["age_up"]
    assert age_up["action"] == "full" and age_up["rule"] == "AGE_UP_FULL"
    assert age_up["reason"] == "threshold_crossed"
    assert age_up["total_delta"] >= 1 and age_up["target_age"] == 32
    assert any(p["kind"] == "age_up" for p in second["passes"])

    # A traded veteran whose base_age equals current age never gets a 0-year full age-up either.
    zero_delta = sp.plan_player(
        make_context(pgid=811, age=35), state(age=34, base_age=35, age_up_done=False),
        season=2036, config=cfg, has_prior_season=True)
    assert zero_delta["plan"]["age_up"]["action"] == "none"
    assert zero_delta["plan"]["age_up"]["reason"] == "entry_at_age"
    assert not any(p["kind"] == "age_up" for p in zero_delta["passes"])


def test_age_up_canonical_entry_at_33_uses_approved_30s_sheet_not_entry_at_age():
    crawford = dict(player(pgid=721, name="George Crawford", position="QB",
                           person_kind="canonical_cast", age=33))
    ctx = sc.build_context(crawford, season=2035)
    assert ctx["canonical_slug"] == "crawford"
    plan = sp.plan_player(ctx, None, season=2035,
                          config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                                  "p_jewelry_reroll": 0.0, "no_jewelry": True},
                          has_prior_season=False)
    age_up = plan["plan"]["age_up"]
    assert age_up["action"] == "canonical_sheet"
    assert age_up["rule"] == "AGE_UP_CANONICAL_SHEET"
    assert age_up["reason"] == "threshold_crossed"
    assert age_up["sheet"] and age_up["sheet"].endswith("crawford_base_30s.webp")
    assert any(p["kind"] == "age_up" and p["rule"] == "AGE_UP_CANONICAL_SHEET"
               for p in plan["passes"])
    age_prompt = [p for p in plan["prompts"] if p["kind"] == "age_up"][0]
    assert age_prompt["template"] == "canonical_sheet_stage"
    assert age_prompt["sheet"] == age_up["sheet"]


# --- JR late tuning (M-5319): position gate, rarity, cooldowns, per-player overrides -------------
def test_position_style_gate_blocks_ol_and_specialists_but_jersey_swap_still_applies():
    blocking_cfg = {
        "p_hair_change": 1.0,
        "p_facial_hair": 1.0,
        "p_jewelry_reroll": 1.0,
        "p_jewelry_skip": 0.0,
    }
    for pos in ("C", "G", "T", "OT", "OG", "LG", "RG", "LT", "RT", "IOL", "K", "P", "LS"):
        ctx = make_context(pgid=400 + len(pos), position=pos, age=27, overall=90,
                           popularity=90, personality=persona(6, 6), team="PHI", jersey=11)
        prior = state(age=27, team="CAR", jersey_number=18, facial_hair="stubble",
                      jewelry=["thin silver chain"])
        plan = sp.plan_player(ctx, prior, season=2035, config=blocking_cfg)
        assert any(p["kind"] == "jersey" for p in plan["passes"]), pos
        assert not any(p["kind"] in ("hair", "facial_hair", "jewelry") for p in plan["passes"]), pos
        assert plan["plan"]["hair"]["rule"] == "POSITION_STYLE_GATE", pos
        assert plan["plan"]["facial_hair"]["rule"] == "POSITION_STYLE_GATE", pos
        assert plan["plan"]["jewelry"]["rule"] == "POSITION_STYLE_GATE", pos
        assert plan["plan"]["jewelry"]["to"] == ["thin silver chain"], pos  # held, never edited
        assert plan["plan"]["jewelry"]["gate"]["style_gate_allowed"] is False, pos
    # Skill positions keep their style edits (QB/HB/FB/RB/WR/TE + defensive skill/DB/front).
    for pos in ("QB", "HB", "FB", "RB", "WR", "TE", "CB", "S", "LB", "EDGE", "LEDG", "DT"):
        ctx = make_context(pgid=500 + len(pos), position=pos, age=27, overall=90,
                           popularity=90, personality=persona(6, 6), team="CAR", jersey=18)
        prior = state(age=27, hair_length="short", hair_texture="straight",
                      hair_style="a short crew cut", facial_hair="stubble", jewelry=[])
        plan = sp.plan_player(ctx, prior, season=2035, config=blocking_cfg)
        assert plan["plan"]["hair"]["rule"] != "POSITION_STYLE_GATE", pos
        assert plan["plan"]["facial_hair"]["rule"] != "POSITION_STYLE_GATE", pos
        assert plan["plan"]["jewelry"]["gate"]["style_gate_allowed"] is True, pos
        assert any(p["kind"] == "facial_hair" for p in plan["passes"]), pos
    # Configurable allowlist: removing WR blocks WR style edits without touching jersey.
    custom = {**blocking_cfg, "style_gate_positions": ["QB"]}
    ctx_wr = make_context(pgid=599, position="WR", age=27, team="PHI", jersey=11)
    prior_wr = state(age=27, team="CAR", jersey_number=18)
    plan_wr = sp.plan_player(ctx_wr, prior_wr, season=2035, config=custom)
    assert [p["kind"] for p in plan_wr["passes"]] == ["jersey"]


def test_jewelry_defaults_are_rare_most_bare_and_tier3_only_exceptional_stars():
    high_persona = persona(5, 6)  # swagger 0.917 -> cap 3
    with_jewelry = 0
    tier3 = 0
    total = 600
    for i in range(total):
        ctx = make_context(pgid=8000 + i, position="WR", age=27, overall=88, popularity=75,
                           personality=high_persona)
        plan = sp.plan_player(ctx, state(jewelry=[], age=27), season=2035 + i)
        items = plan["plan"]["jewelry"]["to"]
        if items:
            with_jewelry += 1
            tier = sp.jewelry_tier_of_items(items)
            assert tier in (1, 2, 3)
            if tier == 3:
                tier3 += 1
    assert with_jewelry > 0  # still feasible across a population
    assert with_jewelry / total < 0.06  # realistic media-day rarity (~1-2% per season)
    assert tier3 <= with_jewelry
    # Tier 3 requires exceptional personality (>= 0.75); 0.667 (mid-high) caps at tier 2.
    cfg = {"p_jewelry_reroll": 1.0, "p_jewelry_skip": 0.0, "p_jewelry_jump": 1.0}
    mid_persona = persona(4, 4)  # 8/12 = 0.667
    saw_tier2 = False
    for i in range(60):
        ctx = make_context(pgid=8600 + i, position="WR", age=27, overall=90, popularity=90,
                           personality=mid_persona)
        plan = sp.plan_player(ctx, state(jewelry=["thick silver chain"], age=27), season=2035 + i,
                              config=cfg)
        gate = plan["plan"]["jewelry"]["gate"]
        assert gate["swagger"] == pytest.approx(8 / 12)
        assert gate["personality_cap"] == 2
        assert gate["allowed_max_tier"] <= 2
        assert plan["plan"]["jewelry"]["tier"] <= 2
        if plan["plan"]["jewelry"]["tier"] == 2:
            saw_tier2 = True
    assert saw_tier2
    # Exceptional swagger (0.75) can reach tier 3 from tier 2 as before.
    assert sp._personality_cap(0.75) == 3
    assert sp._personality_cap(0.60) == 2


def test_hair_and_facial_hair_cooldowns_and_lower_defaults():
    assert sp.P_HAIR_CHANGE < 0.12
    assert sp.P_FACIAL_HAIR < 0.18
    assert sp.HAIR_MIN_SEASONS_BETWEEN_CHANGES == 3
    assert sp.FACIAL_HAIR_MIN_SEASONS_BETWEEN_CHANGES == 2
    cfg = {"p_hair_change": 1.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 0.0}
    ctx = make_context(pgid=9000, age=27)
    prior = state(
        age=27, hair_texture="straight", hair_length="short", hair_style="a short crew cut",
        facial_hair="stubble", hair_last_change_season=2032,
        facial_hair_last_change_season=2033,
    )
    allowed = sp.plan_player(ctx, prior, season=2035, config=cfg)
    assert allowed["plan"]["hair"]["rule"] != "HAIR_COOLDOWN_HOLD"
    assert allowed["plan"]["facial_hair"]["rule"] != "FACIAL_COOLDOWN_HOLD"
    assert allowed["appearance_after"]["hair_last_change_season"] == 2035
    assert allowed["appearance_after"]["facial_hair_last_change_season"] == 2035
    # Within the cooldown windows (hair 2 seasons ago, facial 1 season ago) both hold.
    recent = state(
        age=27, hair_texture="straight", hair_length="short", hair_style="a short crew cut",
        facial_hair="stubble", hair_last_change_season=2033,
        facial_hair_last_change_season=2034,
    )
    held = sp.plan_player(ctx, recent, season=2035, config=cfg)
    assert held["plan"]["hair"]["rule"] == "HAIR_COOLDOWN_HOLD"
    assert held["plan"]["hair"]["action"] == "keep"
    assert held["plan"]["facial_hair"]["rule"] == "FACIAL_COOLDOWN_HOLD"
    assert not any(p["kind"] in ("hair", "facial_hair") for p in held["passes"])
    # Chained state: after a change the next season holds even with probability 1.
    carried = dict(allowed["appearance_after"], team="CAR", jersey_number=18)
    next_plan = sp.plan_player(make_context(pgid=9000, age=28), carried, season=2036, config=cfg)
    assert next_plan["plan"]["hair"]["rule"] == "HAIR_COOLDOWN_HOLD"
    assert next_plan["plan"]["facial_hair"]["rule"] == "FACIAL_COOLDOWN_HOLD"


def test_per_player_seed_and_style_overrides_by_player_key_and_pgid():
    overrides = {
        "pg1325": {
            "seed": 12345,
            "hair": {
                "hair_texture": "wavy",
                "hair_length": "cropped",
                "hair_style": "close-cropped brushed waves with a squared edge-up",
                "hair_color": "black",
            },
            "facial_hair": "goatee",
            "jewelry": ["thin silver chain"],
        },
        1326: {"seed": 987654},
    }
    cfg = {"player_overrides": overrides}
    prior = state(
        age=27, hair_texture="straight", hair_length="short", hair_style="a short crew cut",
        facial_hair="clean", jewelry=[],
    )
    ctx = make_context(pgid=1325, age=27)
    plan = sp.plan_player(ctx, prior, season=2035, config=cfg)
    assert plan["seed"] == 12345
    assert plan["seed_source"] == "player_override" and plan["player_override"] is True
    after = plan["appearance_after"]
    assert after["hair_texture"] == "wavy" and after["hair_length"] == "cropped"
    assert after["hair_style"] == "close-cropped brushed waves with a squared edge-up"
    assert after["facial_hair"] == "goatee"
    assert after["jewelry"] == ["thin silver chain"]
    assert [p["kind"] for p in plan["passes"]] == ["hair", "facial_hair", "jewelry"]
    assert all(p["rule"] == "PLAYER_OVERRIDE" for p in plan["passes"])
    again = sp.plan_player(ctx, prior, season=2035, config=cfg)
    assert sp.canonical_json(plan) == sp.canonical_json(again)
    # Override keyed by integer pgid matches the player context's pgid.
    plan_by_pgid = sp.plan_player(make_context(pgid=1326, age=27), state(age=27),
                                  season=2035, config=cfg)
    assert plan_by_pgid["seed"] == 987654 and plan_by_pgid["seed_source"] == "player_override"
    # Non-overridden players keep the deterministic formula seed.
    plain = sp.plan_player(make_context(pgid=1327, age=27), state(age=27), season=2035, config=cfg)
    assert plain["seed"] == sp.player_seed(2035, "pg1327", cfg)
    assert plain["seed_source"] == "formula" and plain["player_override"] is False
    # Validation refuses bad override shapes.
    for bad in ({"pg1": {"seed": -1}}, {"pg1": {"seed": True}}, {"pg1": {"seed": 1.5}},
                {"pg1": {"unknown": 1}}, {"pg1": {"hair": {"hair_texture": "neon"}}},
                {"pg1": {"jewelry": 7}}, {"": {"seed": 1}}):
        with pytest.raises(ValueError):
            sp.normalize_config({"player_overrides": bad})


def test_madden_front_seven_positions_mapped_and_style_gate_madden_vocabulary():
    # F-B: Madden 27 saves use LE/RE/MLB/LOLB/ROLB; map them and name them in the gate list.
    full_vocab = ("QB", "HB", "FB", "WR", "TE", "LT", "LG", "C", "RG", "RT",
                  "LE", "RE", "DT", "LOLB", "MLB", "ROLB", "CB", "FS", "SS", "K", "P", "LS")
    allowed = {"QB", "HB", "FB", "WR", "TE", "LE", "RE", "DT", "LOLB", "MLB", "ROLB",
               "CB", "FS", "SS"}
    held = {"LT", "LG", "C", "RG", "RT", "K", "P", "LS"}
    cfg = sp.normalize_config({})
    for index, pos in enumerate(full_vocab):
        ctx = make_context(pgid=7000 + index, position=pos, age=27, overall=88, popularity=75)
        assert ctx["position_group"] is not None, pos
        ok, reason = sp._style_gate_check(ctx, cfg)
        if pos in allowed:
            assert (ok, reason) == (True, "allowed"), pos
        else:
            assert pos in held
            assert (ok, reason) == (False, "position_excluded"), pos
    for pos, group in (("LE", "EDGE"), ("RE", "EDGE"), ("MLB", "LB"),
                       ("LOLB", "LB"), ("ROLB", "LB")):
        assert sc.POSITION_GROUP_MAP[pos] == group
        assert sp.POSITION_CATEGORY[group] == "modest"  # jewelry secondary weight, not conservative
        assert pos in sp.STYLE_GATE_POSITIONS
    # Raw front-seven strings actually receive style edits (not POSITION_STYLE_GATE) by default.
    high = persona(5, 6)
    for index, pos in enumerate(("LE", "RE", "MLB", "LOLB", "ROLB")):
        ctx = make_context(pgid=7100 + index, position=pos, age=27, overall=88,
                           popularity=75, personality=high, team="CAR", jersey=18)
        prior = state(age=27, facial_hair="stubble", jewelry=[])
        plan = sp.plan_player(ctx, prior, season=2035, config={
            "p_hair_change": 0.0, "p_facial_hair": 1.0, "p_jewelry_reroll": 1.0,
            "p_jewelry_skip": 0.0})
        assert plan["plan"]["hair"]["rule"] != "POSITION_STYLE_GATE", pos
        assert plan["plan"]["facial_hair"]["rule"] != "POSITION_STYLE_GATE", pos
        assert plan["plan"]["jewelry"]["gate"]["style_gate_allowed"] is True, pos


def test_override_validation_refuses_unknown_facial_hair_and_invalid_jewelry():
    valid = sp.normalize_config({"player_overrides": {"pg1": {
        "facial_hair": "full beard",
        "jewelry": ["thin silver chain", "black wristband", "thin silver chain"],
    }}})
    spec = valid["player_overrides"]["pg1"]
    assert spec["facial_hair"] == "full_beard"
    assert spec["jewelry"] == ["thin silver chain", "black wristband"]
    for bad_facial in ("handlebar", "designer stubble", "fullbeard"):
        with pytest.raises(ValueError, match=r"player_overrides\[pg1\]"):
            sp.normalize_config({"player_overrides": {"pg1": {"facial_hair": bad_facial}}})
    for bad_jewelry in ([3], ["a 24k Rolex watch"], ["a Rolex watch"], ["fancy unknown chain"],
                        [""], ["thin silver chain", 7]):
        with pytest.raises(ValueError, match=r"player_overrides\[pg1\]"):
            sp.normalize_config({"player_overrides": {"pg1": {"jewelry": bad_jewelry}}})
