"""Local decision-model adapter for closed Project Mu calls (writing-frontier Spike 7 / L3, M-5739).

Decision models answer typed closed questions (choice / yes-no / score) about a supplied
``state`` instead of writing prose.  This module is an offline prototype for the handful of closed
calls Mu already makes inside text paths:

* ``coach_pick_decision``      — press conference: which raised hand does the coach call on?
* ``reporter_action_decision`` — press conference: ASK / FOLLOW_UP / REACT / PASS (the action only;
  the text model still writes the question's voice, and requirement prompts stay unchanged)
* ``agent_loop_choice_decision`` — agent loops: which option key does the GM/coach/player take?

Two local, keyless Ollama backends are wrapped:

* :class:`SystemOneBackend` — ``POST {OLLAMA_HOST}/v1/systemone`` (Ollama >= 0.35), the typed
  decision endpoint (OpenAPI: model / state / questions{name: {type: "choice", instructions,
  criteria}}; response answers{name: {choice, probabilities, confidence}}).
* :class:`OllamaChatBackend` — a compatible local Ollama chat model via ``POST /api/chat`` with a
  JSON-schema constrained ``{"choice": ...}`` answer, for machines without a System One model.

**Abstain / decision sink.**  Decision models are confidently wrong on insufficient evidence, so
every question adds an explicit ``__abstain__`` option to ``criteria`` (the "decision sink" of
arXiv:2612.16699) described as "the state does not justify any other option".  A reply that picks
the sink, names anything else, is unreadable, or falls below optional confidence / top-two margin
thresholds returns ``abstained=True, choice=None`` and the caller keeps its existing policy or
text fallback.  Policy and validators remain the authority: the decision model only ever returns
one of the option keys the caller supplied, and an unknown choice is rejected.

No paid API, no API key, no model download and no production default change lives here: the
module never reads a Go key or builds a hosted client, and its tests inject fake HTTP posts or fake
backends.  A :class:`DecisionSink` records decisions and abstentions (in memory and optionally a
JSONL file) for offline accuracy / coverage / latency / fallback measurement.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from newsroom import local_http

DEFAULT_ABSTAIN_KEY = "__abstain__"
ABSTAIN_LABEL = "abstain"
ABSTAIN_DESCRIPTION = (
    "Choose this when the state does not justify any other option: the evidence is missing, "
    "ambiguous, or none of the other options fits (decline to decide / unsure)."
)

DEFAULT_TIMEOUT_S = 10.0
TIMEOUT_ENV = "LOCAL_DECISION_TIMEOUT_S"

SYSTEMONE_PATH = "/v1/systemone"
OLLAMA_CHAT_PATH = "/api/chat"

DECISION_SOURCE_MODEL = "DECISION_MODEL"
DECISION_SOURCE_ABSTAIN = "ABSTAIN"
DECISION_SOURCE_UNAVAILABLE = "UNAVAILABLE"
DECISION_SOURCE_INVALID = "INVALID"

# engines.agent_loops.base.SOURCES is ("POLICY", "MODEL", "MODEL_REJECTED").  Callers that
# store an agent_loop_choice_decision() result map this module's source with the table (or use
# the returned ``loop_source`` field) before writing an agent_loop_decisions row.
AGENT_LOOP_SOURCE_MAP = {
    DECISION_SOURCE_MODEL: "MODEL",
    DECISION_SOURCE_ABSTAIN: "POLICY",
    DECISION_SOURCE_INVALID: "POLICY",
    DECISION_SOURCE_UNAVAILABLE: "POLICY",
    "POLICY": "POLICY",
}

COACH_PICK_INSTRUCTIONS = (
    "Choose which raised hand the head coach should call on next at his postgame press "
    "conference. Pick the person (the option key is the agent id), not the question."
)
REPORTER_ACTION_INSTRUCTIONS = (
    "Choose the reporter's next action at this press conference. Pick one of the offered "
    "action keys. The question's wording is written by a separate text model; choose only the "
    "action."
)

# Coded offline evaluation bars (M-5796 M4): a backend must clear the usefulness bar and beat
# the constant / simple-rule baselines on the same cases.  These are not live model claims.
DECISION_BARS = {
    "min_accuracy_end_to_end": 0.85,
    "max_abstain_rate": 0.15,
}
TRIAGE_BARS = {
    "min_recall_end_to_end": 0.95,
    "min_precision_on_flagged": 0.60,
    "min_specificity_on_decided": 0.50,
}


# ------------------------------------------------------------------------------------------- values ---

@dataclass(frozen=True)
class DecisionOption:
    """One closed option the decision model may choose (``key`` is what the caller receives)."""

    key: str
    label: str = ""
    description: str = ""


@dataclass(frozen=True)
class DecisionPolicy:
    """Abstain / sink policy shared by every backend.

    The abstain option is part of the model's criteria by default (the decision sink).  The
    optional ``min_confidence`` / ``min_margin`` gates are entropy-derived (System One confidence
    is ``1 - H(p)/ln(N)``, not calibrated correctness) and default to 0.0, leaving the sink option
    itself as the abstain signal; a calibration sweep can raise them after a measured run.
    """

    abstain_key: str = DEFAULT_ABSTAIN_KEY
    abstain_description: str = ABSTAIN_DESCRIPTION
    add_abstain_option: bool = True
    min_confidence: float = 0.0
    min_margin: float = 0.0
    timeout_s: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("min_confidence", "min_margin"):
            raw = getattr(self, name)
            try:
                value = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name} must be a finite number >= 0") from exc
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite number >= 0, got {raw!r}")
            object.__setattr__(self, name, value)


@dataclass
class DecisionResult:
    """Outcome of one decision-model call.  ``choice`` is None whenever the call abstains."""

    choice: Optional[str]
    abstained: bool
    source: str
    confidence: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    margin: Optional[float] = None
    latency_ms: float = 0.0
    model: str = ""
    backend: str = ""
    candidate: Optional[str] = None
    error: Optional[str] = None
    usage: Dict[str, Any] = field(default_factory=dict)
    raw: Any = None

    def as_dict(self, *, include_raw: bool = False) -> Dict[str, Any]:
        row = {
            "choice": self.choice,
            "abstained": self.abstained,
            "source": self.source,
            "confidence": None if self.confidence is None else round(float(self.confidence), 6),
            "probabilities": {str(k): round(float(v), 6) for k, v in (self.probabilities or {}).items()},
            "margin": None if self.margin is None else round(float(self.margin), 6),
            "latency_ms": round(float(self.latency_ms or 0.0), 3),
            "model": self.model,
            "backend": self.backend,
            "candidate": self.candidate,
            "error": self.error,
            "usage": dict(self.usage or {}),
        }
        if include_raw:
            row["raw"] = self.raw
        return row


# --------------------------------------------------------------------------------------- helpers ---

def _base_url(base_url: Optional[str] = None) -> str:
    if base_url:
        raw = str(base_url)
    else:
        from engines.llm_provider import get_ollama_base_url
        raw = get_ollama_base_url()
    base = local_http.validate_local_base_url(raw)
    if base.endswith("/v1"):
        base = base[:-3]
    return base


def decision_timeout(timeout_s: Optional[float] = None) -> float:
    """Per-call timeout: explicit value, then ``LOCAL_DECISION_TIMEOUT_S``, then 10 s (clamped > 0)."""
    candidates: List[Any] = [timeout_s]
    if timeout_s is None:
        candidates.append(os.environ.get(TIMEOUT_ENV))
    for raw in candidates:
        if raw is None or raw == "":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            return value
    return DEFAULT_TIMEOUT_S


def normalize_options(options: Sequence[Any]) -> List[DecisionOption]:
    """Accept DecisionOption, ``{"key", "label", "description"}`` dicts, or bare string keys."""
    out: List[DecisionOption] = []
    for item in options or []:
        if isinstance(item, DecisionOption):
            opt = item
        elif isinstance(item, dict):
            key = str(item.get("key") or "").strip()
            opt = DecisionOption(key=key, label=str(item.get("label") or ""),
                                 description=str(item.get("description") or ""))
        else:
            opt = DecisionOption(key=str(item or "").strip())
        if not opt.key:
            raise ValueError("every decision option needs a non-empty key")
        out.append(opt)
    if not out:
        raise ValueError("a decision needs at least one option")
    keys = [o.key for o in out]
    if len(set(keys)) != len(keys):
        raise ValueError(f"duplicate decision option keys: {keys}")
    return out


def _criteria(options: Sequence[DecisionOption], policy: DecisionPolicy) -> Dict[str, Optional[str]]:
    keys = {o.key for o in options}
    if policy.add_abstain_option:
        if not policy.abstain_key:
            raise ValueError("abstain_key must be non-empty when the abstain option is enabled")
        if policy.abstain_key in keys:
            raise ValueError(f"option key collides with the abstain key: {policy.abstain_key!r}")
    criteria: Dict[str, Optional[str]] = {
        o.key: (o.description or o.label or None) for o in options
    }
    if policy.add_abstain_option:
        criteria[policy.abstain_key] = policy.abstain_description or None
    return criteria


def _entropy_confidence(probabilities: Dict[str, float]) -> Optional[float]:
    probs = [float(v) for v in probabilities.values() if math.isfinite(float(v)) and float(v) > 0]
    if len(probs) < 2:
        return None
    total = sum(probs)
    if total <= 0:
        return None
    norm = [p / total for p in probs]
    entropy = -sum(p * math.log(p) for p in norm)
    n = len(norm)
    if n <= 1:
        return None
    return max(0.0, min(1.0, 1.0 - entropy / math.log(n)))


def _coerce_probabilities(raw: Any, allowed_keys: Optional[Iterable[str]] = None
                          ) -> tuple[Dict[str, float], Optional[str]]:
    """Validate offered-key probabilities, normalise to sum 1, or return an error string."""
    if raw is None or not isinstance(raw, dict):
        return {}, None
    allowed = set(str(k) for k in allowed_keys) if allowed_keys is not None else None
    out: Dict[str, float] = {}
    for key, value in raw.items():
        name = str(key)
        if allowed is not None and name not in allowed:
            continue
        if isinstance(value, bool):
            return {}, "probabilities must be finite numbers >= 0"
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return {}, "probabilities must be finite numbers >= 0"
        if not math.isfinite(number) or number < 0:
            return {}, "probabilities must be finite numbers >= 0"
        out[name] = number
    if not out:
        return {}, None
    total = sum(out.values())
    if total <= 0:
        return {}, "probabilities must sum to a positive number"
    return {k: v / total for k, v in out.items()}, None


def _finalize(
    raw_choice: Any,
    probabilities: Any,
    confidence: Any,
    *,
    model: str,
    backend: str,
    latency_ms: float,
    options: Sequence[DecisionOption],
    policy: DecisionPolicy,
    raw: Any = None,
    usage: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    unavailable: bool = True,
) -> DecisionResult:
    """Turn a backend's raw answer into a validated DecisionResult (abstain / invalid / model)."""
    valid_keys = [o.key for o in options]
    abstain_key = policy.abstain_key if policy.add_abstain_option else None
    allowed = set(valid_keys) | ({abstain_key} if abstain_key else set())
    probs, prob_error = _coerce_probabilities(probabilities, allowed)
    candidate = raw_choice if isinstance(raw_choice, str) and raw_choice in allowed else None

    def abstain(source: str, why: Optional[str], conf: Optional[float] = None,
                margin: Optional[float] = None) -> DecisionResult:
        return DecisionResult(choice=None, abstained=True, source=source, confidence=conf,
                              probabilities=probs, margin=margin, latency_ms=latency_ms,
                              model=model, backend=backend, candidate=candidate, error=why,
                              usage=dict(usage or {}), raw=raw)

    if error:
        return abstain(DECISION_SOURCE_UNAVAILABLE if unavailable else DECISION_SOURCE_INVALID,
                       error)
    if not isinstance(raw_choice, str) or raw_choice not in allowed:
        return abstain(DECISION_SOURCE_INVALID,
                       f"choice {raw_choice!r} is not one of the offered options")
    if prob_error:
        return abstain(DECISION_SOURCE_INVALID, prob_error)
    if abstain_key is not None and raw_choice == abstain_key:
        return abstain(DECISION_SOURCE_ABSTAIN, "model chose the abstain/decision-sink option",
                       _coerce_confidence(confidence, probs),
                       _margin(probs, raw_choice))

    conf = _coerce_confidence(confidence, probs)
    margin = _margin(probs, raw_choice)
    if policy.min_confidence and policy.min_confidence > 0:
        if conf is None or conf < float(policy.min_confidence):
            return abstain(DECISION_SOURCE_ABSTAIN,
                           f"confidence {conf!r} below min_confidence {policy.min_confidence}",
                           conf, margin)
    if policy.min_margin and policy.min_margin > 0:
        if margin is None or margin < float(policy.min_margin):
            return abstain(DECISION_SOURCE_ABSTAIN,
                           f"margin {margin!r} below min_margin {policy.min_margin}", conf, margin)
    return DecisionResult(choice=raw_choice, abstained=False, source=DECISION_SOURCE_MODEL,
                          confidence=conf, probabilities=probs, margin=margin, latency_ms=latency_ms,
                          model=model, backend=backend, candidate=candidate, error=None,
                          usage=dict(usage or {}), raw=raw)


