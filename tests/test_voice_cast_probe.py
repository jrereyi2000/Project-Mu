"""The Live probe, offline: the planned request shapes and the two answers a fake client gives.

(VOICE_CAST_SCAFFOLDING_PLAN §2.7, U7). Synthetic and offline: no network, no database, no google-genai
call. The fake client mirrors the shape `probe` drives — `client.aio.live.connect(model=..., config=...)`
returning an async context manager whose session takes `send_client_content` and yields messages from
`receive()` — so a refusal and an acceptance are both proven without spending anything.
"""
import json
from types import SimpleNamespace

import pytest

from tools.voice_cast import probe


# the fake client ------------------------------------------------------------------------------
class APIError(Exception):
    """Stands in for `google.genai.errors.APIError`, with the spike's own message."""


SPIKE_ERROR = "1007 None. Replicated voice is not supported for this model."


class FakeSession:
    def __init__(self, messages=()):
        self.messages = list(messages)
        self.sends = []

    async def send_client_content(self, *, turns=None, turn_complete=True):
        self.sends.append({"turns": turns, "turn_complete": turn_complete})

    def receive(self):
        async def stream():
            for message in self.messages:
                yield message

        return stream()


class FakeConnect:
    """One `async with client.aio.live.connect(...)`; `outcome` is a session's messages or an exception."""

    def __init__(self, outcome):
        self.outcome = outcome

    async def __aenter__(self):
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return FakeSession(self.outcome)

    async def __aexit__(self, *exc_info):
        return False


class FakeLive:
    def __init__(self, router):
        self.router = router
        self.calls = []

    def connect(self, *, model, config):
        self.calls.append({"model": model, "config": config})
        return FakeConnect(self.router(config))


class FakeAio:
    def __init__(self, live):
        self.live = live


class FakeClient:
    def __init__(self, router):
        self.aio = FakeAio(FakeLive(router))

    @property
    def calls(self):
        return self.aio.live.calls


def text_message(text="The probe reached the live model.", prompt=12, response=8):
    return SimpleNamespace(
        text=text,
        server_content=SimpleNamespace(turn_complete=True),
        usage_metadata=SimpleNamespace(
            prompt_token_count=prompt,
            response_token_count=response,
            total_token_count=prompt + response,
        ),
    )


class ExplodingClient:
    """Any use is a failure: the dry run and a missing key must call nothing at all."""

    def __getattr__(self, name):
        raise AssertionError(f"client.{name} was used although no call was allowed")


@pytest.fixture
def no_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(probe, "ENV_FILE", tmp_path / "no.env")


