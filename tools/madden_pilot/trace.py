"""Structured per-run trace for the agentic Madden pilot (PILOT_AGENTIC_PLAN §2.1).

One JSON object per line is appended to ``<run_dir>/trace.jsonl``:

    {"v": 1, "t": <unix>, "mono": <float>, "step": <int|None>, "kind": <kind>, "data": {...}}

Every look, decision, action, expectation, guard, recovery, model call and hand-back can be
recorded here. The writer is deliberately fail-soft: a trace write can never end or alter a
pilot run, so an ``OSError`` (read-only share, disk full) is recorded once on the writer and
``event`` still returns the event dict. Values are made JSON-safe and credential-looking keys
are redacted before anything is written. Existing ``steps/``, ``keys.jsonl``, ``result.json``,
``stop.json`` and ``handback.json`` files are unchanged.

Nothing imports this module yet in the deterministic pilot: an agent/supervisor integration
passes its own ``TraceWriter`` into the new observation/agent layers.
"""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from pathlib import Path
from typing import Any

TRACE_VERSION = 1
TRACE_FILENAME = "trace.jsonl"

#: The closed set of event kinds the plan names (§2.1). A caller may still pass another kind
#: (the writer logs what it is given), but every layer in the agentic pilot uses these.
TRACE_KINDS = (
    "run_start", "look", "classify", "decision", "action", "observation", "expectation",
    "guard", "recovery", "model_call", "handback", "finish",
)

#: Keys that look like credentials and are never written to a trace. ``input_tokens`` and
#: ``output_tokens`` are token *counts*, not credentials, so only exact secret names and
#: explicit ``*_secret`` / ``*_password`` / ``*_api_key`` / ``*_token`` shapes are matched.
_SECRET_KEYS = frozenset({
    "token", "api_token", "access_token", "auth_token", "refresh_token", "jr_token",
    "secret", "client_secret", "password", "passwd", "api_key", "apikey", "authorization",
    "cookie", "cookies", "set-cookie", "x-mu-jr-token",
})
_SECRET_SUFFIXES = ("_secret", "_password", "_passwd", "_api_key", "_apikey", "_auth_token",
                    "_access_token", "_refresh_token", "_jr_token")


def trace_path(run_dir: str | Path) -> Path:
    """The trace file for a run directory (``<run_dir>/trace.jsonl``)."""
    return Path(run_dir) / TRACE_FILENAME


def _is_secret_key(key: Any) -> bool:
    name = str(key).strip().lower().replace("-", "_")
    return name in _SECRET_KEYS or name.endswith(_SECRET_SUFFIXES)