def _coerce_confidence(confidence: Any, probabilities: Dict[str, float]) -> Optional[float]:
    if isinstance(confidence, bool) or confidence is None:
        return _entropy_confidence(probabilities)
    try:
        value = float(confidence)
    except (TypeError, ValueError, OverflowError):
        return _entropy_confidence(probabilities)
    if not math.isfinite(value):
        return _entropy_confidence(probabilities)
    return max(0.0, min(1.0, value))


def _margin(probabilities: Dict[str, float], choice: Optional[str] = None) -> Optional[float]:
    if len(probabilities) < 2:
        return None
    if choice is not None and choice in probabilities:
        others = [float(v) for k, v in probabilities.items() if k != choice]
        if not others:
            return None
        return probabilities[choice] - max(others)
    ordered = sorted((float(v) for v in probabilities.values()), reverse=True)
    return ordered[0] - ordered[1]


def _usage_from_response(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    usage = data.get("usage")
    if isinstance(usage, dict):
        return {k: usage.get(k) for k in ("input_tokens", "output_tokens") if k in usage}
    out: Dict[str, Any] = {}
    if "prompt_eval_count" in data:
        out["input_tokens"] = data.get("prompt_eval_count")
    if "eval_count" in data:
        out["output_tokens"] = data.get("eval_count")
    return out


def _status(resp: Any) -> int:
    try:
        return int(getattr(resp, "status_code", 200))
    except (TypeError, ValueError):
        return 200


def _resp_error(resp: Any) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and body.get("error"):
            return f"HTTP {_status(resp)}: {body['error']}"
    except Exception:  # noqa: BLE001 - best-effort error detail
        pass
    text = getattr(resp, "text", "") or ""
    return f"HTTP {_status(resp)}" + (f": {str(text)[:200]}" if str(text).strip() else "")


# -------------------------------------------------------------------------------------- backends ---

class SystemOneBackend:
    """Ollama ``/v1/systemone`` typed decision backend (local, keyless, no cloud models).

    ``post`` is injectable for offline tests; by default it calls ``requests.post``.  Any transport,
    HTTP, timeout or parse failure returns an abstaining ``UNAVAILABLE`` result and never raises,
    so the caller's existing fallback runs.
    """

    backend_name = "ollama.systemone"

    def __init__(self, model: str, base_url: Optional[str] = None,
                 timeout_s: Optional[float] = None, post: Optional[Callable[..., Any]] = None):
        self.model = local_http.validate_local_model(
            model, kind="SystemOneBackend local decision model")
        self.base_url = _base_url(base_url)
        self.timeout_s = timeout_s
        self._post = post

    def _post_fn(self) -> Callable[..., Any]:
        if self._post is not None:
            return self._post
        import requests
        return requests.post

    def decide(self, state: Any, instructions: str, options: Sequence[Any],
               policy: Optional[DecisionPolicy] = None) -> DecisionResult:
        policy = policy or DecisionPolicy()
        opts = normalize_options(options)
        criteria = _criteria(opts, policy)
        if local_http.llm_disabled():
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=0.0, options=opts, policy=policy,
                             error="model calls are disabled (MU_NO_LLM)")
        payload = {
            "model": self.model,
            "state": state,
            "questions": {
                "decision": {
                    "type": "choice",
                    "instructions": str(instructions or "Choose the option that fits the state."),
                    "criteria": criteria,
                }
            },
        }
        timeout = decision_timeout(policy.timeout_s if policy.timeout_s is not None else self.timeout_s)
        url = f"{self.base_url}{SYSTEMONE_PATH}"
        started = time.perf_counter()
        try:
            resp = local_http.local_post(url, json=payload, timeout=timeout, post=self._post)
        except Exception as exc:  # noqa: BLE001 - fail open to the caller's fallback
            elapsed = (time.perf_counter() - started) * 1000.0
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"{type(exc).__name__}: {str(exc)[:200]}")
        elapsed = (time.perf_counter() - started) * 1000.0
        if 300 <= _status(resp) < 400:
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"HTTP redirect {_status(resp)} refused (loopback only)")
        if _status(resp) >= 400:
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=_resp_error(resp))
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"response was not JSON: {type(exc).__name__}")
        if not isinstance(data, dict):
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error="response JSON was not an object", unavailable=False)
        answers = data.get("answers")
        answer = answers.get("decision") if isinstance(answers, dict) else None
        if not isinstance(answer, dict):
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy, raw=data,
                             usage=_usage_from_response(data),
                             error="response carried no answers.decision object",
                             unavailable=False)
        if str(answer.get("type") or "choice") != "choice":
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy, raw=data,
                             usage=_usage_from_response(data),
                             error=f"unexpected answer type {answer.get('type')!r}",
                             unavailable=False)
        return _finalize(answer.get("choice"), answer.get("probabilities"), answer.get("confidence"),
                         model=self.model, backend=self.backend_name, latency_ms=elapsed,
                         options=opts, policy=policy, raw=data,
                         usage=_usage_from_response(data))


