"""A2 tool-result compaction budget with explicit omission markers and expand path (Spike 5, M-5736).

WRITING_FRONTIER_RESEARCH_DEC2026.md §3.2 A2 / §5.4: verbose tool results are paid for on every
remaining turn of a writer loop, and every result is also appended to the fact-gate evidence. This
module caps a tool result at a character budget WITHOUT ever silently cutting it:

* results within budget are returned byte-identical with ``truncated: False``;
* an over-budget result keeps a head + tail and carries an explicit
  ``[RESULT TRUNCATED ...]`` marker naming the tool, kept/omitted chars, and how to get the rest;
* when a :class:`ToolResultStore` is supplied, the full raw result is stored under a deterministic
  ``call_id`` and the marker names ``expand_tool_result(call_id=..., offset=..., limit=...)`` so
  the full text can be retrieved in chunks; without a store the marker names the original tool and
  its arguments to re-call with narrower filters (an explicit recall path);
* ``meta`` records ``original_chars``, ``sent_chars``, ``omitted_chars``, ``marker``, ``call_id``
  and the ``expand`` descriptor so capture/E1 can report cuts.

The same returned text is what a writer loop shows the model and what the dispatcher appends to
its evidence blocks; ``wrap_tool_with_budget`` returns that single text and reports the same meta,
so the writer and fact gate see identical evidence and absence is never turned into contradiction.

Default-off/backward compatible: nothing in the default full writer loop calls this module. A
dispatcher/compaction integration opts in by calling ``compact_tool_result`` or wrapping tools.
"""
from __future__ import annotations

import functools
import hashlib
import inspect
import json
import threading
from collections import OrderedDict
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from langchain_core.tools import StructuredTool, tool

DEFAULT_TOOL_BUDGET_CHARS = 8000
MIN_BUDGET_CHARS = 64
DEFAULT_EXPAND_LIMIT = 4000
MAX_EXPAND_LIMIT = 20000
MAX_MARKER_ARGS_CHARS = 200
DEFAULT_TOOL_BUDGETS: Dict[str, int] = {}
TRUNCATION_MARKER_PREFIX = "[RESULT TRUNCATED"
TOOL_RESULT_BUDGET_SCHEMA_VERSION = "mu.tool_budget/v1"


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    except Exception:
        return repr(value)


def make_call_id(tool_name: str, args: Any, result: str) -> str:
    """Deterministic content-addressed id for a stored tool result (stable for offline replay)."""
    material = f"{tool_name}\0{_canonical_json(args)}\0{result}".encode("utf-8", "replace")
    return "tb-" + hashlib.sha256(material).hexdigest()[:16]


