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

from langchain_core.tools import tool

DEFAULT_TOOL_BUDGET_CHARS = 8000
MIN_BUDGET_CHARS = 64
DEFAULT_EXPAND_LIMIT = 4000
MAX_EXPAND_LIMIT = 20000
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
        self.max_entries = int(max_entries) if max_entries else 512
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
        expand_hint = (
            f"Re-call {tool_name} with narrower filters to retrieve the rest (args={args_repr})"
        )
    return (
        f"\n{TRUNCATION_MARKER_PREFIX} — PARTIAL RESULT: {tool_name} returned {original_chars} chars; "
        f"showing {kept_chars}, omitting {omitted_chars}. {expand_hint}. "
        f"Do not infer omitted facts or contradictions.]\n"
    )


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

    head_len = max(1, (kept * 2) // 3)
    tail_len = max(0, kept - head_len)
    if tail_len:
        text = original[:head_len] + marker + original[-tail_len:]
    else:
        text = original[:head_len] + marker
    kept_actual = head_len + tail_len
    omitted = original_chars - kept_actual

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
    return {
        "schema_version": TOOL_RESULT_BUDGET_SCHEMA_VERSION,
        "calls": calls,
        "truncated_calls": truncated_calls,
        "original_chars": original,
        "sent_chars": sent,
        "omitted_chars": omitted,
        "chars_saved": original - sent,
    }
