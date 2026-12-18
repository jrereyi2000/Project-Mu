"""Offline tests for A1 composite research bundles (Spike 5, M-5736)."""
import json
import unittest
from unittest import mock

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
        from newsroom.run_context import article_run_context

        with article_run_context(2026, 12):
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
        from newsroom.run_context import article_run_context

        queries = {
            "get_team_context": lambda team: _pretty({"team": team}),
        }
        with article_run_context(2026, 12):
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


class FailedQueryTests(unittest.TestCase):
    """Audit M-5795 MED-1: real db_tools return 'Error: ...' strings instead of raising."""

    def test_error_strings_and_error_json_are_errors_not_executed_text(self):
        cases = [
            ("Error: connection refused", "connection refused"),
            ("Tool Error: database is down", "database is down"),
            ('{"error":"boom"}', "boom"),
        ]
        for raw, reason_part in cases:
            queries = {name: (lambda *a, _raw=raw, **k: _raw) for name in rb.ALLOWED_BUNDLE_QUERIES}
            payload = json.loads(rb.build_team_week_bundle("DAL", queries=queries))
            self.assertEqual(payload["query_count"], 0, raw)
            for source in payload["sources"]:
                self.assertEqual(source["status"], "error", raw)
                self.assertIn(reason_part, source["reason"])
        # JSON error with a real registry-style team bundle
        queries = {name: (lambda *a, **k: {"error": "boom"}) for name in rb.ALLOWED_BUNDLE_QUERIES}
        payload = json.loads(rb.build_team_week_bundle("DAL", queries=queries))
        self.assertEqual(payload["query_count"], 0)
        self.assertTrue(all(s["status"] == "error" for s in payload["sources"]))

    def test_not_found_and_not_played_text_stays_text_with_reason(self):
        queries = {
            "get_game_box_score": lambda game_id: "Game ID 5 not found.",
            "get_advanced_game_analytics": lambda game_id: "Game ID 5 has not been played yet as of this article.",
            "get_weekly_slate": lambda week, season=0: "No games found for Season 2026, Week 1.",
            "get_season_standings": lambda season=0: _pretty({"season": season}),
        }
        payload = json.loads(rb.build_game_recap_bundle(5, season=2026, queries=queries))
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertEqual(by_key["box_score"]["status"], "text")
        self.assertIn("not found", by_key["box_score"]["reason"])
        self.assertEqual(by_key["advanced_game_analytics"]["status"], "text")
        self.assertEqual(by_key["week_slate"]["status"], "skipped")  # no week from either payload
        self.assertEqual(by_key["standings"]["status"], "ok")
        self.assertEqual(payload["query_count"], 3)  # two text returns + standings; skip excluded

    def test_real_registry_db_down_reports_five_errors_and_zero_queries(self):
        # The real db_tools functions catch connection failures and RETURN "Error: ..."; the
        # bundle must mark all five as errors, not as executed text results.
        with mock.patch("newsroom.db_tools.psycopg.connect", side_effect=RuntimeError("connection refused")):
            raw = rb.build_team_week_bundle("5")  # real default_query_registry(), no injected fakes
        payload = json.loads(raw)
        self.assertEqual(payload["query_count"], 0)
        self.assertEqual(len(payload["sources"]), 5)
        self.assertTrue(all(s["status"] == "error" for s in payload["sources"]), payload["sources"])
        self.assertTrue(all("connection refused" in s.get("reason", "") for s in payload["sources"]))


