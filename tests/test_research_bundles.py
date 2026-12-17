"""Offline tests for A1 composite research bundles (Spike 5, M-5736)."""
import json
import unittest

from newsroom.tool_loop import research_bundles as rb


def _pretty(obj):
    return json.dumps(obj, indent=2)


class GameRecapBundleTests(unittest.TestCase):
    def _queries(self, calls):
        def box(game_id):
            calls.append(("get_game_box_score", (game_id,), {}))
            return _pretty({"matchup": "Away 10 @ Home 24", "week": 7, "season": 2026,
                            "key_performances": ["Player X: 2 TD"], "game_script": ["Q1 score"]})

        def adv(game_id):
            calls.append(("get_advanced_game_analytics", (game_id,), {}))
            return _pretty({"game_id": game_id, "week": 7, "status": "COMPLETED", "final": "Away 10 @ Home 24"})

        def slate(week, season=0):
            calls.append(("get_weekly_slate", (week, season), {}))
            return _pretty({"season": season, "week": week, "games": [{"game_id": game_id if False else 3}]})

        def standings(season=0):
            calls.append(("get_season_standings", (season,), {}))
            return _pretty({"season": season, "divisions": []})

        return {
            "get_game_box_score": box,
            "get_advanced_game_analytics": adv,
            "get_weekly_slate": slate,
            "get_season_standings": standings,
        }

    def test_game_recap_bundle_runs_four_queries_and_returns_compact_json(self):
        calls = []
        queries = self._queries(calls)
        out = rb.build_game_recap_bundle(42, season=2026, queries=queries)
        payload = json.loads(out)
        self.assertEqual(payload["bundle"], "game_recap")
        self.assertEqual(payload["version"], rb.BUNDLE_SCHEMA_VERSION)
        self.assertEqual(payload["query_count"], 4)
        self.assertEqual([s["tool"] for s in payload["sources"]], [
            "get_game_box_score", "get_advanced_game_analytics", "get_weekly_slate", "get_season_standings"])
        self.assertEqual([c[0] for c in calls], [
            "get_game_box_score", "get_advanced_game_analytics", "get_weekly_slate", "get_season_standings"])
        # week/season parsed from box score feed the slate call
        self.assertEqual(calls[2][1], (7, 2026))
        self.assertEqual(calls[3][1], (2026,))
        self.assertTrue(all(s["status"] == "ok" for s in payload["sources"]))
        self.assertEqual(payload["data"]["box_score"]["week"], 7)
        self.assertEqual(payload["data"]["advanced_game_analytics"]["final"], "Away 10 @ Home 24")
        self.assertIn("standings", payload["data"])
        # compact JSON: no pretty newlines/spaces between separators
        self.assertNotIn("\n", out)
        self.assertIn('"bundle":"game_recap"', out)

    def test_missing_week_records_explicit_skip_and_still_runs_standings(self):
        calls = []
        queries = self._queries(calls)
        queries["get_game_box_score"] = lambda game_id: _pretty({"matchup": "Away @ Home", "week": None})
        queries["get_advanced_game_analytics"] = lambda game_id: _pretty({"game_id": game_id, "status": "SCHEDULED"})
        out = rb.build_game_recap_bundle(9, season=2026, queries=queries)
        payload = json.loads(out)
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertEqual(by_key["week_slate"]["status"], "skipped")
        self.assertIn("week unavailable", by_key["week_slate"]["reason"])
        self.assertEqual(payload["data"]["week_slate"]["skipped"], True)
        self.assertEqual(by_key["standings"]["status"], "ok")
        self.assertEqual(payload["query_count"], 3)  # box, advanced, standings
        self.assertNotIn("get_weekly_slate", [c[0] for c in calls])

    def test_exception_and_text_returns_are_recorded_explicitly(self):
        def boom(game_id):
            raise RuntimeError("db down")

        queries = {
            "get_game_box_score": boom,
            "get_advanced_game_analytics": lambda game_id: "Game ID 5 not found.",
            "get_weekly_slate": lambda week, season=0: _pretty({"week": week}),
            "get_season_standings": lambda season=0: _pretty({"season": season}),
        }
        payload = json.loads(rb.build_game_recap_bundle(5, season=2026, queries=queries))
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertEqual(by_key["box_score"]["status"], "error")
        self.assertEqual(payload["data"]["box_score"], {"error": "db down"})
        self.assertEqual(by_key["advanced_game_analytics"]["status"], "text")
        self.assertEqual(payload["data"]["advanced_game_analytics"], {"text": "Game ID 5 not found."})
        # week comes from advanced_game_analytics absent -> skipped slate, standings still ok
        self.assertEqual(by_key["week_slate"]["status"], "skipped")
        self.assertEqual(by_key["standings"]["status"], "ok")


