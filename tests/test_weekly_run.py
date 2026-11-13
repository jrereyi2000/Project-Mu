"""Unit tests for picking the newsroom publication week (newsroom/weekly_run.py). No database required.

Run: python3 -m unittest tests.test_weekly_run
"""
import contextlib
import importlib
import io
import os
import sys
import unittest

from unittest import mock

from newsroom import weekly_run
from newsroom.article_jobs import ArticleJob
from newsroom.weekly_run import FINAL_WEEK, publication_week, update_writer_relationships


def weeks(*rows):
    """rows: (week, non_bye_games, completed_games)"""
    return list(rows)


class _Cursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Conn:
    def __init__(self):
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor()

    def commit(self):
        self.committed = True


class WriterRelationshipUpkeepTests(unittest.TestCase):
    """The weekly run grades season calls before applying last week's graded picks/calls."""

    def _run(self, week, season, graded=1, changed=2):
        conn = _Conn()
        order = []
        with mock.patch("psycopg.connect", return_value=conn), \
                mock.patch("newsroom.agent_memory.grade_season_calls",
                           side_effect=lambda cur, s: order.append(("grade", s)) or graded), \
                mock.patch("newsroom.relationships.apply_graded",
                           side_effect=lambda cur, s, w: order.append(("apply", s, w)) or changed), \
                mock.patch("newsroom.relationships.decay",
                           side_effect=lambda cur, s: order.append(("decay", s)) or changed):
            result = update_writer_relationships("dsn", season, week)
        return result, order, conn

    def test_regular_week_grades_then_applies_last_week(self):
        result, order, conn = self._run(week=3, season=2026)
        self.assertEqual(result, {"graded": 1, "changed": 2})
        self.assertEqual(order, [("grade", 2026), ("apply", 2026, 2)])
        self.assertTrue(conn.committed)

    def test_week_one_grades_and_applies_last_season_before_decaying(self):
        """B1 (chunk 8): the season-end calls are graded at the next Week 1 and were never applied, so MVP and the
        awards moved no trust. The whole finished season is applied before the decay."""
        result, order, conn = self._run(week=1, season=2026)
        self.assertEqual(order, [("grade", 2025), ("apply", 2025, None), ("decay", 2026)])
        self.assertEqual(result, {"graded": 1, "changed": 4})       # 2 applied + 2 decayed
        self.assertTrue(conn.committed)

    def test_a_failure_is_reported_and_never_raised(self):
        with mock.patch("psycopg.connect", side_effect=RuntimeError("no database")):
            result = update_writer_relationships("dsn", 2026, 3)
        self.assertIn("no database", result["error"])


class PublicationWeekTests(unittest.TestCase):
    def test_no_games_played_publishes_week_1(self):
        self.assertEqual(publication_week(weeks((1, 16, 0), (2, 16, 0))), 1)

    def test_empty_schedule_publishes_week_1(self):
        self.assertEqual(publication_week([]), 1)

    def test_after_week_5_finishes_publish_week_6(self):
        rows = weeks(*[(w, 16, 16) for w in range(1, 6)], (6, 14, 0), (7, 15, 0))
        self.assertEqual(publication_week(rows), 6)

    def test_partially_played_week_does_not_count(self):
        # User played their Week 6 game; CPU games not simmed yet -> still the Week 6 slate.
        rows = weeks(*[(w, 16, 16) for w in range(1, 6)], (6, 14, 1))
        self.assertEqual(publication_week(rows), 6)

    def test_bye_rows_are_ignored(self):
        # 14 real games + bye rows; non_bye_games already excludes byes.
        rows = weeks((1, 16, 16), (2, 14, 14))
        self.assertEqual(publication_week(rows), 3)

    def test_week_18_rolls_into_wild_card_slate(self):
        rows = weeks(*[(w, 16, 16) for w in range(1, 19)], (19, 6, 0))
        self.assertEqual(publication_week(rows), 19)

    def test_conference_championships_publish_super_bowl_bye_slate(self):
        rows = weeks(*[(w, 16, 16) for w in range(1, 19)], (19, 6, 6), (20, 4, 4), (21, 2, 2))
        self.assertEqual(publication_week(rows), 22)

    def test_nothing_to_publish_after_super_bowl(self):
        rows = weeks((21, 2, 2), (FINAL_WEEK, 1, 1))
        self.assertIsNone(publication_week(rows))

    def test_week_with_only_byes_is_not_finished(self):
        rows = weeks((1, 16, 16), (2, 0, 0))
        self.assertEqual(publication_week(rows), 2)


