"""Offline tests for local closed-call decision modeling (newsroom/local_decision.py, Spike 7 L3)."""
import inspect
import json
import os

import pytest
import requests
from requests.adapters import HTTPAdapter

from newsroom import local_decision as LD
from newsroom import press_agents


class FakeResp:
    def __init__(self, status_code=200, payload=None, text=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text is not None else json.dumps(payload or {})

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class CaptureBackend(LD.MockDecisionBackend):
    """MockDecisionBackend that records the exact prompt inputs the wrappers pass."""

    def __init__(self, answer=None):
        super().__init__(answer)
        self.calls = []

    def decide(self, state, instructions, options, policy=None):
        self.calls.append({
            "state": state,
            "instructions": instructions,
            "options": [o.key for o in LD.normalize_options(options)],
            "policy": policy,
        })
        return super().decide(state, instructions, options, policy)


# ------------------------------------------------------------------------------------ backends ---

def test_systemone_request_shape_and_parsed_choice():
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append({"url": url, "json": json, "timeout": timeout})
        return FakeResp(200, {
            "model": "nimble",
            "answers": {"decision": {
                "type": "choice", "choice": "b",
                "probabilities": {"a": 0.1, "b": 0.8, "__abstain__": 0.1},
                "confidence": 0.5,
            }},
            "usage": {"input_tokens": 12, "output_tokens": 1},
        })

    backend = LD.SystemOneBackend("nimble", base_url="http://localhost:11434/v1/", post=fake_post)
    result = backend.decide("the state", "Pick the best option.", [
        LD.DecisionOption("a", "Alpha", "first option"),
        {"key": "b", "label": "Beta"},
    ])
    assert calls[0]["url"] == "http://localhost:11434/v1/systemone"
    payload = calls[0]["json"]
    assert payload["model"] == "nimble"
    assert payload["state"] == "the state"
    question = payload["questions"]["decision"]
    assert question["type"] == "choice"
    assert question["instructions"] == "Pick the best option."
    assert set(question["criteria"]) == {"a", "b", "__abstain__"}
    assert question["criteria"]["a"] == "first option"
    assert question["criteria"]["b"] == "Beta"
    assert "decline to decide" in question["criteria"]["__abstain__"]
    assert result.choice == "b"
    assert result.abstained is False
    assert result.source == LD.DECISION_SOURCE_MODEL
    assert result.candidate == "b"
    assert result.confidence == pytest.approx(0.5)
    assert result.probabilities["b"] == pytest.approx(0.8)
    assert result.margin == pytest.approx(0.7)
    assert result.usage == {"input_tokens": 12, "output_tokens": 1}
    assert result.latency_ms >= 0.0


def test_systemone_abstain_option_is_a_decision_sink():
    def fake_post(url, json=None, timeout=None):
        return FakeResp(200, {
            "answers": {"decision": {
                "type": "choice", "choice": "__abstain__",
                "probabilities": {"a": 0.1, "b": 0.1, "__abstain__": 0.8},
                "confidence": 0.6,
            }},
        })

    backend = LD.SystemOneBackend("nimble", post=fake_post, base_url="http://localhost:11434")
    result = backend.decide("ambiguous", "Pick.", ["a", "b"])
    assert result.choice is None
    assert result.abstained is True
    assert result.source == LD.DECISION_SOURCE_ABSTAIN
    assert result.candidate == "__abstain__"
    assert "abstain" in (result.error or "").lower()


def test_systemone_confidence_and_margin_thresholds_abstain():
    payload = {
        "answers": {"decision": {
            "type": "choice", "choice": "b",
            "probabilities": {"a": 0.45, "b": 0.55},
            "confidence": 0.05,
        }},
    }

    def fake_post(url, json=None, timeout=None):
        return FakeResp(200, payload)

    backend = LD.SystemOneBackend("nimble", post=fake_post, base_url="http://localhost:11434")
    by_conf = backend.decide("state", "Pick.", ["a", "b"],
                             LD.DecisionPolicy(min_confidence=0.5))
    assert by_conf.abstained is True
    assert by_conf.source == LD.DECISION_SOURCE_ABSTAIN
    assert by_conf.candidate == "b"
    assert "min_confidence" in (by_conf.error or "")
    by_margin = backend.decide("state", "Pick.", ["a", "b"], LD.DecisionPolicy(min_margin=0.5))
    assert by_margin.abstained is True
    assert "min_margin" in (by_margin.error or "")
    kept = backend.decide("state", "Pick.", ["a", "b"],
                          LD.DecisionPolicy(min_confidence=0.01, min_margin=0.05))
    assert kept.choice == "b" and kept.abstained is False


def test_systemone_derives_confidence_from_probabilities_when_absent():
    def fake_post(url, json=None, timeout=None):
        return FakeResp(200, {"answers": {"decision": {
            "type": "choice", "choice": "a",
            "probabilities": {"a": 0.6, "b": 0.3, "__abstain__": 0.1},
        }}})

    backend = LD.SystemOneBackend("nimble", post=fake_post, base_url="http://localhost:11434")
    result = backend.decide("state", "Pick.", ["a", "b"])
    assert result.choice == "a"
    assert result.confidence is not None and 0.0 < result.confidence < 1.0
    assert result.margin == pytest.approx(0.3)


def test_systemone_invalid_and_unavailable_fail_open():
    def invalid_post(url, json=None, timeout=None):
        return FakeResp(200, {"answers": {"decision": {
            "type": "choice", "choice": "not-an-option", "probabilities": {}, "confidence": 0.9}}})

    backend = LD.SystemOneBackend("nimble", post=invalid_post, base_url="http://localhost:11434")
    result = backend.decide("state", "Pick.", ["a", "b"])
    assert result.choice is None and result.abstained is True
    assert result.source == LD.DECISION_SOURCE_INVALID

    error_post = lambda url, json=None, timeout=None: FakeResp(500, {"error": "boom"})  # noqa: E731
    unavailable = LD.SystemOneBackend("nimble", post=error_post,
                                      base_url="http://localhost:11434").decide("s", "P", ["a"])
    assert unavailable.choice is None and unavailable.source == LD.DECISION_SOURCE_UNAVAILABLE
    assert "boom" in (unavailable.error or "")

    def raise_post(url, json=None, timeout=None):
        raise TimeoutError("slow local model")

    timed = LD.SystemOneBackend("nimble", post=raise_post,
                                base_url="http://localhost:11434").decide("s", "P", ["a"])
    assert timed.choice is None and timed.abstained is True
    assert timed.source == LD.DECISION_SOURCE_UNAVAILABLE
    assert "TimeoutError" in (timed.error or "")

    bad_json = LD.SystemOneBackend("nimble", post=lambda *a, **k: FakeResp(200, ValueError("no json")),
                                   base_url="http://localhost:11434").decide("s", "P", ["a"])
    assert bad_json.source == LD.DECISION_SOURCE_UNAVAILABLE
    missing = LD.SystemOneBackend("nimble", post=lambda *a, **k: FakeResp(200, {"answers": {}}),
                                  base_url="http://localhost:11434").decide("s", "P", ["a"])
    assert missing.source == LD.DECISION_SOURCE_INVALID
    assert missing.choice is None and missing.abstained is True


def test_ollama_chat_backend_parses_json_choice_and_fails_open():
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append({"url": url, "json": json})
        return FakeResp(200, {
            "message": {"content": '{"choice": "b"}'},
            "prompt_eval_count": 33, "eval_count": 2,
        })

    backend = LD.OllamaChatBackend("gemma4:e4b", base_url="http://localhost:11434/v1",
                                   post=fake_post)
    result = backend.decide({"claim": "x"}, "Pick one.", ["a", "b"])
    assert calls[0]["url"] == "http://localhost:11434/api/chat"
    payload = calls[0]["json"]
    assert payload["model"] == "gemma4:e4b"
    assert payload["stream"] is False
    assert payload["format"]["properties"]["choice"]["enum"] == ["a", "b", "__abstain__"]
    assert payload["think"] is False
    assert result.choice == "b" and result.abstained is False
    assert result.usage == {"input_tokens": 33, "output_tokens": 2}

    abstain = LD.OllamaChatBackend(
        "gemma4:e4b", base_url="http://localhost:11434",
        post=lambda *a, **k: FakeResp(200, {"message": {"content": '{"choice": "__abstain__"}'}}),
    ).decide("s", "P", ["a"])
    assert abstain.abstained is True and abstain.source == LD.DECISION_SOURCE_ABSTAIN

    bad = LD.OllamaChatBackend(
        "gemma4:e4b", base_url="http://localhost:11434",
        post=lambda *a, **k: FakeResp(200, {"message": {"content": "not json"}}),
    ).decide("s", "P", ["a"])
    assert bad.source == LD.DECISION_SOURCE_INVALID and bad.abstained is True

    unavail = LD.OllamaChatBackend(
        "gemma4:e4b", base_url="http://localhost:11434",
        post=lambda *a, **k: FakeResp(404, {"error": "model not found"}),
    ).decide("s", "P", ["a"])
    assert unavail.source == LD.DECISION_SOURCE_UNAVAILABLE
    assert "model not found" in (unavail.error or "")

    threshold = LD.OllamaChatBackend(
        "gemma4:e4b", base_url="http://localhost:11434",
        post=lambda *a, **k: FakeResp(200, {"message": {"content": '{"choice": "a"}'}}),
    ).decide("s", "P", ["a"], LD.DecisionPolicy(min_confidence=0.2))
    assert threshold.abstained is True and threshold.source == LD.DECISION_SOURCE_ABSTAIN


def test_timeout_and_option_validation():
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv(LD.TIMEOUT_ENV, raising=False)
        assert LD.decision_timeout() == LD.DEFAULT_TIMEOUT_S
        mp.setenv(LD.TIMEOUT_ENV, "2.5")
        assert LD.decision_timeout() == 2.5
        assert LD.decision_timeout(0.5) == 0.5
        mp.setenv(LD.TIMEOUT_ENV, "bad")
        assert LD.decision_timeout() == LD.DEFAULT_TIMEOUT_S
    with pytest.raises(ValueError):
        LD.normalize_options([])
    with pytest.raises(ValueError):
        LD.normalize_options(["a", "a"])
    with pytest.raises(ValueError):
        LD.normalize_options([{"key": ""}])
    backend = LD.SystemOneBackend("nimble", base_url="http://localhost:11434",
                                  post=lambda *a, **k: FakeResp(200, {}))
    with pytest.raises(ValueError):
        backend.decide("s", "P", ["a", "__abstain__"])


# ----------------------------------------------------------------------------------------- sink ---

def test_decision_sink_records_rows_jsonl_and_summary(tmp_path):
    path = tmp_path / "sink" / "decisions.jsonl"
    sink = LD.DecisionSink(str(path))
    ok = LD.DecisionResult(choice="a", abstained=False, source=LD.DECISION_SOURCE_MODEL,
                           confidence=0.8, latency_ms=12.0, model="nimble", backend="ollama.systemone")
    abstain = LD.DecisionResult(choice=None, abstained=True, source=LD.DECISION_SOURCE_ABSTAIN,
                                latency_ms=8.0, model="nimble", backend="ollama.systemone")
    sink.record(ok, kind="coach_pick", case_id="c1", metadata={"hand": "a"})
    sink.record(abstain, kind="coach_pick", case_id="c2")
    assert len(sink.rows) == 2
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == 2
    assert lines[0]["case_id"] == "c1" and lines[0]["kind"] == "coach_pick"
    assert lines[0]["choice"] == "a" and lines[0]["abstained"] is False
    assert lines[1]["abstained"] is True
    summary = sink.summary()
    assert summary["n"] == 2
    assert summary["abstain_rate"] == 0.5
    assert summary["sources"] == {LD.DECISION_SOURCE_MODEL: 1, LD.DECISION_SOURCE_ABSTAIN: 1}
    assert summary["latency_ms"]["mean"] == 10.0


# ------------------------------------------------------------------------------------ adapters ---

SUBJECT = {"id": 9, "name": "Marcus Whitfield", "team_id": 1, "team_name": "Bills"}
HANDS = [
    {"agent_id": "Bills_Beat_1", "display_name": "Dave", "role": "BEAT", "team_name": "Bills"},
    {"agent_id": "ESPN", "display_name": "Nina", "role": "NATIONAL", "follow_up": True},
]


def pick_state(**over):
    state = {
        "conference_id": 77, "season": 2036, "week": 8, "subject": dict(SUBJECT),
        "sheet": {"game": {"week": 8}}, "game_label": "Week 8 against the Falcons",
        "transcript": [], "hands": HANDS, "picks": {}, "hand_counts": {},
        "last_answer": None, "last_asker": None, "questions_asked": 0,
        "follow_ups_in_a_row": 0, "passes_in_a_row": {}, "done": [],
        "skip_history": {},
    }
    state.update(over)
    return state


def test_coach_pick_decision_uses_valid_choice_and_abstains_to_fallback():
    state = pick_state()
    sink = LD.DecisionSink()
    backend = CaptureBackend("ESPN")
    picked = LD.coach_pick_decision(SUBJECT, HANDS, state, backend, sink=sink)
    assert picked["agent_id"] == "ESPN"
    assert picked["source"] == "DECISION_MODEL"
    assert picked["abstained"] is False and picked["fallback_used"] is False
    assert "Dave" in backend.calls[0]["state"] and "Bills_Beat_1" in backend.calls[0]["state"]
    assert "Bills_Beat_1" in backend.calls[0]["options"] and "ESPN" in backend.calls[0]["options"]
    assert sink.rows[0]["kind"] == "coach_pick"

    abstain = CaptureBackend("__abstain__")
    fallback_expected = press_agents.fallback_pick(HANDS, state)["agent_id"]
    dropped = LD.coach_pick_decision(SUBJECT, HANDS, state, abstain)
    assert dropped["agent_id"] == fallback_expected
    assert dropped["source"] == "FALLBACK"
    assert dropped["abstained"] is True and dropped["fallback_used"] is True
    assert dropped["fallback_choice"] == fallback_expected
    assert dropped["decision"]["choice"] is None

    invalid = CaptureBackend("not-a-hand")
    rejected = LD.coach_pick_decision(SUBJECT, HANDS, state, invalid)
    assert rejected["agent_id"] == fallback_expected
    assert rejected["source"] == "FALLBACK"
    assert rejected["decision"]["source"] == LD.DECISION_SOURCE_INVALID


def test_coach_pick_decision_empty_hands_makes_no_model_call():
    backend = CaptureBackend("ESPN")
    result = LD.coach_pick_decision(SUBJECT, [], pick_state(), backend)
    assert backend.calls == []
    assert result["agent_id"] is None
    assert result["source"] == "FALLBACK"
    assert result["model_attempted"] is False
    assert result["abstained"] is True


def test_reporter_action_decision_respects_allowed_actions_and_fallback():
    attendee = HANDS[0]
    state = pick_state()
    backend = CaptureBackend("ASK")
    res = LD.reporter_action_decision(attendee, state, backend)
    assert res["action"] == "ASK" and res["source"] == "DECISION_MODEL"
    assert "FOLLOW_UP" not in backend.calls[0]["options"]
    assert "ASK" in backend.calls[0]["options"] and "PASS" in backend.calls[0]["options"]

    follow_state = pick_state(
        last_answer={"speaker": "SUBJECT", "kind": "ANSWER", "id": 1, "text": "We will watch the tape."},
        last_asker="Bills_Beat_1",
    )
    follow_backend = CaptureBackend("FOLLOW_UP")
    res2 = LD.reporter_action_decision(attendee, follow_state, follow_backend)
    assert res2["action"] == "FOLLOW_UP"
    assert "FOLLOW_UP" in follow_backend.calls[0]["options"]

    abstain = CaptureBackend("__abstain__")
    called = []

    def text_fallback():
        called.append(True)
        return {"action": "ASK", "text": "A text-model question?", "source": "AGENT"}

    res3 = LD.reporter_action_decision(attendee, state, abstain, text_fallback=text_fallback)
    assert called == [True]
    assert res3["action"] == "ASK"
    assert res3["source"] == "AGENT"
    assert res3["abstained"] is True and res3["fallback_used"] is True
    assert res3["decision_action"] is None

    no_fallback = LD.reporter_action_decision(attendee, state, CaptureBackend("__abstain__"))
    assert no_fallback["action"] is None
    assert no_fallback["source"] == "ABSTAIN"
    assert no_fallback["fallback_required"] is True

    capped = CaptureBackend("ASK")
    cap_res = LD.reporter_action_decision(attendee, pick_state(questions_asked=press_agents.MAX_QUESTIONS), capped)
    assert cap_res["action"] == "PASS" and cap_res["source"] == "ENGINE"
    assert capped.calls == []
    done_backend = CaptureBackend("ASK")
    done_res = LD.reporter_action_decision(attendee, pick_state(passes_in_a_row={"Bills_Beat_1": 2}),
                                           done_backend)
    assert done_res["action"] == "PASS" and done_res["source"] == "ENGINE"
    assert done_backend.calls == []


def test_agent_loop_choice_decision_falls_back_to_policy_key():
    opts = [
        {"key": "APPROVE", "action": "approve", "label": "Approve", "detail": {"amount": 5}},
        {"key": "DENY", "action": "deny", "label": "Deny"},
    ]
    backend = CaptureBackend("DENY")
    res = LD.agent_loop_choice_decision("persona", {"facts": 1}, opts, [], backend, policy_key="APPROVE")
    assert res["key"] == "DENY" and res["source"] == "DECISION_MODEL"
    assert "persona" in backend.calls[0]["state"]
    assert "FACTS" in backend.calls[0]["state"]
    abstain = CaptureBackend("__abstain__")
    res2 = LD.agent_loop_choice_decision("persona", {"facts": 1}, opts, [], abstain, policy_key="APPROVE")
    assert res2["key"] == "APPROVE" and res2["source"] == "POLICY"
    assert res2["abstained"] is True and res2["fallback_used"] is True
    assert res2["loop_source"] == "POLICY"
    with pytest.raises(ValueError):
        LD.agent_loop_choice_decision("p", {}, opts, [], backend, policy_key="NOPE")


# ---------------------------------------------------------------------------------- evaluation ---

def test_evaluate_decision_cases_metrics_and_threshold_sweep():
    cases = [
        LD.build_case("coach_pick", {"pick": "a"}, "pick", ["a", "b"], "a", case_id="c1"),
        LD.build_case("coach_pick", {"pick": "b"}, "pick", ["a", "b"], "b", case_id="c2"),
        LD.build_case("reporter_action", {"pick": "__abstain__"}, "pick", ["a", "b"], "a", case_id="c3"),
        LD.build_case("reporter_action", {"pick": "b"}, "pick", ["a", "b"], None, case_id="c4"),
    ]

    def answer(state, opts, policy):
        return state["pick"]

    backend = LD.MockDecisionBackend(answer=answer, probabilities={"a": 0.7, "b": 0.2, "__abstain__": 0.1},
                                     confidence=0.5, latency_ms=4.0)
    report = LD.evaluate_decision_cases(cases, backend)
    assert report["mock"] is True and "plumbing smoke" in report["note"]
    assert report["n"] == 4 and report["labelled"] == 3
    assert report["correct"] == 2
    assert report["abstained"] == 1
    assert report["abstain_rate"] == 0.25
    assert report["coverage"] == 0.75
    assert report["accuracy_on_decided"] == 1.0
    assert report["accuracy_end_to_end"] == pytest.approx(2 / 3, abs=1e-4)
    assert report["by_kind"]["coach_pick"]["accuracy_end_to_end"] == 1.0
    assert report["latency_ms"]["mean"] == 4.0
    rows = report["cases"]
    assert rows[2]["correct"] is False and rows[2]["abstained"] is True
    assert rows[3]["target"] is None and rows[3]["correct"] is False
    sweep = LD.summarize_thresholds(rows, thresholds=(0.0, 0.6))
    assert sweep[0]["decided"] == 2 and sweep[0]["correct"] == 2
    assert sweep[1]["decided"] == 0 and sweep[1]["accuracy_on_decided"] is None


def test_no_paid_api_or_hosted_client_references():
    source = inspect.getsource(LD)
    forbidden = (
        "OPENCODE_GO_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
        "from openai import", "google.genai", "api.openai.com",
    )
    for token in forbidden:
        assert token not in source
    assert os.path.exists(os.path.join(os.path.dirname(__file__), "fixtures", "local_spikes",
                                       "decision_cases.jsonl"))


# ------------------------------------------------------------------------------------ M-5796 fixes ---

def _response(status=200, payload=None, headers=None):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(payload or {}).encode("utf-8")
    resp.headers.update(headers or {})
    return resp


def _patch_send(monkeypatch, sent, responder):
    def fake_send(self, request, **kwargs):
        sent.append({
            "url": request.url,
            "proxies": dict(kwargs.get("proxies") or {}),
            "auth": request.headers.get("Authorization"),
            "body": request.body,
        })
        response = responder(request)
        response.request = request
        response.url = request.url
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)


