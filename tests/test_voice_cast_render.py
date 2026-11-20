"""Render, cache, pricing and the filler (VOICE_CAST_SCAFFOLDING_PLAN §2.5, U5).

Synthetic and offline: a fake `interactions.create` client, a tmp_path cache, no network. The
constants under test are the measured basis in `VOICE_AGENTS_FEASIBILITY.md` §10.3 (25.00 audio
tokens/s, $6.00/1M audio tokens on flash-lite), and the timeouts are injected, never waited for.
"""
import struct

import pytest

from tools.voice_cast.render import (
    AUDIO_TOKENS_PER_SECOND,
    FILLER_TEXT,
    USD_PER_M_AUDIO_TOKENS,
    USD_PER_M_TEXT_TOKENS,
    RenderError,
    cache_key,
    estimate_line_usd,
    filler,
    filler_key,
    render_cached,
    render_filler,
    render_line,
    wav_seconds,
)
from tools.voice_cast.registry import Registry

MODEL = "gemini-3.8-flash-lite-tts"
VOICE = "voice_aazbq4fytd3d"


# fixtures ------------------------------------------------------------------------------------
def make_wav(seconds=1.0, rate=24000, channels=1, bits=16, fill=b"\x00"):
    """A complete 24 kHz mono 16-bit RIFF/WAVE payload, like the unary API returns (§10.1)."""
    block_align = channels * bits // 8
    frames = int(round(seconds * rate))
    data = bytes(fill) * (frames * block_align)
    fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * block_align, block_align, bits)
    chunks = (b"fmt " + struct.pack("<I", len(fmt)) + fmt
              + b"data" + struct.pack("<I", len(data)) + data)
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


class FakeResponse:
    """The unary reply shape: one audio item and a usage object."""

    def __init__(self, wav, audio_tokens=None, input_tokens=20):
        self.output = [{"type": "audio", "data": wav}]
        usage = {"input_tokens": input_tokens}
        if audio_tokens is not None:
            usage["audio_tokens"] = audio_tokens
        self.usage = usage


class FakeInteractions:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class FakeClient:
    def __init__(self, response=None, error=None):
        self.interactions = FakeInteractions(response=response, error=error)

    @property
    def calls(self):
        return self.interactions.calls


def client_for(seconds=1.0):
    return FakeClient(FakeResponse(make_wav(seconds), audio_tokens=int(round(seconds * 25))))


def no_tmp_files(directory):
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


def wav_files(directory):
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".wav"))


def make_row(person_key="gm:0001", **overrides):
    """An approved designed row: `render_cached` refuses a voice JR has not approved (M3)."""
    row = {
        "person_key": person_key,
        "brief_sha256": "a" * 64,
        "voice_id": VOICE,
        "model": MODEL,
        "display_name": "mu-gm-0001",
        "stock": False,
        "accent": "Inland Southern",
        "gender": "male",
        "created_at": "2026-11-19T14:16:47+00:00",
        "expire_time": "2027-11-19T14:16:47+00:00",
        "last_used_at": None,
        "status": "active",
        "preview_path": None,
        "approved_by": "JR",                 # JR's Q3: a voice is approved before a production render
        "approved_at": "2026-11-19T15:00:00+00:00",
    }
    row.update(overrides)
    return row


# the cache key -------------------------------------------------------------------------------
def test_cache_key_changes_with_style_and_model():
    base = cache_key(VOICE, "Look, Marvin, we are not moving it.", "calm", MODEL)
    assert base == cache_key(VOICE, "Look, Marvin, we are not moving it.", "calm", MODEL)
    assert cache_key(VOICE, "Look, Marvin, we are not moving it.", "sharp", MODEL) != base
    assert cache_key(VOICE, "Look, Marvin, we are not moving it.", "calm",
                     "gemini-3.8-flash-tts") != base


def test_label_and_already_spoken_line_share_one_cache_entry(tmp_path):
    # The key is over the spoken text, so the labelled and pre-spoken forms of one line are one file.
    client = client_for()
    labelled = render_cached(client, VOICE, "Marvin Harrison Jr. is here.", cache_dir=tmp_path,
                             names=("Marvin Harrison Jr.",))
    spoken = render_cached(client, VOICE, "Marvin is here.", cache_dir=tmp_path)

    assert spoken["key"] == labelled["key"]
    assert spoken["from_cache"] is True
    assert len(client.calls) == 1


# rendering and cache -------------------------------------------------------------------------
def test_second_identical_call_is_from_cache_and_costs_nothing(tmp_path):
    client = client_for(seconds=1.0)
    first = render_cached(client, VOICE, "One moment of my time.", cache_dir=tmp_path)
    second = render_cached(client, VOICE, "One moment of my time.", cache_dir=tmp_path)

    assert first["from_cache"] is False
    assert first["usd"] > 0
    assert first["seconds"] == pytest.approx(1.0)
    assert second["from_cache"] is True
    assert second["seconds"] == 0.0
    assert second["usd"] == 0.0
    assert second["wav"] == first["wav"]
    assert len(client.calls) == 1


