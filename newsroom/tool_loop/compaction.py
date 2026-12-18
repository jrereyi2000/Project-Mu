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
    """Compact a JSON object/array without cutting inside a value.

    Whole rows/elements (from the middle of lists) or whole key/value entries (from the middle
    of large scalar dicts) are dropped; the output stays valid JSON and carries an explicit
    omitted-count marker. Uses O(log n) rebuilds, not an O(N^2) per-row rebuild loop.
    """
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

    # Compact serialization with no dropped data: whitespace-only savings are not a partial
    # truncation (M-5929 M8 audit-h3 d: shortened=False, omitted_chars=0).
    compact_text = dump(parsed)
    if len(compact_text) <= budget:
        meta = _base_meta(tool_name, budget, original)
        meta.update(sent_chars=len(compact_text), omitted_chars=0, shortened=False, marker="")
        return compact_text, meta

    def marker_obj(omitted_rows=None, omitted_keys=None, omitted_chars=None, text_len=None):
        obj = {"_truncated": "TRUNCATED", "tool": tool_name,
               "omitted_chars": int(omitted_chars if omitted_chars is not None else max(1, len(original) - (text_len or 0))),
               "original_chars": len(original),
               "note": f"call `{tool_name}` with narrower arguments to retrieve more"}
        if omitted_rows is not None:
            obj["omitted_rows"] = int(omitted_rows)
        if omitted_keys is not None:
            obj["omitted_keys"] = int(omitted_keys)
        return obj

    def short_marker(omitted) -> str:
        return dump(marker_obj(omitted_rows=omitted, omitted_chars=omitted))

    # Collect lists and dict nodes (by identity) in document order.
    lists: list[list] = []
    dicts: list[dict] = []
    parents: dict[int, tuple] = {}

    def collect(node, parent=None):
        if isinstance(node, list):
            lists.append(node)
            for item in node:
                collect(item, node)
        elif isinstance(node, dict):
            dicts.append(node)
            for key, item in node.items():
                collect(item, node)

    collect(parsed)
    list_ids = {id(lst) for lst in lists}
    dict_ids = {id(d) for d in dicts}

    def build(state, active_lists, active_dicts, omitted_hint=0, omitted_keys_hint=0,
              text_hint=0) -> str:
        # state maps list id -> kept items (original order) and dict id -> kept keys.
        def transform(node):
            if isinstance(node, list):
                sid = id(node)
                if sid in active_lists and sid in state:
                    kept = state[sid]
                    marker = marker_obj(omitted_rows=active_lists[sid],
                                        omitted_chars=omitted_hint or None,
                                        text_len=text_hint or None)
                    mid = len(kept) // 2
                    return [transform(x) for x in kept[:mid]] + [marker] + [transform(x) for x in kept[mid:]]
                return [transform(x) for x in node]
            if isinstance(node, dict):
                did = id(node)
                if did in active_dicts and did in state:
                    keys = [k for k in node.keys() if k in state[did]]
                    marker = marker_obj(omitted_keys=active_dicts[did], omitted_chars=omitted_hint or None,
                                        text_len=text_hint or None)
                    mid = len(keys) // 2
                    out = {}
                    for k in keys[:mid]:
                        out[k] = transform(node[k])
                    out["_truncated_result"] = marker
                    for k in keys[mid:]:
                        out[k] = transform(node[k])
                    return out
                return {k: transform(v) for k, v in node.items()}
            return node
        return dump(transform(parsed))

    # Only non-empty lists are candidates; prefer the list holding the most serialized chars.
    list_state = {}
    list_active = {}
    list_candidates = []
    for lst in lists:
        if len(lst) < 1:
            continue
        list_candidates.append(lst)
        list_state[id(lst)] = list(lst)
    dict_state = {}
    dict_active = {}
    dict_candidates = [d for d in dicts if len(d) > 1]

    def remove_middle(lst, count):
        n = len(lst)
        count = max(0, min(int(count), n))
        keep = n - count
        head = (keep + 1) // 2
        tail = keep - head
        if tail:
            return lst[:head] + lst[n - tail:]
        return lst[:head]

    def list_weight(lst):
        kept = list_state[id(lst)]
        try:
            return len(dump(kept[:40])) * max(1, len(kept) // 40) if len(kept) > 40 else len(dump(kept))
        except Exception:
            return len(str(kept))

    text = compact_text
    total_omitted = 0
    total_omitted_keys = 0
    # Repeatedly shrink the largest list (binary search removals) until it fits or lists are gone.
    for _round in range(64):
        if len(text) <= budget:
            break
        candidates = [lst for lst in list_candidates if len(list_state[id(lst)]) > 0]
        if candidates:
            target = max(candidates, key=list_weight)
            sid = id(target)
            kept = list_state[sid]
            lo, hi = 1, len(kept)
            best = None
            # binary search smallest removal count for this list that fits (with prior lists active)
            while lo <= hi:
                mid = (lo + hi) // 2
                list_state[sid] = remove_middle(kept, mid)
                trial_counts = {id(l): (len(l) - len(list_state[id(l)])) for l in list_candidates
                                if id(l) in list_state and len(list_state[id(l)]) < len(l)}
                # mark this list at least once so marker is emitted even if mid==len(kept)
                trial_counts[sid] = max(1, trial_counts.get(sid, 0))
                total_rows = sum(trial_counts.values())
                trial = build(list_state, trial_counts, {}, max(1, len(original) - len(compact_text)))
                if len(trial) <= budget:
                    best = (mid, trial, trial_counts)
                    hi = mid - 1
                else:
                    lo = mid + 1
            if best is None:
                # Remove the whole list (keep marker only).
                list_state[sid] = []
                list_active[sid] = len(kept)
                text = build(list_state, list_active, {}, max(1, len(original) - len(compact_text)))
            else:
                mid, trial, trial_counts = best
                list_state[sid] = remove_middle(kept, mid)
                list_active.update({k: max(1, v) for k, v in trial_counts.items()})
                text = trial
            continue
        # No list rows left (or no lists): drop whole key/value entries from the largest dict.
        if dict_candidates:
            target = max((d for d in dict_candidates if len(dict_state.get(id(d), d)) > 0),
                         key=lambda d: len(d), default=None)
            if target is not None:
                did = id(target)
                keys = dict_state.get(did, list(target.keys()))
                if len(keys) <= 1:
                    dict_state[did] = []
                else:
                    # Drop the middle key(s) until it fits (binary search).
                    lo, hi, best = 1, len(keys) - 1, None
                    while lo <= hi:
                        mid = (lo + hi) // 2
                        keep_n = max(1, len(keys) - mid)
                        head = (keep_n + 1) // 2
                        kept_keys = keys[:head] + keys[len(keys) - (keep_n - head):] if keep_n - head else keys[:head]
                        dict_state[did] = kept_keys
                        trial = build(list_state, {}, {did: mid}, max(1, len(original) - len(compact_text)))
                        if len(trial) <= budget:
                            best = (kept_keys, mid, trial)
                            hi = mid - 1
                        else:
                            lo = mid + 1
                    if best is None:
                        dict_state[did] = keys[:1]
                        dict_active[did] = len(keys) - 1
                        text = build(list_state, {}, dict_active, max(1, len(original) - len(compact_text)))
                    else:
                        kept_keys, mid, trial = best
                        dict_state[did] = kept_keys
                        dict_active[did] = mid
                        text = trial
                continue
        break

    # If only whitespace compaction was possible and no rows/keys were dropped, it is not partial.
    if not list_active and not dict_active:
        meta = _base_meta(tool_name, budget, original)
        meta.update(sent_chars=len(compact_text), omitted_chars=0, shortened=False, marker="")
        return compact_text, meta

    # Rebuild with the accurate omitted character count (two passes), and stay within budget.
    def active_build(omitted_val):
        return build(list_state, list_active, dict_active, omitted_val, 0, 0)

    omitted_rows_total = sum(v for v in list_active.values()) if list_active else None
    omitted_keys_total = sum(v for v in dict_active.values()) if dict_active else None
    text = active_build(max(1, len(original) - len(text)))
    for _ in range(2):
        omitted = max(1, len(original) - len(text))
        text = active_build(omitted)
    if len(text) > budget:
        # Tiny-budget fallback: one short valid marker naming the omission, clipped to budget.
        omitted = max(1, len(original) - min(len(original), budget))
        short = dump(marker_obj(omitted_rows=omitted_rows_total, omitted_keys=omitted_keys_total,
                                omitted_chars=omitted))
        if len(short) > budget:
            tiny = f'{{"_truncated":"T","omitted_chars":{omitted}}}'
            short = tiny if len(tiny) <= budget else (tiny[:budget] if budget >= 1 else "")
        text = short
    omitted_final = max(0, len(original) - len(text))
    if omitted_final == 0 and (omitted_rows_total or omitted_keys_total):
        omitted_final = max(1, len(original) - len(compact_text))
    marker_match = re.search(r'\{"_truncated":"TRUNCATED"[^}]*\}', text)
    marker_text = marker_match.group(0) if marker_match else ("TRUNCATED" if "TRUNCATED" in text else "")
    meta = _base_meta(tool_name, budget, original)
    meta.update(sent_chars=len(text), omitted_chars=int(omitted_final), shortened=True,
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
