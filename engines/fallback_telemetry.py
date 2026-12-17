"""
Template-fallback telemetry (T-17 revisit, board M-5374).

Every short-call site keeps its guaranteed non-empty reply by falling back to a template when the model
misses its budget, fails a fact/style check, or is not configured. T-17 asked for those fallbacks to be a
visible failure signal, not only an invisible quality floor: this module records each one as one structured
stdout line (`[fallback] {json}`) and keeps process-local counters a diagnostic or test can read.

`placeholder_opening` marks the fallbacks that show up as a visible placeholder opening: the first line of a
conversation (no prior counterpart line) or the known canned GM opening wording. It is a signal only; nothing
here changes a reply, writes a database, or calls a model.
"""
import json
import re
import threading

# The canned GM opening lines a fallback can show before anyone has said anything (M-999 / P8-10 §9.7; the
# `gm_talk.template` OPEN_TALKS line and its generic default). Speaker-prefixed ("Terry Fontenot: …") is the
# stored form; compare the body with the prefix stripped.
PLACEHOLDER_OPENINGS = (
    "i'm listening. what did you have in mind?",
    "let's talk.",
)
_SPEAKER_PREFIX = re.compile(r"^[^:\n]{1,80}:\s*")
_WS = re.compile(r"\s+")

_lock = threading.Lock()
_counts = {}                       # site -> {"template": n, "placeholder_opening": n, "model_attempted": n}


def _body(text):
    body = _SPEAKER_PREFIX.sub("", str(text or "").strip(), count=1)
    return _WS.sub(" ", body).strip().lower()


def placeholder_opening_text(text):
    """True when `text` is one of the known canned opening placeholders (speaker prefix ignored)."""
    body = _body(text)
    return bool(body) and any(body == phrase or body.endswith(" " + phrase) or body == phrase.rstrip(".")
                              for phrase in PLACEHOLDER_OPENINGS)


def is_placeholder_opening(text=None, *, first_line=False):
    """A visible placeholder opening: the counterpart's first line (`first_line`) or the canned wording."""
    return bool(first_line or placeholder_opening_text(text))


def record(site, *, reason=None, kind=None, intent=None, placeholder_opening=False, model_attempted=True,
           retries=0, elapsed_s=None, budget_s=None, **extra):
    """Record one template fallback; returns the event dict (never raises into the reply path).

    One JSON line on stdout: `[fallback] {"budget_s":10.0,"elapsed_s":0.123,"event":"template_fallback",...}`.
    `placeholder_opening` is the visible-opening failure flag; `model_attempted` is False for a deliberate
    template-only call (no llm configured, `MU_INBOX_LLM=0`, `no model`), so a share can separate the two.
    """
    event = {"event": "template_fallback", "source": "TEMPLATE", "site": str(site), "reason": str(reason or ""),
             "placeholder_opening": bool(placeholder_opening), "model_attempted": bool(model_attempted),
             "retries": int(retries)}
    if kind is not None:
        event["kind"] = str(kind)
    if intent is not None:
        event["intent"] = str(intent)
    if elapsed_s is not None:
        event["elapsed_s"] = round(float(elapsed_s), 3)
    if budget_s is not None:
        event["budget_s"] = round(float(budget_s), 3)
    for key, value in (extra or {}).items():
        if value is not None:
            event[key] = value
    try:
        with _lock:
            slot = _counts.setdefault(event["site"], {"template": 0, "placeholder_opening": 0,
                                                      "model_attempted": 0, "reasons": {}})
            slot["template"] += 1
            if event["placeholder_opening"]:
                slot["placeholder_opening"] += 1
            if event["model_attempted"]:
                slot["model_attempted"] += 1
            why = event["reason"] or "unspecified"
            slot["reasons"][why] = slot["reasons"].get(why, 0) + 1
    except Exception:       # noqa: BLE001 - telemetry never breaks the reply path
        pass
    try:
        print("[fallback] " + json.dumps(event, sort_keys=True, separators=(",", ":"), default=str), flush=True)
    except Exception:       # noqa: BLE001 - a closed stdout never loses a reply
        pass
    return event


def snapshot():
    """A copy of the process-local fallback counters (for diagnostics and tests)."""
    with _lock:
        return {site: dict(values, reasons=dict(values.get("reasons") or {})) for site, values in _counts.items()}


def reset():
    """Clear the process-local counters (tests only)."""
    with _lock:
        _counts.clear()