def redact(value: Any) -> Any:
    """Recursively make ``value`` JSON-safe, dropping credential-looking mapping keys."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        try:
            value = dataclasses.asdict(value)
        except Exception:                     # noqa: BLE001 - a repr never breaks a trace
            return str(value)
    if isinstance(value, dict):
        return {str(key): ("[redacted]" if _is_secret_key(key) else redact(item))
                for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact(item) for item in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError):
        return str(value)


def estimate_cost_usd(provider: str, input_tokens: int | None, output_tokens: int | None,
                      *, pricing: dict | None = None) -> float | None:
    """USD cost estimate for a model call, or None when tokens/pricing are unknown.

    Local ``ollama`` calls are free (0.0). Default cloud rates are USD per million tokens:
    DeepSeek V4.1 Flash off-peak 0.15 in / 0.60 out; OpenAI-compatible ``openai:*`` has no
    standing price table, so its cost is None unless the caller passes ``pricing`` with
    ``input_per_m`` / ``output_per_m`` (or ``provider:model`` entries).
    """
    if provider == "ollama":
        return 0.0
    rates = {"deepseek": {"input_per_m": 0.15, "output_per_m": 0.60}}
    chosen = None
    if isinstance(pricing, dict):
        chosen = pricing.get(provider)
    if chosen is None:
        chosen = rates.get(provider)
    if not isinstance(chosen, dict):
        return None
    if input_tokens is None and output_tokens is None:
        return None
    in_rate = float(chosen.get("input_per_m") or 0.0)
    out_rate = float(chosen.get("output_per_m") or 0.0)
    cost = ((input_tokens or 0) * in_rate + (output_tokens or 0) * out_rate) / 1_000_000.0
    return round(cost, 8)


class TraceWriter:
    """Append-only trace writer for one run directory.

    ``event`` never raises. A write failure is remembered once (``self.failed`` and
    ``self.failure``) and further events are still returned but not retried indefinitely.
    """

    def __init__(self, run_dir: str | Path):
        self.run_dir = Path(run_dir)
        self.path = trace_path(run_dir)
        self._step: int | None = None
        self._lock = threading.Lock()
        self.failed = False
        self.failure: str | None = None

    @property
    def step(self) -> int | None:
        return self._step

    def set_step(self, step: int | None) -> None:
        """The default ``step`` field for following events."""
        try:
            self._step = None if step is None else int(step)
        except (TypeError, ValueError):
            self._step = None

    def event(self, kind: str, /, **data: Any) -> dict:
        """Append one event and return it as a dict (even when the file write failed).

        ``kind`` is positional-only so an event's own data may carry a ``kind`` field (for
        example a decision's ``kind: "handback"``).
        """
        if "step" in data:
            step = data.pop("step")
            try:
                step = None if step is None else int(step)
            except (TypeError, ValueError):
                step = None
        else:
            step = self._step
        event = {
            "v": TRACE_VERSION,
            "t": time.time(),
            "mono": round(time.monotonic(), 6),
            "step": step,
            "kind": str(kind),
            "data": redact(data),
        }
        if self.failed:
            return event
        try:
            line = json.dumps(event, ensure_ascii=False, allow_nan=False, default=str)
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except (OSError, TypeError, ValueError) as exc:
            with self._lock:
                if not self.failed:
                    self.failed = True
                    self.failure = f"{type(exc).__name__}: {exc}"
        return event

    # -------------------------------------------------------------- typed helpers
    def look(self, **data: Any) -> dict:
        return self.event("look", **data)

    def classify(self, **data: Any) -> dict:
        return self.event("classify", **data)

    def decision(self, **data: Any) -> dict:
        return self.event("decision", **data)

    def observation(self, **data: Any) -> dict:
        return self.event("observation", **data)

    def expectation(self, **data: Any) -> dict:
        return self.event("expectation", **data)

    def guard(self, **data: Any) -> dict:
        return self.event("guard", **data)

    def recovery(self, **data: Any) -> dict:
        return self.event("recovery", **data)

    def handback(self, **data: Any) -> dict:
        return self.event("handback", **data)

    def finish(self, **data: Any) -> dict:
        return self.event("finish", **data)

    def action(self, *, decision: str = "deterministic", expected: Any = (),
               kind: str = "action", **data: Any) -> dict:
        """An action event with the decision source and the expected next state/effect."""
        return self.event(kind, decision=decision, expected=list(expected or ()), **data)

    def model_call(self, *, provider: str, model: str, prompt_id: str | None = None,
                   seconds: float | None = None, input_tokens: int | None = None,
                   output_tokens: int | None = None, cost_usd: float | None = None,
                   frame_id: str | None = None, crop: Any = None, **data: Any) -> dict:
        """A model-call event carrying the plan's §2.1 cost/latency fields."""
        if cost_usd is None:
            cost_usd = estimate_cost_usd(provider, input_tokens, output_tokens)
        return self.event("model_call", provider=provider, model=model, prompt_id=prompt_id,
                          seconds=seconds, input_tokens=input_tokens,
                          output_tokens=output_tokens, cost_usd=cost_usd,
                          frame_id=frame_id, crop=crop, **data)

    def timing(self, kind: str, timing_ms: dict | None = None, **data: Any) -> dict:
        """An event with a ``timing_ms`` block (millisecond timings, keys as given)."""
        return self.event(kind, timing_ms=dict(timing_ms or {}), **data)