def test_cache_file_is_the_wav_written_straight_out_and_atomically(tmp_path):
    wav = make_wav(0.5)
    client = FakeClient(FakeResponse(wav, audio_tokens=13))
    result = render_cached(client, VOICE, "Straight out.", cache_dir=tmp_path)

    path = tmp_path / (result["key"] + ".wav")
    assert path.is_file()
    assert path.read_bytes() == wav == result["wav"]
    assert wav[:4] == b"RIFF"                 # no wrapper was added
    assert no_tmp_files(tmp_path) == []


def test_failed_render_writes_no_cache_file(tmp_path):
    client = FakeClient(error=TimeoutError("stalled"))
    result = render_cached(client, VOICE, "Never mind.", cache_dir=tmp_path,
                           timeout=0.2, retries=0)

    assert result["timeout"] is True
    assert result["wav"] == b""
    assert wav_files(tmp_path) == []
    assert no_tmp_files(tmp_path) == []
    assert len(client.calls) == 1


def test_render_line_retries_a_timeout_once_then_reports_it():
    client = FakeClient(error=TimeoutError("stalled"))
    result = render_line(client, VOICE, "Say something.", timeout=0.2, retries=1)

    assert result["timeout"] is True
    assert result["wav"] == b""
    assert result["usd"] == 0.0
    assert result["tokens"] is None
    assert len(client.calls) == 2              # one retry


def test_a_real_stall_is_cut_off_client_side():
    import threading

    release = threading.Event()

    class Slow:
        def create(self, **kwargs):
            release.wait(5.0)                  # a ~135 s stall, stood in for
            return FakeResponse(make_wav(0.2))

    class SlowClient:
        interactions = Slow()

    result = render_line(SlowClient(), VOICE, "Still there?", timeout=0.05, retries=0)
    release.set()
    assert result["timeout"] is True
    assert result["wav"] == b""


# the spoken line -----------------------------------------------------------------------------
def test_a_name_goes_through_spoken_name(tmp_path):
    client = client_for()
    render_cached(client, VOICE, "Look, Marvin Harrison Jr., we are not moving it.",
                  cache_dir=tmp_path, names=("Marvin Harrison Jr.",))

    sent = client.calls[0]["input"][0]["content"][0]["text"]
    assert sent == "Look, Marvin, we are not moving it."


def test_two_men_with_one_first_name_stay_whole(tmp_path):
    client = client_for()
    render_cached(client, VOICE, "Josh Allen and Josh Jacobs both said no.",
                  cache_dir=tmp_path, names=("Josh Allen", "Josh Jacobs"))

    sent = client.calls[0]["input"][0]["content"][0]["text"]
    assert sent == "Josh Allen and Josh Jacobs both said no."


def test_a_pick_is_spoken_not_read_as_a_table_entry(tmp_path):
    client = client_for()
    render_cached(client, VOICE, "We keep 2027 R2 (CAR) and that is that.",
                  cache_dir=tmp_path,
                  picks=[{"needle": "2027 R2 (CAR)", "pick": (2027, 2, "CAR"),
                          "whose": "mine", "origin": "CAR"}])

    sent = client.calls[0]["input"][0]["content"][0]["text"]
    assert sent == "We keep my 2027 second and that is that."


def test_style_reaches_the_request_and_the_key(tmp_path):
    client = client_for()
    first = render_cached(client, VOICE, "Say it again.", style="clipped, impatient",
                          cache_dir=tmp_path)
    second = render_cached(client, VOICE, "Say it again.", style="warm and slow",
                           cache_dir=tmp_path)

    part = client.calls[0]["input"][0]["content"][0]
    assert part["speech_metadata"] == {"style": "clipped, impatient"}
    assert client.calls[0]["response_format"]["type"] == "audio"
    assert client.calls[0]["generation_config"]["speech_config"] == [{"voice": VOICE}]
    assert first["key"] != second["key"]
    assert second["from_cache"] is False       # a different delivery is a different line


