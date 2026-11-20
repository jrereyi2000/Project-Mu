"""Voice Design and stock assignment (VOICE_CAST_SCAFFOLDING_PLAN.md §2.4, §4, U4).

Synthetic and offline: a **fake client** stands in for `google.genai`, a `tmp_path` registry stands in for
`data/voice_cast/registry.json`, and an injected catalogue list stands in for `data/voice_cast/library.json`. No
network, no database, no real voice designed and nothing spent.
"""
import json
import re
from pathlib import Path

import pytest

from tools.voice_cast import brief as brief_module
from tools.voice_cast import design
from tools.voice_cast.design import (
    DESIGN_ESTIMATE_USD,
    DesignError,
    accent_family,
    assign_stock,
    design_cast,
    design_one,
    estimate,
    format_report,
    price,
)
from tools.voice_cast.registry import CAP, Registry

SEASON = 2026
NOW = "2026-11-19T14:16:47+00:00"
EXPIRES = "2099-01-01T00:00:00+00:00"     # never expires during a test
WAV = b"RIFF$\x00\x00\x00WAVEfmt "        # enough of a WAV header to be written and read back
USAGE = {
    "total_input_tokens": 230,
    "total_output_tokens": 700,
    "total_thought_tokens": 300,
    "total_tokens": 1230,
    "output_tokens_by_modality": [{"modality": "audio", "tokens": 700}],
}
USAGE_USD = round(230 / 1e6 * 0.50 + (700 + 300) / 1e6 * 6.00, 6)     # §10.3, flash-lite


# ------------------------------------------------------------------------------- a fake client ---
class FakeAudio:
    def __init__(self, data):
        self.data = data


class FakeVoice:
    """A `voices.create` response: a persistent id, the 1-year TTL, the usage and the audition WAV."""

    def __init__(self, voice_id, display_name, expire_time=EXPIRES, usage=None, audio=WAV):
        self.id = voice_id
        self.name = f"voices/{voice_id}"
        self.display_name = display_name
        self.expire_time = expire_time
        self.usage = dict(USAGE if usage is None else usage)
        self.sample_audio = FakeAudio(audio) if audio is not None else None


class FakeVoices:
    def __init__(self, library=None, expire_time=EXPIRES, usage=None, audio=WAV, delete_error=None):
        self.library = list(library or ())
        self.list_calls = 0
        self.creates = []
        self.deletes = []
        self.delete_error = delete_error
        self.expire_time = expire_time
        self.usage = usage
        self.audio = audio

    def list(self, **kwargs):
        self.list_calls += 1
        return list(self.library)

    def create(self, voice=None, store=None):
        self.creates.append({"voice": voice, "store": store})
        n = len(self.creates)
        return FakeVoice(f"voice_u4created{n:04d}", (voice or {}).get("display_name"),
                         expire_time=self.expire_time, usage=self.usage, audio=self.audio)

    def delete(self, voice_id):
        """`client.voices.delete(vid)` frees a stored-voice slot (measured 2026-11-19: 18 stored to 17)."""
        self.deletes.append(voice_id)
        if self.delete_error is not None:
            raise self.delete_error
        return {}


class FakeClient:
    def __init__(self, library=None, **kwargs):
        self.voices = FakeVoices(library, **kwargs)


# ------------------------------------------------------------------------------------- fixtures ---
def person(key, *, role="gm", team=None, source="design", display_name=None, **brief_input):
    """One cast row in cast.py's shape."""
    body = {"role": role, "team": team, "team_city": None, "team_name": None, "display_name": display_name or key,
            "name": display_name or key, "gender": None, "age": None, "age_band": None, "sliders": None,
            "traits": [], "samples": None, "voice": None, "voice_card": None, "voice_card_source": None,
            "template_role": None, "archetype": None, "handle": None, "persona_id": None, "profile_key": None,
            "slant": None, "schemes": None}
    body.update(brief_input)
    return {"person_key": key, "role": role, "team": team, "display_name": display_name or key,
            "voice_source": source, "persona_source": "synthetic", "brief_input": body}