class ShortCallModelDefaultTests(unittest.TestCase):
    """D3 (JR 2026-11-13): every short-call site defaults to `glm-5.3-flash` on OpenCode Go, and an env value
    still wins. The module binds its defaults at import, so each case reloads it with the env it wants and
    `tearDown` rebinds it to this process's real environment."""

    KEYS = ("AGENT_MEMORY_MODEL", "SOCIAL_MODEL")

    def tearDown(self):
        importlib.reload(weekly_run)

    def _reload_with(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in self.KEYS}
        clean.update(env)
        with mock.patch.dict(os.environ, clean, clear=True):
            return importlib.reload(weekly_run)

    def test_short_call_defaults_are_glm_when_unset(self):
        module = self._reload_with()
        self.assertEqual(module.MEMORY_MODEL, "glm-5.3-flash")
        self.assertEqual(module.SOCIAL_MODEL, "glm-5.3-flash")
        # and the GLM id is a Go call without any LLM_PROVIDER_* var being set
        from engines.llm_provider import resolve_provider
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_provider(source="agent_memory", model=module.MEMORY_MODEL), "go")
            self.assertEqual(resolve_provider(source="agent_wire", model=module.SOCIAL_MODEL), "go")

    def test_an_env_value_still_wins_over_the_glm_default(self):
        module = self._reload_with(AGENT_MEMORY_MODEL="gemini-3.8-flash",
                                   SOCIAL_MODEL="muse-spark-1.3-contributor")
        self.assertEqual(module.MEMORY_MODEL, "gemini-3.8-flash")
        self.assertEqual(module.SOCIAL_MODEL, "muse-spark-1.3-contributor")

    def test_the_article_default_is_not_part_of_this_flip(self):
        """Every article already wrote on GLM (`newsroom/model_default.py`, 2026-11-12), so D3 changes no article."""
        from newsroom.model_default import DEFAULT_WRITER_MODEL
        module = self._reload_with()
        self.assertEqual(module.DEFAULT_MODEL, DEFAULT_WRITER_MODEL)
        self.assertEqual(DEFAULT_WRITER_MODEL, "glm-5.3-flash")


class _RunCursor:
    """Answers the weekly run's own SQL and the id reservation from one fake connection.

    `nextval` returns the next block of ids in reverse order, so a passing test proves that
    `reserve_feed_ids` sorts them rather than trusting the server's row order.
    """

    def __init__(self, conn):
        self.conn = conn
        self._row = None
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        statement = " ".join(sql.split())
        self.conn.statements.append(statement)
        self._row, self._rows = None, []
        if "nextval" in statement:
            n = int(params[0])
            ids = list(range(self.conn.next_id, self.conn.next_id + n))
            self.conn.next_id += n
            self.conn.nextval_calls += 1
            self._rows = [(i,) for i in reversed(ids)]
        elif "pg_try_advisory_lock" in statement:
            self._row = (True,)

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _RunConn:
    def __init__(self):
        self.statements = []
        self.next_id = 900
        self.nextval_calls = 0
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _RunCursor(self)

    def commit(self):
        self.commits += 1