class ToolResultStore:
    """Small in-process store of full tool results for expansion after compaction.

    Keyed by ``call_id``; bounded by ``max_entries`` (oldest entries evicted first when over the
    cap). Thread-safe so parallel article workers sharing a dispatcher cannot corrupt it.
    """

    def __init__(self, max_entries: int = 512):
        try:
            value = int(max_entries)
        except (TypeError, ValueError):
            raise ValueError("max_entries must be a positive integer")
        if value <= 0:
            raise ValueError("max_entries must be a positive integer")
        self.max_entries = value
        self._entries: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._lock = threading.Lock()

    def put(self, call_id: str, tool_name: str, result: str, args: Any = None) -> Dict[str, Any]:
        text = str(result)
        entry = {
            "call_id": call_id,
            "tool": tool_name,
            "args": args if args is not None else {},
            "result": text,
            "original_chars": len(text),
        }
        with self._lock:
            self._entries[call_id] = entry
            self._entries.move_to_end(call_id)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
        return entry

    def get(self, call_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            entry = self._entries.get(call_id)
            if entry is not None:
                self._entries.move_to_end(call_id)
            return dict(entry) if entry is not None else None

    def info(self, call_id: str) -> Optional[Dict[str, Any]]:
        entry = self.get(call_id)
        if entry is None:
            return None
        return {k: entry[k] for k in ("call_id", "tool", "args", "original_chars")}

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_DEFAULT_STORE = ToolResultStore()


def default_store() -> ToolResultStore:
    """Return the process-wide store used by the ``expand_tool_result`` tool."""
    return _DEFAULT_STORE


def reset_default_store() -> None:
    """Clear the process-wide store (tests / new weekly run)."""
    _DEFAULT_STORE.clear()


def resolve_budget_chars(
    tool_name: str,
    budget_chars: Optional[int] = None,
    per_tool_budgets: Optional[Mapping[str, int]] = None,
) -> int:
    """Budget for ``tool_name``: explicit arg > per-tool override > module default."""
    if budget_chars is not None:
        value = budget_chars
    elif per_tool_budgets and tool_name in per_tool_budgets:
        value = per_tool_budgets[tool_name]
    elif tool_name in DEFAULT_TOOL_BUDGETS:
        value = DEFAULT_TOOL_BUDGETS[tool_name]
    else:
        value = DEFAULT_TOOL_BUDGET_CHARS
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = DEFAULT_TOOL_BUDGET_CHARS
    return max(value, MIN_BUDGET_CHARS)


def _marker_text(
    tool_name: str,
    *,
    kept_chars: int,
    original_chars: int,
    omitted_chars: int,
    call_id: str,
    store: Optional[ToolResultStore],
    args: Any,
) -> str:
    if store is not None:
        expand_hint = (
            f'Expand with expand_tool_result(call_id="{call_id}", offset=0, limit={DEFAULT_EXPAND_LIMIT})'
        )
    else:
        args_repr = _canonical_json(args) if args is not None else "{}"
        if len(args_repr) > MAX_MARKER_ARGS_CHARS:
            args_repr = args_repr[:MAX_MARKER_ARGS_CHARS - 3] + "..."
        expand_hint = (
            f"Re-call {tool_name} with narrower filters to retrieve the rest (args={args_repr})"
        )
    return (
        f"\n{TRUNCATION_MARKER_PREFIX} — PARTIAL RESULT: {tool_name} returned {original_chars} chars; "
        f"showing {kept_chars}, omitting {omitted_chars}. {expand_hint}. "
        f"Do not infer omitted facts or contradictions.]\n"
    )


def _is_bundle_payload(original: str) -> Optional[Dict[str, Any]]:
    """Parse a ``mu.research_bundle/v1`` JSON result, or return None."""
    if not original.startswith("{"):
        return None
    try:
        parsed = json.loads(original)
    except Exception:
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("data"), dict):
        return None
    if not str(parsed.get("version") or "").startswith("mu.research_bundle/"):
        return None
    return parsed


def _section_marker_text(
    tool_name: str, key: str, *, original_chars: int, kept_chars: int, omitted_chars: int,
    section_id: str, store: Optional[ToolResultStore],
) -> str:
    if store is not None:
        hint = f'Expand with expand_tool_result(call_id="{section_id}", offset=0, limit={DEFAULT_EXPAND_LIMIT})'
    else:
        hint = f'Re-call {tool_name} with narrower arguments (section="{key}", call_id={section_id})'
    return (
        f"{TRUNCATION_MARKER_PREFIX} — PARTIAL RESULT: {tool_name}[{key}] returned {original_chars} chars; "
        f"showing {kept_chars}, omitting {omitted_chars}. {hint}. "
        f"Do not infer omitted facts or contradictions.]"
    )