class OllamaChatBackend:
    """Compatible local Ollama chat model with a JSON-schema constrained choice answer.

    Used when a System One model is unavailable on the machine; the model receives the same state,
    option criteria and abstain sink inside its prompt and must return ``{"choice": "<key>"}``.
    Failures fail open to an abstaining ``UNAVAILABLE`` result.
    """

    backend_name = "ollama.chat"

    def __init__(self, model: str, base_url: Optional[str] = None,
                 timeout_s: Optional[float] = None, post: Optional[Callable[..., Any]] = None,
                 think: Optional[bool] = False, num_ctx: Optional[int] = None,
                 temperature: float = 0.0):
        self.model = local_http.validate_local_model(
            model, kind="OllamaChatBackend local model")
        self.base_url = _base_url(base_url)
        self.timeout_s = timeout_s
        self._post = post
        self.think = think
        self.num_ctx = num_ctx
        self.temperature = temperature

    def _post_fn(self) -> Callable[..., Any]:
        if self._post is not None:
            return self._post
        import requests
        return requests.post

    @staticmethod
    def _state_text(state: Any) -> str:
        if isinstance(state, str):
            return state
        try:
            return json.dumps(state, ensure_ascii=False, sort_keys=True, default=str)
        except Exception:  # noqa: BLE001
            return str(state)

    def decide(self, state: Any, instructions: str, options: Sequence[Any],
               policy: Optional[DecisionPolicy] = None) -> DecisionResult:
        policy = policy or DecisionPolicy()
        opts = normalize_options(options)
        criteria = _criteria(opts, policy)
        if local_http.llm_disabled():
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=0.0, options=opts, policy=policy,
                             error="model calls are disabled (MU_NO_LLM)")
        lines = [
            "You answer one closed choice question. Reply with exactly one JSON object "
            '{"choice": "<option key>"} and nothing else.',
            "",
            f"QUESTION: {instructions or 'Choose the option that fits the state.'}",
            "",
            "OPTIONS (choose one key):",
        ]
        for key, desc in criteria.items():
            lines.append(f"- {key}: {desc}" if desc else f"- {key}")
        lines += ["", "STATE:", self._state_text(state)]
        messages = [
            {"role": "system", "content": "You are a local decision function. Answer only with the "
                                           "constrained JSON choice."},
            {"role": "user", "content": "\n".join(lines)},
        ]
        schema = {
            "type": "object",
            "properties": {"choice": {"type": "string", "enum": list(criteria.keys())}},
            "required": ["choice"],
            "additionalProperties": False,
        }
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "options": {"temperature": float(self.temperature)},
        }
        if self.think is not None:
            payload["think"] = bool(self.think)
        if self.num_ctx:
            payload["options"]["num_ctx"] = int(self.num_ctx)
        timeout = decision_timeout(policy.timeout_s if policy.timeout_s is not None else self.timeout_s)
        url = f"{self.base_url}{OLLAMA_CHAT_PATH}"
        started = time.perf_counter()
        try:
            resp = local_http.local_post(url, json=payload, timeout=timeout, post=self._post)
        except Exception as exc:  # noqa: BLE001
            elapsed = (time.perf_counter() - started) * 1000.0
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"{type(exc).__name__}: {str(exc)[:200]}")
        elapsed = (time.perf_counter() - started) * 1000.0
        if 300 <= _status(resp) < 400:
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"HTTP redirect {_status(resp)} refused (loopback only)")
        if _status(resp) >= 400:
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=_resp_error(resp))
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy,
                             error=f"response was not JSON: {type(exc).__name__}")
        content = ""
        if isinstance(data, dict):
            message = data.get("message")
            if isinstance(message, dict):
                content = str(message.get("content") or "")
            elif isinstance(data.get("response"), str):
                content = data["response"]
        parsed = _parse_json_object(content)
        if not isinstance(parsed, dict):
            return _finalize(None, {}, None, model=self.model, backend=self.backend_name,
                             latency_ms=elapsed, options=opts, policy=policy, raw=data,
                             usage=_usage_from_response(data),
                             error="reply was not a JSON object", unavailable=False)
        return _finalize(parsed.get("choice"), {}, None, model=self.model,
                         backend=self.backend_name, latency_ms=elapsed, options=opts,
                         policy=policy, raw=data, usage=_usage_from_response(data))


