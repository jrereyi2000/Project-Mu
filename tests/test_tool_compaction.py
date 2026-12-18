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


def test_json_compaction_keeps_valid_json_and_whole_values_at_every_budget():
    import json
    rows = [{"player": f"P{i:03d}", "pass_yds": 4000 + i * 7, "team": f"Team{i % 32}"}
            for i in range(400)]
    original = json.dumps({"season": 2036, "rows": rows}, indent=2)
    source_values = {(r["player"], r["pass_yds"]) for r in rows}
    for budget in list(range(500, 8001, 500)) + [8000]:
        text, meta = compact_tool_result("get_record_book", original, budget_chars=budget)
        parsed = json.loads(text)
        assert len(text) <= budget
        assert meta["shortened"] is True and meta["omitted_chars"] > 0
        assert str(meta["omitted_chars"]) in text
        assert "TRUNCATED" in text
        assert meta["marker"] in text
        seen = []

        def walk(node):
            if isinstance(node, dict):
                if "player" in node and "pass_yds" in node:
                    seen.append((node["player"], node["pass_yds"]))
                for val in node.values():
                    walk(val)
            elif isinstance(node, list):
                for val in node:
                    walk(val)

        walk(parsed)
        assert seen, "kept rows must still be visible"
        assert all(pair in source_values for pair in seen)


def test_text_compaction_cuts_whole_lines_only():
    original = "\n".join(f"line {i} value={i * 3}" for i in range(400))
    text, meta = compact_tool_result("get_weekly_slate", original, budget_chars=500)
    assert len(text) <= 500
    assert "TRUNCATED" in text
    for line in text.splitlines():
        if "TRUNCATED" in line:
            continue
        assert line in original.splitlines()


def test_json_compaction_is_fast_valid_and_whitespace_only_is_not_partial():
    import json
    import time
    from newsroom.tool_loop.compaction import compact_tool_result
    big = json.dumps({"a": [{"i": i, "v": "x" * 40} for i in range(12000)]})
    started = time.time()
    out, meta = compact_tool_result("t", big)
    assert time.time() - started < 5.0
    assert len(out) <= 8000 and meta["shortened"] is True
    parsed = json.loads(out)
    assert parsed["a"] and any("_truncated" in x for x in parsed["a"] if isinstance(x, dict))
    for budget in (1, 120):
        out2, meta2 = compact_tool_result("get_weekly_slate", json.dumps({"g": ["x" * 90] * 5}),
                                          budget_chars=budget)
        assert len(out2) <= budget
        assert meta2["omitted_chars"] > 0
    scalar, smeta = compact_tool_result("t", json.dumps({f"k{i}": i for i in range(1200)}))
    assert smeta["shortened"] is True and len(json.loads(scalar)) > 1
    indented = json.dumps({"a": list(range(900))}, indent=4)
    wout, wmeta = compact_tool_result("t", indented)
    assert wmeta["shortened"] is False and wmeta["omitted_chars"] == 0
    assert json.loads(wout) == json.loads(indented)