# the ledger ----------------------------------------------------------------------------------
def test_a_re_design_that_lands_mid_render_is_not_reverted_by_the_touch(tmp_path):
    """audit-c1 N2: the spend and the TTL touch are two mutations, and a design can land between them.

    The old touch read the row from memory and wrote the whole row back, so a re-design's new voice
    was replaced by the deleted one — H1's resurrection path. The touch must stamp only a row that
    still holds the voice this render used.
    """
    path = tmp_path / "registry.json"
    Registry.load_or_new(path).put(make_row("gm:0001", voice_id="voice_OLD"))

    class RacingRegistry(Registry):
        def spend(self, *args, **kwargs):
            entry = super().spend(*args, **kwargs)
            rival = Registry.load(path)          # a design process re-designs gm:0001 mid-render
            rival.put(dict(rival.get("gm:0001"), voice_id="voice_NEW", approved_by=None, approved_at=None))
            return entry

    registry = RacingRegistry.load(path)
    render_cached(client_for(), "voice_OLD", "Third and six.", cache_dir=tmp_path / "cache",
                  registry=registry, person_key="gm:0001")

    row = Registry.load(path).get("gm:0001")
    assert row["voice_id"] == "voice_NEW"        # the re-design's row survives the touch
    assert row["approved_by"] is None            # and keeps its own approval state, not the old one's
    assert row["last_used_at"] is None           # a touch of a voice the row no longer holds is a no-op


def test_render_filler_spends_and_touches_the_row_it_used(tmp_path):
    """A filler is a real synthesis of the row's voice, so it records the use and moves the TTL clock."""
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("gm:0001"))

    result = render_filler(client_for(), VOICE, "gm:0001", registry=registry,
                           cache_dir=tmp_path / "cache")

    assert result["from_cache"] is False
    assert registry.spend_log()[0]["kind"] == "filler"
    assert Registry.load(tmp_path / "registry.json").get("gm:0001")["last_used_at"] is not None


def test_spend_entry_carries_a_non_zero_usd_and_the_person_key(tmp_path):
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("gm:0001"))
    client = client_for(seconds=1.0)           # 25 audio tokens at $6.00/1M

    render_cached(client, VOICE, "A line worth paying for.", cache_dir=tmp_path / "cache",
                  registry=registry, person_key="gm:0001")

    entries = registry.spend_log()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["kind"] == "render"
    assert entry["person_key"] == "gm:0001"
    expected = ((25 / 1_000_000.0) * USD_PER_M_AUDIO_TOKENS[MODEL]
                + (20 / 1_000_000.0) * USD_PER_M_TEXT_TOKENS)
    assert entry["usd"] == pytest.approx(expected)
    assert entry["usd"] > 0
    assert entry["tokens"] == 25
    # a real synthesis is a use, so the TTL clock moves with it
    assert registry.get("gm:0001")["last_used_at"] is not None


def test_a_cache_hit_writes_no_ledger_entry(tmp_path):
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("gm:0001"))
    client = client_for()
    cache_dir = tmp_path / "cache"

    render_cached(client, VOICE, "Twice.", cache_dir=cache_dir, registry=registry,
                  person_key="gm:0001")
    render_cached(client, VOICE, "Twice.", cache_dir=cache_dir, registry=registry,
                  person_key="gm:0001")

    assert len(registry.spend_log()) == 1


# approval gates use (Q3, audit-c1 M3) --------------------------------------------------------
class UntouchableClient:
    """A client that fails if anything reaches it: an unapproved voice must be refused before the call."""

    def __getattr__(self, name):
        raise AssertionError(f"render touched client.{name} for an unapproved voice")


def test_an_unapproved_voice_is_refused_before_the_cache_and_before_any_call(tmp_path):
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("gm:0001", approved_by=None, approved_at=None))

    with pytest.raises(RenderError) as refused:
        render_cached(UntouchableClient(), VOICE, "Not yet, JR.", cache_dir=tmp_path / "cache",
                      registry=registry, person_key="gm:0001")
    assert "not approved" in str(refused.value)
    assert "--allow-unapproved" in str(refused.value)
    assert registry.spend_log() == []
    assert not (tmp_path / "cache").exists() or wav_files(tmp_path / "cache") == []


def test_allow_unapproved_renders_and_records_the_use_as_unapproved(tmp_path):
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("gm:0001", approved_by=None, approved_at=None))
    client = client_for()

    result = render_cached(client, VOICE, "An unapproved line.", cache_dir=tmp_path / "cache",
                           registry=registry, person_key="gm:0001", allow_unapproved=True)

    assert result["from_cache"] is False
    assert result["approved"] is False
    assert len(client.calls) == 1
    entry = registry.spend_log()[0]
    assert entry["kind"] == "render-unapproved"          # the exception is on the record
    assert entry["usd"] > 0


def test_an_approved_stock_voice_renders_normally(tmp_path):
    """Q3 covers stock assignments too: approval is what gates use, not whether a slot was spent."""
    registry = Registry.load_or_new(tmp_path / "registry.json")
    registry.put(make_row("media:car_beat", stock=True, expire_time=None, approved_by="JR",
                          approved_at="2026-11-19T15:00:00+00:00"))
    result = render_cached(client_for(), VOICE, "Beat line.", cache_dir=tmp_path / "cache",
                           registry=registry, person_key="media:car_beat")
    assert result["approved"] is True
    assert registry.spend_log()[0]["kind"] == "render"