def _parse_json_object(text: str) -> Optional[Dict[str, Any]]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except Exception:  # noqa: BLE001
        pass
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
        return value if isinstance(value, dict) else None
    except Exception:  # noqa: BLE001
        return None


class MockDecisionBackend:
    """Deterministic offline backend for plumbing tests and CLI smoke runs.

    NOT a model: a CLI report produced with it is marked ``mock: true`` and its accuracy figures
    must never be cited as a measurement.  ``answer`` may be an option key, the abstain key, a
    callable ``(state, options, policy) -> key | dict``, or None (choose the first option).
    """

    backend_name = "mock"

    def __init__(self, answer: Any = None, *, model: str = "mock", latency_ms: float = 0.0,
                 probabilities: Optional[Dict[str, float]] = None,
                 confidence: Optional[float] = None):
        self.answer = answer
        self.model = model
        self.latency_ms = latency_ms
        self.probabilities = probabilities
        self.confidence = confidence
        self.call_count = 0

    def decide(self, state: Any, instructions: str, options: Sequence[Any],
               policy: Optional[DecisionPolicy] = None) -> DecisionResult:
        policy = policy or DecisionPolicy()
        opts = normalize_options(options)
        _criteria(opts, policy)  # validates options / abstain collision
        self.call_count += 1
        spec = self.answer
        if callable(spec):
            spec = spec(state, opts, policy)
        probs: Any = dict(self.probabilities or {})
        conf = self.confidence
        if spec is None:
            choice = opts[0].key
        elif isinstance(spec, dict):
            choice = spec.get("choice")
            probs = spec.get("probabilities") or probs
            conf = spec.get("confidence", conf)
        else:
            choice = spec
        return _finalize(choice, probs, conf, model=self.model, backend=self.backend_name,
                         latency_ms=self.latency_ms, options=opts, policy=policy)


# ------------------------------------------------------------------------------------------ sink ---

class DecisionSink:
    """In-memory (and optional JSONL) record of decisions and abstentions for offline evaluation.

    Writes only to the path the caller names (never a database); an OSError prints one warning
    and keeps the in-memory row so telemetry never fails a decision.
    """

    def __init__(self, path: Optional[str] = None):
        self.path = str(path) if path else None
        self.rows: List[Dict[str, Any]] = []

    def record(self, result: DecisionResult, *, kind: Optional[str] = None,
               case_id: Optional[Any] = None, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        row = result.as_dict()
        if kind:
            row["kind"] = kind
        if case_id is not None:
            row["case_id"] = case_id
        if metadata:
            row["metadata"] = dict(metadata)
        self.rows.append(row)
        if self.path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
            except OSError as exc:
                print(f"[local_decision] could not append decision sink {self.path}: {exc}", flush=True)
        return row

    def summary(self) -> Dict[str, Any]:
        n = len(self.rows)
        sources: Dict[str, int] = {}
        latencies: List[float] = []
        for row in self.rows:
            source = str(row.get("source") or "UNKNOWN")
            sources[source] = sources.get(source, 0) + 1
            try:
                latencies.append(float(row.get("latency_ms") or 0.0))
            except (TypeError, ValueError):
                pass
        abstained = sum(1 for r in self.rows if r.get("abstained"))
        return {
            "n": n,
            "sources": sources,
            "abstain_rate": (abstained / n) if n else 0.0,
            "latency_ms": _latency_stats(latencies),
        }


def _latency_stats(values: Sequence[float]) -> Dict[str, Optional[float]]:
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(float(v)))
    if not vals:
        return {"mean": None, "p50": None, "p95": None, "max": None}
    def pct(p: float) -> float:
        idx = min(len(vals) - 1, max(0, int(math.ceil(p * len(vals))) - 1))
        return vals[idx]
    return {
        "mean": round(statistics.fmean(vals), 3),
        "p50": round(pct(0.50), 3),
        "p95": round(pct(0.95), 3),
        "max": round(vals[-1], 3),
    }


