"""Offline tests for the structured VLM schema, adapter and budget (plan U2 / §2.5)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests
from PIL import Image

from tools.madden_pilot import recovery, trace, vision, vlm_schema
from tools.madden_pilot.vlm_schema import FrameProposal, FrameQuery, VLMAdapter, validate_proposal


def make_png(path, size=(320, 180)):
    Image.new("RGB", size, (30, 60, 90)).save(path)
    return path


def query(**overrides):
    fields = dict(task="classify_frame", known_screens=("HUB_WEEKLY", "MAIN_MENU"),
                  expected_next=("HUB_WEEKLY",), ocr_lines=("2026: WEEK 3",),
                  context={"frame_id": "run:1:abcd", "mode": "shadow"},
                  crops=({"name": "header", "region": [0, 0, 300, 60], "scale": 2},))
    fields.update(overrides)
    return FrameQuery(**fields)


GOOD = {
    "screen": "HUB_WEEKLY", "novel": {"summary": "weekly hub", "kind": "hub", "hazards": []},
    "confidence": 0.92, "options": [{"label": "ADVANCE WEEK", "box": [10, 20, 100, 20]}],
    "selected": "ADVANCE WEEK", "recovery": "settle_region",
    "reason": "header band visible", "evidence": ["crop:header"],
}


# --------------------------------------------------------------------------- schema
def test_frame_query_normalises_and_caps():
    q = FrameQuery(task="classify_frame", known_screens=["A"], crops=(
        {"name": "a"}, {"name": "b"}, {"name": "c"}), max_output_tokens=5000)
    assert q.known_screens == ("A",)
    assert len(q.crops) == vlm_schema.MAX_CROPS == 2
    assert q.max_output_tokens == vlm_schema.MAX_OUTPUT_TOKENS == 220
    q2 = FrameQuery(task="classify_frame", max_output_tokens=0)
    assert q2.max_output_tokens == 1
    q3 = FrameQuery(task="classify_frame", max_output_tokens="bad")
    assert q3.max_output_tokens == 220


def test_validate_proposal_accepts_valid_dict_and_fenced_json():
    proposal = validate_proposal(GOOD, query())
    assert isinstance(proposal, FrameProposal)
    assert proposal.screen == "HUB_WEEKLY"
    assert proposal.confidence == pytest.approx(0.92)
    assert proposal.recovery == "settle_region"
    assert proposal.selected == "ADVANCE WEEK"
    assert proposal.options[0]["label"] == "ADVANCE WEEK"
    assert proposal.novel["kind"] == "hub"
    assert proposal.validation_errors == ()
    fenced = "Here:\n```json\n" + json.dumps(GOOD) + "\n```"
    assert validate_proposal(fenced, query()).screen == "HUB_WEEKLY"


def test_validate_proposal_neutralises_unknown_screen_and_recovery():
    raw = dict(GOOD, screen="NOT_A_SCREEN", recovery="press_space")
    proposal = validate_proposal(raw, query())
    assert proposal.screen is None
    assert proposal.recovery is None
    errors = " ".join(proposal.validation_errors)
    assert "unknown screen: NOT_A_SCREEN" in errors
    assert "unknown recovery: press_space" in errors


def test_validate_proposal_unknown_and_bad_fields():
    raw = {"screen": "HUB_WEEKLY", "confidence": "high", "options": [
        {"label": "OK", "box": [1, 2, 3, 4]}, {"box": [1, 2, 3, 4]}, "junk", {"label": "BAD", "box": [1]}],
        "novel": "not-an-object", "recovery": "modal_interrupt", "reason": "x", "evidence": "crop:header"}
    proposal = validate_proposal(raw, query())
    assert proposal.confidence == 0.0
    assert proposal.novel is None
    assert [o["label"] for o in proposal.options] == ["OK", "BAD"]
    assert proposal.options[1] == {"label": "BAD"}
    assert proposal.evidence == ("crop:header",)
    assert "invalid confidence" in " ".join(proposal.validation_errors)
    # modal_interrupt is a registry id, so with the default allowed list it stays
    assert proposal.recovery == "modal_interrupt"


def test_validate_proposal_malformed_never_raises():
    bad = validate_proposal("not json at all", query())
    assert bad.screen is None and bad.confidence == 0.0
    assert "malformed" in bad.reason
    for raw in (None, 12, [], "{]", ""):
        proposal = validate_proposal(raw, query)
        assert proposal.confidence == 0.0
        assert proposal.screen is None


def test_validate_proposal_allowed_recoveries_subset():
    raw = dict(GOOD, recovery="modal_interrupt")
    assert validate_proposal(raw, query()).recovery == "modal_interrupt"
    narrow = validate_proposal(raw, query(), allowed_recoveries=("settle_region",))
    assert narrow.recovery is None
    assert "unknown recovery" in " ".join(narrow.validation_errors)


# --------------------------------------------------------------------------- backend config
def test_structured_backend_env_and_defaults(monkeypatch):
    monkeypatch.delenv(vision.ENV_VLM, raising=False)
    assert vision.structured_backend({}) == "ollama:qwen3.5:4b"
    assert vision.structured_backend({"MU_PILOT_VLM": "deepseek:deepseek-flash"}) == \
        "deepseek:deepseek-flash"
    assert vision.structured_backend({"MU_PILOT_VLM": "none"}) == "none"
    with pytest.raises(ValueError):
        vision.structured_backend({"MU_PILOT_VLM": "gemini:flash"})
    with pytest.raises(ValueError):
        vision.structured_backend({"MU_PILOT_VLM": "ollama"})
    assert vision.cloud_allowed({}) is False
    assert vision.cloud_allowed({"MU_PILOT_VLM_CLOUD": "1"}) is True
    assert vision.cloud_allowed({"MU_PILOT_VLM_CLOUD": "off"}) is False


# --------------------------------------------------------------------------- structured_call
class FakeOllama:
    def __init__(self, answer=json.dumps(GOOD), error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


class FakeChat:
    def __init__(self, answer=json.dumps(GOOD), usage=None, error=None):
        self.answer = answer
        self.usage = usage or {"prompt_tokens": 1200, "completion_tokens": 60}
        self.error = error
        self.calls = []

    @property
    def chat(self):
        outer = self

        class Completions:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                if outer.error:
                    raise outer.error
                return {"choices": [{"message": {"content": outer.answer}}], "usage": outer.usage}

        class Chat:
            completions = Completions()

        return Chat()


def test_structured_call_ollama_non_thinking_and_images(tmp_path):
    png = make_png(tmp_path / "frame.png")
    crop = make_png(tmp_path / "crop.png")
    client = FakeOllama()
    q = query(crops=({"name": "header"}, {"name": "rail"}, {"name": "extra"}))
    text, seconds, spec, usage = vision.structured_call_usage(
        q, png, [crop, crop, crop], timeout=5.0, client=client, backend="ollama:qwen3.5:4b", env={})
    assert spec == "ollama:qwen3.5:4b"
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert seconds >= 0.0
    call = client.calls[0]
    assert call["model"] == "qwen3.5:4b"
    assert call["think"] is False
    assert call["options"]["temperature"] == 0
    assert call["options"]["num_predict"] == 220
    assert len(call["images"]) == vision.MAX_STRUCTURED_IMAGES == 2
    assert usage["max_output_tokens"] == 220
    assert "QUERY_JSON" in call["prompt"] and "HUB_WEEKLY" in call["prompt"]


def test_structured_call_cloud_refused_by_default(tmp_path):
    png = make_png(tmp_path / "frame.png")
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, client=FakeChat(), backend="deepseek:deepseek-flash",
                               env={})
    assert "cloud VLM disabled" in str(excinfo.value)
    # Opt-in via env or explicit env dict allows the OpenAI-compatible call.
    client = FakeChat()
    text, _, spec = vision.structured_call(query(), png, client=client,
                                           backend="deepseek:deepseek-flash",
                                           env={"MU_PILOT_VLM_CLOUD": "1"})
    assert spec == "deepseek:deepseek-flash"
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    call = client.calls[0]
    content = call["messages"][0]["content"]
    assert any(part.get("type") == "image_url" for part in content)


def test_structured_call_openai_sends_no_thinking_option(tmp_path):
    png = make_png(tmp_path / "frame.png")
    client = FakeChat()
    vision.structured_call(query(), png, client=client, backend="openai:local-vlm",
                           env={"MU_PILOT_VLM_CLOUD": "1"})
    call = client.calls[0]
    assert call["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_structured_call_none_backend_raises(tmp_path):
    png = make_png(tmp_path / "frame.png")
    with pytest.raises(vision.VisionUnavailable):
        vision.structured_call(query(), png, backend="none")


def test_structured_call_no_images_or_timeout(tmp_path):
    png = make_png(tmp_path / "frame.png")
    with pytest.raises(vision.VisionUnavailable):
        vision.structured_call(query(), None, client=FakeOllama(), backend="ollama:x", env={})
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, client=FakeOllama(error=requests.ConnectionError("down")),
                               backend="ollama:x", env={})
    assert "unavailable" in str(excinfo.value)
    with pytest.raises(ValueError):
        vision.parse_backend("gemini:flash")          # existing parser still rejects gemini


# --------------------------------------------------------------------------- adapter
def test_vlm_adapter_valid_call_records_trace_and_cost(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")
    seen = {}

    def call_fn(q, p, crops, timeout):
        seen["query"] = q
        seen["png"] = p
        seen["timeout"] = timeout
        return json.dumps(GOOD), 0.42, "ollama:qwen3.5:4b", {"input_tokens": 800, "output_tokens": 40}

    adapter = VLMAdapter(writer, backend="ollama:qwen3.5:4b", call_fn=call_fn, env={})
    result = adapter.describe(query(), png, [])
    assert result.error is None
    assert result.proposal.screen == "HUB_WEEKLY"
    assert result.model == "ollama:qwen3.5:4b"
    assert result.seconds == pytest.approx(0.42)
    assert result.input_tokens == 800 and result.output_tokens == 40
    assert result.cost_usd == 0.0
    assert seen["png"] == png
    events = [json.loads(line) for line in writer.path.read_text().splitlines()]
    assert events[-1]["kind"] == "model_call"
    data = events[-1]["data"]
    assert data["provider"] == "ollama"
    assert data["prompt_id"] == vlm_schema.PROMPT_ID
    assert data["frame_id"] == "run:1:abcd"
    assert data["crop"] == ["header"]
    snap = adapter.snapshot()
    assert snap["calls"] == 1 and snap["budget_usd"] == 0.25


def test_vlm_adapter_cloud_disabled_skip_reason(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")
    adapter = VLMAdapter(writer, backend="deepseek:deepseek-flash", env={})
    result = adapter.describe(query(), png)
    assert result.proposal is None
    assert "cloud_disabled" in result.error
    assert adapter.calls == 0
    events = [json.loads(line) for line in writer.path.read_text().splitlines()]
    assert events[-1]["kind"] == "model_call" and "cloud_disabled" in events[-1]["data"]["error"]


def test_vlm_adapter_budget_and_max_calls(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")
    adapter = VLMAdapter(writer, backend="deepseek:deepseek-flash", budget_usd=0.001,
                         max_calls=5, env={"MU_PILOT_VLM_CLOUD": "1"})

    def call_fn(q, p, crops, timeout):
        return json.dumps(GOOD), 1.0, "deepseek:deepseek-flash", {
            "input_tokens": 2000, "output_tokens": 200}

    adapter.call_fn = call_fn
    first = adapter.describe(query(), png)
    assert first.error is None
    assert first.cost_usd > 0.0004
    adapter.spent_usd = adapter.budget_usd         # exhaust the budget
    second = adapter.describe(query(), png)
    assert second.proposal is None
    assert "budget_exhausted" in second.error
    assert adapter.calls == 1

    capped = VLMAdapter(writer, backend="ollama:x", max_calls=1,
                        call_fn=lambda *a: (json.dumps(GOOD), 0.1, "ollama:x"))
    assert capped.describe(query(), png).error is None
    third = capped.describe(query(), png)
    assert "max_calls_reached" in third.error


def test_vlm_adapter_timeout_or_error_returns_result_no_raise(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")

    def boom(*args):
        raise vision.VisionUnavailable("timed out after 20s")

    adapter = VLMAdapter(writer, backend="ollama:x", call_fn=boom, env={})
    result = adapter.describe(query(), png)
    assert result.proposal is None
    assert "timed out" in result.error
    assert adapter.calls == 1
    events = [json.loads(line) for line in writer.path.read_text().splitlines()]
    assert events[-1]["kind"] == "model_call"
    assert "timed out" in events[-1]["data"]["error"]


def test_vlm_adapter_none_backend_is_off(tmp_path):
    png = make_png(tmp_path / "frame.png")
    adapter = VLMAdapter(backend="none", env={})
    result = adapter.describe(query(), png)
    assert result.proposal is None
    assert "no_backend" in result.error
    assert adapter.calls == 0


def test_vlm_adapter_timeout_defaults_local_and_cloud():
    assert vision.structured_timeout("ollama:qwen3.5:4b", {}) == 20.0
    assert vision.structured_timeout("deepseek:deepseek-flash", {}) == 15.0
    assert vision.structured_timeout("ollama:x", {"MU_PILOT_VLM_TIMEOUT_S": "7"}) == 7.0


def test_adapter_never_widens_recovery_beyond_registry(tmp_path):
    png = make_png(tmp_path / "frame.png")
    bad = dict(GOOD, recovery="press_key")
    adapter = VLMAdapter(backend="ollama:x", env={},
                         call_fn=lambda *a: (json.dumps(bad), 0.1, "ollama:x"))
    result = adapter.describe(query(), png)
    assert result.proposal.recovery is None
    assert result.proposal.recovery not in recovery.IDS
    assert result.proposal.screen == "HUB_WEEKLY"