def make_brief(key, *, accent_target="Southeast (small market)", gender="male", age_band="mid",
               text="Speak low, plain and unhurried, with a Southeast accent."):
    """A brief in brief.py's shape with a real payload hash."""
    body = {"persona_key": key, "display_name_hint": key, "gender": gender, "accent_target": accent_target,
            "age_band": age_band, "pace": "measured", "register": "plain, blunt, no flourish",
            "style_hint": "even tone, measured pace", "brief_text": text, "brief_sha256": ""}
    body["brief_sha256"] = brief_module.payload_sha256(body)
    return body


def catalogue():
    """A small catalogue with one voice in each of the accents a Southeast male GM can want."""
    return [
        {"id": "voice_south1", "display_name": "Southern One", "accent": "Inland Southern", "gender": "male",
         "pitch": "low", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_south2", "display_name": "Southern Two", "accent": "Inland Southern", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_gulf_f", "display_name": "Gulf Female", "accent": "Gulf Coast", "gender": "female",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_ga_m", "display_name": "General Male", "accent": "General American", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_ga_f", "display_name": "General Female", "accent": "General American", "gender": "female",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_east_m", "display_name": "East Male", "accent": "East Coast", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
    ]


def stored_row(key, **overrides):
    """A stored (designed) registry row occupying a slot."""
    row = {"person_key": key, "brief_sha256": "0" * 64, "voice_id": f"voice_stored_{key.replace(':', '_')}",
           "model": "models/gemini-3.8-flash-tts", "display_name": f"mu-{key}", "stock": False,
           "accent": "Inland Southern", "gender": "male", "created_at": NOW, "expire_time": EXPIRES,
           "last_used_at": None, "status": "active", "preview_path": None, "approved_by": None,
           "approved_at": None}
    row.update(overrides)
    return row


@pytest.fixture()
def path(tmp_path):
    return tmp_path / "voice_cast" / "registry.json"


@pytest.fixture()
def registry(path):
    return Registry.load_or_new(path)


@pytest.fixture()
def previews(tmp_path):
    return tmp_path / "previews"


@pytest.fixture()
def cast_rows():
    """Three designed people and two stock beat reporters (Q1: the beat spends no slot)."""
    return [
        person("gm:101", role="gm", team="CAR", display_name="Silas Jessup"),
        person("owner:CAR", role="owner", team="CAR", display_name="Vera Abernathy"),
        person("media:ESPN", role="media", display_name="The Athletic"),
        person("media:beat:CAR", role="media", team="CAR", source="stock", display_name="Carolina beat reporter"),
        person("media:beat:ATL", role="media", team="ATL", source="stock", display_name="Atlanta beat reporter"),
    ]


@pytest.fixture()
def briefs():
    return {
        "gm:101": make_brief("gm:101", gender="male", accent_target="Southeast (small market)"),
        "owner:CAR": make_brief("owner:CAR", gender="female", accent_target="Southeast (small market)"),
        "media:ESPN": make_brief("media:ESPN", gender="male", accent_target="none"),
        "media:beat:CAR": make_brief("media:beat:CAR", accent_target="Southeast (small market)"),
        "media:beat:ATL": make_brief("media:beat:ATL", accent_target="Southeast (small market)"),
    }


def prefill(registry, count, *, tag="other"):
    """Give the registry `count` stored voices so only a known headroom is left."""
    for index in range(count):
        registry.put(stored_row(f"gm:{tag}-{index:03d}"))


# --------------------------------------------------------------------------------- price/estimate ---
def test_the_price_is_the_measured_rate_and_thought_tokens_bill_as_audio():
    assert price(USAGE, "gemini-3.8-flash-lite-tts") == USAGE_USD
    # the dearer flash rate on the same usage
    assert price(USAGE, "models/gemini-3.8-flash-tts") == round(
        230 / 1e6 * 0.50 + (700 + 300) / 1e6 * 9.00, 6)
    assert price(None) == 0.0


def test_the_estimate_is_the_plans_per_voice_figure():
    assert estimate([1, 2, 3]) == round(3 * 0.0069, 6)
    assert DESIGN_ESTIMATE_USD == 0.0069


# ------------------------------------------------------------------------------------ design_one ---
def test_design_one_creates_stores_the_row_the_preview_and_one_ledger_entry(registry, previews):
    client = FakeClient()
    brief = make_brief("gm:101")
    result = design_one(client, brief, registry, preview_dir=previews)

    assert result["status"] == "created"
    assert len(client.voices.creates) == 1

    sent = client.voices.creates[0]
    assert sent["store"] is True
    assert sent["voice"]["type"] == "prompted"
    assert sent["voice"]["language_code"] == "en-US"
    assert sent["voice"]["prompted"]["input"] == brief["brief_text"]
    assert sent["voice"]["display_name"] == "mu-gm-101"

    row = registry.get("gm:101")
    assert row["stock"] is False
    assert row["status"] == "active"
    assert row["voice_id"] == result["voice_id"]
    assert row["brief_sha256"] == brief["brief_sha256"]
    assert row["expire_time"] == "2099-01-01T00:00:00+00:00"       # the TTL the API returned
    assert row["preview_path"] == str(previews / f"{result['voice_id']}.wav")
    assert (previews / f"{result['voice_id']}.wav").read_bytes() == WAV

    ledger = registry.spend_log()
    assert len(ledger) == 1
    assert ledger[0]["kind"] == "design"
    assert ledger[0]["person_key"] == "gm:101"
    assert ledger[0]["usd"] == USAGE_USD
    assert ledger[0]["tokens"] == 1230


def test_design_one_dry_run_calls_nothing_and_costs_nothing(registry, previews):
    client = FakeClient()
    result = design_one(client, make_brief("gm:101"), registry, dry_run=True, preview_dir=previews)

    assert result["status"] == "dry_run"
    assert result["estimated_usd"] == DESIGN_ESTIMATE_USD
    assert client.voices.creates == []
    assert registry.rows() == []
    assert registry.spend_log() == []


def test_design_one_refuses_a_brief_with_no_text(registry):
    brief = make_brief("gm:101", text="")
    with pytest.raises(DesignError):
        design_one(FakeClient(), brief, registry)


# ------------------------------------------------------------------------------------ design_cast ---
def test_a_cast_of_three_designs_three_and_a_second_run_reuses_all_three(
        registry, cast_rows, briefs, previews):
    client = FakeClient()
    first = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                        current_season=SEASON, preview_dir=previews)

    assert first["status"] == "ok"
    assert len(first["designed"]) == 3
    assert [row["person_key"] for row in first["designed"]] == ["gm:101", "owner:CAR", "media:ESPN"]
    assert len(client.voices.creates) == 3
    assert first["spent_usd"] == round(3 * USAGE_USD, 6)

    second = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert second["status"] == "ok"
    assert second["designed"] == []
    assert len(second["reused"]) == 3
    assert {item["person_key"] for item in second["reused"]} == {"gm:101", "owner:CAR", "media:ESPN"}
    assert len(client.voices.creates) == 3                 # idempotent on brief_sha256: no second call
    assert second["spent_usd"] == 0.0
    assert len(registry.spend_log()) == 3                  # and no second charge