# ------------------------------------------------------------------------------- closed-call adapters ---

def _press():
    from newsroom import press_agents
    return press_agents


def coach_pick_state(subject: Dict[str, Any], hands: Sequence[Dict[str, Any]],
                     state: Optional[Dict[str, Any]] = None, coach_views: Any = None) -> str:
    """The coach_pick state for a decision model: the same hands, history and guidance, compact.

    Mirrors ``press_agents._pick_prompt``: when a hand has no history record in
    ``state['skip_history']`` and ``state['cur']`` is supplied, it reads the season history with
    ``press_agents.skip_history`` (zeros when the cursor/table is unavailable).
    """
    pa = _press()
    state = state or {}
    valid = [h for h in (hands or []) if isinstance(h, dict) and h.get("agent_id")]
    lines = [
        f"Coach {(subject or {}).get('name') or 'the head coach'} is choosing who asks next at his "
        f"postgame press conference after {pa._game_label(state)}.",
        "THE RAISED HANDS (names, outlets, roles, follow-up marked):",
        *[pa._hand_line(h) for h in valid],
    ]
    history = pa._get(state, "skip_history") or {}
    cur = pa._get(state, "cur")
    coach_id = (subject or {}).get("id")
    season = pa._get(state, "season")
    hist_lines = []
    for hand in valid:
        key = hand.get("person_key") or hand.get("agent_id")
        rec = history.get(key) or history.get(hand["agent_id"])
        if rec is None and cur is not None and coach_id is not None and season is not None:
            rec = pa.skip_history(cur, key, coach_id, int(season))
        rec = rec or {}
        hist_lines.append(
            f"- {hand.get('display_name') or hand['agent_id']}: hands up "
            f"{int(rec.get('hands') or 0)}, picked {int(rec.get('picked') or 0)}"
        )
    if hist_lines:
        lines += ["YOUR PICK AND SKIP HISTORY WITH THESE REPORTERS THIS SEASON:", *hist_lines]
    lines.append(
        "GUIDANCE: a coach usually lets the local beat open the questioning, takes a fair spread of "
        "the room, and allows a follow-up when a reporter wants to press on the last answer. Pick the "
        "person, not the question."
    )
    if coach_views is not None:
        lines += ["YOUR OWN VIEWS OF THE REPORTERS (one-way):",
                  json.dumps(coach_views, indent=1, sort_keys=True, default=str)]
    return "\n\n".join(lines)


def _handout_options(hands: Sequence[Dict[str, Any]]) -> List[DecisionOption]:
    pa = _press()
    options: List[DecisionOption] = []
    for hand in hands:
        if not isinstance(hand, dict) or not hand.get("agent_id"):
            continue
        name = hand.get("display_name") or hand["agent_id"]
        role = "beat" if str(hand.get("role") or "").upper() == "BEAT" else "national"
        outlet = hand.get("team_name") or hand.get("outlet") or hand.get("pool_tier") or ""
        follow = ", wants a follow-up" if hand.get("follow_up") else ""
        desc = f"{name}, {role} reporter" + (f", {outlet}" if outlet else "") + follow
        options.append(DecisionOption(key=str(hand["agent_id"]), label=name, description=desc))
    return options


def coach_pick_decision(
    subject: Dict[str, Any],
    hands: Sequence[Dict[str, Any]],
    state: Optional[Dict[str, Any]],
    backend: Any,
    *,
    coach_views: Any = None,
    policy: Optional[DecisionPolicy] = None,
    sink: Optional[DecisionSink] = None,
) -> Dict[str, Any]:
    """Closed-call coach pick; abstain/invalid/unavailable falls back to ``press_agents.fallback_pick``.

    Returns ``agent_id`` (always valid), ``reason``, ``source`` (``DECISION_MODEL`` or
    ``FALLBACK``), ``abstained`` (True when the fallback ran), ``fallback_used``, ``fallback_choice``
    and the raw ``decision`` record.  Empty hands make no model call, matching ``coach_pick``.
    """
    pa = _press()
    valid_hands: List[Dict[str, Any]] = []
    seen_hands = set()
    for h in hands or []:
        if isinstance(h, dict) and h.get("agent_id") and h["agent_id"] not in seen_hands:
            seen_hands.add(h["agent_id"])
            valid_hands.append(h)
    if not valid_hands:
        fallback = pa.fallback_pick([], state)
        result = DecisionResult(choice=None, abstained=True, source=DECISION_SOURCE_ABSTAIN,
                                model=getattr(backend, "model", ""),
                                backend=getattr(backend, "backend_name", ""),
                                error="no hands raised")
        if sink is not None:
            sink.record(result, kind="coach_pick", metadata={"model_attempted": False})
        return {"agent_id": None, "reason": fallback["reason"], "source": "FALLBACK",
                "abstained": True, "fallback_used": True, "fallback_choice": None,
                "retries": 0, "decision": result.as_dict(), "model_attempted": False}
    opts = _handout_options(valid_hands)
    state_text = coach_pick_state(subject, valid_hands, state, coach_views)
    result = backend.decide(state_text, COACH_PICK_INSTRUCTIONS, opts, policy or DecisionPolicy())
    fallback = pa.fallback_pick(valid_hands, state)
    if sink is not None:
        sink.record(result, kind="coach_pick",
                    metadata={"options": [o.key for o in opts],
                              "fallback_choice": fallback.get("agent_id")})
    if not result.abstained and result.choice:
        reason = "The coach called on him."
        return {"agent_id": result.choice, "reason": reason, "source": "DECISION_MODEL",
                "abstained": False, "fallback_used": False, "fallback_choice": None,
                "retries": 0, "decision": result.as_dict(), "model_attempted": True}
    return {"agent_id": fallback.get("agent_id"), "reason": fallback.get("reason"),
            "source": "FALLBACK", "abstained": True, "fallback_used": True,
            "fallback_choice": fallback.get("agent_id"), "retries": 0,
            "decision": result.as_dict(), "model_attempted": True}


