"""Offline tests for A2 tool-result compaction budget + expand path (Spike 5, M-5736)."""
import json
import re
import unittest
from unittest import mock

from newsroom.tool_loop import research_bundles as rb
from newsroom.tool_loop import tool_result_budget as tb


class CompactBudgetTests(unittest.TestCase):
    def test_result_within_budget_is_unchanged(self):
        text, meta = tb.compact_tool_result("t", "hello", budget_chars=100, args={"a": 1})
        self.assertEqual(text, "hello")
        self.assertFalse(meta["truncated"])
        self.assertEqual(meta["original_chars"], 5)
        self.assertEqual(meta["sent_chars"], 5)
        self.assertEqual(meta["omitted_chars"], 0)
        self.assertEqual(meta["kept_chars"], 5)
        self.assertIsNone(meta["marker"])
        self.assertIsNone(meta["expand"])
        self.assertEqual(meta["call_id"], tb.make_call_id("t", {"a": 1}, "hello"))

    def test_over_budget_has_explicit_marker_and_never_silently_cuts(self):
        original = "HEAD-" + ("x" * 2000) + "-TAIL"
        text, meta = tb.compact_tool_result("verbose_tool", original, budget_chars=500,
                                            args={"season": 2026})
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["original_chars"], len(original))
        self.assertEqual(meta["sent_chars"], len(text))
        self.assertGreater(meta["omitted_chars"], 0)
        self.assertEqual(meta["kept_chars"] + meta["omitted_chars"], len(original))
        self.assertIn(tb.TRUNCATION_MARKER_PREFIX, text)
        self.assertIn(tb.TRUNCATION_MARKER_PREFIX, meta["marker"])
        self.assertIn("PARTIAL RESULT", text)
        self.assertIn("verbose_tool", meta["marker"])
        self.assertIn(str(meta["omitted_chars"]), meta["marker"])
        self.assertTrue(text.startswith("HEAD-"))
        self.assertTrue(text.endswith("-TAIL"))
        self.assertLessEqual(len(text), 500)
        self.assertEqual(meta["expand"]["kind"], "recall")
        self.assertIn("Re-call verbose_tool", meta["marker"])
        self.assertIn('"season":2026', meta["marker"])

    def test_tiny_budget_still_includes_marker(self):
        text, meta = tb.compact_tool_result("t", "z" * 1000, budget_chars=1)
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["budget_chars"], tb.MIN_BUDGET_CHARS)
        self.assertIn(tb.TRUNCATION_MARKER_PREFIX, text)
        self.assertGreater(meta["omitted_chars"], 0)
        self.assertEqual(meta["sent_chars"], len(text))

    def test_deterministic_call_id_and_per_tool_budget(self):
        payload = "y" * 900
        _t1, m1 = tb.compact_tool_result("a", payload, args={"k": 1}, budget_chars=300)
        _t2, m2 = tb.compact_tool_result("a", payload, args={"k": 1}, budget_chars=300)
        _t3, m3 = tb.compact_tool_result("a", payload, args={"k": 2}, budget_chars=300)
        self.assertEqual(m1["call_id"], m2["call_id"])
        self.assertNotEqual(m1["call_id"], m3["call_id"])
        small, meta = tb.compact_tool_result("verbose", payload, per_tool_budgets={"verbose": 250})
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["budget_chars"], 250)
        self.assertLessEqual(len(small), 250)

    def test_budget_report_sums_metas(self):
        metas = []
        for size in (10, 900, 1000):
            _text, meta = tb.compact_tool_result("t", "q" * size, budget_chars=300)
            metas.append(meta)
        report = tb.budget_report(metas)
        self.assertEqual(report["calls"], 3)
        self.assertEqual(report["truncated_calls"], 2)
        self.assertEqual(report["original_chars"], 1910)
        self.assertEqual(report["omitted_chars"], sum(m["omitted_chars"] for m in metas))
        self.assertEqual(report["chars_saved"], report["original_chars"] - report["sent_chars"])


