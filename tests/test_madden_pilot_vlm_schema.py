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
                           env={"MU_PILOT_VLM_CLOUD": "1",
                                "OPENAI_BASE_URL": "http://127.0.0.1:8000/v1"})
    call = client.calls[0]
    assert call["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_structured_route_rejects_paid_defaults_and_direct_deepseek(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    from newsroom.tool_loop import openai_loop
    built = []
    monkeypatch.setattr(openai_loop, "build_default_client",
                        lambda provider, max_retries=None: built.append((provider, max_retries)))
    # openai: with no explicit local base URL must refuse before any client construction/call.
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, backend="openai:test",
                               env={"MU_PILOT_VLM_CLOUD": "1"})
    assert "OPENAI_BASE_URL" in str(excinfo.value)
    assert built == []
    # A public OpenAI endpoint is refused too.
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, backend="openai:test",
                               env={"MU_PILOT_VLM_CLOUD": "1",
                                    "OPENAI_BASE_URL": "https://api.openai.com/v1"})
    assert "non-local" in str(excinfo.value)
    assert built == []
    # Direct paid DeepSeek override is refused; the Go route is the approved one.
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, backend="deepseek:deepseek-flash",
                               env={"MU_PILOT_VLM_CLOUD": "1",
                                    "DEEPSEEK_BASE_URL": "https://api.deepseek.com"})
    assert "direct DeepSeek" in str(excinfo.value)
    assert built == []


@pytest.mark.parametrize("url,expected", [
    ("http://127.0.0.1:8000/v1", True),
    ("http://localhost:8000/v1", True),
    ("http://[::1]:8000/v1", True),
    ("http://10.0.0.5:8000/v1", True),
    ("http://172.16.0.1:8000/v1", True),
    ("http://192.168.1.10:8000/v1", True),
    ("http://100.82.39.8:17430/v1", True),
    ("http://ollama:11434/v1", True),
    ("https://opencode.ai/inference/go/openai/v1", False),
    ("https://8.8.8.8/v1", False),
    ("http://134744072/v1", False),
    ("http://0x08080808/v1", False),
    ("http://010.010.010.010/v1", False),
    ("http://0x08.0x08.0x08.0x08/v1", False),
    ("http://134744072./v1", False),
    ("http://8\u30028\u30028\u30028/v1", False),
    ("http://evil\u3002example/v1", False),
    ("http://evil\uff0eexample/v1", False),
    ("http://evil\uff61example/v1", False),
    ("http://opencode\u3002ai/v1", False),
    ("http://evil\u3002example.local/v1", False),
])
def test_is_local_endpoint_rejects_ambiguous_numeric_hosts(url, expected):
    assert vision._is_local_endpoint(url) is expected


@pytest.mark.parametrize("backend,env_key", [
    ("openai:local-vlm", "OPENAI_BASE_URL"),
    ("deepseek:deepseek-flash", "OPENCODE_GO_BASE_URL"),
])
@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("host", [
    "8.8.8.8", "134744072", "0x08080808", "010.010.010.010",
    "0x08.0x08.0x08.0x08", "134744072.",
])
def test_structured_route_rejects_numeric_public_hosts_before_construction(
        tmp_path, monkeypatch, backend, env_key, scheme, host):
    png = make_png(tmp_path / "frame.png")
    import openai
    from newsroom.tool_loop import openai_loop
    constructed = []

    def fake_openai(**kwargs):
        constructed.append(("sdk", kwargs))
        return FakeChat()

    def fake_build(*args, **kwargs):
        constructed.append(("build", args, kwargs))
        return FakeChat()

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setattr(openai_loop, "build_default_client", fake_build)
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    with pytest.raises(vision.VisionUnavailable):
        vision.structured_call(
            query(), png, backend=backend,
            env={"MU_PILOT_VLM_CLOUD": "1", env_key: f"{scheme}://{host}/v1"})
    assert constructed == []