class BundleSeasonAndCutoffTests(unittest.TestCase):
    """Audit M-5795 MED-2/MED-3: season resolution and same-cutoff guarantees."""

    def _game_queries(self, calls):
        def box(game_id):
            calls.append(("get_game_box_score", (game_id,), {}))
            # Real box score has week but NO season key.
            return _pretty({"matchup": "Away 10 @ Home 24", "week": 10, "key_performances": []})

        def adv(game_id):
            calls.append(("get_advanced_game_analytics", (game_id,), {}))
            return _pretty({"game_id": game_id, "week": 10, "status": "COMPLETED"})

        def slate(week, season=0):
            calls.append(("get_weekly_slate", (week, season), {}))
            game_id = 473 if season == 2035 else 999
            return _pretty({"season": season, "week": week, "games": [{"game_id": game_id}]})

        def standings(season=0):
            calls.append(("get_season_standings", (season,), {}))
            return _pretty({"season": season, "divisions": []})

        return {
            "get_game_box_score": box,
            "get_advanced_game_analytics": adv,
            "get_weekly_slate": slate,
            "get_season_standings": standings,
        }

    def test_game_bundle_uses_game_season_not_context_season(self):
        from newsroom.run_context import article_run_context

        for requested, expect_note in ((0, False), (2035, False), (2036, True)):
            calls = []
            queries = self._game_queries(calls)
            with article_run_context(2036, 11):
                raw = rb.build_game_recap_bundle(
                    473, season=requested, queries=queries, game_lookup=lambda gid: 2035,
                )
            payload = json.loads(raw)
            self.assertEqual(payload["season"], 2035)
            self.assertEqual(calls[2][1], (10, 2035))
            self.assertEqual(calls[3][1], (2035,))
            self.assertIn(473, [g["game_id"] for g in payload["data"]["week_slate"]["games"]])
            self.assertEqual(payload["data"]["standings"]["season"], 2035)
            if expect_note:
                self.assertIn("disagrees with game season 2035", payload["season_note"])
                by_key = {s["key"]: s for s in payload["sources"]}
                self.assertEqual(by_key["week_slate"]["requested_season"], 2036)
                self.assertIn("using game season 2035", by_key["standings"]["season_note"])
            else:
                self.assertNotIn("season_note", payload)

    def _team_queries(self, calls, *, stored_record="6-11", schedule_record="5-5"):
        def make(name, payload_fn):
            def fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return _pretty(payload_fn(*args, **kwargs))
            return fn

        return {
            "get_team_context": make("get_team_context", lambda team: {"team": "Patriots", "record": stored_record}),
            "get_team_season_schedule": make(
                "get_team_season_schedule",
                lambda team, season=0: {"season": season, "record": schedule_record, "season_schedule": []},
            ),
            "get_team_injury_report": make(
                "get_team_injury_report",
                lambda team, week=0, season=0: {
                    "season": season, "week": week,
                    "injuries": ([{"player_name": "Future Leak"}] if week >= 15 else []),
                },
            ),
            "get_team_efficiency_profile": make(
                "get_team_efficiency_profile", lambda team, season=0: {"season": season, "record": schedule_record},
            ),
            "get_team_roster_depth_chart": make(
                "get_team_roster_depth_chart", lambda team, season=0: {"season": season, "roster": []},
            ),
        }

    def test_team_bundle_skips_team_context_for_a_different_season(self):
        from newsroom.run_context import article_run_context

        calls = []
        queries = self._team_queries(calls)
        with article_run_context(2036, 11):
            payload = json.loads(rb.build_team_week_bundle("Patriots", season=2035, queries=queries))
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertEqual(by_key["team_context"]["status"], "skipped")
        self.assertIn("has no season selector", by_key["team_context"]["reason"])
        self.assertTrue(payload["data"]["team_context"]["skipped"])
        self.assertEqual(payload["query_count"], 4)
        self.assertEqual(payload["data"]["season_schedule"]["season"], 2035)
        self.assertNotIn("get_team_context", [c[0] for c in calls])

    def test_team_bundle_cutoff_replaces_stored_record_and_clamps_injury_week(self):
        from newsroom.run_context import article_run_context

        calls = []
        queries = self._team_queries(calls)
        with article_run_context(2036, 11):
            raw = rb.build_team_week_bundle("Patriots", week=15, queries=queries)
        payload = json.loads(raw)
        self.assertNotIn("6-11", raw)
        self.assertEqual(payload["data"]["team_context"]["record"], "5-5")
        self.assertIn("publication cutoff week 11", payload["data"]["team_context"]["record_source"])
        injury = payload["data"]["injury_report"]
        self.assertEqual(injury["week"], 11)
        self.assertNotIn("Future Leak", raw)
        injury_call = [c for c in calls if c[0] == "get_team_injury_report"][0]
        self.assertEqual(injury_call[1], ("Patriots", 11, 2036))
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertIn("clamped to publication cutoff week 11", by_key["injury_report"]["note"])
        self.assertEqual(by_key["injury_report"]["requested_week"], 15)
        self.assertIn("replaced by visible season_schedule record", by_key["team_context"]["note"])


