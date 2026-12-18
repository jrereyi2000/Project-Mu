"""Offline replay test for Spike 5 (A1/A2/C3): deterministic, no DB, no network."""
import json
import unittest
from unittest import mock

from tools import spike5_offline_replay as replay


class Spike5OfflineReplayTests(unittest.TestCase):
    def test_replay_runs_with_sockets_blocked_and_is_deterministic(self):
        def no_socket(*args, **kwargs):
            raise AssertionError("offline replay must not open a network socket")

        with mock.patch("socket.socket", side_effect=no_socket):
            first = replay.run_replay()
            second = replay.run_replay()
        self.assertEqual(first, second)
        self.assertTrue(first["offline"])
        self.assertEqual(first["spike"], "5 (A1/A2/C3)")
        self.assertEqual(first["handoff"], "M-5736")
        self.assertRegex(first["determinism_sha256"], r"^[0-9a-f]{64}$")

    def test_c3_replay_metrics_and_coverage(self):
        result = replay.run_replay()["c3_selective_tool_exposure"]
        self.assertEqual(result["article_type_count"], 68)
        self.assertGreater(result["selective_plans"], 60)
        self.assertEqual(result["required_tools_covered"].split("/")[0],
                         result["required_tools_covered"].split("/")[1])
        self.assertIn("by construction", result["required_tools_coverage_note"])
        self.assertGreater(result["playoff_override_scans"]["cases"], 0)
        self.assertGreater(result["playoff_override_scans"]["selective_plans"], 0)
        self.assertIn("FRANCHISE_STATE_OF_THE_UNION", result["fallback_types"])
        self.assertLess(result["selective_tool_count_max"], result["full_national_tool_count"])
        trade = result["sample_types"]["TRADE_GRADES"]
        self.assertEqual(trade["mode"], "selective")
        self.assertLess(trade["selected_tool_count"], trade["full_tool_count"])
        self.assertGreater(trade["definition_chars_saved"], 0)
        intrinsic = result["sample_types"]["MACRO_SLATE_RECAP"]
        self.assertIn("get_game_recap_bundle", intrinsic["tool_names"])
        self.assertEqual(result["search_check"]["top_match"], "get_game_box_score")

    def test_a1_a2_replay_metrics(self):
        result = replay.run_replay()["a1_a2_bundle_and_budget"]
        self.assertEqual(result["naive_flow"]["tool_calls"], 4)
        self.assertEqual(result["bundle_flow"]["tool_calls"], 1)
        self.assertEqual(result["bundle_flow"]["calls_saved"], 3)
        self.assertEqual(result["bundle_flow"]["query_count"], 4)
        self.assertGreater(result["bundle_flow"]["chars_saved_vs_naive"], 0)
        comp = result["compaction"]
        self.assertTrue(comp["truncated"])
        self.assertTrue(comp["marker_present"])
        self.assertIn("[RESULT TRUNCATED", comp["marker_excerpt"])
        self.assertEqual(comp["budget_chars"], 8000)
        self.assertGreater(comp["original_chars"], comp["budget_chars"])
        self.assertTrue(comp["valid_json"])
        self.assertTrue(comp["all_keys_present"])
        self.assertGreater(comp["omitted_chars"], 0)
        self.assertEqual(comp["expand_kind"], "store")
        self.assertTrue(comp["expand_roundtrip_exact"])
        self.assertTrue(comp["wrapper_text_matches_compaction"])


if __name__ == "__main__":
    unittest.main()