def _render_bundle_section(
    tool_name: str,
    key: str,
    value: Any,
    section_text: str,
    share: int,
    *,
    args: Any,
    store: Optional[ToolResultStore],
) -> Tuple[Any, Dict[str, Any]]:
    original_chars = len(section_text)
    if original_chars <= share:
        return value, {
            "original_chars": original_chars, "kept_chars": original_chars,
            "omitted_chars": 0, "call_id": None, "truncated": False,
        }
    section_id = make_call_id(f"{tool_name}#{key}", args, section_text)

    def make_marker(kept_chars: int) -> str:
        omitted = original_chars - kept_chars
        hint = (
            f'expand_tool_result(call_id="{section_id}")' if store is not None
            else f're-call {tool_name} with narrower arguments (section="{key}")'
        )
        if share < 400:
            # Very tight budgets: keep the marker short enough that the section object can fit;
            # the object's call_id names the exact expansion target.
            return f"{TRUNCATION_MARKER_PREFIX} — partial]"
        return (
            f"{TRUNCATION_MARKER_PREFIX} — PARTIAL RESULT: {tool_name}[{key}] returned {original_chars} chars; "
            f"showing {kept_chars}, omitting {omitted}. {hint}. "
            f"Do not infer omitted facts or contradictions.]"
        )

    # Leave a section whole when its marker would be longer than the section itself: replacing a
    # tiny payload with a marker object makes the result longer and wastes budget.
    minimal_obj = {"__truncated__": True, "call_id": section_id, "marker": make_marker(0)}
    minimal_size = len(json.dumps(minimal_obj, separators=(",", ":"), ensure_ascii=False))
    if original_chars <= minimal_size:
        return value, {
            "original_chars": original_chars, "kept_chars": original_chars,
            "omitted_chars": 0, "call_id": None, "truncated": False,
        }

    kept = max(0, min(original_chars - 1, share - 220))
    marker = make_marker(kept)
    for _ in range(8):
        marker = make_marker(kept)
        if kept <= 0:
            break
        if kept + len(marker) <= max(share, minimal_size):
            break
        new_kept = max(0, kept - (kept + len(marker) - max(share, minimal_size)))
        if new_kept == kept:
            break
        kept = new_kept
    obj: Dict[str, Any] = {
        "__truncated__": True,
        "call_id": section_id,
        "original_chars": original_chars,
        "kept_chars": kept,
        "omitted_chars": original_chars - kept,
        "marker": marker,
    }
    if kept:
        head_len = max(1, (kept * 2) // 3)
        tail_len = kept - head_len
        preview = section_text[:head_len] + (section_text[-tail_len:] if tail_len else "")
        obj["text"] = preview
    if share < 400:
        # Below the normal budget, drop optional object fields so the key + call_id fit; the
        # expansion metadata still lives in meta["section_truncation"].
        obj = {"__truncated__": True, "call_id": section_id, "marker": marker}
        if kept:
            obj["text"] = preview
    if store is not None:
        store.put(section_id, f"{tool_name}:{key}", section_text, args={"section": key})
    return obj, {
        "original_chars": original_chars, "kept_chars": kept,
        "omitted_chars": original_chars - kept, "call_id": section_id, "truncated": True,
    }


def _compact_bundle_result(
    tool_name: str,
    original: str,
    parsed: Dict[str, Any],
    budget: int,
    *,
    cid: str,
    args: Any,
    store: Optional[ToolResultStore],
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Section-wise compaction of an A1 research bundle: valid JSON, every data key kept.

    A bundle is one tool result holding 4-5 payloads. Generic head/tail cutting removes whole
    sections and leaves invalid JSON at the default 8,000-char budget, so each over-budget section
    is replaced by an explicit marker object with its own call_id (expandable from the store) while
    the bundle stays parseable and every data key remains present. The result stays valid JSON down
    to the minimum that holds the ledger plus one short marker per key; below that minimum (about
    1,000-1,200 chars for a full real bundle) the generic head/tail fallback is used and documented.
    """
    original_chars = len(original)
    data = parsed["data"]
    section_texts = {
        key: json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        for key, value in data.items()
    }
    envelope = {k: v for k, v in parsed.items() if k != "data"}
    max_section = max((len(t) for t in section_texts.values()), default=0)
    summary_marker = (
        f"{TRUNCATION_MARKER_PREFIX} — PARTIAL RESULT: {tool_name} bundle; see section call_id/marker."
    )

    def build(share: int) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
        new_data: Dict[str, Any] = {}
        infos: Dict[str, Dict[str, Any]] = {}
        for key, value in data.items():
            rendered, info = _render_bundle_section(
                tool_name, key, value, section_texts[key], share, args=args, store=store,
            )
            new_data[key] = rendered
            infos[key] = info
        payload = dict(envelope)
        payload["truncation_marker"] = summary_marker
        payload["data"] = new_data
        return payload, infos

    def serialise(payload: Dict[str, Any]) -> str:
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    # Without storing sections during the binary search (store.set default overwrites same ids).
    lo, hi = 0, max_section
    best_payload = None
    best_infos = None
    while lo <= hi:
        mid = (lo + hi) // 2
        payload, infos = build(mid)
        if len(serialise(payload)) <= budget:
            best_payload, best_infos = payload, infos
            lo = mid + 1
        else:
            hi = mid - 1
    if best_payload is None:
        payload, infos = build(0)
        if len(serialise(payload)) > budget:
            return None
        best_payload, best_infos = payload, infos
    text = serialise(best_payload)
    if len(text) >= original_chars:
        return None
    if store is not None:
        store.put(cid, tool_name, original, args)
    truncated_keys = [k for k, info in best_infos.items() if info["truncated"]]
    omitted = sum(info["omitted_chars"] for info in best_infos.values())
    meta = {
        "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
        "tool": tool_name,
        "args": args if args is not None else {},
        "original_chars": original_chars,
        "sent_chars": len(text),
        "kept_chars": original_chars - omitted,
        "omitted_chars": omitted,
        "budget_chars": budget,
        "truncated": True,
        "shortened": True,
        "marker": summary_marker,
        "call_id": cid,
        "expand": (
            {"kind": "store", "call_id": cid, "tool": tool_name, "args": args if args is not None else {}}
            if store is not None else
            {"kind": "recall", "call_id": cid, "tool": tool_name, "args": args if args is not None else {}}
        ),
        "truncated_sections": truncated_keys,
        "sections_truncated_count": len(truncated_keys),
        "section_truncation": best_infos,
    }
    return text, meta


def compact_tool_result(
    tool_name: str,
    result: Any,
    *,
    args: Any = None,
    budget_chars: Optional[int] = None,
    per_tool_budgets: Optional[Mapping[str, int]] = None,
    tool_budgets: Optional[Mapping[str, int]] = None,
    call_id: Optional[str] = None,
    store: Optional[ToolResultStore] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Cap ``result`` at a char budget with an explicit marker, never silently dropping text.

    Returns ``(text_for_model, meta)``. ``meta`` includes ``original_chars``, ``sent_chars``,
    ``omitted_chars``, ``truncated`` (and the compatibility alias ``shortened``), ``marker``,
    ``budget_chars``, ``call_id``, and ``expand`` (``{"kind": "store"|"recall", ...}``).
    ``tool_budgets`` is accepted as a compatibility alias for ``per_tool_budgets`` (matching
    ``newsroom/tool_loop/compaction.py`` from the U0-U3 dossier build; the two modules are
    independent and either can be wired into the dispatch seam).
    """
    original = result if isinstance(result, str) else ("" if result is None else str(result))
    original_chars = len(original)
    merged_budgets: Optional[Dict[str, int]] = None
    if tool_budgets or per_tool_budgets:
        merged_budgets = dict(tool_budgets or {})
        if per_tool_budgets:
            merged_budgets.update(per_tool_budgets)
    budget = resolve_budget_chars(tool_name, budget_chars, merged_budgets)
    cid = call_id or make_call_id(tool_name, args, original)
    if original_chars <= budget:
        return original, {
            "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
            "tool": tool_name,
            "args": args if args is not None else {},
            "original_chars": original_chars,
            "sent_chars": original_chars,
            "kept_chars": original_chars,
            "omitted_chars": 0,
            "budget_chars": budget,
            "truncated": False,
            "shortened": False,
            "marker": None,
            "call_id": cid,
            "expand": None,
        }

    # A research bundle is one result holding 4-5 payloads: budget it section by section so it
    # stays valid JSON with every data key present (or explicitly marked with its own call_id),
    # instead of head/tail-cutting whole sections away.
    parsed_bundle = _is_bundle_payload(original)
    if parsed_bundle is not None:
        bundle_result = _compact_bundle_result(
            tool_name, original, parsed_bundle, budget, cid=cid, args=args, store=store,
        )
        if bundle_result is not None:
            return bundle_result

    # Solve for how many content chars to keep so the kept text + marker fit the budget when
    # possible. The marker is mandatory even at tiny budgets: never silently cut.
    kept = max(budget - 1, 32)
    kept = min(kept, original_chars - 1)
    marker = ""
    for _ in range(8):
        omitted = original_chars - kept
        marker = _marker_text(
            tool_name,
            kept_chars=kept,
            original_chars=original_chars,
            omitted_chars=omitted,
            call_id=cid,
            store=store,
            args=args,
        )
        total = kept + len(marker)
        if total <= budget:
            break
        new_kept = kept - (total - budget)
        if new_kept < 16:
            kept = 16
            omitted = original_chars - kept
            marker = _marker_text(
                tool_name,
                kept_chars=kept,
                original_chars=original_chars,
                omitted_chars=omitted,
                call_id=cid,
                store=store,
                args=args,
            )
            break
        kept = new_kept

    omitted = original_chars - kept
    marker = _marker_text(
        tool_name,
        kept_chars=kept,
        original_chars=original_chars,
        omitted_chars=omitted,
        call_id=cid,
        store=store,
        args=args,
    )
    head_len = max(1, (kept * 2) // 3)
    tail_len = max(0, kept - head_len)
    if tail_len:
        text = original[:head_len] + marker + original[-tail_len:]
    else:
        text = original[:head_len] + marker
    kept_actual = head_len + tail_len
    omitted = original_chars - kept_actual

    # Never send a "compacted" text that is longer than the original (tiny result, verbose
    # no-store recall hint): return the original byte-identical instead.
    if len(text) >= original_chars:
        return original, {
            "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
            "tool": tool_name,
            "args": args if args is not None else {},
            "original_chars": original_chars,
            "sent_chars": original_chars,
            "kept_chars": original_chars,
            "omitted_chars": 0,
            "budget_chars": budget,
            "truncated": False,
            "shortened": False,
            "marker": None,
            "call_id": cid,
            "expand": None,
        }

    if store is not None:
        store.put(cid, tool_name, original, args)
        expand = {"kind": "store", "call_id": cid, "tool": tool_name, "args": args if args is not None else {}}
    else:
        expand = {"kind": "recall", "call_id": cid, "tool": tool_name, "args": args if args is not None else {}}

    meta = {
        "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
        "tool": tool_name,
        "args": args if args is not None else {},
        "original_chars": original_chars,
        "sent_chars": len(text),
        "kept_chars": kept_actual,
        "omitted_chars": omitted,
        "budget_chars": budget,
        "truncated": True,
        "shortened": True,
        "marker": marker,
        "call_id": cid,
        "expand": expand,
    }
    return text, meta


def expand_from_store(
    store: ToolResultStore,
    call_id: str,
    offset: int = 0,
    limit: int = DEFAULT_EXPAND_LIMIT,
) -> Dict[str, Any]:
    """Return a slice of a stored full result as a JSON-ready dict (no exception on bad ids)."""
    entry = store.get(call_id)
    if entry is None:
        return {
            "error": "unknown_call_id",
            "call_id": call_id,
            "hint": "The call_id is missing or was evicted from this store; re-call the original tool with narrower filters.",
        }
    try:
        offset_i = int(offset)
        limit_i = int(limit)
    except (TypeError, ValueError):
        return {"error": "invalid_offset_or_limit", "call_id": call_id}
    if offset_i < 0:
        offset_i = 0
    if limit_i <= 0:
        limit_i = DEFAULT_EXPAND_LIMIT
    limit_i = min(limit_i, MAX_EXPAND_LIMIT)
    full = entry["result"]
    total = len(full)
    chunk = full[offset_i:offset_i + limit_i]
    next_offset = offset_i + len(chunk)
    has_more = next_offset < total
    return {
        "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
        "call_id": call_id,
        "tool": entry["tool"],
        "args": entry["args"],
        "offset": offset_i,
        "limit": limit_i,
        "total_chars": total,
        "returned_chars": len(chunk),
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
        "text": chunk,
    }


@tool
def expand_tool_result(call_id: str, offset: int = 0, limit: int = DEFAULT_EXPAND_LIMIT) -> str:
    """Expand a truncated tool result (A2). Given the call_id printed in a [RESULT TRUNCATED ...] marker, returns compact JSON with the requested text slice, total_chars, returned_chars, has_more and next_offset; call again with next_offset to read the rest. Returns a JSON error if the call_id is unknown (re-call the original tool with narrower filters instead)."""
    return json.dumps(expand_from_store(default_store(), call_id, offset=offset, limit=limit), separators=(",", ":"), ensure_ascii=False)


EXPAND_TOOL_NAME = "expand_tool_result"
EXPAND_TOOL = expand_tool_result


def make_expand_tool(store: ToolResultStore):
    """Return an ``expand_tool_result`` tool bound to one article's private ``store``.

    Wiring a per-article store (``wrap_tool_with_budget(..., store=store)``) requires exposing an
    expand tool that reads THAT store; the process-wide ``expand_tool_result`` only reads the
    shared default store and would answer ``unknown_call_id`` for the marker's call_id.
    """
    def _expand(call_id: str, offset: int = 0, limit: int = DEFAULT_EXPAND_LIMIT) -> str:
        """Expand a truncated tool result (A2) from this article's store. Given the call_id printed in a [RESULT TRUNCATED ...] marker, returns compact JSON with the requested text slice, total_chars, returned_chars, has_more and next_offset; call again with next_offset to read the rest. Returns a JSON error if the call_id is unknown (re-call the original tool with narrower filters instead)."""
        return json.dumps(
            expand_from_store(store, call_id, offset=offset, limit=limit),
            separators=(",", ":"), ensure_ascii=False,
        )

    # _execute_agent unwraps .func and wraps it with functools.wraps; the Google transport reads
    # the declaration name/description from __name__/__doc__ (was offered as "_expand").
    _expand.__name__ = EXPAND_TOOL_NAME
    return StructuredTool.from_function(
        func=_expand,
        name=EXPAND_TOOL_NAME,
        description=_expand.__doc__,
    )


def _bind_args(inner: Callable, args: Tuple[Any, ...], kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    try:
        bound = inspect.signature(inner).bind_partial(*args, **kwargs)
        return dict(bound.arguments)
    except Exception:
        out = {"_positional": list(args)} if args else {}
        out.update(kwargs)
        return out


def wrap_tool_with_budget(
    tool_fn: Any,
    *,
    tool_name: Optional[str] = None,
    budget_chars: Optional[int] = None,
    per_tool_budgets: Optional[Mapping[str, int]] = None,
    store: Optional[ToolResultStore] = None,
    on_meta: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Callable:
    """Wrap a tool callable so its return value passes through the A2 compaction budget.

    The underlying tool is called exactly once; the returned wrapper returns the compacted text
    (the same text a dispatcher appends to evidence), records ``on_meta(meta)`` when supplied and
    preserves ``__name__``/``__doc__`` plus LangChain-style ``name``/``description`` attributes.
    """
    inner = getattr(tool_fn, "func", tool_fn)
    name = tool_name or getattr(tool_fn, "name", None) or getattr(inner, "__name__", "tool")
    description = getattr(tool_fn, "description", None) or getattr(inner, "__doc__", "") or ""

    @functools.wraps(inner)
    def wrapper(*args: Any, **kwargs: Any) -> str:
        raw = inner(*args, **kwargs)
        bound = _bind_args(inner, args, kwargs)
        text, meta = compact_tool_result(
            name,
            raw,
            args=bound,
            budget_chars=budget_chars,
            per_tool_budgets=per_tool_budgets,
            store=store,
        )
        if on_meta is not None:
            on_meta(meta)
        return text

    wrapper.__name__ = name
    wrapper.__doc__ = description
    try:
        wrapper.name = name  # type: ignore[attr-defined]
        wrapper.description = description  # type: ignore[attr-defined]
    except Exception:
        pass
    return wrapper


def budget_report(metas: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Summarise a list of compaction metas for capture / offline replay."""
    calls = len(metas)
    truncated_calls = sum(1 for m in metas if m.get("truncated"))
    original = sum(int(m.get("original_chars") or 0) for m in metas)
    sent = sum(int(m.get("sent_chars") or 0) for m in metas)
    omitted = sum(int(m.get("omitted_chars") or 0) for m in metas)
    sections_truncated = sum(
        int(m.get("sections_truncated_count") or len(m.get("truncated_sections") or []))
        for m in metas
    )
    return {
        "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
        "calls": calls,
        "truncated_calls": truncated_calls,
        "sections_truncated": sections_truncated,
        "original_chars": original,
        "sent_chars": sent,
        "omitted_chars": omitted,
        "chars_saved": original - sent,
    }
