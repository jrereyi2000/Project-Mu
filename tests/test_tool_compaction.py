"""A2 compaction: explicit omission markers, budgets, never silent cuts."""
from newsroom.tool_loop.compaction import (
    DEFAULT_TOOL_BUDGET_CHARS,
    compact_tool_result,
)


def test_short_result_unchanged_with_meta():
    text, meta = compact_tool_result("get_weekly_slate", "short result")
    assert text == "short result"
    assert meta["original_chars"] == meta["sent_chars"] == len("short result")
    assert meta["omitted_chars"] == 0
    assert meta["shortened"] is False
    assert meta["marker"] == ""


def test_long_result_keeps_head_tail_and_visible_marker():
    original = "HEAD-" + ("x" * 3000) + "-TAIL"
    text, meta = compact_tool_result("get_game_box_score", original, budget_chars=500)
    assert len(text) <= 500
    assert text.startswith("HEAD-")
    assert text.endswith("-TAIL")
    assert "TRUNCATED" in text
    assert "get_game_box_score" in text
    assert str(meta["omitted_chars"]) in text
    assert meta["original_chars"] == len(original)
    assert meta["sent_chars"] == len(text)
    assert meta["omitted_chars"] > 0
    assert meta["shortened"] is True
    assert meta["marker"] in text


def test_per_tool_budget_override_and_default():
    original = "a" * (DEFAULT_TOOL_BUDGET_CHARS + 1000)
    text, meta = compact_tool_result("get_record_book", original)
    assert meta["budget_chars"] == DEFAULT_TOOL_BUDGET_CHARS
    assert len(text) == DEFAULT_TOOL_BUDGET_CHARS
    assert meta["omitted_chars"] == len(original) - (meta["sent_chars"] - len(meta["marker"]))
    text2, meta2 = compact_tool_result("get_record_book", original,
                                       tool_budgets={"get_record_book": 4000})
    assert meta2["budget_chars"] == 4000
    assert meta2["omitted_chars"] == len(original) - meta2["sent_chars"] + len(meta2["marker"])
    assert len(text2) <= 4000


def test_tiny_budget_returns_explicit_marker_not_silent_empty():
    text, meta = compact_tool_result("get_weekly_slate", "z" * 100, budget_chars=10)
    assert text
    assert meta["shortened"] is True
    assert meta["omitted_chars"] > 0