# the per-run money cap (R4, audit-c1 M2) ----------------------------------------------------
def test_render_refuses_a_line_estimated_over_the_cap_before_any_call(tmp_path):
    long_line = "word " * 3000
    estimate = estimate_line_usd(long_line, model=MODEL)
    assert estimate > 0.01

    with pytest.raises(RenderError) as refused:
        render_cached(UntouchableClient(), VOICE, long_line, cache_dir=tmp_path / "cache",
                      max_usd=0.01)
    assert "over_budget" in str(refused.value)
    assert f"${estimate:.4f}" in str(refused.value)
    assert not (tmp_path / "cache").exists() or wav_files(tmp_path / "cache") == []


def test_render_allows_a_line_under_the_cap(tmp_path):
    result = render_cached(client_for(), VOICE, "Short line.", cache_dir=tmp_path / "cache",
                           max_usd=2.0)
    assert result["path"]
    assert estimate_line_usd("Short line.", model=MODEL) < 2.0


# pricing -------------------------------------------------------------------------------------
def test_price_follows_the_measured_basis(tmp_path):
    wav = make_wav(6.48)                        # the spike's line_05 duration
    client = FakeClient(FakeResponse(wav, audio_tokens=162, input_tokens=22))

    result = render_line(client, VOICE, "Look, Malik, we are not moving our 2028 first.")

    assert result["tokens"] == 162
    expected = 162 / 1_000_000.0 * 6.00 + 22 / 1_000_000.0 * 0.50
    assert result["usd"] == pytest.approx(expected)
    assert result["seconds"] == pytest.approx(6.48)


def test_tokens_are_derived_from_the_wav_when_usage_omits_them():
    wav = make_wav(2.0)
    client = FakeClient(FakeResponse(wav, audio_tokens=None, input_tokens=None))

    result = render_line(client, VOICE, "Two seconds.")

    assert result["tokens"] == int(round(2.0 * AUDIO_TOKENS_PER_SECOND))
    assert result["usd"] > 0


def test_an_unpriced_model_is_refused_before_any_call(tmp_path):
    client = client_for()
    with pytest.raises(RenderError):
        render_cached(client, VOICE, "Nothing here.", model="gemini-9-nope-tts",
                      cache_dir=tmp_path)
    assert client.calls == []


def test_a_non_wav_reply_is_refused(tmp_path):
    client = FakeClient(FakeResponse(b"not a wav at all"))
    with pytest.raises(RenderError):
        render_cached(client, VOICE, "Bad payload.", cache_dir=tmp_path)
    assert wav_files(tmp_path) == []


def test_wav_seconds_reads_the_header():
    assert wav_seconds(make_wav(1.25)) == pytest.approx(1.25)
    with pytest.raises(RenderError):
        wav_seconds(b"RIFF\x00\x00\x00\x00NOPE")


# the filler ----------------------------------------------------------------------------------
def test_a_stalled_turn_gets_the_pre_rendered_filler(tmp_path):
    good = client_for(seconds=0.6)
    rendered = render_filler(good, VOICE, "gm:0001", cache_dir=tmp_path)
    assert rendered["timeout"] is False
    standby = filler("gm:0001", cache_dir=tmp_path)
    assert standby == rendered["wav"]
    assert standby

    stalled = FakeClient(error=TimeoutError("stalled"))
    result = render_cached(stalled, VOICE, "What about the pick?", cache_dir=tmp_path,
                           person_key="gm:0001", timeout=0.2, retries=0)

    assert result["timeout"] is True
    assert result["filler"] is True
    assert result["wav"] == standby
    assert wav_files(tmp_path) == [filler_key("gm:0001") + ".wav"]   # no line was cached


def test_filler_is_a_lookup_and_never_synthesises(tmp_path):
    client = client_for()
    assert filler("gm:0001", cache_dir=tmp_path) is None
    assert client.calls == []
    assert wav_files(tmp_path) == []


def test_filler_key_is_fixed_per_person(tmp_path):
    assert filler_key("gm:0001") == filler_key("gm:0001")
    assert filler_key("gm:0001") != filler_key("gm:0002")
    good = client_for()
    render_filler(good, VOICE, "gm:0001", cache_dir=tmp_path)
    assert good.calls[0]["input"][0]["content"][0]["text"] == FILLER_TEXT


def test_render_filler_times_out_without_writing(tmp_path):
    stalled = FakeClient(error=TimeoutError("stalled"))
    result = render_filler(stalled, VOICE, "gm:0001", cache_dir=tmp_path,
                           timeout=0.2, retries=0)
    assert result["timeout"] is True
    assert result["wav"] == b""
    assert filler("gm:0001", cache_dir=tmp_path) is None
    assert wav_files(tmp_path) == []