SYSTEMONE_OK = {"answers": {"decision": {"type": "choice", "choice": "a"}}}
CHAT_OK = {"message": {"content": '{"choice": "a"}'}}


@pytest.mark.parametrize("backend_cls,ok_payload", [
    (LD.SystemOneBackend, SYSTEMONE_OK),
    (LD.OllamaChatBackend, CHAT_OK),
])
def test_local_only_rejects_remote_odd_endpoints_userinfo_and_cloud_tags(
        monkeypatch, backend_cls, ok_payload):
    sent = []
    _patch_send(monkeypatch, sent, lambda request: _response(200, ok_payload))
    bad_urls = [
        "http://evil.example:80",
        "http://134744072:11434",
        "http://0x8080808:11434",
        "http://8.8.2056:11434",
        "http://user:key@localhost:11434",
        "ftp://localhost:11434",
        "http://localhost:11434/v1?x=1",
    ]
    for bad in bad_urls:
        with pytest.raises(ValueError):
            backend_cls("m", base_url=bad)
    for env_host in ("evil.example", "http://evil.example:11434", "http://134744072:11434"):
        monkeypatch.setenv("OLLAMA_HOST", env_host)
        with pytest.raises(ValueError):
            backend_cls("m")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    for cloud in ("gpt-oss:120b-cloud", "x:cloud", "thing-CLOUD"):
        with pytest.raises(ValueError):
            backend_cls(cloud, base_url="http://localhost:11434")
    assert sent == []