@pytest.mark.parametrize("backend,env_key", [
    ("openai:local-vlm", "OPENAI_BASE_URL"),
    ("deepseek:deepseek-flash", "OPENCODE_GO_BASE_URL"),
])
@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("host", [
    "8\u30028\u30028\u30028", "evil\u3002example", "evil\uff0eexample",
    "evil\uff61example", "opencode\u3002ai", "evil\u3002example.local",
])
def test_structured_route_rejects_non_ascii_hosts_before_construction(
        tmp_path, monkeypatch, backend, env_key, scheme, host):
    png = make_png(tmp_path / "frame.png")
    import openai
    from newsroom.tool_loop import openai_loop
    constructed = []

    def fake_openai(**kwargs):
        constructed.append(("sdk", kwargs))
        return FakeChat()

    def fake_build(*args, **kwargs):
        constructed.append(("build", args, kwargs))
        return FakeChat()

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setattr(openai_loop, "build_default_client", fake_build)
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    with pytest.raises(vision.VisionUnavailable):
        vision.structured_call(
            query(), png, backend=backend,
            env={"MU_PILOT_VLM_CLOUD": "1", env_key: f"{scheme}://{host}/v1"})
    assert constructed == []


@pytest.mark.parametrize("backend,env_key,url,expected_host", [
    ("openai:local-vlm", "OPENAI_BASE_URL", "http://127.0.0.1:8000/v1", "127.0.0.1"),
    ("openai:local-vlm", "OPENAI_BASE_URL", "http://localhost:8000/v1", "localhost"),
    ("openai:local-vlm", "OPENAI_BASE_URL", "http://10.0.0.5:8000/v1", "10.0.0.5"),
    ("openai:local-vlm", "OPENAI_BASE_URL", "http://[::1]:8000/v1", "::1"),
    ("openai:local-vlm", "OPENAI_BASE_URL", "http://ollama:11434/v1", "ollama"),
    ("deepseek:deepseek-flash", "OPENCODE_GO_BASE_URL", "http://127.0.0.1:8000/v1", "127.0.0.1"),
    ("deepseek:deepseek-flash", "OPENCODE_GO_BASE_URL",
     "https://opencode.ai/inference/go/openai/v1", "opencode.ai"),
])
def test_structured_route_contacts_validated_host_through_real_sdk(
        tmp_path, monkeypatch, backend, env_key, url, expected_host):
    """The host the real OpenAI SDK puts on the wire is the validated host."""
    png = make_png(tmp_path / "frame.png")
    import httpx2
    import openai  # noqa: F401 - the real SDK client is built, only its transport is stubbed
    from urllib.parse import urlsplit
    from newsroom.tool_loop import openai_loop
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    wire = []

    def handler(self, request):
        body = request.read()
        wire.append((request.url.scheme, request.url.raw_host.decode(), request.url.port,
                     len(body)))
        return httpx2.Response(
            200, request=request,
            json={"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                  "choices": [{"index": 0, "finish_reason": "stop",
                               "message": {"role": "assistant",
                                           "content": json.dumps(GOOD)}}],
                  "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handler)
    env = {"MU_PILOT_VLM_CLOUD": "1", env_key: url}
    if env_key == "OPENCODE_GO_BASE_URL":
        env["OPENCODE_GO_API_KEY"] = "fake"
    text, _, spec = vision.structured_call(query(), png, backend=backend, env=env)
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert len(wire) == 1
    scheme, host, port, body_len = wire[0]
    expected = urlsplit(url)
    assert host == expected.hostname
    assert host == expected_host
    assert scheme == expected.scheme
    assert port == expected.port
    assert body_len > 0


@pytest.mark.parametrize("backend,env_key", [
    ("openai:local-vlm", "OPENAI_BASE_URL"),
    ("deepseek:deepseek-flash", "OPENCODE_GO_BASE_URL"),
])
@pytest.mark.parametrize("host", [
    "8\u30028\u30028\u30028", "evil\u3002example", "evil\u3002example.local",
])
def test_structured_route_non_ascii_host_never_reaches_sdk_transport(
        tmp_path, monkeypatch, backend, env_key, host):
    png = make_png(tmp_path / "frame.png")
    import httpx2
    from newsroom.tool_loop import openai_loop
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    wire = []

    def handler(self, request):
        wire.append(str(request.url))
        raise AssertionError("non-ASCII host reached the transport")

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handler)
    env = {"MU_PILOT_VLM_CLOUD": "1", env_key: f"https://{host}/v1"}
    if env_key == "OPENCODE_GO_BASE_URL":
        env["OPENCODE_GO_API_KEY"] = "fake"
    with pytest.raises(vision.VisionUnavailable):
        vision.structured_call(query(), png, backend=backend, env=env)
    assert wire == []