class ExpandStoreTests(unittest.TestCase):
    def test_store_expand_path_reassembles_full_text(self):
        original = "START-" + "".join(chr(65 + (i % 26)) for i in range(2500)) + "-END"
        store = tb.ToolResultStore()
        text, meta = tb.compact_tool_result("big", original, budget_chars=400, args={"x": 1}, store=store)
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["expand"]["kind"], "store")
        self.assertIn("expand_tool_result(call_id=", meta["marker"])
        self.assertIn(meta["call_id"], meta["marker"])
        self.assertEqual(store.count(), 1)
        info = store.info(meta["call_id"])
        self.assertEqual(info["tool"], "big")
        self.assertEqual(info["original_chars"], len(original))

        chunks = []
        offset = 0
        for _ in range(20):
            page = tb.expand_from_store(store, meta["call_id"], offset=offset, limit=600)
            self.assertNotIn("error", page)
            chunks.append(page["text"])
            if not page["has_more"]:
                self.assertIsNone(page["next_offset"])
                break
            offset = page["next_offset"]
        self.assertEqual("".join(chunks), original)
        self.assertNotIn(original, text)  # model only saw the budgeted head+tail+marker

    def test_expand_errors_and_clamping(self):
        store = tb.ToolResultStore()
        self.assertEqual(tb.expand_from_store(store, "missing")["error"], "unknown_call_id")
        store.put("id1", "tool", "abcdefghij", args={})
        page = tb.expand_from_store(store, "id1", offset=-5, limit=4)
        self.assertEqual(page["text"], "abcd")
        self.assertEqual(page["offset"], 0)
        self.assertTrue(page["has_more"])
        self.assertEqual(page["next_offset"], 4)
        page2 = tb.expand_from_store(store, "id1", offset=8, limit=100000)
        self.assertEqual(page2["limit"], tb.MAX_EXPAND_LIMIT)
        self.assertEqual(page2["text"], "ij")
        self.assertFalse(page2["has_more"])
        self.assertEqual(tb.expand_from_store(store, "id1", offset="x", limit=4)["error"], "invalid_offset_or_limit")

    def test_expand_tool_json_wrapper_uses_default_store(self):
        tb.reset_default_store()
        try:
            fn = getattr(tb.expand_tool_result, "func", tb.expand_tool_result)
            text, meta = tb.compact_tool_result("big", "A" * 1200, budget_chars=300,
                                                store=tb.default_store())
            raw = fn(meta["call_id"], offset=0, limit=100)
            payload = json.loads(raw)
            self.assertEqual(payload["call_id"], meta["call_id"])
            self.assertEqual(payload["returned_chars"], 100)
            self.assertTrue(payload["has_more"])
            self.assertEqual(payload["text"], "A" * 100)
            missing = json.loads(fn("nope"))
            self.assertEqual(missing["error"], "unknown_call_id")
        finally:
            tb.reset_default_store()


class WrapperTests(unittest.TestCase):
    def test_wrap_tool_with_budget_returns_same_text_and_meta(self):
        calls = []

        def my_tool(team: str, limit: int = 5) -> str:
            """My tool doc."""
            calls.append((team, limit))
            return "R" * 1400

        metas = []
        store = tb.ToolResultStore()
        wrapped = tb.wrap_tool_with_budget(
            my_tool, budget_chars=400, store=store, on_meta=metas.append)
        self.assertEqual(wrapped.__name__, "my_tool")
        self.assertEqual(wrapped.__doc__, "My tool doc.")
        self.assertEqual(wrapped.description, "My tool doc.")
        out = wrapped("Patriots", limit=3)
        self.assertEqual(calls, [("Patriots", 3)])
        self.assertEqual(len(metas), 1)
        self.assertTrue(metas[0]["truncated"])
        self.assertIn(tb.TRUNCATION_MARKER_PREFIX, out)
        self.assertEqual(store.count(), 1)
        # same call as compact_tool_result with the bound args (writer and evidence see one text)
        direct, direct_meta = tb.compact_tool_result(
            "my_tool", "R" * 1400, args={"team": "Patriots", "limit": 3},
            budget_chars=400, store=tb.ToolResultStore())
        self.assertEqual(out, direct)
        self.assertEqual(metas[0]["call_id"], direct_meta["call_id"])

    def test_wrap_preserves_langchain_tool_attributes(self):
        from langchain_core.tools import tool

        @tool
        def sample_tool(x: int) -> str:
            """Sample doc."""
            return "S" * 700

        wrapped = tb.wrap_tool_with_budget(sample_tool, budget_chars=300)
        self.assertEqual(wrapped.name, "sample_tool")
        self.assertEqual(wrapped.description, "Sample doc.")
        self.assertIn(tb.TRUNCATION_MARKER_PREFIX, wrapped(1))