@pytest.fixture
def designed_voice(tmp_path, monkeypatch):
    """A designed voice in the registry, and no spike fallback to lean on."""
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            {
                "version": 1,
                "voices": {
                    "media:beat:ARI": {
                        "person_key": "media:beat:ARI",
                        "voice_id": "voice_stock000001",
                        "stock": True,
                        "status": "active",
                    },
                    "gm:41": {
                        "person_key": "gm:41",
                        "voice_id": "voice_designed01",
                        "stock": False,
                        "status": "active",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(probe, "REGISTRY_PATH", registry)
    monkeypatch.setattr(probe, "SPIKE_VOICES_PATH", tmp_path / "no_spike.json")


@pytest.fixture
def has_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    monkeypatch.setattr(probe, "ENV_FILE", "/nonexistent/.env")


# the dry run ----------------------------------------------------------------------------------
def test_dry_run_plans_both_requests_and_calls_nothing(designed_voice, tmp_path):
    out = tmp_path / "probe.json"
    result = probe.probe(ExplodingClient(), out=out)

    assert result["status"] == "dry_run"
    assert result["spend_usd"] == 0.0
    assert result["model"] == probe.MODEL

    text = result["questions"]["text_modality"]
    assert text["status"] == "dry_run"
    assert text["request"]["connect"] == {
        "model": probe.MODEL,
        "config": {"response_modalities": ["TEXT"]},
    }
    assert text["request"]["send_client_content"]["turn_complete"] is True
    assert text["request"]["send_client_content"]["turns"][0]["parts"][0]["text"] == probe.PROMPT

    voice = result["questions"]["designed_voice"]
    assert voice["status"] == "dry_run"
    assert voice["voice_id"] == "voice_designed01"
    assert voice["voice_source"] == "registry:gm:41"
    config = voice["request"]["connect"]["config"]
    assert config["response_modalities"] == ["AUDIO"]
    assert config["speech_config"]["voice_config"]["prebuilt_voice_config"]["voice_name"] == (
        "voice_designed01"
    )

    assert not out.exists(), "a dry run writes nothing"


def test_planned_request_is_plain_data():
    shape = probe.planned_request("AUDIO", "voice_x")
    assert shape["connect"]["config"]["speech_config"]["voice_config"] == {
        "prebuilt_voice_config": {"voice_name": "voice_x"}
    }
    assert probe.planned_request("TEXT")["connect"]["config"] == {"response_modalities": ["TEXT"]}


# an acceptance --------------------------------------------------------------------------------
def test_text_modality_accepted_records_the_first_response(designed_voice, has_key, tmp_path):
    client = FakeClient(lambda config: [text_message()])
    out = tmp_path / "probe.json"

    result = probe.probe(client, live=True, out=out)

    assert result["status"] == "probed"
    text = result["questions"]["text_modality"]
    assert text["status"] == "accepted"
    assert text["error"] is None
    assert text["text"] == "The probe reached the live model."
    assert text["first_response_s"] is not None and text["first_response_s"] >= 0
    assert text["connect_s"] is not None
    assert text["tokens"] == {
        "prompt_token_count": 12,
        "response_token_count": 8,
        "total_token_count": 20,
    }
    assert 0 < text["usd"] < 0.01
    assert result["spend_usd"] < 0.01

    assert result["questions"]["designed_voice"]["status"] == "accepted"
    assert len(client.calls) == 2
    assert client.calls[0]["model"] == probe.MODEL


# a refusal ------------------------------------------------------------------------------------
def test_replicated_voice_refusal_is_recorded_verbatim(designed_voice, has_key, tmp_path):
    def router(config):
        if config.response_modalities == ["TEXT"]:
            return [text_message()]
        return APIError(SPIKE_ERROR)

    out = tmp_path / "probe.json"
    result = probe.probe(FakeClient(router), live=True, out=out)

    voice = result["questions"]["designed_voice"]
    assert voice["status"] == "refused"
    assert voice["error"] == f"APIError: {SPIKE_ERROR}"
    assert voice["voice_id"] == "voice_designed01"
    assert voice["usd"] == 0.0
    assert result["questions"]["text_modality"]["status"] == "accepted"


def test_a_text_refusal_does_not_crash_the_probe(designed_voice, has_key, tmp_path):
    def router(config):
        if config.response_modalities == ["TEXT"]:
            return APIError("400 invalid argument: response_modalities")
        return [text_message()]

    result = probe.probe(FakeClient(router), live=True, out=tmp_path / "probe.json")

    text = result["questions"]["text_modality"]
    assert text["status"] == "refused"
    assert text["error"] == "APIError: 400 invalid argument: response_modalities"


# the key --------------------------------------------------------------------------------------
def test_missing_key_returns_no_key_and_calls_nothing(designed_voice, no_key, tmp_path):
    out = tmp_path / "probe.json"
    result = probe.probe(ExplodingClient(), live=True, out=out)

    assert result["status"] == "no_key"
    assert result["questions"]["text_modality"]["status"] == "no_key"
    assert result["questions"]["designed_voice"]["status"] == "no_key"
    assert result["spend_usd"] == 0.0
    assert not out.exists()


def test_no_designed_voice_is_recorded_not_invented(tmp_path, monkeypatch, has_key):
    monkeypatch.setattr(probe, "REGISTRY_PATH", tmp_path / "missing_registry.json")
    monkeypatch.setattr(probe, "SPIKE_VOICES_PATH", tmp_path / "missing_spike.json")
    client = FakeClient(lambda config: [text_message()])

    result = probe.probe(client, live=True, out=tmp_path / "probe.json")

    voice = result["questions"]["designed_voice"]
    assert voice["status"] == "no_voice_available"
    assert voice["voice_id"] is None
    assert len(client.calls) == 1, "no audio call when there is no designed voice to try"


# the file -------------------------------------------------------------------------------------
def test_written_json_round_trips(designed_voice, has_key, tmp_path):
    out = tmp_path / "probe.json"
    result = probe.probe(FakeClient(lambda config: [text_message()]), live=True, out=out)

    written = json.loads(out.read_text(encoding="utf-8"))
    assert written == result
    assert set(written) >= {"probed_at", "model", "questions", "spend_usd"}
    assert set(written["questions"]) == {"text_modality", "designed_voice"}
    assert written["questions"]["text_modality"]["request"]["connect"]["config"] == {
        "response_modalities": ["TEXT"]
    }


def test_dated_default_name_resolves_to_today(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    path = probe._out_path(probe.DEFAULT_OUT)
    assert path.parent == tmp_path / "data" / "voice_cast"
    assert "<date>" not in path.name
    assert path.name.startswith("probe_") and path.suffix == ".json"