REPORTER_ACTION_DESCRIPTIONS = {
    "ASK": "Ask a new question about the game.",
    "FOLLOW_UP": "Press the coach on his last answer (only the reporter who asked it, at most two in a row).",
    "REACT": "Pick up another reporter's question or the coach's answer to it.",
    "PASS": "You have nothing left to ask; pass this round.",
}


def reporter_allowed_actions(attendee: Dict[str, Any], state: Optional[Dict[str, Any]]) -> List[str]:
    """The action keys a reporter may legally take now (mirrors ``press_agents`` state rules)."""
    pa = _press()
    state = state or {}
    actions = list(pa.REPORTER_ACTIONS)
    if not pa._follow_up_allowed(state, attendee.get("agent_id")):
        actions = [a for a in actions if a != "FOLLOW_UP"]
    return actions


def reporter_action_state(attendee: Dict[str, Any], state: Optional[Dict[str, Any]]) -> str:
    """Compact state for the closed action choice (the full prompt reads the sheet; the action
    decision only needs the room and the last turns, truncated so it stays within a small model)."""
    pa = _press()
    state = state or {}
    turns = pa._turns(state)[-6:]
    lines = [
        f"Reporter {(attendee.get('display_name') or attendee.get('agent_id'))} at Coach "
        f"{pa._subject_name(pa._subject(state))}'s postgame press conference after {pa._game_label(state)}.",
        f"Questions asked so far: {int(pa._get(state, 'questions_asked') or 0)}; "
        f"follow-ups in a row: {int(pa._get(state, 'follow_ups_in_a_row') or 0)}.",
    ]
    if turns:
        lines.append("RECENT TRANSCRIPT:")
        for turn in turns:
            speaker = turn.get("speaker") or "?"
            kind = turn.get("kind") or ""
            agent = turn.get("agent_id") or ""
            text = str(turn.get("text") or "")[:280]
            lines.append(f"- {speaker} {kind} {agent}: {text}".strip())
    else:
        lines.append("RECENT TRANSCRIPT: (the coach has not spoken yet)")
    lines.append(
        "FOLLOW_UP allowed now: " + ("yes" if pa._follow_up_allowed(state, attendee.get("agent_id")) else "no")
    )
    return "\n".join(lines)


def reporter_action_decision(
    attendee: Dict[str, Any],
    state: Optional[Dict[str, Any]],
    backend: Any,
    *,
    text_fallback: Optional[Callable[[], Dict[str, Any]]] = None,
    policy: Optional[DecisionPolicy] = None,
    sink: Optional[DecisionSink] = None,
) -> Dict[str, Any]:
    """Choose only the reporter's closed action; the text model still writes the voice.

    Engine-stopped turns (25-question cap, two passes in a row) return PASS with ``source=ENGINE``
    and make no model call, matching ``press_agents.reporter_turn``.  On abstain the wrapper calls
    ``text_fallback`` when supplied (e.g. ``lambda: press_agents.reporter_turn(attendee, state, llm)``)
    and returns its result with ``abstained=True`` and ``fallback_used=True``; the fallback's own
    ``source`` is preserved (for example ``AGENT``), and a result with no source gets
    ``TEXT_FALLBACK``.  With no fallback it returns ``action=None, source="ABSTAIN",
    fallback_required=True``.
    """
    pa = _press()
    state = state or {}
    agent_id = attendee.get("agent_id")
    if pa._cap_reached(state):
        return {"action": "PASS", "source": "ENGINE", "abstained": False, "fallback_used": False,
                "fallback_required": False, "decision": None,
                "problem": f"the {pa.MAX_QUESTIONS}-question safety cap was reached"}
    if pa._reporter_done(state, agent_id):
        return {"action": "PASS", "source": "ENGINE", "abstained": False, "fallback_used": False,
                "fallback_required": False, "decision": None,
                "problem": "this reporter is done (two passes in a row)."}
    actions = reporter_allowed_actions(attendee, state)
    opts = [DecisionOption(key=a, label=a, description=REPORTER_ACTION_DESCRIPTIONS.get(a, ""))
            for a in actions]
    state_text = reporter_action_state(attendee, state)
    result = backend.decide(state_text, REPORTER_ACTION_INSTRUCTIONS, opts,
                            policy or DecisionPolicy())
    if sink is not None:
        sink.record(result, kind="reporter_action",
                    metadata={"options": actions, "agent_id": agent_id})
    if not result.abstained and result.choice:
        return {"action": result.choice, "source": "DECISION_MODEL", "abstained": False,
                "fallback_used": False, "fallback_required": False, "decision": result.as_dict()}
    if text_fallback is not None:
        fb = text_fallback()
        fb = dict(fb or {})
        fb.setdefault("source", "TEXT_FALLBACK")
        fb.update({"abstained": True, "fallback_used": True, "fallback_required": False,
                   "decision": result.as_dict(), "decision_action": None})
        return fb
    return {"action": None, "source": "ABSTAIN", "abstained": True, "fallback_used": False,
            "fallback_required": True, "decision": result.as_dict()}