class AuditFixRegressionTests(unittest.TestCase):
    """Regressions for audit M-5795 (MED-4, MED-5, LOW-2, LOW-5)."""

    def test_private_store_expand_tool_reads_only_its_own_store(self):
        store = tb.ToolResultStore()
        original = "PRIVATE-" + "".join(chr(33 + (i % 90)) for i in range(9000))
        wrapped = tb.wrap_tool_with_budget(
            lambda game_id: original, tool_name="get_x", store=store)
        text = wrapped(1)
        match = re.search(r'call_id="([^"]+)"', text)
        self.assertIsNotNone(match)
        cid = match.group(1)
        expand_tool = tb.make_expand_tool(store)
        self.assertEqual(expand_tool.name, tb.EXPAND_TOOL_NAME)
        chunks, offset = [], 0
        for _ in range(20):
            page = json.loads(expand_tool.func(cid, offset=offset, limit=2000))
            self.assertNotIn("error", page)
            chunks.append(page["text"])
            if not page["has_more"]:
                break
            offset = page["next_offset"]
        self.assertEqual("".join(chunks), original)
        # Another article's private store must not resolve this article's call_id.
        other = tb.make_expand_tool(tb.ToolResultStore())
        self.assertEqual(json.loads(other.func(cid))["error"], "unknown_call_id")

    def _real_shaped_bundle(self):
        perf = [f"Player {i} (QB, Team): {200 + i} pass yds, 2 TD" for i in range(40)]
        script = [f"Q{(i % 4) + 1} 0{(i + 1) % 10}:{(50 - i) % 60:02d} - scoring play {i}" for i in range(50)]
        box = {"matchup": "Away 10 @ Home 24", "week": 11, "excitement_index": "70.0",
               "key_performances": perf, "game_script": script}
        advanced = {"game_id": 3964, "matchup": "Away @ Home", "week": 11, "status": "COMPLETED",
                    "final": "Away 10 @ Home 24", "notes": "x" * 2500}
        slate = {"season": 2036, "week": 11, "total_games": 16,
                 "games": [{"game_id": 3900 + i, "matchup": f"A {i} @ H {i}", "status": "COMPLETED",
                            "away_score": 17, "home_score": 24, "margin": 7} for i in range(30)]}
        standings = {"season": 2036, "standings": {
            f"Division {i}": [{"team": f"Team {i}-{j}", "record": "7-3", "win_pct": 0.7,
                               "points_for": 300, "points_against": 250, "point_differential": "+50"}
                              for j in range(4)] for i in range(8)}}
        queries = {
            "get_game_box_score": lambda game_id: json.dumps(box, indent=2),
            "get_advanced_game_analytics": lambda game_id: json.dumps(advanced, indent=2),
            "get_weekly_slate": lambda week, season=0: json.dumps(slate, indent=2),
            "get_season_standings": lambda season=0: json.dumps(standings, indent=2),
        }
        raw = rb.build_game_recap_bundle(3964, season=2036, queries=queries)
        return raw, json.loads(raw)

    def test_bundle_at_default_budget_stays_valid_json_with_every_section_marked(self):
        raw, original = self._real_shaped_bundle()
        self.assertGreater(len(raw), tb.DEFAULT_TOOL_BUDGET_CHARS)
        store = tb.ToolResultStore()
        text, meta = tb.compact_tool_result(rb.GAME_RECAP_BUNDLE_NAME, raw, store=store)
        self.assertTrue(meta["truncated"])
        self.assertLessEqual(len(text), tb.DEFAULT_TOOL_BUDGET_CHARS)
        payload = json.loads(text)
        self.assertEqual(set(payload["data"]), set(original["data"]))
        self.assertTrue(meta["truncated_sections"])
        expand_tool = tb.make_expand_tool(store)
        for key, section in payload["data"].items():
            if isinstance(section, dict) and section.get("__truncated__"):
                self.assertIn(key, meta["truncated_sections"])
                self.assertIn(tb.TRUNCATION_MARKER_PREFIX, section["marker"])
                self.assertTrue(section["call_id"])
                page = json.loads(expand_tool.func(section["call_id"], offset=0, limit=tb.MAX_EXPAND_LIMIT))
                self.assertEqual(json.loads(page["text"]), original["data"][key])
            else:
                self.assertEqual(section, original["data"][key])
        self.assertEqual(meta["section_truncation"].keys(), original["data"].keys())
        report = tb.budget_report([meta])
        self.assertEqual(report["sections_truncated"], meta["sections_truncated_count"])

    def test_bundle_without_store_still_parses_and_marks_sections(self):
        raw, original = self._real_shaped_bundle()
        text, meta = tb.compact_tool_result("get_game_recap_bundle", raw)
        payload = json.loads(text)
        self.assertEqual(set(payload["data"]), set(original["data"]))
        self.assertTrue(meta["truncated_sections"])
        for key in meta["truncated_sections"]:
            self.assertTrue(payload["data"][key]["__truncated__"])
            self.assertIn(tb.TRUNCATION_MARKER_PREFIX, payload["data"][key]["marker"])

    def test_compacted_text_never_longer_than_original_and_args_are_capped(self):
        original = "x" * 68
        text, meta = tb.compact_tool_result("t", original, budget_chars=64)
        self.assertEqual(text, original)
        self.assertFalse(meta["truncated"])
        self.assertEqual(meta["omitted_chars"], 0)
        huge_args = {"query": "q" * 5000}
        long_original = "y" * 5000
        text2, meta2 = tb.compact_tool_result("t", long_original, args=huge_args, budget_chars=800)
        self.assertLess(len(text2), len(long_original))
        self.assertNotIn("q" * 1000, meta2["marker"])
        self.assertLess(len(meta2["marker"]), 700)

    def test_store_rejects_non_positive_size_with_value_error(self):
        for bad in (-1, 0):
            with self.assertRaises(ValueError):
                tb.ToolResultStore(bad)

    def test_bundle_stays_valid_json_at_documented_budgets_and_marker_is_sent(self):
        raw, original = self._real_shaped_bundle()
        sent_marker = None
        for budget in (8000, 4000, 2500, 1600):
            store = tb.ToolResultStore()
            text, meta = tb.compact_tool_result(
                rb.GAME_RECAP_BUNDLE_NAME, raw, budget_chars=budget, store=store)
            self.assertLessEqual(len(text), budget, budget)
            self.assertTrue(meta["truncated"], budget)
            payload = json.loads(text)
            self.assertEqual(set(payload["data"]), set(original["data"]), budget)
            self.assertIn(tb.TRUNCATION_MARKER_PREFIX, text)
            self.assertTrue(meta["marker"].strip(), budget)
            self.assertIn(meta["marker"].strip(), text, budget)
            sent_marker = meta["marker"]
            # Any truncated section is explicitly marked with an expandable call_id.
            for key, section in payload["data"].items():
                if isinstance(section, dict) and section.get("__truncated__"):
                    self.assertIn(tb.TRUNCATION_MARKER_PREFIX, section["marker"])
                    self.assertTrue(section["call_id"])
                    page = json.loads(tb.make_expand_tool(store).func(section["call_id"], 0, 100))
                    self.assertNotIn("error", page)
        self.assertIsNotNone(sent_marker)

    def test_team_shaped_bundle_keeps_valid_json_and_keys_at_1600(self):
        perf = [f"Player {i} (QB, Team): {200 + i} pass yds" for i in range(30)]
        data = {
            "team_context": {"team": "Eagles", "record": "5-5", "notes": "y" * 1800},
            "season_schedule": {"season": 2036, "games": [{"week": i, "outcome": "W 24-17"} for i in range(18)]},
            "injury_report": {"season": 2036, "week": 11, "injuries": perf},
            "team_efficiency": {"season": 2036, "pace_production": 57.4, "notes": "z" * 1500},
            "roster_depth_chart": {"season": 2036, "players": perf * 2},
        }
        sources = [{"key": k, "tool": "get_" + k, "args": {"_positional": ["8", 2036]},
                    "status": "ok", "chars": 10} for k in data]
        raw = rb._bundle_json("team_week", sources, data, season=2036)
        for budget in (8000, 4000, 2500, 1600):
            text, meta = tb.compact_tool_result(
                rb.TEAM_WEEK_BUNDLE_NAME, raw, budget_chars=budget, store=tb.ToolResultStore())
            self.assertLessEqual(len(text), budget, budget)
            payload = json.loads(text)
            self.assertEqual(set(payload["data"]), set(data), budget)
            self.assertIn(meta["marker"].strip(), text, budget)

    def test_section_is_left_whole_when_its_marker_would_be_longer(self):
        tidy = {"a": 1}
        big = {"rows": [{"name": f"Player {i}", "value": "v" * 40} for i in range(80)]}
        sources = [
            {"key": "tiny", "tool": "get_game_box_score", "args": {}, "status": "ok", "chars": 9},
            {"key": "big", "tool": "get_advanced_game_analytics", "args": {}, "status": "ok", "chars": 5000},
        ]
        raw = rb._bundle_json("game_recap", sources, {"tiny": tidy, "big": big}, season=2036)
        text, meta = tb.compact_tool_result(
            rb.GAME_RECAP_BUNDLE_NAME, raw, budget_chars=1800, store=tb.ToolResultStore())
        payload = json.loads(text)
        self.assertEqual(payload["data"]["tiny"], tidy)
        self.assertTrue(payload["data"]["big"].get("__truncated__"))
        self.assertNotIn("tiny", meta["truncated_sections"])

    def test_exact_head_tail_slices_and_marker_counts(self):
        original = "HEAD-" + ("a" * 997) + "-TAIL"
        text, meta = tb.compact_tool_result("verbose_tool", original, budget_chars=500, args={"k": 1})
        kept = meta["kept_chars"]
        marker = meta["marker"]
        self.assertEqual(len(text), kept + len(marker))
        head_len = max(1, (kept * 2) // 3)
        tail_len = kept - head_len
        expected = original[:head_len] + marker + (original[-tail_len:] if tail_len else "")
        self.assertEqual(text, expected)
        self.assertEqual(meta["sent_chars"], len(expected))
        self.assertEqual(meta["omitted_chars"], len(original) - kept)


if __name__ == "__main__":
    unittest.main()
