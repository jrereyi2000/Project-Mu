"""Optional cheap planner/tool-caller producing a frozen `mu.evidence_pack/v1` (U2, Arm C).

The planner receives only a compact dossier outline, the article assignment and the schemas
of an allow-listed set of read-only tools. It never sees persona prose, never writes article
text, and its bounded follow-up calls are validated, compacted (A2) and cached (C4). Any
failure is recorded as `planner_failed` and never raises into the writer.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import inspect
import json
import os
import time

from newsroom.run_context import article_run_context
from newsroom.tool_loop.compaction import compact_tool_result
from newsroom.tool_loop.openai_loop import build_default_client, run_openai_tool_loop

EVIDENCE_PACK_SCHEMA_VERSION = "mu.evidence_pack/v1"
PLANNER_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "planner.json")

DEFAULT_CONFIG = {
    "version": "v1",
    "max_calls": 8,
    "max_steps": 4,
    "max_chars": 60000,
    "planner_model_env": "DOSSIER_PLANNER_MODEL",
    "default_planner_model": "deepseek-v4.1-flash",
    "label": "dossier_planner",
    "tool_budget_chars": 8000,
}

PLANNER_SYSTEM_INSTRUCTION = (
    "You are a narrow research planner for a football newsroom. You do not write article prose and "
    "you never adopt a persona voice. You receive a frozen evidence dossier outline, the article "
    "assignment, and a small allow-list of read-only database tools. Call only those tools, only to "
    "fill explicit missing entries, gaps or omitted rows in the dossier, within the hard call cap. "
    "Never invent facts. When you have enough evidence (or no useful call remains), finish without "
    "calling more tools by replying with a one-line note of what remains missing."
)


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def load_planner_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(PLANNER_CONFIG_PATH, encoding="utf-8") as handle:
            cfg.update(json.load(handle) or {})
    except Exception:
        pass
    return cfg


def planner_model_default(cfg: dict | None = None) -> str:
    cfg = cfg or load_planner_config()
    env_name = cfg.get("planner_model_env") or "DOSSIER_PLANNER_MODEL"
    return os.environ.get(env_name) or cfg.get("default_planner_model") or "deepseek-v4.1-flash"


def dossier_outline(dossier: dict) -> dict:
    """Small planner-safe view of the dossier: ids, statuses, cards, labels, gaps — no prose."""
    sections = []
    for section in dossier.get("sections") or []:
        cards = list(section.get("cards") or [])
        sections.append({
            "id": section.get("id"),
            "title": section.get("title"),
            "status": section.get("status"),
            "source_tool": (section.get("source") or {}).get("tool"),
            "cards": cards[:12],
            "labels": section.get("labels") or {},
            "omissions": section.get("omissions"),
            "detail": section.get("detail"),
        })
    return {
        "schema_version": dossier.get("schema_version"),
        "dossier_id": dossier.get("dossier_id"),
        "article_type": dossier.get("article_type"),
        "slot": dossier.get("slot"),
        "subject": dossier.get("subject"),
        "publication_horizon": dossier.get("publication_horizon"),
        "freshness": dossier.get("freshness"),
        "template": dossier.get("template"),
        "sections": sections,
        "missing": dossier.get("missing") or [],
        "source_conflicts": dossier.get("source_conflicts") or [],
    }


def _planner_prompt(dossier: dict, task_instruction: str, tool_names: list[str], cfg: dict) -> str:
    outline = dossier_outline(dossier)
    gaps = []
    for item in outline.get("missing") or []:
        gaps.append(f"- missing section {item.get('section')}: {item.get('reason')}")
    for section in outline.get("sections") or []:
        if section.get("omissions"):
            gaps.append(f"- omitted rows in {section.get('id')}: {json.dumps(section['omissions'], sort_keys=True)}")
    return (
        "DOSSIER OUTLINE (JSON, planner-safe):\n"
        + json.dumps(outline, indent=1, ensure_ascii=False)
        + "\n\nARTICLE ASSIGNMENT (no persona voice):\n" + (task_instruction or "")[:12000]
        + "\n\nALLOWED FOLLOW-UP TOOLS (only these; hard cap "
        + f"{int(cfg.get('max_calls', 8))} calls / {int(cfg.get('max_steps', 4))} steps):\n- "
        + "\n- ".join(tool_names)
        + "\n\nEXPLICIT GAPS:\n" + ("\n".join(gaps) if gaps else "- none reported; only call a tool for a concrete gap")
        + "\n\nReply only with tool calls or a one-line note. Do not write article prose."
    )


def _resolve_callables(tool_names: list[str], tool_callables: dict | None) -> tuple[dict, str | None]:
    from newsroom.tool_loop.tool_cache import READ_ONLY_TOOLS
    callables = {}
    for name in tool_names:
        if name not in READ_ONLY_TOOLS:
            return {}, f"tool {name!r} is not in the read-only allow-list"
        fn = (tool_callables or {}).get(name)
        if fn is None:
            try:
                from newsroom import db_tools
                fn = getattr(db_tools, name, None)
            except Exception:
                fn = None
            if fn is None:
                try:
                    from newsroom import fantasy_tools
                    fn = getattr(fantasy_tools, name, None)
                except Exception:
                    fn = None
        if fn is None:
            return {}, f"unknown tool {name!r}"
        callables[name] = getattr(fn, "func", fn)
    return callables, None


def _pack_id(pack: dict) -> str:
    payload = copy.deepcopy(pack)
    payload.pop("pack_id", None)
    payload.pop("stats", None)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def build_evidence_pack(
    *,
    dossier: dict,
    task_instruction: str,
    season: int,
    week: int,
    planner_model: str | None = None,
    tool_names: list[str] | None = None,
    cache=None,
    max_calls: int | None = None,
    max_steps: int | None = None,
    max_chars: int | None = None,
    client=None,
    tool_callables: dict | None = None,
    provider: str = "opencode-go",
) -> dict:
    """Run the bounded planner loop and return a frozen `mu.evidence_pack/v1` (never raises)."""
    cfg = load_planner_config()
    started = time.perf_counter()
    model = planner_model or planner_model_default(cfg)
    calls_cap = int(max_calls if max_calls is not None else cfg.get("max_calls", 8))
    steps_cap = int(max_steps if max_steps is not None else cfg.get("max_steps", 4))
    chars_cap = int(max_chars if max_chars is not None else cfg.get("max_chars", 60000))
    budget_chars = int(cfg.get("tool_budget_chars", 8000))
    allowed_names = list(tool_names or [])
    calls: list[dict] = []
    sections_added: list[str] = []
    stats = {
        "calls": 0, "steps": 0, "planner_input_tokens": 0, "planner_output_tokens": 0,
        "planner_list_cost_usd": 0.0, "planner_allowance_usd": 0.0,
        "planner_ms": 0, "cache_hits": 0,
    }
    error_text = None
    planner_failed = False
    chars_used = 0

    def finish() -> dict:
        nonlocal stats
        stats["calls"] = len(calls)
        stats["planner_ms"] = round((time.perf_counter() - started) * 1000, 2)
        base_sections = {
            (s.get("source") or {}).get("tool"): s.get("id") for s in (dossier.get("sections") or [])
        }
        dedup_added = []
        for name in [c.get("tool") for c in calls if c.get("status") == "ok"]:
            sid = base_sections.get(name) or name
            if sid not in dedup_added:
                dedup_added.append(sid)
        missing = [
            {"fact": item.get("section"), "why": item.get("reason")}
            for item in (dossier.get("missing") or [])
        ]
        pack = {
            "schema_version": EVIDENCE_PACK_SCHEMA_VERSION,
            "base_dossier_id": dossier.get("dossier_id"),
            "planner_model": model,
            "calls": calls,
            "sections_added": dedup_added,
            "missing": missing,
            "stats": stats,
            "sterile": True,
            "planner_failed": bool(planner_failed),
        }
        if error_text:
            pack["error"] = error_text
        pack["pack_id"] = _pack_id(pack)
        return pack

    if not allowed_names:
        planner_failed = True
        error_text = "no allowed planner tools configured"
        return finish()

    callables, resolve_error = _resolve_callables(allowed_names, tool_callables)
    if resolve_error:
        planner_failed = True
        error_text = resolve_error
        return finish()

    hits_before = cache.stats().get("hits", 0) if cache is not None else 0
    recorded_attempts = 0

    def make_wrapper(name: str, inner):
        sig = None
        try:
            sig = inspect.signature(inner)
        except Exception:
            sig = None

        @functools.wraps(inner)
        def wrapper(**kwargs):
            nonlocal recorded_attempts, chars_used
            recorded_attempts += 1
            if len([c for c in calls if c.get("status") == "ok"]) >= calls_cap:
                text = f"Tool Error: planner call cap ({calls_cap}) reached; finish with what you have."
                calls.append({"tool": name, "args": kwargs, "status": "error", "chars": len(text),
                              "text": text, "error": text})
                return text
            if sig is not None:
                try:
                    sig.bind(**kwargs)
                except TypeError as exc:
                    text = f"Tool Error: invalid arguments for {name}: {exc}"
                    calls.append({"tool": name, "args": kwargs, "status": "error", "chars": len(text),
                                  "text": text, "error": text})
                    return text
            try:
                if cache is not None:
                    raw = cache.get_or_call(name, inner, **kwargs)
                else:
                    raw = inner(**kwargs)
                raw_text = "" if raw is None else str(raw)
                if raw_text.lstrip().startswith(("Error:", "Tool Error:")):
                    status, err = "error", raw_text
                else:
                    status, err = "ok", None
            except Exception as exc:  # noqa: BLE001 - planner errors never raise
                raw_text = f"Tool Error: {exc}"
                status, err = "error", str(exc)
            remaining = max(0, chars_cap - chars_used)
            allowance = min(budget_chars, remaining) if remaining > 0 else 1
            text, meta = compact_tool_result(name, raw_text, budget_chars=allowance)
            if remaining <= 0 and not meta["shortened"]:
                text = "[PACK MAX_CHARS REACHED: no room for further tool text; finish from the dossier.]"
                meta = dict(meta, shortened=True, sent_chars=len(text), omitted_chars=len(raw_text))
            chars_used += len(text)
            entry = {"tool": name, "args": kwargs, "status": status, "chars": len(text), "text": text}
            if err:
                entry["error"] = err
            if meta.get("omitted_chars"):
                entry["omitted_chars"] = meta["omitted_chars"]
                entry["omitted_marker"] = meta.get("marker", "")
            calls.append(entry)
            return text

        wrapper.__name__ = name
        wrapper.__qualname__ = name
        return wrapper

    wrapped = [make_wrapper(name, callables[name]) for name in allowed_names]

    try:
        with article_run_context(int(season), int(week)):
            active_client = client
            if active_client is None:
                active_client = build_default_client(provider)
            result = run_openai_tool_loop(
                active_client,
                model,
                PLANNER_SYSTEM_INSTRUCTION,
                _planner_prompt(dossier, task_instruction, allowed_names, cfg),
                tools=wrapped,
                max_steps=steps_cap,
                temperature=0.0,
                provider=provider,
                label=cfg.get("label") or "dossier_planner",
            )
        stats["steps"] = int(getattr(result, "iterations", 0) or 0)
        usage = getattr(result, "usage", None) or {}
        stats["planner_input_tokens"] = int(usage.get("input_tokens") or 0)
        stats["planner_output_tokens"] = int(usage.get("output_tokens") or 0) + int(usage.get("thinking_tokens") or 0)
        usage_calls = getattr(result, "usage_calls", None) or []
        list_cost = sum(float(c.get("list_cost_usd") or 0.0) for c in usage_calls)
        allowance = sum(float(c.get("allowance_usd") or 0.0) for c in usage_calls)
        stats["planner_list_cost_usd"] = round(list_cost, 6)
        stats["planner_allowance_usd"] = round(allowance, 6)
        if getattr(result, "error", None):
            error_text = str(result.error)
            planner_failed = True
        valid_calls = [c for c in calls if c.get("status") == "ok"]
        if not valid_calls:
            planner_failed = True
            error_text = error_text or "planner made no valid tool calls"
        if not (getattr(result, "text", "") or "").strip() and not valid_calls:
            planner_failed = True
            error_text = error_text or "planner returned no usable result"
    except Exception as exc:  # noqa: BLE001 - failure path is data, never an exception into the writer
        planner_failed = True
        error_text = f"{type(exc).__name__}: {exc}"
        stats["steps"] = stats.get("steps", 0)
    if cache is not None:
        stats["cache_hits"] = max(0, cache.stats().get("hits", 0) - hits_before)
    return finish()
