"""Tests for the deterministic voice design brief (VOICE_CAST_SCAFFOLDING_PLAN §2.2, U2).

Synthetic and offline: no database, no network, no model. The persona dicts are hand-built to the shape cast.py
puts in `brief_input`; the archetype-backed material is asserted against the real config only where the shape of
that config is the thing under test.
"""
import hashlib
import json
import re

import pytest

from engines import gm_voices
from tools.voice_cast import brief as briefs


# --------------------------------------------------------------------- helpers --
def _gm_person(**over):
    person = {"person_key": "gm:42", "role": "gm", "team": "ATL", "display_name": "Cody Whitlock"}
    person.update(over)
    return person


def _gm_persona(**over):
    persona = {
        "role": "gm",
        "team": "ATL",
        "name": "Cody Whitlock",
        "traits": {"aggressiveness": 0.7, "risk_appetite": 0.3, "pick_affinity": 1.0, "youth_bias": 0.1},
    }
    persona.update(over)
    return persona


VALID_CARD = {
    "register": "Talks in short, flat sentences and asks a question he already knows the answer to.",
    "samples": ["Put your number on the table and let us get somewhere.",
                "I am not here to wait. Tell me what closes this today."],
    "tics": ["says 'look' before he pushes back"],
    "avoids": ["framework", "process"],
    "wants": "a number on the table before the call ends",
}


def _media_person(**over):
    person = {"person_key": "media:espn-1", "role": "media", "team": None, "display_name": "Studio Analyst"}
    person.update(over)
    return person


def _media_persona(**over):
    """The archetype entry's shape (newsroom/config/agent_personas.json): voice, sliders, traits, want, fear."""
    persona = {
        "role": "media",
        "voice": "You are a big-network studio analyst: loud, star-driven and tuned to what the national audience "
                 "is talking about.",
        "sliders": {"temperament": 7, "sociability": 9, "confidence": 8, "openness": 2, "warmth": 2, "drive": 2},
        "traits": ["SPOTLIGHT_SEEKER", "HOT_TAKER", "QUOTABLE"],
        "want": "to own the conversation the next morning",
        "fear": "being the last voice on a story everyone has moved past",
    }
    persona.update(over)
    return persona


def _owner_person(**over):
    person = {"person_key": "owner:ATL", "role": "owner", "team": "ATL", "display_name": "Arthur Blank"}
    person.update(over)
    return person


def _owner_persona(**over):
    persona = {
        "role": "OWNER",
        "team": "ATL",
        "name": "Arthur Blank",
        "voice": "Gracious and values-driven, a retail founder's talk of people and culture. Kind to the people "
                 "he lets go, firm about the result.",
        "sliders": {"temperament": 5, "sociability": 5, "confidence": 5, "openness": 5, "warmth": 7, "drive": 5},
        "traits": ["HEADLINE_HUNTER", "HANDS_OFF", "PEACEMAKER"],
        "motivation": {"want": "a first title for the city", "fear": "running out of time"},
    }
    persona.update(over)
    return persona


# ------------------------------------------------------------------ the shape --
def test_the_brief_has_exactly_the_fields_of_the_plan():
    brief = briefs.brief_for(_gm_person(), _gm_persona())
    assert tuple(brief) == briefs.BRIEF_FIELDS
    assert set(brief) == {
        "persona_key", "display_name_hint", "gender", "accent_target", "age_band", "pace",
        "register", "style_hint", "brief_text", "brief_sha256",
    }
    assert brief["gender"] in briefs.GENDERS
    assert brief["age_band"] in briefs.AGE_BANDS
    assert brief["pace"] in briefs.PACES
    assert len(brief["brief_sha256"]) == 64