@pytest.mark.parametrize("backend_cls,ok_payload", [
    (LD.SystemOneBackend, SYSTEMONE_OK),
    (LD.OllamaChatBackend, CHAT_OK),
])
@pytest.mark.parametrize("base_url", [
    "http://localhost:11434",
    "http://127.0.0.1:11434",
    "http://[::1]:11434",
])
def test_local_only_loopback_hosts_still_work(monkeypatch, backend_cls, ok_payload, base_url):
    sent = []
    _patch_send(monkeypatch, sent, lambda request: _response(200, ok_payload))
    result = backend_cls("m", base_url=base_url).decide("state", "Pick.", ["a", "b"])
    assert result.choice == "a" and result.abstained is False
    assert len(sent) == 1
    assert sent[0]["proxies"] == {}
    assert "SECRET PRESS TEXT" in str(sent[0]["body"]) or sent[0]["url"].startswith(base_url)


@pytest.mark.parametrize("backend_cls,ok_payload", [
    (LD.SystemOneBackend, SYSTEMONE_OK),
    (LD.OllamaChatBackend, CHAT_OK),
])
def test_local_only_refuses_redirect_proxy_and_mu_no_llm(monkeypatch, backend_cls, ok_payload):
    sent = []
    redirect = _response(307, {}, {"Location": "http://redirect.example/v1/systemone"})
    _patch_send(monkeypatch, sent, lambda request: redirect)
    result = backend_cls("m", base_url="http://localhost:11434").decide(
        "SECRET PRESS TEXT", "Pick.", ["a", "b"])
    assert result.abstained is True and result.source == LD.DECISION_SOURCE_UNAVAILABLE
    assert len(sent) == 1

    sent.clear()
    _patch_send(monkeypatch, sent, lambda request: _response(200, ok_payload))
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    ok = backend_cls("m", base_url="http://localhost:11434").decide("s", "P", ["a", "b"])
    assert ok.choice == "a"
    assert len(sent) == 1 and sent[0]["proxies"] == {}
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)

    sent.clear()
    monkeypatch.setenv("MU_NO_LLM", "1")
    disabled = backend_cls("m", base_url="http://localhost:11434").decide("s", "P", ["a", "b"])
    assert disabled.abstained is True and disabled.source == LD.DECISION_SOURCE_UNAVAILABLE
    assert "MU_NO_LLM" in (disabled.error or "")
    assert sent == []
    monkeypatch.delenv("MU_NO_LLM", raising=False)


