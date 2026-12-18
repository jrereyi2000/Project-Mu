"""A2 tool-result compaction with explicit omission markers (EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_PLAN §2.4).

This module is pure and offline. It is used only by the hybrid writer modes
(`dossier_slim`, `planner_writer`); the control (`full`) arm keeps today's full tool results.

A result longer than its budget is cut at a structural boundary so no fact is ever corrupted:
JSON results lose whole rows/elements (the output stays valid JSON, with the omitted count and
marker inside the JSON) and multi-line text loses whole lines. A single-line non-JSON result
keeps the historical head + marker + tail cut. Nothing is dropped silently: `meta` records the
original, sent and omitted sizes and the marker text. Callers pass the *same* compacted text to
the writer and to the fact gate's evidence blocks.
"""
from __future__ import annotations

import copy
import json
import re

DEFAULT_TOOL_BUDGET_CHARS = 8_000
TRUNCATION_MARKER = (
    "\n[TRUNCATED: {omitted} of {original} chars omitted from the middle of {tool} result; "
    "call `{tool}` with narrower arguments to retrieve more.]\n"
)


def budget_for(tool_name: str, budget_chars: int | None = None,
               tool_budgets: dict | None = None) -> int:
    if budget_chars is not None:
        return max(1, int(budget_chars))
    if tool_budgets and tool_name in tool_budgets:
        return max(1, int(tool_budgets[tool_name]))
    return DEFAULT_TOOL_BUDGET_CHARS


def _base_meta(tool_name: str, budget: int, original: str) -> dict:
    return {
        "tool": tool_name,
        "budget_chars": budget,
        "original_chars": len(original),
        "sent_chars": len(original),
        "omitted_chars": 0,
        "shortened": False,
        "marker": "",
    }