class ArticleStageTests(unittest.TestCase):
    """One article stage (plan U3): both slates planned together, ids reserved once, one pool."""

    def _run(self, *, dry_run=False, national=True, fantasy=True, social=False,
             national_exists=False, fantasy_exists=False,
             article_workers=None, social_workers=None, max_workers=None,
             nat_saved=True, fan_saved=True,
             fact_gate="19 articles written, 19 fact-gated (0 flagged)"):
        conn = _RunConn()
        captured = {"conn": conn, "connects": [], "planners": [], "runs": [], "socials": []}
        self.captured = captured
        out = io.StringIO()

        class _Dispatcher:
            api_key = "KEY"

            def __init__(self, debug_mode=False):
                self.debug_mode = debug_mode

            def plan_weekly_national(self, brief, season, week, article_count=None):
                captured["planners"].append(("national", season, week))
                return [ArticleJob("national", "Hero Slot", "Hero by A", dict(brief), 1, "GAME_RECAP"),
                        ArticleJob("national", "Slot 1", "Recap by B", dict(brief), 2, "GAME_RECAP")]

            def plan_weekly_fantasy(self, season, week):
                captured["planners"].append(("fantasy", season, week))
                return [ArticleJob("fantasy", "Fantasy 1", "Start/Sit by C", {}, None, "FANTASY_START_SIT")]

        def fake_run(dispatcher, jobs, **kw):
            captured["runs"].append({"jobs": jobs, **kw})
            seen = {"national": 0, "fantasy": 0}
            results = []
            for job in jobs:
                index = seen[job.desk]
                seen[job.desk] += 1
                flag = nat_saved if job.desk == "national" else fan_saved
                saved = not dry_run and (flag is True or (flag == "partial" and index == 0))
                results.append({
                    "article_id": 700 + len(results) if saved else None,
                    "error": None if saved else "Gemini error: 429 rate limit",
                    "slot": job.slot,
                    "article_type": job.article_type,
                })
            return results

        def fake_social(conn_info, season, week, **kw):
            captured["socials"].append(kw)
            return {"status": "dry_run" if kw.get("dry_run") else "published", "saved": 0}

        def fake_connect(*a, **kw):
            captured["connects"].append(kw)
            return conn

        with contextlib.redirect_stdout(out), \
                mock.patch("psycopg.connect", fake_connect), \
                mock.patch.object(weekly_run, "national_slate_exists", lambda *a: national_exists), \
                mock.patch.object(weekly_run, "fantasy_slate_exists", lambda *a: fantasy_exists), \
                mock.patch("newsroom.social_publish.social_slate_exists", lambda *a: False), \
                mock.patch.object(weekly_run, "update_writer_relationships",
                                  lambda *a, **kw: {"graded": 0, "changed": 0}), \
                mock.patch.object(weekly_run, "fact_gate_summary", lambda *a: fact_gate), \
                mock.patch("newsroom.agent_memory.refresh_season_summaries", lambda *a, **kw: 0), \
                mock.patch("newsroom.swarm_dispatcher.SwarmDispatcher", _Dispatcher), \
                mock.patch("newsroom.swarm_dispatcher.build_weekly_assignment_brief",
                           lambda *a, **kw: {"season": 2026}), \
                mock.patch("newsroom.article_jobs.run_article_jobs", fake_run), \
                mock.patch("newsroom.social_publish.run_social_week", fake_social):
            res = weekly_run.run_weekly_swarm(season=2026, week=3, dry_run=dry_run, db_conn_info="dsn",
                                              national=national, fantasy=fantasy, social=social,
                                              article_workers=article_workers, social_workers=social_workers,
                                              max_workers=max_workers)
        return res, out.getvalue()

    def test_both_slates_run_in_one_pool(self):
        self._run()
        self.assertEqual(len(self.captured["runs"]), 1, "one pool for national + Mu Fantasy")
        run = self.captured["runs"][0]
        self.assertEqual([j.desk for j in run["jobs"]], ["national", "national", "fantasy"])
        self.assertEqual(self.captured["planners"], [("national", 2026, 3), ("fantasy", 2026, 3)])

    def test_one_id_block_is_reserved_with_the_national_ids_first(self):
        self._run()
        conn = self.captured["conn"]
        self.assertEqual(conn.nextval_calls, 1, "one reservation for both slates")
        jobs = self.captured["runs"][0]["jobs"]
        ids = [j.feed_id for j in jobs]
        self.assertTrue(all(i is not None for i in ids))
        self.assertEqual(ids, sorted(ids), "ids ascend in commission order")
        national_ids = [j.feed_id for j in jobs if j.desk == "national"]
        fantasy_ids = [j.feed_id for j in jobs if j.desk == "fantasy"]
        self.assertLess(max(national_ids), min(fantasy_ids), "the national block comes first")
        self.assertEqual(conn.commits, 1)

    def test_the_pool_gets_the_article_workers_and_the_retry_rule(self):
        self._run(article_workers=7)
        run = self.captured["runs"][0]
        self.assertEqual(run["max_workers"], 7)
        self.assertEqual((run["season"], run["week"]), (2026, 3))
        self.assertEqual(run["model"], weekly_run.DEFAULT_MODEL)
        self.assertTrue(run["live"])
        self.assertTrue(run["save_to_db"])
        self.assertTrue(run["should_requeue"]({"error": "429 Too Many Requests"}))
        self.assertFalse(run["should_requeue"]({"error": "Gemini error: 400 bad request"}))

    def test_the_article_pool_defaults_to_the_constant(self):
        self._run()
        self.assertEqual(self.captured["runs"][0]["max_workers"], weekly_run.ARTICLE_WORKERS)

    def test_an_existing_national_slate_runs_the_fantasy_jobs_only(self):
        res, log = self._run(national_exists=True)
        self.assertEqual(self.captured["planners"], [("fantasy", 2026, 3)])
        self.assertEqual([j.desk for j in self.captured["runs"][0]["jobs"]], ["fantasy"])
        self.assertEqual(self.captured["conn"].nextval_calls, 1, "one id for the one fantasy job")
        self.assertEqual(res["national"], "skipped_exists")
        self.assertIn("[Newsroom] National slate: skipped_exists.", log)

    def test_an_existing_fantasy_slate_runs_the_national_jobs_only(self):
        res, _ = self._run(fantasy_exists=True)
        self.assertEqual(self.captured["planners"], [("national", 2026, 3)])
        self.assertEqual([j.desk for j in self.captured["runs"][0]["jobs"]], ["national", "national"])
        self.assertEqual(res["fantasy"], "skipped_exists")

    def test_a_dry_run_reserves_nothing(self):
        res, _ = self._run(dry_run=True)
        self.assertEqual(self.captured["conn"].nextval_calls, 0)
        self.assertEqual(len(self.captured["connects"]), 1, "the advisory-lock connection only")
        run = self.captured["runs"][0]
        self.assertEqual([j.feed_id for j in run["jobs"]], [None, None, None])
        self.assertFalse(run["live"])
        self.assertFalse(run["save_to_db"])
        self.assertEqual(res["status"], "dry_run")

    def test_max_workers_sets_both_pools(self):
        self._run(social=True, max_workers=4)
        self.assertEqual(self.captured["runs"][0]["max_workers"], 4)
        self.assertEqual([s["max_workers"] for s in self.captured["socials"]], [4])

    def test_the_fact_gate_summary_is_still_printed(self):
        _, log = self._run(fact_gate="19 articles written, 19 fact-gated (0 flagged)")
        self.assertIn("[Newsroom] Fact gate: 19 articles written, 19 fact-gated (0 flagged).", log)

    def test_a_national_slate_that_saved_no_article_is_not_published(self):
        """The old unconditional status recorded a week of failed writer calls as done, so no run retried it."""
        res, log = self._run(nat_saved=False)
        self.assertEqual(res["national"], "failed_no_articles")
        self.assertEqual(res["status"], "failed_no_articles")
        self.assertIn("[Newsroom] National slate: 0 of 2 articles saved (every writer call failed); "
                      "leaving the week unpublished so it is retried, not recorded as published.", log)
        self.assertEqual(res["fantasy"], "published", "the fantasy desk keeps its own status")

    def test_a_national_slate_where_every_article_saved_is_published(self):
        res, _ = self._run()
        self.assertEqual(res["national"], "published")
        self.assertEqual(res["status"], "published")

    def test_a_partly_written_national_slate_still_counts_as_published(self):
        res, log = self._run(nat_saved="partial")
        self.assertEqual(res["national"], "published")
        self.assertNotIn("0 of 2 articles saved", log)

    def test_a_dry_run_stays_a_dry_run(self):
        res, _ = self._run(dry_run=True)
        self.assertEqual(res["national"], "dry_run")
        self.assertEqual(res["fantasy"], "dry_run")
        self.assertEqual(res["status"], "dry_run")

    def test_a_fantasy_slate_that_saved_no_article_is_not_published(self):
        res, log = self._run(fan_saved=False)
        self.assertEqual(res["fantasy"], "failed_no_articles")
        self.assertEqual(res["status"], "failed_no_articles")
        self.assertIn("[Newsroom] Mu Fantasy slate: 0 of 1 articles saved (every writer call failed); "
                      "leaving the week unpublished so it is retried, not recorded as published.", log)
        self.assertEqual(res["national"], "published", "the national desk keeps its own status")