def test_agent_loop_accepts_real_options_hides_detail_and_maps_source():
    from engines.agent_loops import base as loop_base

    options = [
        loop_base.Option("ACCEPT", "ACCEPT", {"reservation": 123}, "Accept"),
        loop_base.Option("REJECT", "REJECT", {"reservation": 999}, "Turn down"),
    ]
    policy_key = loop_base.policy_choice(
        options, {}, {"ACCEPT": 1}, loop_base.rng_for(2036, 1, "CONTRACT", "p:1"))
    fallback = LD.agent_loop_choice_decision(
        "persona", {}, options, [], LD.MockDecisionBackend("__abstain__"), policy_key=policy_key)
    assert fallback["key"] == policy_key and fallback["source"] == "POLICY"
    assert fallback["loop_source"] == "POLICY"
    assert fallback["loop_source"] in loop_base.SOURCES

    payloads = []

    def fake_post(url, json=None, timeout=None):
        payloads.append(json)
        return FakeResp(200, {"answers": {"decision": {
            "type": "choice", "choice": "ACCEPT"}}})

    backend = LD.SystemOneBackend("nimble", base_url="http://localhost:11434", post=fake_post)
    decided = LD.agent_loop_choice_decision(
        "persona", {"facts": 1}, options, [], backend, policy_key="REJECT")
    assert decided["key"] == "ACCEPT" and decided["source"] == "DECISION_MODEL"
    assert decided["loop_source"] == "MODEL"
    assert decided["loop_source"] in loop_base.SOURCES
    payload_text = json.dumps(payloads[0])
    assert "123" not in payload_text and "999" not in payload_text
    assert "reservation" not in payload_text
    criteria = payloads[0]["questions"]["decision"]["criteria"]
    assert criteria["ACCEPT"] == "Accept" and criteria["REJECT"] == "Turn down"


