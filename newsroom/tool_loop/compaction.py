"""A2 tool-result compaction with explicit omission markers (EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_PLAN §2.4).

This module is pure and offline. It is used only by the hybrid writer modes
(`dossier_slim`, `planner_writer`); the control (`full`) arm keeps today's full tool results.

A result longer than its budget keeps a head and a tail and inserts a visible
`TRUNCATED` marker naming the omitted character count and the tool to call for more. Nothing
is dropped silently: `meta` records the original, sent and omitted sizes and the marker text.
Callers pass the *same* compacted text to the writer and to the fact gate's evidence blocks.
"""
from __future__ import annotations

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


def compact_tool_result(tool_name: str, result: str, *, budget_chars: int | None = None,
                        tool_budgets: dict | None = None) -> tuple[str, dict]:
    """Return `(text_for_model, meta)`.

    If `len(result) <= budget`, the result is returned unchanged. Otherwise a head + visible
    marker + tail is returned, with the marker naming the omitted characters and the tool to
    call for more. `meta` always carries `original_chars`, `sent_chars`, `omitted_chars`,
    `shortened`, `marker` and `budget_chars`.
    """
    original = "" if result is None else str(result)
    budget = budget_for(tool_name, budget_chars, tool_budgets)
    meta = {
        "tool": tool_name,
        "budget_chars": budget,
        "original_chars": len(original),
        "sent_chars": len(original),
        "omitted_chars": 0,
        "shortened": False,
        "marker": "",
    }
    if len(original) <= budget:
        return original, meta

    # Two passes: the first estimates the marker, the second sizes head/tail against the real
    # marker length, so the returned text stays within the budget whenever the budget can fit
    # the marker itself.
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
        # Budget smaller than the marker: return an explicit marker, never a silent cut.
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