def test_a_changed_brief_re_designs_into_one_slot_and_deletes_the_voice_it_replaced(
        registry, cast_rows, briefs, previews):
    """H1/F3: a re-design used to create a second stored voice and overwrite the row, orphaning the old slot.

    One person holds one slot however many times his brief changes: the old voice is deleted from the API
    once the new one is stored, and that delete is a $0 line in the ledger.
    """
    client = FakeClient()
    design_cast(client, SEASON, registry=registry, cast=cast_rows[:1], briefs=briefs,
                current_season=SEASON, preview_dir=previews)
    assert registry.headroom() == CAP - 1
    old_voice = registry.get("gm:101")["voice_id"]

    changed = dict(briefs)
    changed["gm:101"] = make_brief("gm:101", text="Now clipped, impatient, cuts filler.")
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows[:1], briefs=changed,
                         current_season=SEASON, preview_dir=previews)

    assert result["status"] == "ok"
    assert len(result["designed"]) == 1
    assert result["designed"][0]["brief_sha256"] == changed["gm:101"]["brief_sha256"]
    assert result["designed"][0]["replaced"] == old_voice
    assert len(client.voices.creates) == 2
    assert client.voices.deletes == [old_voice]                       # the old voice is gone from the API
    assert result["designed"][0]["deleted"] == old_voice
    assert [row["person_key"] for row in registry.rows()] == ["gm:101"]   # one row, no retired sibling
    assert registry.headroom() == CAP - 1                             # one person, one slot
    assert [entry["kind"] for entry in registry.spend_log()] == ["design", "design", "delete"]
    assert registry.spend_log()[-1]["usd"] == 0.0
    assert registry.spend_log()[-1]["person_key"] == "gm:101"

    # and a second re-design still holds one slot
    again = dict(changed)
    again["gm:101"] = make_brief("gm:101", text="Slow, dry, and quiet at the edges.")
    design_cast(client, SEASON, registry=registry, cast=cast_rows[:1], briefs=again,
                current_season=SEASON, preview_dir=previews)
    assert registry.headroom() == CAP - 1
    assert len(client.voices.deletes) == 2


