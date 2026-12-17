"""Typed frame-query / proposal schema and budgeted VLM wrapper (PILOT_AGENTIC_PLAN §2.5).

The model receives a closed-vocabulary :class:`FrameQuery` (known screens, expected next
screens, OCR lines, context, crops, a token cap) and must answer with one JSON object matching
:class:`FrameProposal`. :func:`validate_proposal` never raises: it tolerates code fences and
prose, maps an unknown screen/recovery to ``None`` and records the validation error, and a
malformed answer becomes a zero-confidence proposal. The executor re-reads the frame and runs
every guard; a proposal can never authorize a key, a raw coordinate or a safety proof.

The budgeted wrapper class below wraps ``vision.structured_call_usage`` with the per-run budget
(``MU_PILOT_VLM_BUDGET_USD``, default 0.25; ``MU_PILOT_VLM_MAX_CALLS``, default 20), the cloud
gate (``MU_PILOT_VLM_CLOUD=0`` refuses non-local providers with a clear skip reason), timeout
and one `model_call` trace event per call or skipped call.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from tools.madden_pilot import recovery, trace as trace_mod, vision

TASKS = ("classify_frame", "propose_recovery", "explain_mismatch")
PROMPT_ID = "madden_pilot.structured.v1"
MAX_CROPS = 2
MAX_OUTPUT_TOKENS = vision.MAX_OUTPUT_TOKENS
DEFAULT_BUDGET_USD = vision.DEFAULT_BUDGET_USD
DEFAULT_MAX_CALLS = vision.DEFAULT_MAX_CALLS
#: Conservative worst-case input token bound used to preflight cloud calls before dispatch.
#: A cloud request is only admitted when even this bound plus the output cap fits the budget
#: remaining; an unpriced paid route is refused outright.
MAX_CLOUD_INPUT_TOKENS = 32_000
#: Cap for one per-call trace row's proposal evidence (raw reply / validation / proposal).
PROPOSAL_TRACE_MAX_CHARS = 1_200
PROPOSAL_TRACE_MAX_STR = 120
PROPOSAL_TRACE_MAX_ITEMS = 4
PROPOSAL_TRACE_REPLY_CHARS = 300

_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_SECRET_TEXT_RE = re.compile(
    r"(?i)([\"']?(?:api[_-]?key|token|secret|password|passwd|authorization)\b[\"']?\s*[:=%]?\s*"
    r"[\"']?)([^\"'\s,;}\]]+)"
)
_KEYLIKE_RE = re.compile(r"\b(?:sk|pk|rk|ghp|xox[baprs])[-_][A-Za-z0-9_-]{8,}\b")
_DATA_URI_RE = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+")


class RunLedger:
    """One shared call/cost ledger for a run (used across bench labels and models)."""

    def __init__(self) -> None:
        self.calls = 0
        self.spent_usd = 0.0


def _scrub_text(text: Any, limit: int) -> str:
    value = str(text)
    value = _DATA_URI_RE.sub("[redacted-image]", value)
    value = _BEARER_RE.sub("Bearer [redacted]", value)
    value = _SECRET_TEXT_RE.sub(lambda match: match.group(1) + "[redacted]", value)
    value = _KEYLIKE_RE.sub("[redacted]", value)
    if len(value) > limit:
        return value[:limit] + "…[truncated]"
    return value


def _bound_trace(value: Any, *, max_str: int = PROPOSAL_TRACE_MAX_STR,
                 max_items: int = PROPOSAL_TRACE_MAX_ITEMS) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _scrub_text(value, max_str)
    if isinstance(value, dict):
        return {str(k): _bound_trace(v, max_str=max_str, max_items=max_items)
                for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        return [_bound_trace(item, max_str=max_str, max_items=max_items)
                for item in items[:max_items]] + (
                    ["…[truncated]"] if len(items) > max_items else [])
    return _scrub_text(value, max_str)


def _proposal_trace(proposal: FrameProposal | None, raw_text: Any = None) -> dict | None:
    """Bounded, redacted proposal/reply evidence for one ``model_call`` trace row."""
    if proposal is None and raw_text is None:
        return None
    payload: dict[str, Any] = dict(proposal.as_dict()) if proposal is not None else {}
    if raw_text is not None:
        payload["reply"] = _scrub_text(raw_text, PROPOSAL_TRACE_REPLY_CHARS)
    redacted = trace_mod.redact(payload)
    bounded = _bound_trace(redacted)
    try:
        serialized = json.dumps(bounded, ensure_ascii=False)
    except (TypeError, ValueError):
        serialized = str(bounded)
    if len(serialized) > PROPOSAL_TRACE_MAX_CHARS:
        # Keep the structure's keys but shrink the reply first, then the proposal strings.
        if isinstance(bounded, dict) and "reply" in bounded:
            bounded["reply"] = _scrub_text(str(bounded.get("reply") or ""), 80)
            bounded["truncated"] = True
            serialized = json.dumps(bounded, ensure_ascii=False)
        if len(serialized) > PROPOSAL_TRACE_MAX_CHARS:
            bounded = {"truncated": True,
                       "preview": _scrub_text(serialized, PROPOSAL_TRACE_MAX_CHARS)}
    return bounded


@dataclass(frozen=True)
class FrameQuery:
    task: str
    known_screens: tuple[str, ...] = ()
    expected_next: tuple[str, ...] = ()
    ocr_lines: tuple[str, ...] = ()
    context: dict = field(default_factory=dict)
    crops: tuple[dict, ...] = ()
    max_output_tokens: int = MAX_OUTPUT_TOKENS

    def __post_init__(self) -> None:
        object.__setattr__(self, "known_screens", tuple(str(s) for s in (self.known_screens or ())))
        object.__setattr__(self, "expected_next", tuple(str(s) for s in (self.expected_next or ())))
        object.__setattr__(self, "ocr_lines", tuple(str(s) for s in (self.ocr_lines or ())))
        object.__setattr__(self, "context", dict(self.context or {}))
        crops = tuple(dict(c) if isinstance(c, dict) else {"name": str(c)}
                      for c in (self.crops or ()))[:MAX_CROPS]
        object.__setattr__(self, "crops", crops)
        try:
            raw_cap = (MAX_OUTPUT_TOKENS if self.max_output_tokens is None
                       else int(self.max_output_tokens))
            cap = max(1, min(MAX_OUTPUT_TOKENS, raw_cap))
        except (TypeError, ValueError):
            cap = MAX_OUTPUT_TOKENS
        object.__setattr__(self, "max_output_tokens", cap)


@dataclass(frozen=True)
class FrameProposal:
    screen: str | None
    novel: dict | None
    confidence: float
    options: tuple[dict, ...]
    selected: str | None
    recovery: str | None
    reason: str
    evidence: tuple[str, ...]
    validation_errors: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "screen": self.screen, "novel": self.novel, "confidence": self.confidence,
            "options": [dict(o) for o in self.options], "selected": self.selected,
            "recovery": self.recovery, "reason": self.reason,
            "evidence": list(self.evidence),
            "validation_errors": list(self.validation_errors),
        }


@dataclass(frozen=True)
class VLMResult:
    proposal: FrameProposal | None
    model: str
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    error: str | None = None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _failure(reason: str, errors: tuple[str, ...] = ()) -> FrameProposal:
    return FrameProposal(
        screen=None, novel=None, confidence=0.0, options=(), selected=None,
        recovery=None, reason=reason, evidence=(), validation_errors=tuple(errors) or (reason,),
    )


def _box(value: Any) -> list[float] | None:
    try:
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            return None
        return [float(v) for v in value]
    except (TypeError, ValueError):
        return None


def validate_proposal(raw: str | dict, query: FrameQuery,
                      allowed_recoveries: tuple[str, ...] | list[str] = recovery.IDS) -> FrameProposal:
    """Validate a model answer into a :class:`FrameProposal`; never raises.

    Accepts a dict or JSON text inside fences/prose. Unknown ``screen`` values and unknown
    ``recovery`` ids are neutralised to ``None`` and recorded in ``validation_errors``; invalid
    fields are dropped rather than trusted. A non-object answer returns a zero-confidence
    proposal naming the failure.
    """
    try:
        obj: Any
        if isinstance(raw, dict):
            obj = raw
        elif isinstance(raw, str):
            obj = vision.extract_json(raw)
        else:
            return _failure(f"proposal is not a dict or JSON string ({type(raw).__name__})")
        if not isinstance(obj, dict):
            return _failure("malformed proposal: answer is not a JSON object")
        errors: list[str] = []
        known = {str(s) for s in (getattr(query, "known_screens", ()) or ())}
        known_folded = {s.strip().upper(): s for s in known}

        raw_screen = _text(obj.get("screen"))
        screen: str | None = None
        if raw_screen is not None:
            if raw_screen in known:
                screen = raw_screen
            elif raw_screen.upper() in known_folded:
                screen = known_folded[raw_screen.upper()]
            elif raw_screen.upper() == "UNKNOWN":
                screen = None
            else:
                errors.append(f"unknown screen: {raw_screen}")

        novel = obj.get("novel")
        if isinstance(novel, dict):
            hazards = novel.get("hazards") or []
            if isinstance(hazards, str):
                hazards = [hazards]
            novel = {
                "summary": str(novel.get("summary") or ""),
                "kind": str(novel.get("kind") or "other"),
                "hazards": [str(h) for h in hazards if str(h).strip()][:8],
            }
        elif novel is not None:
            errors.append("novel is not an object")
            novel = None

        confidence_raw = obj.get("confidence", 0.0)
        try:
            confidence = float(confidence_raw)
            if confidence != confidence:      # NaN
                raise ValueError("nan")
            confidence = max(0.0, min(1.0, confidence))
        except (TypeError, ValueError):
            errors.append(f"invalid confidence: {confidence_raw!r}")
            confidence = 0.0

        options: list[dict] = []
        raw_options = obj.get("options") or []
        if not isinstance(raw_options, (list, tuple)):
            errors.append("options is not a list")
            raw_options = []
        for item in raw_options:
            if not isinstance(item, dict):
                continue
            label = _text(item.get("label"))
            if not label:
                continue
            entry: dict[str, Any] = {"label": label}
            box = _box(item.get("box"))
            if box is not None:
                entry["box"] = box
            options.append(entry)

        selected = _text(obj.get("selected"))

        raw_recovery = _text(obj.get("recovery"))
        allowed = {str(r) for r in (allowed_recoveries or recovery.IDS)}
        allowed &= set(recovery.IDS)
        recovery_id: str | None = None
        if raw_recovery is not None:
            if raw_recovery in allowed:
                recovery_id = raw_recovery
            else:
                errors.append(f"unknown recovery: {raw_recovery}")

        reason = str(obj.get("reason") or "")
        if not reason and errors:
            reason = "; ".join(errors)
        evidence_raw = obj.get("evidence") or []
        if isinstance(evidence_raw, str):
            evidence_raw = [evidence_raw]
        evidence = tuple(str(item) for item in evidence_raw if str(item).strip())[:12] \
            if isinstance(evidence_raw, (list, tuple)) else ()

        if screen is None and novel is None and recovery_id is None and not reason and not errors:
            errors.append("empty proposal: no screen, novel, recovery or reason")
        return FrameProposal(
            screen=screen, novel=novel, confidence=confidence, options=tuple(options),
            selected=selected, recovery=recovery_id, reason=reason, evidence=evidence,
            validation_errors=tuple(errors),
        )
    except Exception as exc:                  # noqa: BLE001 - validation must never raise
        return _failure(f"validation error: {type(exc).__name__}: {exc}")


class VLMAdapter:
    """Budgeted structured VLM calls over ``vision.structured_call_usage``.

    ``call_fn`` is an offline test seam with signature ``(query, png, crop_pngs, timeout)``
    returning a 3- or 4-tuple like ``structured_call_usage``; production passes ``None``.
    Every call (including a skipped/refused/failed one) emits one ``model_call`` trace event
    when a trace writer is supplied.
    """

    def __init__(self, trace: Any = None, *, budget_usd: float | None = None,
                 max_calls: int | None = None, timeout_s: float | None = None,
                 backend: str | None = None, call_fn: Callable[..., Any] | None = None,
                 env: Any = None, ledger: RunLedger | None = None):
        self.trace = trace
        self._env = env
        self.ledger = ledger if ledger is not None else RunLedger()
        def env_value(name: str, default: str | None = None) -> str | None:
            return vision._env_value(env, name, default)

        if backend is None:
            try:
                self.backend = vision.structured_backend(env)
            except ValueError:
                self.backend = "none"
        else:
            self.backend = backend
        if budget_usd is None:
            raw = env_value(vision.ENV_VLM_BUDGET_USD, "")
            try:
                budget_usd = float(raw) if raw else DEFAULT_BUDGET_USD
            except ValueError:
                budget_usd = DEFAULT_BUDGET_USD
        if max_calls is None:
            raw = env_value(vision.ENV_VLM_MAX_CALLS, "")
            try:
                max_calls = int(raw) if raw else DEFAULT_MAX_CALLS
            except ValueError:
                max_calls = DEFAULT_MAX_CALLS
        self.budget_usd = max(0.0, float(budget_usd))
        self.max_calls = max(0, int(max_calls))
        if timeout_s is None:
            timeout_s = vision.structured_timeout(self.backend, env)
        self.timeout_s = float(timeout_s)
        self.call_fn = call_fn

    @property
    def calls(self) -> int:
        return int(self.ledger.calls)

    @calls.setter
    def calls(self, value: int) -> None:
        self.ledger.calls = max(0, int(value))

    @property
    def spent_usd(self) -> float:
        return float(self.ledger.spent_usd)

    @spent_usd.setter
    def spent_usd(self, value: float) -> None:
        self.ledger.spent_usd = max(0.0, float(value))

    # ------------------------------------------------------------------ budget
    def provider_model(self) -> tuple[str, str]:
        spec = self.backend or "none"
        if spec.lower() == "none" or ":" not in spec:
            return "none", spec
        provider, model = spec.split(":", 1)
        return provider.strip().lower(), model.strip()

    def budget_left(self) -> float:
        return max(0.0, self.budget_usd - self.spent_usd)

    def _preflight_charge(self, provider: str) -> tuple[float | None, str]:
        """Worst-case USD cost bound of one cloud call, or a refusal reason."""
        provider = str(provider or "").split(":", 1)[0].strip().lower()
        if provider == "ollama":
            return 0.0, "ok"
        if provider not in vision.CLOUD_PROVIDERS:
            return None, f"unapproved_route: {provider or 'unknown'} is not a local or Go route"
        if trace_mod.estimate_cost_usd(provider, 1, 1) is None:
            return None, (f"unpriced_paid_route: {provider} has no price table; "
                          "a budget cannot bound it, so it is refused")
        bound = trace_mod.estimate_cost_usd(provider, MAX_CLOUD_INPUT_TOKENS,
                                            MAX_OUTPUT_TOKENS)
        if bound is None:
            return None, f"unpriced_paid_route: {provider} price is unknown"
        return float(bound), "ok"

    def can_call(self) -> tuple[bool, str]:
        """``(allowed, reason)`` from the local budget/call/cloud/preflight gates (no network)."""
        provider, _model = self.provider_model()
        if provider == "none":
            return False, "no_backend: MU_PILOT_VLM is none"
        if self.calls >= self.max_calls:
            return False, f"max_calls_reached: {self.max_calls}"
        if self.budget_usd <= 0 or (self.spent_usd >= self.budget_usd and self.spent_usd > 0):
            return False, f"budget_exhausted: ${self.spent_usd:.4f} of ${self.budget_usd:.2f}"
        if provider in vision.CLOUD_PROVIDERS and not vision.cloud_allowed(self._env):
            return False, "cloud_disabled: MU_PILOT_VLM_CLOUD=0"
        charge, why = self._preflight_charge(provider)
        if charge is None:
            return False, why
        if charge > 0 and charge > self.budget_left() + 1e-12:
            return False, (f"budget_preflight_exceeded: worst-case ${charge:.4f} exceeds "
                           f"${self.budget_left():.4f} remaining")
        return True, "ok"

    def snapshot(self) -> dict:
        provider, model = self.provider_model()
        return {
            "backend": self.backend, "provider": provider, "model": model,
            "calls": self.calls, "max_calls": self.max_calls,
            "spent_usd": round(self.spent_usd, 8), "budget_usd": self.budget_usd,
            "budget_left_usd": round(self.budget_left(), 8),
            "timeout_s": self.timeout_s,
        }

    # ------------------------------------------------------------------ call
    def _emit(self, query: FrameQuery | None, **fields: Any) -> None:
        if self.trace is None:
            return
        try:
            fields.setdefault("task", getattr(query, "task", None))
            self.trace.model_call(**fields)
        except Exception:                     # noqa: BLE001 - tracing never breaks a call
            pass

    def _conservative_charge(self, provider: str) -> float:
        """Cost charged when a cloud call's usage is missing/unknown (never treat as $0)."""
        provider = str(provider or "").split(":", 1)[0].strip().lower()
        if provider == "ollama":
            return 0.0
        bound = trace_mod.estimate_cost_usd(provider, MAX_CLOUD_INPUT_TOKENS,
                                            MAX_OUTPUT_TOKENS)
        if bound is not None:
            return float(bound)
        return float(self.budget_usd) if self.budget_usd > 0 else 0.0

    def describe(self, query: FrameQuery, png: str | Any = None,
                 crop_pngs: Any = None) -> VLMResult:
        """Call the structured backend once and return a validated :class:`VLMResult`."""
        provider, model = self.provider_model()
        spec = self.backend or "none"
        frame_id = None
        try:
            ctx = getattr(query, "context", None) or {}
            frame_id = ctx.get("frame_id") if isinstance(ctx, dict) else None
        except Exception:                     # noqa: BLE001
            frame_id = None
        crop_names = [str(c.get("name")) if isinstance(c, dict) else str(c)
                      for c in (getattr(query, "crops", ()) or ())]
        ok, reason = self.can_call()
        if not ok:
            self._emit(query, provider=provider, model=spec, prompt_id=PROMPT_ID,
                       seconds=0.0, input_tokens=None, output_tokens=None,
                       cost_usd=None, frame_id=frame_id, crop=crop_names, proposal=None,
                       error=reason)
            return VLMResult(proposal=None, model=spec, seconds=0.0, error=reason)

        self.ledger.calls += 1
        usage: dict = {}
        try:
            if self.call_fn is not None:
                raw = self.call_fn(query, png, crop_pngs, self.timeout_s)
                if isinstance(raw, VLMResult):
                    used_provider = str(raw.model or spec).split(":", 1)[0].strip().lower()
                    raw_cost = raw.cost_usd
                    if raw_cost is None:
                        raw_cost = self._conservative_charge(used_provider)
                    if raw_cost:
                        self.ledger.spent_usd += float(raw_cost)
                    self._emit(query, provider=used_provider, model=raw.model or spec,
                               prompt_id=PROMPT_ID, seconds=raw.seconds,
                               input_tokens=raw.input_tokens, output_tokens=raw.output_tokens,
                               cost_usd=raw_cost, frame_id=frame_id, crop=crop_names,
                               proposal=_proposal_trace(raw.proposal),
                               accepted=bool(raw.proposal and raw.proposal.confidence > 0),
                               validation_errors=list(raw.proposal.validation_errors)
                               if raw.proposal else [],
                               error=raw.error)
                    return raw
                if isinstance(raw, tuple):
                    if len(raw) >= 4:
                        text, seconds, used_spec, usage = raw[0], float(raw[1]), raw[2], raw[3] or {}
                    else:
                        text, seconds, used_spec = raw[0], float(raw[1]), raw[2]
                        usage = {}
                else:
                    text, seconds, used_spec = str(raw), 0.0, spec
            else:
                text, seconds, used_spec, usage = vision.structured_call_usage(
                    query, png, crop_pngs, self.timeout_s, backend=self.backend, env=self._env)
                seconds = float(seconds)
        except Exception as exc:  # noqa: BLE001 - VisionUnavailable/ValueError/etc. -> result
            error = str(exc) if isinstance(exc, vision.VisionUnavailable) else \
                f"{type(exc).__name__}: {exc}"
            self._emit(query, provider=provider, model=spec, prompt_id=PROMPT_ID,
                       seconds=0.0, input_tokens=None, output_tokens=None, cost_usd=None,
                       frame_id=frame_id, crop=crop_names, proposal=None, error=error)
            return VLMResult(proposal=None, model=spec, seconds=0.0, error=error)

        raw_text = text if isinstance(text, str) else str(text)
        in_tok = usage.get("input_tokens") if isinstance(usage, dict) else None
        out_tok = usage.get("output_tokens") if isinstance(usage, dict) else None
        used_provider = str(used_spec or spec).split(":", 1)[0].strip().lower()
        cost = trace_mod.estimate_cost_usd(used_provider, in_tok, out_tok)
        if used_provider in vision.CLOUD_PROVIDERS and (
                in_tok is None or out_tok is None or cost is None):
            cost = self._conservative_charge(used_provider)
        if cost is not None:
            self.ledger.spent_usd += float(cost)
        proposal = validate_proposal(text, query)
        self._emit(query, provider=used_provider, model=str(used_spec or spec),
                   prompt_id=PROMPT_ID, seconds=round(seconds, 4), input_tokens=in_tok,
                   output_tokens=out_tok, cost_usd=cost, frame_id=frame_id,
                   crop=crop_names, proposal=_proposal_trace(proposal, raw_text),
                   accepted=proposal.confidence > 0,
                   validation_errors=list(proposal.validation_errors))
        return VLMResult(proposal=proposal, model=str(used_spec or spec), seconds=seconds,
                         input_tokens=in_tok, output_tokens=out_tok, cost_usd=cost, error=None)