class AuditM5917RegressionTests(unittest.TestCase):
    """Regressions for audit-cp recheck M-5917 (F3, F4, F5)."""

    def _game_queries(self, calls, *, season_key=False):
        def box(game_id):
            calls.append(("get_game_box_score", (game_id,), {}))
            payload = {"matchup": "Away 10 @ Home 24", "week": 10, "key_performances": []}
            if season_key:
                payload["season"] = 2026
            return _pretty(payload)

        def adv(game_id):
            calls.append(("get_advanced_game_analytics", (game_id,), {}))
            return _pretty({"game_id": game_id, "week": 10, "status": "COMPLETED"})

        def slate(week, season=0):
            calls.append(("get_weekly_slate", (week, season), {}))
            return _pretty({"season": season, "week": week, "games": []})

        def standings(season=0):
            calls.append(("get_season_standings", (season,), {}))
            return _pretty({"season": season, "divisions": []})

        return {
            "get_game_box_score": box,
            "get_advanced_game_analytics": adv,
            "get_weekly_slate": slate,
            "get_season_standings": standings,
        }

    def _team_queries(self, calls):
        def make(name, payload_fn):
            def fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return _pretty(payload_fn(*args, **kwargs))
            return fn

        return {
            "get_team_context": make("get_team_context", lambda team: {
                "team": "Eagles", "record": "6-11", "head_coach": "Coach (current season)"}),
            "get_team_season_schedule": make(
                "get_team_season_schedule",
                lambda team, season=0: {"season": season, "record": "0-0", "season_schedule": []},
            ),
            "get_team_injury_report": make(
                "get_team_injury_report",
                lambda team, week=0, season=0: {
                    "season": season, "week": week, "injuries": [{"player_name": "Future Leak"}]},
            ),
            "get_team_efficiency_profile": make(
                "get_team_efficiency_profile", lambda team, season=0: {"season": season, "record": "0-0"},
            ),
            "get_team_roster_depth_chart": make(
                "get_team_roster_depth_chart",
                lambda team, season=0: {"season": season, "roster": [{"name": "Future Roster Leak"}]},
            ),
        }

    def test_later_season_cutoff_zero_skips_injury_and_roster(self):
        from newsroom.run_context import article_run_context

        for week in (0, 15):
            calls = []
            queries = self._team_queries(calls)
            with article_run_context(2035, 5):
                raw = rb.build_team_week_bundle("Eagles", week=week, season=2036, queries=queries)
            payload = json.loads(raw)
            by_key = {s["key"]: s for s in payload["sources"]}
            self.assertEqual(by_key["injury_report"]["status"], "skipped")
            self.assertIn("cutoff week 0", by_key["injury_report"]["reason"])
            self.assertEqual(by_key["roster_depth_chart"]["status"], "skipped")
            self.assertIn("cutoff week 0", by_key["roster_depth_chart"]["reason"])
            self.assertTrue(payload["data"]["injury_report"]["skipped"])
            self.assertTrue(payload["data"]["roster_depth_chart"]["skipped"])
            self.assertNotIn("Future Leak", raw)
            self.assertNotIn("Future Roster Leak", raw)
            called = [c[0] for c in calls]
            self.assertNotIn("get_team_injury_report", called)
            self.assertNotIn("get_team_roster_depth_chart", called)

    def test_failed_season_lookup_skips_slate_and_standings_unless_explicit_season(self):
        from newsroom.run_context import article_run_context

        def failing_lookup(game_id):
            raise RuntimeError("lookup failed")

        for lookup in (lambda gid: None, failing_lookup):
            calls = []
            queries = self._game_queries(calls)
            with article_run_context(2036, 11):
                payload = json.loads(rb.build_game_recap_bundle(
                    473, season=0, queries=queries, game_lookup=lookup))
            self.assertIn("could not be resolved", payload["season_note"])
            by_key = {s["key"]: s for s in payload["sources"]}
            self.assertEqual(by_key["week_slate"]["status"], "skipped")
            self.assertEqual(by_key["standings"]["status"], "skipped")
            self.assertTrue(payload["data"]["week_slate"]["skipped"])
            self.assertTrue(payload["data"]["standings"]["skipped"])
            self.assertEqual([c[0] for c in calls],
                             ["get_game_box_score", "get_advanced_game_analytics"])
            self.assertEqual(payload["query_count"], 2)

        calls = []
        queries = self._game_queries(calls)
        with article_run_context(2036, 11):
            payload = json.loads(rb.build_game_recap_bundle(
                473, season=2036, queries=queries, game_lookup=lambda gid: None))
        self.assertIn("unverified", payload["season_note"])
        self.assertEqual(calls[2][1], (10, 2036))
        self.assertEqual(calls[3][1], (2036,))
        self.assertEqual(payload["query_count"], 4)

    def test_default_lookup_is_actually_used_when_no_query_map_is_injected(self):
        from newsroom.run_context import article_run_context

        calls = []
        queries = self._game_queries(calls)
        with article_run_context(2036, 11), \
                mock.patch.object(rb, "default_query_registry", return_value=queries), \
                mock.patch.object(rb, "default_game_season_lookup", return_value=2035) as lookup:
            payload = json.loads(rb.build_game_recap_bundle(473, season=0, queries=None, game_lookup=None))
        lookup.assert_called_once_with(473)
        self.assertEqual(payload["season"], 2035)
        self.assertEqual(calls[2][1], (10, 2035))
        self.assertEqual(calls[3][1], (2035,))
        self.assertNotIn("season_note", payload)

    def test_no_context_prior_season_team_bundle_skips_mixed_season_team_context(self):
        calls = []
        queries = self._team_queries(calls)
        with mock.patch("newsroom.db_tools.resolve_season", return_value=2036):
            payload = json.loads(rb.build_team_week_bundle("Eagles", season=2035, queries=queries))
        by_key = {s["key"]: s for s in payload["sources"]}
        self.assertEqual(by_key["team_context"]["status"], "skipped")
        self.assertIn("current league season is 2036", by_key["team_context"]["reason"])
        self.assertTrue(payload["data"]["team_context"]["skipped"])
        self.assertNotIn("get_team_context", [c[0] for c in calls])


if __name__ == "__main__":
    unittest.main()