def test_a_failed_delete_keeps_the_old_voice_counted_as_a_retired_row(
        registry, cast_rows, briefs, previews):
    """H1: a DELETE that fails leaves the old voice stored, so its slot must still be counted (and recorded)."""
    client = FakeClient(delete_error=RuntimeError("the API said no"))
    design_cast(client, SEASON, registry=registry, cast=cast_rows[:1], briefs=briefs,
                current_season=SEASON, preview_dir=previews)
    old_voice = registry.get("gm:101")["voice_id"]

    changed = dict(briefs)
    changed["gm:101"] = make_brief("gm:101", text="Now clipped, impatient, cuts filler.")
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows[:1], briefs=changed,
                         current_season=SEASON, preview_dir=previews)

    assert result["designed"][0]["deleted"] is None
    assert "the API said no" in result["designed"][0]["delete_error"]
    retired = [row for row in registry.rows() if row["status"] == "retired"]
    assert [row["voice_id"] for row in retired] == [old_voice]        # the old slot is still real
    assert retired[0]["person_key"].startswith("gm:101#superseded:")
    assert registry.headroom() == CAP - 2                             # two voices really exist
    assert registry.spend_log()[-1]["kind"] == "delete-failed"


def test_the_season_guard_refuses_a_season_that_is_not_the_leagues_current_one(
        registry, cast_rows, briefs, previews):
    client = FakeClient()
    refused = design_cast(client, 2034, registry=registry, cast=cast_rows, briefs=briefs,
                          current_season=SEASON, preview_dir=previews)

    assert refused["status"] == "blocked"
    assert refused["reason"] == "not_current_season"
    assert "force=True" in refused["message"]
    assert client.voices.creates == []
    assert registry.rows() == []
    assert registry.spend_log() == []

    forced = design_cast(client, 2034, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, force=True, preview_dir=previews)

    assert forced["status"] == "ok"
    assert len(forced["designed"]) == 3
    assert len(client.voices.creates) == 3


def test_an_unknown_current_season_blocks_rather_than_guessing_the_calendar(
        registry, cast_rows, briefs, previews, monkeypatch):
    monkeypatch.delenv(design.CURRENT_SEASON_ENV, raising=False)
    client = FakeClient()
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         preview_dir=previews)

    assert result["status"] == "blocked"
    assert result["reason"] == "unknown_current_season"
    assert client.voices.creates == []