class TeamWeekBundleTests(unittest.TestCase):
    def test_team_week_bundle_calls_five_existing_queries_with_args(self):
        calls = []

        def make(name, payload):
            def fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return _pretty(payload)
            return fn

        queries = {
            "get_team_context": make("get_team_context", {"team": "Patriots"}),
            "get_team_season_schedule": make("get_team_season_schedule", {"team": "Patriots", "season": 2026}),
            "get_team_injury_report": make("get_team_injury_report", {"injuries": []}),
            "get_team_efficiency_profile": make("get_team_efficiency_profile", {"team": "Patriots"}),
            "get_team_roster_depth_chart": make("get_team_roster_depth_chart", {"team": "Patriots"}),
        }
        payload = json.loads(rb.build_team_week_bundle("Patriots", week=8, season=2026, queries=queries))
        self.assertEqual(payload["bundle"], "team_week")
        self.assertEqual(payload["query_count"], 5)
        self.assertEqual([s["tool"] for s in payload["sources"]], [
            "get_team_context",
            "get_team_season_schedule",
            "get_team_injury_report",
            "get_team_efficiency_profile",
            "get_team_roster_depth_chart",
        ])
        self.assertEqual([c[0] for c in calls], [s["tool"] for s in payload["sources"]])
        self.assertEqual(calls[2][1], ("Patriots", 8, 2026))
        self.assertEqual(calls[1][1], ("Patriots", 2026))
        self.assertTrue(all(s["status"] == "ok" for s in payload["sources"]))
        self.assertNotIn("\n", json.dumps(payload, separators=(",", ":")))

    def test_missing_query_callable_is_recorded_unavailable_not_silent(self):
        queries = {
            "get_team_context": lambda team: _pretty({"team": team}),
        }
        payload = json.loads(rb.build_team_week_bundle("Patriots", week=8, season=2026, queries=queries))
        statuses = {s["tool"]: s["status"] for s in payload["sources"]}
        self.assertEqual(statuses["get_team_context"], "ok")
        self.assertEqual(statuses["get_team_season_schedule"], "unavailable")
        self.assertEqual(payload["data"]["season_schedule"]["error"], "query get_team_season_schedule is unavailable")
        self.assertEqual(len(payload["sources"]), 5)


class BundleToolContractTests(unittest.TestCase):
    def test_bundle_tools_are_registered_and_do_not_collide_with_existing_tools(self):
        from newsroom import db_tools, fantasy_tools

        existing = {getattr(o, "name", n) for n, o in vars(db_tools).items()
                    if hasattr(o, "name") and hasattr(o, "func")}
        existing |= {t.name for t in fantasy_tools.FANTASY_TOOLS}
        names = {t.name for t in rb.bundle_tools()}
        self.assertEqual(names, {"get_game_recap_bundle", "get_team_week_bundle"})
        self.assertFalse(names & existing)
        for t in rb.bundle_tools():
            self.assertTrue(t.description)
            self.assertTrue(callable(t.func))

    def test_only_read_only_existing_db_tools_are_allowed(self):
        from newsroom import db_tools

        for name in rb.ALLOWED_BUNDLE_QUERIES:
            self.assertTrue(hasattr(db_tools, name), name)
            self.assertTrue(name.startswith("get_"), name)
        with self.assertRaises(ValueError):
            rb._run_query({}, [], {}, "x", "not_a_tool")


if __name__ == "__main__":
    unittest.main()