def test_probability_validation_margin_threshold_and_overflow():
    def decide(answer, policy=None, options=("a", "b")):
        backend = LD.SystemOneBackend(
            "nimble", base_url="http://localhost:11434",
            post=lambda *a, **k: FakeResp(200, {"answers": {"decision": answer}}))
        return backend.decide("s", "P", list(options), policy)

    normalized = decide({"type": "choice", "choice": "a",
                         "probabilities": {"a": 1.4, "b": 0.6}})
    assert normalized.probabilities == pytest.approx({"a": 0.7, "b": 0.3})
    assert normalized.margin == pytest.approx(0.4)
    assert decide({"type": "choice", "choice": "a",
                   "probabilities": {"a": 1.4, "b": 0.6}},
                  LD.DecisionPolicy(min_margin=0.5)).abstained is True

    negative = decide({"type": "choice", "choice": "a",
                       "probabilities": {"a": 0.2, "b": -0.9}}, LD.DecisionPolicy(min_margin=0.5))
    assert negative.abstained is True and negative.source == LD.DECISION_SOURCE_INVALID
    assert "probabilities" in (negative.error or "")

    not_argmax = decide({"type": "choice", "choice": "a",
                         "probabilities": {"a": 0.05, "b": 0.95}, "confidence": 0.7},
                        LD.DecisionPolicy(min_confidence=0.5, min_margin=0.5))
    assert not_argmax.abstained is True
    assert not_argmax.margin == pytest.approx(-0.9)
    assert "min_margin" in (not_argmax.error or "")

    unknown = decide({"type": "choice", "choice": "a", "probabilities": {"zzz": 0.99, "y": 0.01}},
                     LD.DecisionPolicy(min_confidence=0.5, min_margin=0.5))
    assert unknown.abstained is True and unknown.probabilities == {}

    def raw_decide(text):
        class RawResp(FakeResp):
            def json(self):
                return json.loads(self.text)

        backend = LD.SystemOneBackend(
            "nimble", base_url="http://localhost:11434",
            post=lambda *a, **k: RawResp(200, text=text))
        return backend.decide("s", "P", ["a", "b"])

    nan_probs = raw_decide('{"answers":{"decision":{"choice":"a",'
                           '"probabilities":{"a":NaN,"b":NaN}}}}')
    assert nan_probs.source == LD.DECISION_SOURCE_INVALID and nan_probs.abstained is True
    huge = raw_decide('{"answers":{"decision":{"choice":"a",'
                      '"probabilities":{"a":1' + "0" * 400 + '}}}}')
    assert huge.source == LD.DECISION_SOURCE_INVALID and huge.abstained is True
    with pytest.raises(ValueError):
        LD.DecisionPolicy(min_confidence=float("nan"))
    with pytest.raises(ValueError):
        LD.DecisionPolicy(min_margin=float("inf"))
    with pytest.raises(ValueError):
        LD.DecisionPolicy(min_confidence=-0.1)