def test_dry_run_calls_nothing_and_prices_only_the_designed_rows(
        registry, cast_rows, briefs, previews, path):
    client = FakeClient()
    result = design_cast(client, SEASON, dry_run=True, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["status"] == "dry_run"
    assert client.voices.creates == []
    assert not path.exists()                               # nothing written at all
    assert [item["person_key"] for item in result["planned"]] == ["gm:101", "owner:CAR", "media:ESPN"]
    assert result["skipped_stock"] == 2
    assert result["estimated_usd"] == round(3 * DESIGN_ESTIMATE_USD, 6)
    assert result["spent_usd"] == 0.0
    assert "brief" not in result["planned"][0]             # the report carries the hash, not the prose


def test_headroom_zero_blocks_before_any_call(registry, cast_rows, briefs, previews):
    prefill(registry, CAP)
    assert registry.headroom() == 0
    client = FakeClient()
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["status"] == "blocked"
    assert result["reason"] == "no_headroom"
    assert client.voices.creates == []


def test_a_batch_larger_than_headroom_blocks(registry, cast_rows, briefs, previews):
    prefill(registry, CAP - 2)
    assert registry.headroom() == 2
    client = FakeClient()
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["status"] == "blocked"
    assert result["reason"] == "batch_over_headroom"
    assert "needs 3" in result["message"] and "headroom is 2" in result["message"]
    assert client.voices.creates == []


def test_design_cast_never_touches_a_stock_person(registry, cast_rows, briefs, previews):
    client = FakeClient()
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["skipped_stock"] == 2
    for key in ("media:beat:CAR", "media:beat:ATL"):
        assert registry.get(key) is None                         # not assigned here, not designed here
        assert key not in {entry["person_key"] for entry in registry.spend_log()}
        assert key not in {item["person_key"] for item in result["designed"]}
        assert key not in {item["person_key"] for item in result["reused"]}
    assert len(client.voices.creates) == 3


def test_limit_caps_the_batch(registry, cast_rows, briefs, previews):
    client = FakeClient()
    result = design_cast(client, SEASON, limit=2, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["status"] == "ok"
    assert len(result["designed"]) == 2
    assert len(client.voices.creates) == 2
    assert [item["person_key"] for item in result["planned"]] == ["gm:101", "owner:CAR"]


def test_a_stock_person_is_not_counted_in_the_design_estimate(registry, cast_rows, briefs, previews):
    """§4: the estimate counts designed voices only, whatever the beat's size."""
    client = FakeClient()
    result = design_cast(client, SEASON, dry_run=True, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)

    assert result["summary"]["designed"] == 3
    assert result["summary"]["stock"] == 2
    assert result["estimated_usd"] == estimate([1, 2, 3])


# ---------------------------------------------------------------------------------- the money cap ---
def test_a_batch_over_the_money_cap_is_refused_before_any_call(registry, cast_rows, briefs, previews):
    """M2 / plan R4: `--max-usd` (default $2) refuses the batch on its estimate, before the first call."""
    client = FakeClient()
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews, max_usd=0.01)

    assert result["status"] == "blocked"
    assert result["reason"] == "over_budget"
    assert "$0.0207" in result["message"] and "$0.0100" in result["message"]
    assert client.voices.creates == []
    assert registry.rows() == []


def test_a_dry_run_prints_the_estimate_against_the_cap(registry, cast_rows, briefs, previews):
    client = FakeClient()
    result = design_cast(client, SEASON, dry_run=True, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews, max_usd=2.0)
    assert result["status"] == "dry_run"
    assert result["max_usd"] == 2.0
    assert "budget:" in format_report(result)
    assert "$0.0207" in format_report(result)


def test_the_loop_stops_before_the_call_that_would_pass_the_cap(registry, cast_rows, briefs, previews):
    """A real call can cost more than its estimate; the cap is checked again against the actual spend."""
    expensive = {"total_input_tokens": 0, "total_output_tokens": 2000, "total_thought_tokens": 0,
                 "total_tokens": 2000, "output_tokens_by_modality": [{"modality": "audio", "tokens": 2000}]}
    client = FakeClient(usage=expensive)            # 2000 audio tokens at $6.00/1M = $0.012 a voice
    result = design_cast(client, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews, max_usd=0.025)

    assert result["status"] == "partial"
    assert len(result["designed"]) == 2             # 0.012, then 0.024; the third would pass $0.025
    assert len(client.voices.creates) == 2
    assert result["stopped_reason"] == "over_budget"
    assert result["undesigned"] == ["media:ESPN"]
    assert result["spent_usd"] == round(2 * 0.012, 6)


def test_a_bad_cap_is_refused(registry, cast_rows, briefs):
    with pytest.raises(DesignError):
        design_cast(None, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                    current_season=SEASON, max_usd=-1)
    with pytest.raises(DesignError):
        design_cast(None, SEASON, registry=registry, cast=cast_rows, briefs=briefs,
                    current_season=SEASON, max_usd=float("nan"))


# ------------------------------------------------------------------------------------ assign_stock ---
def test_assign_stock_writes_a_catalogue_row_with_no_ttl_and_a_zero_dollar_entry(registry):
    client = FakeClient()
    brief = make_brief("media:beat:CAR")
    result = assign_stock(client, person("media:beat:CAR", source="stock"), brief, registry,
                          library=catalogue())

    assert result["status"] == "assigned"
    assert result["usd"] == 0.0
    assert client.voices.creates == []                     # a catalogue match is never a design call

    row = registry.get("media:beat:CAR")
    assert row["stock"] is True
    assert row["expire_time"] is None                      # a catalogue reference carries no TTL
    assert row["status"] == "active"
    assert row["voice_id"] in {voice["id"] for voice in catalogue()}
    assert row["accent"] == "Inland Southern"              # the Southeast family, not a fallback
    assert registry.headroom() == CAP                      # zero slots spent

    ledger = registry.spend_log()
    assert len(ledger) == 1
    assert ledger[0]["kind"] == "stock"
    assert ledger[0]["usd"] == 0.0


def test_the_same_person_twice_proposes_the_same_catalogue_voice(path, tmp_path):
    first = Registry.load_or_new(tmp_path / "one.json")
    second = Registry.load_or_new(tmp_path / "two.json")
    person_row = person("media:beat:CAR", source="stock")
    brief = make_brief("media:beat:CAR")

    a = assign_stock(FakeClient(), person_row, brief, first, library=catalogue())
    b = assign_stock(FakeClient(), person_row, brief, second, library=catalogue())

    assert a["voice_id"] == b["voice_id"]                  # a stable hash of person_key, not list order
    shuffled = list(reversed(catalogue()))
    c = assign_stock(FakeClient(), person_row, brief, Registry.load_or_new(tmp_path / "three.json"),
                     library=shuffled)
    assert c["voice_id"] == a["voice_id"]

    again = assign_stock(FakeClient(), person_row, brief, first, library=catalogue())
    assert again["status"] == "reused"
    assert again["voice_id"] == a["voice_id"]
    assert len(first.spend_log()) == 1                     # a re-run does not charge twice


def test_a_filter_with_no_candidates_records_the_gap_and_never_designs(registry):
    library = [{"id": "voice_tokyo", "display_name": "Tokyo", "accent": "Tokyo Japanese", "gender": "female",
                "pitch": "high", "language_code": "ja-JP", "type": "prebuilt"}]
    client = FakeClient()
    brief = make_brief("media:beat:CAR", gender="male", accent_target="Southeast (small market)")
    result = assign_stock(client, person("media:beat:CAR", source="stock"), brief, registry, library=library)

    assert result["status"] == "no_candidate"
    assert "does not design instead" in result["reason"]
    assert client.voices.creates == []                     # the gap is reported, not papered over with a slot
    assert registry.rows() == []
    assert registry.spend_log() == []
    assert registry.headroom() == CAP


def test_assign_stock_falls_back_to_general_american_before_giving_up(registry):
    library = [voice for voice in catalogue() if voice["accent"] == "General American"]
    result = assign_stock(FakeClient(), person("media:beat:ATL", source="stock"),
                          make_brief("media:beat:ATL", gender="male"), registry, library=library)

    assert result["status"] == "assigned"
    assert result["accent"] == "General American"
    assert result["matched"] == "accent+gender+pitch"


def test_a_garbled_catalogue_raises_instead_of_reporting_a_gap(registry, tmp_path):
    bad = tmp_path / "library.json"
    bad.write_text("{ not json", encoding="utf-8")
    with pytest.raises(DesignError):
        design.load_library(bad)

    good = tmp_path / "no_voices.json"
    good.write_text(json.dumps({"total": 0}), encoding="utf-8")
    with pytest.raises(DesignError):
        design.load_library(good)


def test_the_dry_run_report_lists_the_cast_its_count_and_the_estimate(registry, cast_rows, briefs, previews):
    result = design_cast(FakeClient(), SEASON, dry_run=True, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)
    text = design.format_report(result)

    assert "season 2026" in text and "dry run" in text
    assert "3 designed, 2 stock" in text
    assert "gm:101" in text and "owner:CAR" in text and "media:ESPN" in text
    assert "media:beat:CAR" not in text
    assert "to design (3" in text
    assert "$0.0207" in text                     # $0.0069 × 3
    assert "estimate: $0.0207" in text


def test_a_blocked_run_says_why_in_its_report(registry, cast_rows, briefs, previews):
    result = design_cast(FakeClient(), 2034, registry=registry, cast=cast_rows, briefs=briefs,
                         current_season=SEASON, preview_dir=previews)
    text = design.format_report(result)
    assert "refused [not_current_season]" in text
    assert "force=True" in text


def test_the_accent_family_is_the_catalogues_own_vocabulary():
    assert accent_family("Southeast (small market)") == ("Inland Southern", "Gulf Coast", "General American")
    assert accent_family("none") == ("General American",)
    assert accent_family("East Coast") == ("East Coast",)
    assert accent_family("Mars (small market)") == ("General American",)


def test_the_accent_family_reads_the_audits_measured_descriptor():
    """M4: the descriptor carries the audit's labels in order and the band in brackets, which is not an accent."""
    assert accent_family("Inland Southern, General American (small market)") == (
        "Inland Southern", "General American")
    assert accent_family("General American, West Coast (mid market)") == ("General American", "West Coast")
    assert accent_family("Gulf Coast, Inland Southern, General American (major market)") == (
        "Gulf Coast", "Inland Southern", "General American")
    # a catalogue that spells a label differently still wins its own spelling
    library = [{"id": "voice_x", "accent": "northwest", "gender": "male", "type": "prebuilt",
                "language_code": "en-US"}]
    assert accent_family("Northwest, General American (small market)", library)[0] == "northwest"


REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIT_DOC = REPO_ROOT / "docs" / "reference" / "VOICE_LIBRARY_AUDIT_2026-11-19.md"


def _audit_teams():
    """The library audit's own 32-row coverage table, parsed from the **tracked** audit doc §3.

    `data/reference/voice_library_audit/coverage.json` is git-ignored (`.gitignore:13`), so reading it
    made this test pass in the main checkout and fail with `FileNotFoundError` in every worktree and
    fresh clone (audit-c1 N1). The doc is in the repo and the path is resolved from this file, so the
    table is read wherever the suite runs, and it is the table `brief.TEAM_REGIONS` has to match.
    """
    lines = AUDIT_DOC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## 3."))
    rows = []
    for line in lines[start + 1:]:
        if line.startswith("**Roles"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 6 and re.fullmatch(r"[A-Z]{2,3}", cells[0]):
            rows.append({"abbr": cells[0], "accents": [part.strip() for part in cells[2].split(",")]})
    return rows


def test_the_audit_table_is_read_from_the_repository_not_the_working_directory(tmp_path, monkeypatch):
    """audit-c1 N1: the M4 test must not depend on cwd or on the git-ignored `data/` copy."""
    assert AUDIT_DOC.is_file()
    assert str(AUDIT_DOC).startswith(str(REPO_ROOT))

    monkeypatch.chdir(tmp_path)                  # a worktree or a fresh clone has no data/ at all
    rows = _audit_teams()
    assert len(rows) == 32
    assert {row["abbr"] for row in rows} >= {"ATL", "AZ", "BUF", "KC", "SEA", "WAS"}
    assert rows[1] == {"abbr": "AZ", "accents": ["West Coast", "General American"]}


def test_every_league_team_matches_the_library_audits_measured_family():
    """M4: the region table disagreed with the audit for 16 of 32 teams, and AZ came out Inland Southern."""
    rows = _audit_teams()
    assert len(rows) == 32
    assert {row["abbr"] for row in rows} - {"AZ"} | {"ARI"} == set(brief_module.TEAM_REGIONS)
    for row in rows:
        target = brief_module.team_accent_target(row["abbr"])
        assert accent_family(target)[0] == row["accents"][0], (row["abbr"], target)
        assert list(accent_family(target))[:len(row["accents"])] == row["accents"], (row["abbr"], target)

    # the AZ fix: Phoenix is West Coast first, not Inland Southern
    assert accent_family(brief_module.team_accent_target("AZ"))[0] == "West Coast"


def test_three_seats_of_one_team_get_three_distinct_voices(registry):
    """M5: 13 voices covered 30 of 66 beat seats, and two Broncos beats shared one; the pick must spread."""
    library = [
        {"id": "voice_south_a", "display_name": "A", "accent": "Inland Southern", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_south_b", "display_name": "B", "accent": "Inland Southern", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
        {"id": "voice_south_c", "display_name": "C", "accent": "Inland Southern", "gender": "male",
         "pitch": "medium", "language_code": "en-US", "type": "prebuilt"},
    ]
    seats = [person(f"media:beat:T0{n}", role="media", team="T01", source="stock") for n in (1, 2, 3)]
    briefs = {seat["person_key"]: make_brief(seat["person_key"], accent_target="Inland Southern (small market)")
              for seat in seats}

    picked = [assign_stock(FakeClient(), seat, briefs[seat["person_key"]], registry, library=library)["voice_id"]
              for seat in seats]
    assert len(set(picked)) == 3                    # three seats, three voices
    assert set(picked) == {"voice_south_a", "voice_south_b", "voice_south_c"}

    # deterministic: the same seats against a fresh registry pick the same three in the same order
    fresh = Registry(registry.path.with_name("fresh.json"))
    again = [assign_stock(FakeClient(), seat, briefs[seat["person_key"]], fresh, library=library)["voice_id"]
             for seat in seats]
    assert again == picked

    # and a rerun over the same registry reuses them rather than churning
    rerun = [assign_stock(FakeClient(), seat, briefs[seat["person_key"]], registry, library=library)["status"]
             for seat in seats]
    assert rerun == ["reused", "reused", "reused"]


def test_a_single_candidate_is_shared_rather_than_left_empty(registry):
    """The spread yields to the gap: one candidate and two seats means two assignments, not a no_candidate."""
    library = [{"id": "voice_only", "display_name": "Only", "accent": "Inland Southern", "gender": "male",
                "pitch": "medium", "language_code": "en-US", "type": "prebuilt"}]
    seats = [person(f"media:beat:T0{n}", role="media", team="T01", source="stock") for n in (1, 2)]
    for seat in seats:
        result = assign_stock(FakeClient(), seat, make_brief(seat["person_key"],
                                                            accent_target="Inland Southern (small market)"),
                              registry, library=library)
        assert result["status"] == "assigned"
        assert result["voice_id"] == "voice_only"