def _compact_json(tool_name: str, original: str, budget: int) -> tuple[str, dict] | None:
    """Compact a JSON object/array by dropping whole rows/elements; the result stays valid JSON."""
    stripped = original.strip()
    if stripped[:1] not in ("{", "["):
        return None
    try:
        parsed = json.loads(original)
    except Exception:
        return None
    if not isinstance(parsed, (dict, list)):
        return None

    def dump(value) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    # Each mutable list keeps its surviving items; removed items are replaced by one marker object.
    lists: list[list] = []

    def collect(node):
        if isinstance(node, list):
            lists.append(node)
            for item in node:
                collect(item)
        elif isinstance(node, dict):
            for item in node.values():
                collect(item)

    collect(parsed)
    # Skip empty/singleton lists: there is nothing to drop inside them.
    lists = [lst for lst in lists if len(lst) > 0]
    state = {id(lst): list(lst) for lst in lists}

    def build(omitted_chars: int, marker_rows: dict) -> str:
        def transform(node):
            if isinstance(node, list):
                sid = id(node)
                kept = state.get(sid)
                if kept is None:
                    return [transform(x) for x in node]
                rows = [transform(x) for x in kept]
                if marker_rows.get(sid):
                    marker = {
                        "_truncated": "TRUNCATED",
                        "tool": tool_name,
                        "omitted_rows": int(marker_rows[sid]),
                        "omitted_chars": int(omitted_chars),
                        "original_chars": len(original),
                        "note": f"call `{tool_name}` with narrower arguments to retrieve more",
                    }
                    mid = len(rows) // 2
                    rows = rows[:mid] + [marker] + rows[mid:]
                return rows
            if isinstance(node, dict):
                return {k: transform(v) for k, v in node.items()}
            return node
        return dump(transform(parsed))

    removed_counts = {id(lst): 0 for lst in lists}
    text = dump(parsed)
    omitted = 0
    passes = 0
    # Prune whole rows from the largest surviving list until the JSON fits the budget.
    while len(text) > budget and passes < 20000:
        passes += 1
        candidates = [lst for lst in lists if len(state[id(lst)]) > 0]
        if not candidates:
            break
        # Prefer the list contributing the most serialized characters.
        def weight(lst):
            kept = state[id(lst)]
            return len(dump(kept)) + 64 * (1 if removed_counts[id(lst)] else 0)
        target = max(candidates, key=weight)
        kept = state[id(target)]
        # Drop from the middle so head and tail rows both survive.
        idx = len(kept) // 2
        kept.pop(idx)
        removed_counts[id(target)] += 1
        marker_rows = {k: v for k, v in removed_counts.items() if v}
        text = build(omitted, marker_rows)
        omitted = max(1, len(original) - len(text))
        text = build(omitted, marker_rows)

    marker_rows = {k: v for k, v in removed_counts.items() if v}
    if not marker_rows and len(text) <= budget:
        # The compact serialization already fits: no rows were dropped, only indentation.
        meta = _base_meta(tool_name, budget, original)
        meta.update(sent_chars=len(text), omitted_chars=max(0, len(original) - len(text)),
                    shortened=True, marker="")
        return text, meta
    if not marker_rows:
        # JSON with no removable list rows (a huge scalar object): emit a valid JSON marker only.
        omitted = max(1, len(original) - 2)
        marker = {
            "_truncated": "TRUNCATED",
            "tool": tool_name,
            "omitted_chars": omitted,
            "original_chars": len(original),
            "note": f"call `{tool_name}` with narrower arguments to retrieve more",
        }
        text = dump({"_truncated_result": marker})
        if len(text) > budget:
            # Tiny budget: fall back to a short marker string (still names the omission).
            short = f'{{"_truncated":"TRUNCATED","tool":"{tool_name}","omitted_chars":{omitted}}}'
            text = short[:budget] if len(short) > budget else short
    else:
        # Rebuild with the final omitted count; keep inside the budget when the marker allows it.
        while len(text) > budget and passes < 30000:
            passes += 1
            candidates = [lst for lst in lists if len(state[id(lst)]) > 0]
            if not candidates:
                break
            target = max(candidates, key=lambda l: len(dump(state[id(l)])) + 64 * (1 if removed_counts[id(l)] else 0))
            state[id(target)].pop(len(state[id(target)]) // 2)
            removed_counts[id(target)] += 1
            marker_rows = {k: v for k, v in removed_counts.items() if v}
            omitted = max(1, len(original) - len(text))
            text = build(omitted, marker_rows)
            omitted = max(1, len(original) - len(text))
            text = build(omitted, marker_rows)

    marker_match = re.search(r'\{"_truncated":"TRUNCATED"[^}]*\}', text)
    marker_text = marker_match.group(0) if marker_match else ""
    meta = _base_meta(tool_name, budget, original)
    meta.update(sent_chars=len(text), omitted_chars=int(omitted), shortened=True,
                marker=marker_text)
    return text, meta


def _compact_lines(tool_name: str, original: str, budget: int) -> tuple[str, dict]:
    """Compact multi-line text by dropping whole lines from the middle (never mid-line)."""
    lines = original.splitlines()
    omitted = len(original)
    marker = TRUNCATION_MARKER.format(omitted=omitted, original=len(original), tool=tool_name)
    # Two passes so the marker's own length is accounted for in the chosen lines.
    for _ in range(2):
        available = budget - len(marker)
        if available <= 0:
            break
        head, tail = [], []
        head_idx, tail_idx = 0, len(lines) - 1
        used = 0
        take_head = True
        while head_idx <= tail_idx:
            line = lines[head_idx] if take_head else lines[tail_idx]
            cost = len(line) + 1
            if used + cost > available:
                break
            if take_head:
                head.append(line)
                head_idx += 1
            else:
                tail.append(line)
                tail_idx -= 1
            used += cost
            take_head = not take_head
        tail.reverse()
        kept_text = "\n".join(head + tail)
        omitted = max(0, len(original) - len(kept_text))
        marker = TRUNCATION_MARKER.format(omitted=omitted, original=len(original), tool=tool_name)
    if budget - len(marker) <= 0:
        text = marker[:budget]
        meta = _base_meta(tool_name, budget, original)
        meta.update(sent_chars=len(text), omitted_chars=max(1, len(original) - len(text)),
                    shortened=True, marker=marker)
        return text, meta
    # Recompute line selection with the final marker.
    available = budget - len(marker)
    head, tail = [], []
    head_idx, tail_idx = 0, len(lines) - 1
    used = 0
    take_head = True
    while head_idx <= tail_idx:
        line = lines[head_idx] if take_head else lines[tail_idx]
        cost = len(line) + 1
        if used + cost > available:
            break
        if take_head:
            head.append(line)
            head_idx += 1
        else:
            tail.append(line)
            tail_idx -= 1
        used += cost
        take_head = not take_head
    tail.reverse()
    text = "\n".join(head) + marker + "\n".join(tail)
    if len(text) > budget:
        text = text[:budget]
    meta = _base_meta(tool_name, budget, original)
    meta.update(sent_chars=len(text), omitted_chars=int(omitted), shortened=True, marker=marker)
    return text, meta


def compact_tool_result(tool_name: str, result: str, *, budget_chars: int | None = None,
                        tool_budgets: dict | None = None) -> tuple[str, dict]:
    """Return `(text_for_model, meta)`.

    If `len(result) <= budget`, the result is returned unchanged. Otherwise JSON results lose
    whole rows (valid JSON with the omitted count inside) and multi-line text loses whole lines;
    a single-line non-JSON result keeps a head + visible marker + tail. `meta` always carries
    `original_chars`, `sent_chars`, `omitted_chars`, `shortened`, `marker` and `budget_chars`.
    """
    original = "" if result is None else str(result)
    budget = budget_for(tool_name, budget_chars, tool_budgets)
    meta = _base_meta(tool_name, budget, original)
    if len(original) <= budget:
        return original, meta

    json_result = _compact_json(tool_name, original, budget)
    if json_result is not None:
        return json_result
    if "\n" in original:
        return _compact_lines(tool_name, original, budget)

    # Single-line non-JSON text: historical head + marker + tail cut (no line boundary exists).
    omitted = len(original)
    marker = TRUNCATION_MARKER.format(omitted=omitted, original=len(original), tool=tool_name)
    for _ in range(2):
        available = max(0, budget - len(marker))
        if available < 2:
            break
        head_len = available // 2
        tail_len = available - head_len
        omitted = max(0, len(original) - head_len - tail_len)
        marker = TRUNCATION_MARKER.format(omitted=omitted, original=len(original), tool=tool_name)

    available = max(0, budget - len(marker))
    if available <= 0:
        text = marker[:budget]
        meta.update(sent_chars=len(text), omitted_chars=len(original) - len(text),
                    shortened=True, marker=marker)
        return text, meta

    head_len = available // 2
    tail_len = available - head_len
    text = original[:head_len] + marker + original[-tail_len:] if tail_len else original[:head_len] + marker
    omitted = max(0, len(original) - head_len - tail_len)
    meta.update(sent_chars=len(text), omitted_chars=omitted, shortened=True, marker=marker)
    return text, meta