def agent_loop_choice_decision(
    persona_block: str,
    facts: Any,
    options: Sequence[Any],
    history: Sequence[Any],
    backend: Any,
    *,
    policy_key: str,
    policy: Optional[DecisionPolicy] = None,
    sink: Optional[DecisionSink] = None,
) -> Dict[str, Any]:
    """Closed option choice for agent loops.  ``policy_key`` is the seeded policy's choice and the
    authority on abstain: an abstaining/invalid decision returns it with ``source="POLICY"``.

    Accepts real ``engines.agent_loops.base.Option`` objects as well as option dicts and bare
    keys/``DecisionOption``.  The model sees only ``label or action`` (never the hidden ``detail``,
    matching ``base.build_prompt``).  ``loop_source`` maps ``source`` into
    ``engines.agent_loops.base.SOURCES`` (``DECISION_MODEL`` -> ``MODEL``; POLICY/ABSTAIN/INVALID/
    UNAVAILABLE -> ``POLICY``) for storing an ``agent_loop_decisions`` row.
    """
    from engines.agent_loops import base as loop_base

    rows: List[DecisionOption] = []
    for item in options or []:
        if isinstance(item, DecisionOption):
            key = str(item.key or "").strip()
            visible = str(item.label or key)
            rows.append(DecisionOption(key=key, label=visible))
        elif isinstance(item, loop_base.Option) or isinstance(item, dict):
            row = loop_base.option_dicts([item])[0]
            key = str(row.get("key") or "").strip()
            visible = str(row.get("label") or row.get("action") or key)
            rows.append(DecisionOption(key=key, label=visible))
        else:
            rows.append(DecisionOption(key=str(item)))
    opts = normalize_options(rows)
    keys = {o.key for o in opts}
    if policy_key not in keys:
        raise ValueError(f"policy_key {policy_key!r} is not one of the option keys")
    state_text = "\n\n".join(str(s) for s in [
        persona_block or "",
        "FACTS:\n" + (facts if isinstance(facts, str) else json.dumps(facts, sort_keys=True, default=str)),
        ("HISTORY:\n" + json.dumps(list(history), sort_keys=True, default=str)) if history else "",
    ] if s)
    instructions = "Choose exactly one option key for this agent-loop decision."
    result = backend.decide(state_text, instructions, opts, policy or DecisionPolicy())
    if sink is not None:
        sink.record(result, kind="agent_loop_choice",
                    metadata={"options": [o.key for o in opts], "policy_key": policy_key})
    if not result.abstained and result.choice:
        return {"key": result.choice, "source": "DECISION_MODEL",
                "loop_source": AGENT_LOOP_SOURCE_MAP["DECISION_MODEL"], "abstained": False,
                "fallback_used": False, "fallback_key": None, "decision": result.as_dict()}
    return {"key": policy_key, "source": "POLICY",
            "loop_source": AGENT_LOOP_SOURCE_MAP["POLICY"], "abstained": True,
            "fallback_used": True, "fallback_key": policy_key, "decision": result.as_dict()}


# ------------------------------------------------------------------------------------ evaluation ---

