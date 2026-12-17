"""SwarmDispatcher._execute_agent must only save real model output to news_feed. No database required
(psycopg.connect is mocked). Needs the project's Python deps (psycopg, langchain_core) to import the dispatcher.

Run: python3 -m unittest tests.test_article_saving
"""
import importlib.util
import unittest
from unittest import mock

DEPS_AVAILABLE = all(importlib.util.find_spec(m) for m in ("psycopg", "langchain_core"))


def compiled_prompt():
    return {
        "display_name": "Bill Barnwell", "handle": "@billbarnwell", "content_type": "ARTICLE",
        "archetype": "BARNWELL", "article_type": "MACRO_SLATE_RECAP", "article_type_name": "The Macro Slate Recap",
        "playoff_override": None, "temporal_mode": "RETROSPECTIVE", "recap_week": 6,
        "system_instruction": "sys", "task_instruction": "task",
    }


@unittest.skipUnless(DEPS_AVAILABLE, "project dependencies (psycopg, langchain_core) not installed")
class ArticleSavingTests(unittest.TestCase):
    def setUp(self):
        from newsroom import swarm_dispatcher
        self.module = swarm_dispatcher
        self.sd = swarm_dispatcher.SwarmDispatcher.__new__(swarm_dispatcher.SwarmDispatcher)
        self.sd.debug_mode = False
        self.sd.db = mock.Mock(db_conn_info="stub")
        self.sd.entity_tagger = mock.Mock()
        self.sd.tools_for = lambda article_type=None: []
        self.sd._ballot_brief = lambda *a, **k: None

    def run_agent(self, **kwargs):
        with mock.patch.object(self.module.psycopg, "connect") as connect:
            res = self.sd._execute_agent(compiled_prompt(), 2035, 7, None, slot="Hero Slot", **kwargs)
        return res, connect

    def test_mock_output_is_never_saved(self):
        res, connect = self.run_agent(live=False, save_to_db=True)
        connect.assert_not_called()
        self.assertIsNone(res["article_id"])

    def test_a_gemini_model_is_rejected_and_not_saved(self):
        """A retired Gemini id is refused with a Go-only failure; no Google client is built and nothing is saved."""
        with mock.patch("newsroom.tool_loop.go_transport.go_client",
                        side_effect=AssertionError("a Go client was built for a retired id")), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a Google client was built")):
            res, connect = self.run_agent(live=True, save_to_db=True, model="gemini-3.8-flash")
        connect.assert_not_called()
        self.assertIsNone(res["article_id"])
        self.assertIn("Go model required", res["error"])
        self.assertIn("gemini-3.8-flash", res["error"])

    def test_missing_go_key_is_not_saved(self):
        """The default writer is `glm-5.3-flash` (D3): with no Go key its own error is reported and nothing is
        saved, and no Google API key can stand in for it."""
        with mock.patch("newsroom.tool_loop.go_transport.go_client",
                        side_effect=ValueError("OPENCODE_GO_API_KEY is not set")), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a Google client was built")):
            res, connect = self.run_agent(live=True, save_to_db=True)
        connect.assert_not_called()
        self.assertIsNone(res["article_id"])
        self.assertIn("OPENCODE_GO_API_KEY", res["error"])
        self.assertIn("Go client unavailable", res["error"])

    def test_a_model_exception_is_not_saved(self):
        """A Go writer call that raises reports a Go-model error and saves nothing (no paid fallback)."""
        client = mock.Mock()
        client.chats.create.side_effect = RuntimeError("quota")
        with mock.patch("newsroom.tool_loop.go_transport.go_client", return_value=client):
            res, connect = self.run_agent(live=True, save_to_db=True)
        connect.assert_not_called()
        self.assertIsNone(res["article_id"])
        self.assertIn("quota", res["error"])
        self.assertIn("Go model error", res["error"])


if __name__ == "__main__":
    unittest.main()