class WorkerConstantTests(unittest.TestCase):
    """The article and social pools have their own defaults, and `MU_MEDIA_*_WORKERS` overrides each."""

    KEYS = ("MU_MEDIA_ARTICLE_WORKERS", "MU_MEDIA_SOCIAL_WORKERS")

    def tearDown(self):
        importlib.reload(weekly_run)

    def _reload_with(self, **env):
        clean = {k: v for k, v in os.environ.items() if k not in self.KEYS}
        clean.update(env)
        with mock.patch.dict(os.environ, clean, clear=True):
            return importlib.reload(weekly_run)

    def test_the_defaults_are_20_articles_and_15_agent_wire_posts(self):
        module = self._reload_with()
        self.assertEqual((module.ARTICLE_WORKERS, module.SOCIAL_WORKERS), (20, 15))

    def test_an_env_value_wins_for_each_pool(self):
        module = self._reload_with(MU_MEDIA_ARTICLE_WORKERS="6", MU_MEDIA_SOCIAL_WORKERS="2")
        self.assertEqual((module.ARTICLE_WORKERS, module.SOCIAL_WORKERS), (6, 2))


class CliWorkerFlagTests(unittest.TestCase):
    """`--article-workers` and `--social-workers` are separate, and `--workers` still sets both."""

    def _main(self, argv):
        seen = {}
        out = io.StringIO()

        def fake_swarm(*a, **kw):
            seen["args"], seen["kwargs"] = a, kw
            return {"status": "published"}

        with contextlib.redirect_stdout(out), \
                mock.patch.object(weekly_run, "run_weekly_swarm", fake_swarm), \
                mock.patch.object(sys, "argv", ["weekly_run"] + argv):
            weekly_run.main()
        return seen

    def test_the_two_pools_parse_separately(self):
        seen = self._main(["--season", "2026", "--week", "3",
                           "--article-workers", "8", "--social-workers", "3"])
        self.assertEqual(seen["kwargs"]["article_workers"], 8)
        self.assertEqual(seen["kwargs"]["social_workers"], 3)
        self.assertIsNone(seen["kwargs"]["max_workers"])

    def test_workers_still_sets_both(self):
        seen = self._main(["--season", "2026", "--week", "3", "--workers", "6"])
        self.assertEqual(seen["kwargs"]["max_workers"], 6)
        self.assertIsNone(seen["kwargs"]["article_workers"])
        self.assertIsNone(seen["kwargs"]["social_workers"])

    def test_the_help_lists_the_worker_flags_and_says_workers_sets_both(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "argv", ["weekly_run", "--help"]):
            with self.assertRaises(SystemExit):
                weekly_run.main()
        text = " ".join(out.getvalue().split())
        self.assertIn("--article-workers", text)
        self.assertIn("--social-workers", text)
        self.assertIn("Set both the article pool and the Agent Wire worker count", text)


if __name__ == "__main__":
    unittest.main()