def build_case(kind: str, state: Any, instructions: str, options: Sequence[Any],
               target: Optional[str], *, case_id: Optional[str] = None,
               meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Normalise one labelled closed-call case (JSONL-ready)."""
    opts = normalize_options(options)
    return {
        "id": case_id or "",
        "kind": kind,
        "state": state,
        "instructions": instructions,
        "options": [{"key": o.key, "label": o.label, "description": o.description} for o in opts],
        "target": target,
        "meta": dict(meta or {}),
    }


def evaluate_decision_cases(
    cases: Iterable[Dict[str, Any]],
    backend: Any,
    *,
    policy: Optional[DecisionPolicy] = None,
    sink: Optional[DecisionSink] = None,
) -> Dict[str, Any]:
    """Run a backend over labelled cases and report accuracy, coverage, abstain and latency.

    ``target`` is the expected option key (e.g. the recorded text-path choice on archived press
    rounds, so the number is *agreement with the recorded path*, not human ground truth).  Cases
    with no target are run and counted in coverage/abstain/latency but excluded from accuracy.
    """
    policy = policy or DecisionPolicy()
    rows: List[Dict[str, Any]] = []
    per_case: List[Dict[str, Any]] = []
    for index, raw in enumerate(cases):
        case = dict(raw)
        case_id = case.get("id") or f"case-{index + 1}"
        opts = normalize_options(case.get("options") or [])
        target = case.get("target")
        kind = str(case.get("kind") or "unknown")
        meta = case.get("meta") or {}
        result = backend.decide(case.get("state"), str(case.get("instructions") or ""), opts, policy)
        row = result.as_dict()
        if sink is not None:
            sink.record(result, kind=kind, case_id=case_id, metadata={"target": target})
        rows.append(row)
        follow_allowed = meta.get("follow_up_allowed")
        if follow_allowed is None and isinstance(case.get("state"), str):
            if "FOLLOW_UP allowed now: yes" in case["state"]:
                follow_allowed = True
            elif "FOLLOW_UP allowed now: no" in case["state"]:
                follow_allowed = False
        per_case.append({
            "id": case_id,
            "kind": kind,
            "target": target,
            "choice": result.choice,
            "abstained": result.abstained,
            "source": result.source,
            "correct": (target is not None and not result.abstained and result.choice == target),
            "confidence": row.get("confidence"),
            "margin": row.get("margin"),
            "latency_ms": row.get("latency_ms"),
            "options": [o.key for o in opts],
            "first_option": opts[0].key,
            "conference_id": meta.get("conference_id"),
            "follow_up_allowed": follow_allowed,
            "candidate": result.candidate,
            "error": result.error,
            "meta": meta,
        })
    summary = _decision_metrics(per_case)
    by_kind: Dict[str, Any] = {}
    by_kind_baselines: Dict[str, Any] = {}
    by_kind_bars: Dict[str, Any] = {}
    for kind in sorted({r["kind"] for r in per_case}):
        rows_k = [r for r in per_case if r["kind"] == kind]
        by_kind[kind] = _decision_metrics(rows_k)
        by_kind_baselines[kind] = _decision_baselines(rows_k)
        by_kind_bars[kind] = (_decision_bars_result(by_kind[kind], by_kind_baselines[kind])
                              if by_kind[kind].get("labelled") else {"passed": True,
                                                                     "note": "no labelled cases"})
    overall_baselines = _decision_baselines(per_case)
    overall_bars = _decision_bars_result(summary, overall_baselines)
    summary["by_kind"] = by_kind
    summary["baselines"] = {"overall": overall_baselines, "by_kind": by_kind_baselines}
    summary["bars"] = {
        "coded": dict(DECISION_BARS),
        "overall": overall_bars,
        "by_kind": by_kind_bars,
        "passed": bool(overall_bars["passed"] and all(b.get("passed") for b in by_kind_bars.values())),
    }
    summary["cases"] = per_case
    summary["backend"] = getattr(backend, "backend_name", type(backend).__name__)
    summary["model"] = getattr(backend, "model", "")
    summary["mock"] = isinstance(backend, MockDecisionBackend)
    if summary["mock"]:
        summary["note"] = ("deterministic mock backend: plumbing smoke only, not a model "
                           "measurement; do not cite accuracy figures as model quality")
    return summary


def _decision_metrics(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    labelled = [r for r in rows if r.get("target") is not None]
    decided = [r for r in rows if not r.get("abstained")]
    decided_labelled = [r for r in decided if r.get("target") is not None]
    correct = sum(1 for r in decided_labelled if r.get("correct"))
    decisive_target = sum(1 for r in labelled if not r.get("abstained"))
    abstains = n - len(decided)
    latencies = [float(r.get("latency_ms") or 0.0) for r in rows]
    return {
        "n": n,
        "labelled": len(labelled),
        "correct": correct,
        "abstained": abstains,
        "abstain_rate": round(abstains / n, 4) if n else 0.0,
        "coverage": round(len(decided) / n, 4) if n else 0.0,
        "accuracy_on_decided": round(correct / len(decided_labelled), 4) if decided_labelled else None,
        "accuracy_end_to_end": round(correct / len(labelled), 4) if labelled else None,
        "sources": {
            source: sum(1 for r in rows if r.get("source") == source)
            for source in sorted({str(r.get("source")) for r in rows})
        },
        "latency_ms": _latency_stats(latencies),
    }


def _decision_baselines(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Constant / first-option / simple-rule baselines over one group of labelled rows."""
    labelled = [r for r in rows if r.get("target") is not None]
    n = len(labelled)
    if not n:
        return {}

    def score(predict: Callable[[Dict[str, Any]], Optional[str]]) -> Dict[str, Any]:
        correct = sum(1 for r in labelled if predict(r) == r.get("target"))
        return {"n": n, "correct": correct, "accuracy_end_to_end": round(correct / n, 4)}

    counts: Dict[str, int] = {}
    for r in labelled:
        target = str(r.get("target"))
        counts[target] = counts.get(target, 0) + 1
    majority = max(counts, key=lambda k: counts[k])
    const = score(lambda r: majority)
    const["choice"] = majority
    first = score(lambda r: r.get("first_option") or (r.get("options") or [None])[0])
    baselines: Dict[str, Any] = {"constant": const, "first_option": first}

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in labelled:
        cid = r.get("conference_id")
        if cid is not None:
            groups.setdefault(str(cid), []).append(r)
    if groups:
        choices = {}
        for cid, group in groups.items():
            group_counts: Dict[str, int] = {}
            for r in group:
                target = str(r.get("target"))
                group_counts[target] = group_counts.get(target, 0) + 1
            choices[cid] = max(group_counts, key=lambda k: group_counts[k])
        baselines["constant_by_conference"] = score(
            lambda r: choices.get(str(r.get("conference_id")), majority))

    rule_rows = [r for r in labelled
                 if r.get("kind") == "reporter_action" and r.get("follow_up_allowed") is not None]
    if rule_rows:
        def rule_choice(row: Dict[str, Any]) -> Optional[str]:
            offered = list(row.get("options") or [])
            want = "FOLLOW_UP" if (row.get("follow_up_allowed") and "FOLLOW_UP" in offered) else "ASK"
            if want not in offered:
                want = offered[0] if offered else None
            return want

        correct = sum(1 for r in rule_rows if rule_choice(r) == r.get("target"))
        baselines["simple_rule"] = {
            "n": len(rule_rows),
            "correct": correct,
            "accuracy_end_to_end": round(correct / len(rule_rows), 4),
            "rule": "FOLLOW_UP if allowed (I asked last) else ASK",
        }
    return baselines


def _decision_bars_result(metrics: Dict[str, Any], baselines: Dict[str, Any]) -> Dict[str, Any]:
    accuracy = metrics.get("accuracy_end_to_end")
    abstain_rate = float(metrics.get("abstain_rate") or 0.0)
    checks: Dict[str, bool] = {
        f"accuracy_end_to_end>={DECISION_BARS['min_accuracy_end_to_end']}":
            accuracy is not None and accuracy >= float(DECISION_BARS["min_accuracy_end_to_end"]),
        f"abstain_rate<={DECISION_BARS['max_abstain_rate']}":
            abstain_rate <= float(DECISION_BARS["max_abstain_rate"]),
    }
    baseline_accuracies: Dict[str, Optional[float]] = {}
    for name, base in (baselines or {}).items():
        if isinstance(base, dict) and base.get("accuracy_end_to_end") is not None:
            value = float(base["accuracy_end_to_end"])
            baseline_accuracies[name] = value
            checks[f"beats_{name}"] = accuracy is not None and accuracy > value
    failed = [name for name, ok in checks.items() if not ok]
    return {
        "passed": not failed,
        "checks": checks,
        "failed": failed,
        "coded": dict(DECISION_BARS),
        "baselines": baseline_accuracies,
    }


def summarize_thresholds(
    case_rows: Sequence[Dict[str, Any]],
    thresholds: Sequence[float] = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5),
    *,
    abstain_key: str = DEFAULT_ABSTAIN_KEY,
) -> List[Dict[str, Any]]:
    """Offline sweep of a confidence threshold over recorded results (no new model calls).

    Uses each row's ``candidate`` (the raw model top choice), ``confidence`` and ``target``.
    At threshold 0 rows with no confidence are counted as decided, matching ``_finalize`` (a
    backend with no confidence gate uses its choice); above 0 they abstain.  A sweep where no
    row carries a confidence is flagged ``confidence_available: false``.
    """
    checked_thresholds: List[float] = []
    for raw in thresholds:
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"threshold must be finite and >= 0, got {raw!r}") from exc
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"threshold must be finite and >= 0, got {raw!r}")
        checked_thresholds.append(value)
    any_confidence = False
    missing_confidence = 0
    for row in case_rows:
        if row.get("target") is None:
            continue
        cand = row.get("candidate")
        if cand is None or cand == abstain_key:
            continue
        conf = row.get("confidence")
        if conf is None:
            missing_confidence += 1
        else:
            try:
                number = float(conf)
            except (TypeError, ValueError, OverflowError):
                number = None
            if number is not None and math.isfinite(number):
                any_confidence = True
    out: List[Dict[str, Any]] = []
    for thr in sorted(checked_thresholds):
        examined = decided = correct = 0
        for row in case_rows:
            if row.get("target") is None:
                continue
            examined += 1
            cand = row.get("candidate")
            if cand is None or cand == abstain_key:
                continue
            conf = row.get("confidence")
            if conf is None:
                if thr > 0:
                    continue
            else:
                try:
                    number = float(conf)
                except (TypeError, ValueError, OverflowError):
                    number = None
                if number is None or not math.isfinite(number) or number < thr:
                    continue
            decided += 1
            if cand == row.get("target"):
                correct += 1
        entry = {
            "min_confidence": thr,
            "n": examined,
            "decided": decided,
            "correct": correct,
            "coverage": round(decided / examined, 4) if examined else 0.0,
            "accuracy_on_decided": round(correct / decided, 4) if decided else None,
            "accuracy_end_to_end": round(correct / examined, 4) if examined else None,
            "confidence_available": any_confidence,
            "rows_without_confidence": missing_confidence,
        }
        if not any_confidence:
            entry["note"] = ("no confidence available: rows carry no confidence; threshold 0 "
                             "counts choices as decided, thresholds above 0 abstain on all")
        out.append(entry)
    return out