def test_the_hash_is_the_canonical_json_of_every_other_field():
    brief = briefs.brief_for(_media_person(), _media_persona())
    body = {k: v for k, v in brief.items() if k != "brief_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    assert brief["brief_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert brief["brief_sha256"] == briefs.payload_sha256(brief)


# --------------------------------------------------------------- determinism --
def test_the_same_persona_twice_gives_the_same_hash():
    first = briefs.brief_for(_gm_person(), _gm_persona())
    second = briefs.brief_for(_gm_person(), _gm_persona())
    assert first == second
    assert first["brief_sha256"] == second["brief_sha256"]

    media_first = briefs.brief_for(_media_person(), _media_persona())
    media_second = briefs.brief_for(_media_person(), _media_persona())
    assert media_first["brief_sha256"] == media_second["brief_sha256"]


def test_changing_only_the_register_changes_the_hash():
    one = briefs.brief_for(_media_person(), _media_persona(voice="A dry studio analyst: quiet, wry and precise."))
    two = briefs.brief_for(_media_person(), _media_persona(voice="A loud studio analyst: star-driven and loud."))
    assert one["register"] != two["register"]
    differing = [k for k in briefs.BRIEF_FIELDS if k != "brief_sha256" and one[k] != two[k]]
    assert set(differing) <= {"register", "brief_text"}
    assert one["brief_sha256"] != two["brief_sha256"]


# ------------------------------------------------------------------------ GM --
def test_a_gm_with_a_valid_card_carries_that_card_register_verbatim():
    brief = briefs.brief_for(_gm_person(), _gm_persona(voice_card=json.dumps(VALID_CARD)))
    assert brief["register"] == VALID_CARD["register"]
    assert VALID_CARD["register"] in brief["brief_text"]

    as_dict = briefs.brief_for(_gm_person(), _gm_persona(voice_card=dict(VALID_CARD)))
    assert as_dict["register"] == VALID_CARD["register"]
    assert as_dict["brief_sha256"] == brief["brief_sha256"]


def test_a_gm_with_a_card_from_the_database_row_reads_it_as_json_text():
    # gm_profiles.voice_card is TEXT: parse_card takes the stored JSON string as-is.
    brief = briefs.brief_for(_gm_person(), _gm_persona(voice_card=json.dumps(VALID_CARD, indent=1)))
    assert brief["register"] == VALID_CARD["register"]


def test_a_gm_with_no_card_falls_back_to_the_trait_template_deterministically():
    persona = _gm_persona(traits={"aggressiveness": 0.9, "risk_appetite": 0.7,
                                  "pick_affinity": 1.2, "youth_bias": 0.5})
    first = briefs.brief_for(_gm_person(), persona)
    second = briefs.brief_for(_gm_person(), persona)
    assert first == second
    expected = gm_voices.template_card(persona["traits"], role="GM")["register"]
    assert first["register"] == expected


def test_a_gm_with_no_card_and_no_traits_still_gets_a_stable_register():
    first = briefs.brief_for(_gm_person(), {"role": "gm", "team": "ATL"})
    second = briefs.brief_for(_gm_person(), {"role": "gm", "team": "ATL"})
    assert first["register"] and first["register"] == second["register"]
    assert first["brief_sha256"] == second["brief_sha256"]


def test_an_invalid_card_falls_back_the_same_way_as_a_missing_one():
    missing = briefs.brief_for(_gm_person(), _gm_persona())
    invalid_card = dict(VALID_CARD)
    invalid_card["register"] = "short"          # under the 10-character floor
    invalid = briefs.brief_for(_gm_person(), _gm_persona(voice_card=invalid_card))
    assert invalid["register"] == missing["register"]
    assert invalid["brief_sha256"] == missing["brief_sha256"]


def test_a_gm_trait_change_moves_the_pace():
    brisk = briefs.brief_for(_gm_person(), _gm_persona(
        traits={"aggressiveness": 0.9, "risk_appetite": 0.9, "pick_affinity": 1.0, "youth_bias": 0.0}))
    slow = briefs.brief_for(_gm_person(), _gm_persona(
        traits={"aggressiveness": 0.1, "risk_appetite": 0.1, "pick_affinity": 1.0, "youth_bias": 0.0}))
    assert brisk["pace"] == "brisk"
    assert slow["pace"] == "slow"


# --------------------------------------------------------------------- media --
def test_a_media_archetype_with_no_age_or_gender_reads_unknown_not_a_guess():
    brief = briefs.brief_for(_media_person(), _media_persona())
    assert "age" not in _media_persona()
    assert "gender" not in _media_persona()
    assert brief["age_band"] == "unknown"
    assert brief["gender"] == "unknown"
    assert brief["accent_target"] == "none"     # a national archetype carries no team


def test_a_stated_gender_and_age_are_used():
    brief = briefs.brief_for(_media_person(), _media_persona(gender="female", age=41))
    assert brief["gender"] == "female"
    assert brief["age_band"] == "mid"
    assert briefs.brief_for(_media_person(), _media_persona(age=29))["age_band"] == "young"
    assert briefs.brief_for(_media_person(), _media_persona(age=63))["age_band"] == "older"


def test_an_unrecognised_gender_word_is_unknown_not_a_guess():
    assert briefs.brief_for(_media_person(), _media_persona(gender="unstated-ish"))["gender"] == "unknown"


# --------------------------------------------------------------- owners/coach --
def test_an_owner_register_comes_from_the_reviewed_profiles_voice_block():
    persona = _owner_persona()
    brief = briefs.brief_for(_owner_person(), persona)
    assert brief["register"] == persona["voice"]
    assert persona["voice"] in brief["brief_text"]


def test_a_coach_register_comes_from_the_voice_block_too():
    coach = {"person_key": "coach:7", "role": "coach", "team": "ATL", "display_name": "Kevin Stefanski"}
    persona = {
        "role": "HC",
        "team": "ATL",
        "voice": "Calm, organized and understated, with a dry wit; he credits assistants and players.",
        "sliders": {"temperament": 2, "sociability": 4, "confidence": 5, "openness": 6, "warmth": 6, "drive": 6},
        "traits": ["MEASURED", "ANALYTICS_BELIEVER", "LOYAL"],
    }
    brief = briefs.brief_for(coach, persona)
    assert brief["register"] == persona["voice"]
    assert brief["pace"] == "measured"
    assert brief["style_hint"].startswith("warm tone, measured pace, leaning measured")


def test_a_voice_block_may_be_a_dict_with_a_register():
    persona = _owner_persona(voice={"register": "Speaks in even, numbered sentences."})
    assert briefs.brief_for(_owner_person(), persona)["register"] == "Speaks in even, numbered sentences."


def test_a_profile_with_no_voice_block_gets_a_slider_derived_fallback():
    persona = _owner_persona()
    persona.pop("voice")
    first = briefs.brief_for(_owner_person(), persona)
    second = briefs.brief_for(_owner_person(), persona)
    assert first["register"]
    assert "warm" in first["register"] or "even" in first["register"]
    assert first == second


# ------------------------------------------------------------------ accent --
def test_accent_target_resolves_every_league_team_code():
    # This league stores Arizona as AZ and Jacksonville as JAX; an unresolved code gives a GM no accent target,
    # which shipped once (U6's live run: 41 of 137 briefs read "none").
    assert briefs.team_accent_target("AZ") == briefs.team_accent_target("ARI")
    assert briefs.team_accent_target("AZ") != "none"
    for code in ("ARI", "AZ", "JAX", "JAC", "WAS", "WSH", "LV", "LVR"):
        assert briefs.team_accent_target(code) != "none", code


def test_accent_target_is_the_audits_family_plus_the_market_band():
    # The accent labels are the library audit's measured per-metro row (VOICE_LIBRARY_AUDIT_2026-11-19 §3), most
    # specific first; the band is market_constants' own market gravity (audit-c1 M4).
    assert briefs.team_accent_target("ATL") == "Inland Southern, General American (small market)"
    assert briefs.team_accent_target("Falcons") == "Inland Southern, General American (small market)"
    assert briefs.team_accent_target("Atlanta Falcons") == "Inland Southern, General American (small market)"
    assert briefs.team_accent_target("DAL") == "Inland Southern, Gulf Coast, General American (major market)"
    assert briefs.team_accent_target("WAS") == "East Coast, General American (mid market)"     # WSH is an alias
    assert briefs.team_accent_target("WSH") == briefs.team_accent_target("WAS")


def test_an_unknown_team_gives_no_accent_target():
    assert briefs.team_accent_target("XYZ") == "none"
    assert briefs.team_accent_target(None) == "none"
    brief = briefs.brief_for({"person_key": "gm:1", "role": "gm"}, {"role": "gm"})
    assert brief["accent_target"] == "none"
    assert "no fixed accent" in brief["brief_text"]


def test_the_gms_team_reaches_the_brief():
    brief = briefs.brief_for(_gm_person(team="DAL"), _gm_persona(team=None))
    assert brief["accent_target"] == "Inland Southern, Gulf Coast, General American (major market)"


# -------------------------------------------------------------------- text --
DENYLIST = ("Arthur Blank", "Kevin Stefanski", "Jerry Jones", "Bill Belichick", "Andy Reid", "Terry Pegula")


def test_the_brief_text_names_no_real_person():
    briefs_to_check = [
        briefs.brief_for(_gm_person(), _gm_persona(voice_card=VALID_CARD)),
        briefs.brief_for(_owner_person(), _owner_persona()),
        briefs.brief_for(_media_person(), _media_persona()),
    ]
    for brief in briefs_to_check:
        for name in DENYLIST:
            assert name not in brief["brief_text"]
            assert name.lower() not in brief["brief_text"].lower()


def test_a_name_on_the_persona_never_reaches_the_brief_text():
    persona = _owner_persona(name="Arthur Blank")
    brief = briefs.brief_for(_owner_person(), persona)
    assert brief["display_name_hint"] == "Arthur Blank"      # the hint may name who the voice is for
    assert "Arthur" not in brief["brief_text"]


def test_the_brief_text_is_two_to_four_sentences_of_speech_terms():
    for brief in (briefs.brief_for(_gm_person(), _gm_persona(voice_card=VALID_CARD)),
                  briefs.brief_for(_media_person(), _media_persona())):
        text = brief["brief_text"]
        assert text.endswith(".")
        # Sentence count ignores the quoted sample lines, which carry their own stops.
        unquoted = re.sub(r'"[^"]*"', "Q", text)
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", unquoted) if s.strip()]
        assert 2 <= len(sentences) <= 4, text
        assert brief["pace"] in text
        if brief["gender"] == "unknown":
            assert "unstated" in text
        else:
            assert brief["gender"] in text
        age_words = {"young": "young", "mid": "middle-aged", "older": "older"}
        if brief["age_band"] == "unknown":
            assert "unstated" in text
        else:
            assert age_words[brief["age_band"]] in text


def test_the_cast_sentence_reads_naturally_at_every_known_and_unknown_combination():
    stated = briefs.brief_for(_media_person(), _media_persona(gender="female", age=63))
    assert "Cast an older female voice, with no fixed accent." in stated["brief_text"]

    unstated = briefs.brief_for(_owner_person(), _owner_persona())
    assert ("Cast an adult voice, age and gender unstated, "
            "with an Inland Southern or General American accent (small market).") in unstated["brief_text"]


# ------------------------------------------------------------------ inputs --
def test_the_person_key_and_name_come_from_the_cast_row():
    brief = briefs.brief_for(_gm_person(), _gm_persona())
    assert brief["persona_key"] == "gm:42"
    assert brief["display_name_hint"] == "Cody Whitlock"


def test_a_missing_person_key_falls_back_to_the_role_and_team_not_a_name():
    brief = briefs.brief_for({"role": "owner", "team": "ATL"}, _owner_persona())
    assert brief["persona_key"] == "owner:atl"
    assert "Arthur" not in brief["persona_key"]


def test_a_non_dict_input_is_refused():
    with pytest.raises(TypeError):
        briefs.brief_for(None, _gm_persona())
    with pytest.raises(TypeError):
        briefs.brief_for(_gm_person(), ["not", "a", "dict"])