def test_structured_route_go_alias_without_network(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    from newsroom.tool_loop import openai_loop
    built = []
    client = FakeChat()

    def fake_build(provider, max_retries=None, *, base_url=None, api_key=None):
        built.append((provider, max_retries, base_url))
        return client

    monkeypatch.setattr(openai_loop, "build_default_client", fake_build)
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    text, _, spec = vision.structured_call(
        query(), png, backend="deepseek:deepseek-flash",
        env={"MU_PILOT_VLM_CLOUD": "1"})
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert spec == "deepseek:deepseek-flash"
    assert built == [("opencode-go", 0, "https://opencode.ai/inference/go/openai/v1")]
    assert client.calls and client.calls[0]["model"] == "deepseek-v4.1-flash"


def test_structured_route_explicit_local_openai_builds_client(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    from newsroom.tool_loop import openai_loop
    built = []
    client = FakeChat()

    def fake_build(provider, max_retries=None, *, base_url=None, api_key=None):
        built.append((provider, max_retries, base_url))
        return client

    monkeypatch.setattr(openai_loop, "build_default_client", fake_build)
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    vision.structured_call(query(), png, backend="openai:local-vlm",
                           env={"MU_PILOT_VLM_CLOUD": "1",
                                "OPENAI_BASE_URL": "http://127.0.0.1:8000/v1"})
    assert built == [("openai", 0, "http://127.0.0.1:8000/v1")]
    assert client.calls and client.calls[0]["model"] == "local-vlm"


def test_structured_route_binds_validated_local_openai_url_to_sdk(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    import openai
    from newsroom.tool_loop import openai_loop
    seen = []
    chat = FakeChat()

    def fake_openai(**kwargs):
        seen.append(kwargs)
        return chat

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setattr(openai_loop, "_env",
                        lambda key: "fake-key" if key == "OPENAI_API_KEY" else None)
    text, _, spec = vision.structured_call(
        query(), png, backend="openai:local-vlm",
        env={"MU_PILOT_VLM_CLOUD": "1",
             "OPENAI_BASE_URL": "http://127.0.0.1:8000/v1"})
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert spec == "openai:local-vlm"
    assert len(seen) == 1
    assert seen[0]["base_url"] == "http://127.0.0.1:8000/v1"
    assert seen[0]["api_key"] == "local"
    assert seen[0]["max_retries"] == 0
    assert chat.calls and chat.calls[0]["model"] == "local-vlm"


@pytest.mark.parametrize("caller_env,process_url,expected", [
    ({"MU_PILOT_VLM_CLOUD": "1", "OPENAI_BASE_URL": "http://127.0.0.1:8000/v1"},
     "https://api.openai.com/v1", "disagrees"),
    ({"MU_PILOT_VLM_CLOUD": "1"},
     "http://127.0.0.1:8000/v1", "OPENAI_BASE_URL"),
    ({"MU_PILOT_VLM_CLOUD": "1", "OPENAI_BASE_URL": "https://api.openai.com/v1"},
     "http://127.0.0.1:8000/v1", "non-local"),
    ({"MU_PILOT_VLM_CLOUD": "1", "OPENAI_BASE_URL": "http://localhost:8000/v1"},
     "https://api.openai.com/v1", "disagrees"),
])
def test_structured_route_refuses_process_env_url_tampering(tmp_path, monkeypatch,
                                                           caller_env, process_url, expected):
    png = make_png(tmp_path / "frame.png")
    from newsroom.tool_loop import openai_loop
    built = []
    monkeypatch.setattr(openai_loop, "build_default_client",
                        lambda *a, **k: built.append((a, k)))
    monkeypatch.setattr(openai_loop, "_env",
                        lambda key: process_url if key == "OPENAI_BASE_URL" else None)
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(query(), png, backend="openai:local-vlm", env=caller_env)
    assert expected in str(excinfo.value)
    assert built == []


def test_structured_route_go_binds_validated_endpoint_and_alias(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    import openai
    from newsroom.tool_loop import openai_loop
    seen = []
    chat = FakeChat()

    def fake_openai(**kwargs):
        seen.append(kwargs)
        return chat

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setattr(openai_loop, "_env",
                        lambda key: "go-key" if key == "OPENCODE_GO_API_KEY" else None)
    text, _, spec = vision.structured_call(
        query(), png, backend="deepseek:deepseek-flash",
        env={"MU_PILOT_VLM_CLOUD": "1"})
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert spec == "deepseek:deepseek-flash"
    assert len(seen) == 1
    assert seen[0]["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert seen[0]["api_key"] == "go-key"
    assert seen[0]["default_headers"]["x-opencode-session"].startswith("mu-pipeline-")
    assert seen[0]["max_retries"] == 0
    assert chat.calls and chat.calls[0]["model"] == "deepseek-v4.1-flash"


def test_structured_route_go_override_validated_bound_and_tamper_refused(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    from newsroom.tool_loop import openai_loop
    built = []
    chat = FakeChat()

    def fake_build(provider, max_retries=None, *, base_url=None, api_key=None):
        built.append((provider, max_retries, base_url, api_key))
        return chat

    monkeypatch.setattr(openai_loop, "build_default_client", fake_build)
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    text, _, _ = vision.structured_call(
        query(), png, backend="deepseek:deepseek-flash",
        env={"MU_PILOT_VLM_CLOUD": "1",
             "OPENCODE_GO_BASE_URL": "https://opencode.ai/inference/openai/v1"})
    assert json.loads(text)["screen"] == "HUB_WEEKLY"
    assert built == [("opencode-go", 0,
                      "https://opencode.ai/inference/openai/v1", None)]
    # A local/private Go proxy override is bound explicitly too.
    vision.structured_call(
        query(), png, backend="deepseek:deepseek-flash",
        env={"MU_PILOT_VLM_CLOUD": "1",
             "OPENCODE_GO_BASE_URL": "http://127.0.0.1:8000/v1"})
    assert built[-1] == ("opencode-go", 0, "http://127.0.0.1:8000/v1", None)
    # A disagreeing ambient Go override is refused before any client construction.
    built.clear()
    monkeypatch.setattr(openai_loop, "_env",
                        lambda key: "https://opencode.ai/inference/go/openai/v1"
                        if key == "OPENCODE_GO_BASE_URL" else None)
    with pytest.raises(vision.VisionUnavailable) as excinfo:
        vision.structured_call(
            query(), png, backend="deepseek:deepseek-flash",
            env={"MU_PILOT_VLM_CLOUD": "1",
                 "OPENCODE_GO_BASE_URL": "https://opencode.ai/inference/openai/v1"})
    assert "disagrees" in str(excinfo.value)
    assert built == []
    # Non-approved / cleartext-remote / credentialed Go overrides are refused too.
    monkeypatch.setattr(openai_loop, "_env", lambda key: None)
    for bad in ("https://api.openai.com/v1",
                "http://opencode.ai/inference/go/openai/v1",
                "https://user:pass@opencode.ai/inference/go/openai/v1"):
        with pytest.raises(vision.VisionUnavailable):
            vision.structured_call(
                query(), png, backend="deepseek:deepseek-flash",
                env={"MU_PILOT_VLM_CLOUD": "1",
                     "OPENCODE_GO_BASE_URL": bad})
    assert built == []


def test_vlm_adapter_structured_path_binds_validated_sdk_endpoint(tmp_path, monkeypatch):
    png = make_png(tmp_path / "frame.png")
    import openai
    from newsroom.tool_loop import openai_loop
    writer = trace.TraceWriter(tmp_path / "run")
    seen = []
    chat = FakeChat()

    def fake_openai(**kwargs):
        seen.append(kwargs)
        return chat

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    monkeypatch.setattr(openai_loop, "_env",
                        lambda key: "go-key" if key == "OPENCODE_GO_API_KEY" else None)
    adapter = VLMAdapter(writer, backend="deepseek:deepseek-flash",
                         env={"MU_PILOT_VLM_CLOUD": "1"})
    result = adapter.describe(query(), png)
    assert result.error is None
    assert result.proposal and result.proposal.screen == "HUB_WEEKLY"
    assert len(seen) == 1
    assert seen[0]["base_url"] == "https://opencode.ai/inference/go/openai/v1"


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
    adapter = VLMAdapter(writer, backend="deepseek:deepseek-flash", budget_usd=0.01,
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


def test_vlm_adapter_cloud_preflight_and_unpriced_refused_with_skip_trace(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")
    for spec, reason_part in (("openai:test", "unpriced_paid_route"),
                              ("deepseek:test", "budget_preflight_exceeded")):
        calls = []
        adapter = VLMAdapter(writer, backend=spec, budget_usd=0.001,
                             env={"MU_PILOT_VLM_CLOUD": "1"},
                             call_fn=lambda *a: calls.append(a) or (
                                 json.dumps(GOOD), 0.2, spec, {"input_tokens": 20000,
                                                               "output_tokens": 100}))
        result = adapter.describe(query(), png)
        assert result.proposal is None
        assert reason_part in result.error
        assert calls == []
        assert adapter.calls == 0 and adapter.spent_usd == 0.0
        events = [json.loads(line) for line in writer.path.read_text().splitlines()]
        row = [e for e in events if e["kind"] == "model_call"][-1]["data"]
        assert reason_part in row["error"]
        assert row["proposal"] is None


def test_vlm_adapter_missing_usage_charged_conservatively(tmp_path):
    png = make_png(tmp_path / "frame.png")
    adapter = VLMAdapter(backend="deepseek:deepseek-flash", budget_usd=0.25,
                         env={"MU_PILOT_VLM_CLOUD": "1"},
                         call_fn=lambda *a: (json.dumps(GOOD), 0.1,
                                             "deepseek:deepseek-flash", {}))
    result = adapter.describe(query(), png)
    assert result.error is None
    assert adapter.spent_usd > 0.001
    assert result.cost_usd == pytest.approx(adapter.spent_usd)


def test_shared_run_ledger_caps_calls_across_adapters(tmp_path):
    png = make_png(tmp_path / "frame.png")
    ledger = vlm_schema.RunLedger()
    calls = []
    a = VLMAdapter(backend="ollama:one", max_calls=1, ledger=ledger,
                   call_fn=lambda *args: calls.append("a") or (
                       json.dumps(GOOD), 0.1, "ollama:one", {"input_tokens": 1,
                                                             "output_tokens": 1}))
    b = VLMAdapter(backend="ollama:two", max_calls=1, ledger=ledger,
                   call_fn=lambda *args: calls.append("b") or (
                       json.dumps(GOOD), 0.1, "ollama:two", {"input_tokens": 1,
                                                             "output_tokens": 1}))
    assert a.describe(query(), png).error is None
    blocked = b.describe(query(), png)
    assert "max_calls_reached" in blocked.error
    assert calls == ["a"]
    assert a.calls == b.calls == 1
    assert a.snapshot()["max_calls"] == b.snapshot()["max_calls"] == 1


def test_model_call_trace_contains_bounded_redacted_proposal_evidence(tmp_path):
    png = make_png(tmp_path / "frame.png")
    writer = trace.TraceWriter(tmp_path / "run")
    good = dict(GOOD, recovery="settle_region", reason="x" * 5000,
                evidence=["Bearer secret-token-123", 'api_key: "sk-abcdef123456"'])
    adapter = VLMAdapter(writer, backend="ollama:x",
                         call_fn=lambda *a: (json.dumps(good), 0.1, "ollama:x",
                                             {"input_tokens": 10, "output_tokens": 5}))
    result = adapter.describe(query(), png)
    assert result.error is None
    events = [json.loads(line) for line in writer.path.read_text().splitlines()]
    row = [e for e in events if e["kind"] == "model_call"][-1]["data"]
    assert row["proposal"] and row["proposal"]["screen"] == "HUB_WEEKLY"
    assert row["proposal"]["recovery"] == "settle_region"
    serialized = json.dumps(row["proposal"])
    assert len(serialized) <= vlm_schema.PROPOSAL_TRACE_MAX_CHARS + 200
    assert "truncated" in serialized
    assert "secret-token-123" not in serialized
    assert "sk-abcdef123456" not in serialized
    assert "data:image" not in serialized

    # A malformed/rejected reply still gets one bounded, scrubbed proposal evidence row.
    adapter2 = VLMAdapter(writer, backend="ollama:x",
                          call_fn=lambda *a: ("not json " + "y" * 5000, 0.1, "ollama:x",
                                              {"input_tokens": 10, "output_tokens": 5}))
    assert adapter2.describe(query(), png).error is None
    events = [json.loads(line) for line in writer.path.read_text().splitlines()]
    row2 = [e for e in events if e["kind"] == "model_call"][-1]["data"]
    assert row2["proposal"] and row2["proposal"].get("reason")
    assert len(json.dumps(row2["proposal"])) <= vlm_schema.PROPOSAL_TRACE_MAX_CHARS + 200
    assert row2["proposal"]["reply"].count("y") < 1000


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