def test_threshold_sweep_counts_missing_confidence_at_zero_and_flags_no_confidence():
    cases = [LD.build_case("k", "s", "q", ["a", "b"], "a", case_id=str(i)) for i in range(4)]
    chat = LD.OllamaChatBackend(
        "m", base_url="http://localhost:11434",
        post=lambda *a, **k: FakeResp(200, {"message": {"content": '{"choice": "a"}'}}))
    report = LD.evaluate_decision_cases(cases, chat)
    assert report["coverage"] == 1.0 and report["accuracy_end_to_end"] == 1.0
    sweep = LD.summarize_thresholds(report["cases"])
    assert sweep[0]["min_confidence"] == 0.0
    assert sweep[0]["decided"] == 4 and sweep[0]["correct"] == 4
    assert sweep[0]["coverage"] == 1.0 and sweep[0]["accuracy_end_to_end"] == 1.0
    assert sweep[0]["confidence_available"] is False
    assert "no confidence available" in sweep[0]["note"]
    assert sweep[1]["min_confidence"] == 0.1 and sweep[1]["decided"] == 0


def test_fixture_uses_adapter_builders_and_follow_up_rule_fails_coded_bars():
    path = os.path.join(os.path.dirname(__file__), "fixtures", "local_spikes",
                        "decision_cases.jsonl")
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    coach = [r for r in rows if r["kind"] == "coach_pick"]
    reporter = [r for r in rows if r["kind"] == "reporter_action"]
    assert len(coach) == 15 and len(reporter) == 21
    for case in coach:
        assert "THE RAISED HANDS" in case["state"] and "GUIDANCE:" in case["state"]
        assert case["options"]
        assert all(o["label"] and o["description"] for o in case["options"])
        assert case["target"] in [o["key"] for o in case["options"]]
    for case in reporter:
        assert "RECENT TRANSCRIPT" in case["state"]
        offered = [o["key"] for o in case["options"]]
        assert case["target"] in offered
        assert ("FOLLOW_UP" in offered) == bool(case["meta"]["follow_up_allowed"])
        assert all(o["label"] and o["description"] for o in case["options"])

    def follow_up_rule(state, opts, policy):
        keys = [o.key for o in opts]
        if "FOLLOW_UP allowed now: yes" in str(state) and "FOLLOW_UP" in keys:
            return "FOLLOW_UP"
        return "ASK" if "ASK" in keys else keys[0]

    report = LD.evaluate_decision_cases(rows, LD.MockDecisionBackend(answer=follow_up_rule))
    ra = report["by_kind"]["reporter_action"]
    assert report["baselines"]["by_kind"]["reporter_action"]["simple_rule"]["accuracy_end_to_end"] \
        == pytest.approx(ra["accuracy_end_to_end"])
    assert report["bars"]["by_kind"]["reporter_action"]["passed"] is False
    assert "beats_simple_rule" in report["bars"]["by_kind"]["reporter_action"]["failed"]
    assert "constant" in report["baselines"]["by_kind"]["coach_pick"]
    assert "first_option" in report["baselines"]["by_kind"]["coach_pick"]


def test_coach_pick_adapter_dedupes_hands_and_reads_skip_history_from_cur():
    hand = {"agent_id": "B1", "display_name": "Dave", "role": "BEAT"}
    duplicate = LD.coach_pick_decision(
        {"name": "X"}, [hand, dict(hand)], {}, LD.MockDecisionBackend("__abstain__"))
    assert duplicate["agent_id"] == press_agents.fallback_pick([hand, dict(hand)], {})["agent_id"]

    class HistoryCursor:
        def execute(self, sql, params=None):
            if "to_regclass" in sql:
                self._row = (True,)
            else:
                self._row = (5, 3, 4)

        def fetchone(self):
            return self._row

    state = pick_state()
    state["skip_history"] = {}
    state["cur"] = HistoryCursor()
    backend = CaptureBackend("ESPN")
    LD.coach_pick_decision(SUBJECT, HANDS, state, backend)
    assert "hands up 5, picked 3" in backend.calls[0]["state"]
