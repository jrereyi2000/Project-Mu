"""The weekly run's Agent Wire step: a week a killed run left behind is finished, a finished one is not.

The live 2026 Week 2 published its 14 national articles and no national Agent Wire slate at all (M-1194): its
`watch_save --once` parent was terminated at Step 8 before the fantasy and social stages, and nothing ever
returns to the week a killed run stopped in — `watch_save` passes its save's own week, so the next save
publishes the next week and the hole is permanent. These tests drive `run_weekly_swarm` with a fake connection
and a fake social desk (no database, no model call).

Run: python3 -m unittest tests.test_weekly_run_social
"""
import contextlib
import io
import unittest
from unittest import mock

import newsroom.social_publish as social
import newsroom.swarm_dispatcher as swarm
import newsroom.weekly_run as weekly_run


class _Cursor:
    """A cursor that answers the weekly run's own queries from `state`.

    state = {"article_weeks": [2], "slates": {2: (0, 0), 3: (114, 14)}} where a slate is (posts, replies).
    """

    def __init__(self, state):
        self.state = state
        self.sql = ""
        self.params = ()
        self._rows = []
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = " ".join(sql.split())
        self.params = params or ()
        self._rows, self._row = [], None
        if "pg_try_advisory_lock" in self.sql:
            # params = (namespace, season * 100 + week): a week another run holds is refused.
            self._row = (self.params[1] % 100 not in self.state.get("busy_weeks", []),)
        elif "DISTINCT week" in self.sql:
            self._rows = [(w,) for w in self.state.get("article_weeks", []) if w < self.params[1]]
        elif "reply_to_id IS NOT NULL" in self.sql:
            self._row = self.state["slates"].get(self.params[1], (0, 0))

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, state):
        self.state = state

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor(self.state)

    def commit(self):
        pass


class _Dispatcher:
    api_key = "KEY"

    def __init__(self, debug_mode=False):
        pass

    def plan_weekly_national(self, brief, season, week, article_count=None):
        return []

    def plan_weekly_fantasy(self, season, week):
        return []


class _Run:
    """Drives `run_weekly_swarm` with a fake connection and a fake social desk."""

    def _run(self, state, social_exists=None, week=3, social_flag=True, dry_run=False,
             raise_on=None, fantasy_exists=False, social_workers=None, max_workers=None):
        calls, out, workers = [], io.StringIO(), []
        self.workers = workers

        def fake_social(conn_info, season, w, **kw):
            if raise_on is not None and w == raise_on:
                raise RuntimeError("boom")
            calls.append((season, w, kw.get("dry_run", False)))
            workers.append(kw.get("max_workers"))
            return {"status": "dry_run" if kw.get("dry_run") else "published", "saved": 114}

        def exists(cur, season, w):
            if social_exists is None:
                posts, replies = state["slates"].get(w, (0, 0))
                return bool(posts and replies)
            return social_exists(w)

        with contextlib.redirect_stdout(out), \
                mock.patch("psycopg.connect", lambda *a, **kw: _Conn(state)), \
                mock.patch.object(weekly_run, "national_slate_exists", lambda *a: False), \
                mock.patch.object(weekly_run, "fantasy_slate_exists", lambda *a: fantasy_exists), \
                mock.patch.object(social, "social_slate_exists", exists), \
                mock.patch.object(weekly_run, "update_writer_relationships",
                                  lambda *a, **kw: {"graded": 0, "changed": 0}), \
                mock.patch("newsroom.agent_memory.refresh_season_summaries", lambda *a, **kw: 0), \
                mock.patch.object(swarm, "SwarmDispatcher", _Dispatcher), \
                mock.patch.object(swarm, "build_weekly_assignment_brief", lambda *a, **kw: {}), \
                mock.patch.object(social, "run_social_week", fake_social):
            res = weekly_run.run_weekly_swarm(season=2026, week=week, dry_run=dry_run, social=social_flag,
                                              social_workers=social_workers, max_workers=max_workers)
        return res, calls, out.getvalue()


class KilledWeekTests(_Run, unittest.TestCase):
    """A weekly run finishes the one week a killed run left owed, and only then writes its own."""

    def test_the_next_run_finishes_a_week_a_killed_run_left_behind(self):
        """The live shape: Week 2 has its national articles and no national post; the Week 3 run owes it."""
        res, calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}})
        self.assertEqual(calls, [(2026, 2, False), (2026, 3, False)])
        self.assertIn("Week 2's Agent Wire slate was left unfinished by an earlier run (0 posts, 0 replies stored)",
                      log)
        self.assertEqual(res["status"], "published")

    def test_a_half_written_week_is_finished_too(self):
        """A kill inside the social stage: the posts it saved are reused and the rest written."""
        _, calls, log = self._run({"article_weeks": [2], "slates": {2: (5, 0), 3: (0, 0)}})
        self.assertEqual(calls, [(2026, 2, False), (2026, 3, False)])
        self.assertIn("(5 posts, 0 replies stored): finishing it now", log)

    def test_a_finished_older_week_is_not_published_again(self):
        _, calls, log = self._run({"article_weeks": [2], "slates": {2: (114, 14), 3: (0, 0)}})
        self.assertEqual(calls, [(2026, 3, False)])
        self.assertNotIn("left unfinished", log)

    def test_a_week_that_never_started_is_not_backfilled(self):
        """No national articles means no run ever began that week: nothing is owed."""
        _, calls, log = self._run({"article_weeks": [], "slates": {3: (0, 0)}})
        self.assertEqual(calls, [(2026, 3, False)])
        self.assertNotIn("left unfinished", log)

    def test_a_week_another_run_holds_is_left_to_it(self):
        _, calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}, "busy_weeks": [2]})
        self.assertEqual(calls, [(2026, 3, False)])
        self.assertIn("already being written by another run", log)

    def test_a_dry_run_names_the_owed_week_and_publishes_nothing_there(self):
        _, calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0), 3: (0, 0)}}, dry_run=True)
        self.assertEqual(calls, [(2026, 3, True)])
        self.assertIn("dry run: not publishing it here", log)

    def test_skip_social_never_backfills(self):
        _, calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}}, social_flag=False)
        self.assertEqual(calls, [])
        self.assertNotIn("left unfinished", log)

    def test_only_the_newest_owed_week_is_finished_and_the_rest_are_named(self):
        _, calls, log = self._run({"article_weeks": [4, 3, 2], "slates": {2: (0, 0), 3: (0, 0), 4: (0, 0)}},
                                  week=4)
        self.assertEqual(calls, [(2026, 3, False), (2026, 4, False)])
        self.assertIn("then the 1 older week(s) still owed", log)

    def test_a_failing_backfill_does_not_take_the_current_week_down(self):
        """AUDIT M-1242 M1: `try/finally` with no `except` let an old week that fails every time raise out
        of the run, so the current week's social was never written and watch_save stopped with WeekStopped."""
        res, calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}}, raise_on=2)
        self.assertEqual(calls, [(2026, 3, False)], "the current week must still be written")
        self.assertIn("Week 2's Agent Wire slate could not be finished (RuntimeError: boom); "
                      "publishing Week 3 anyway", log)
        self.assertIn("that week stays owed for a later run", log)
        self.assertEqual(res["status"], "published")

    def test_a_killed_weeks_lost_fantasy_slate_is_named(self):
        """AUDIT M-1242 M2: the backfill writes the Agent Wire slate only, so a week killed between the
        fantasy and social stages keeps its hole. It must be said, not silently absorbed."""
        _, _calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}})
        self.assertIn("Week 2's Mu Fantasy slate was never written", log)

    def test_a_week_with_its_fantasy_slate_is_not_called_lost(self):
        _, _calls, log = self._run({"article_weeks": [2], "slates": {2: (0, 0)}}, fantasy_exists=True)
        self.assertNotIn("Mu Fantasy slate was never written", log)


class AgentWireWorkerTests(_Run, unittest.TestCase):
    """The Agent Wire has its own pool (plan U3): both calls take `social_workers`, not the article count."""

    def test_both_calls_get_the_social_workers(self):
        _, calls, _ = self._run({"article_weeks": [2], "slates": {2: (0, 0)}}, social_workers=9)
        self.assertEqual(calls, [(2026, 2, False), (2026, 3, False)])
        self.assertEqual(self.workers, [9, 9])

    def test_the_default_is_the_social_constant(self):
        self._run({"article_weeks": [2], "slates": {2: (0, 0)}})
        self.assertEqual(self.workers, [weekly_run.SOCIAL_WORKERS, weekly_run.SOCIAL_WORKERS])

    def test_max_workers_sets_the_agent_wire_pool_too(self):
        # `max_workers` is the back-compat knob: it sets both pools.
        _, calls, _ = self._run({"article_weeks": [2], "slates": {2: (0, 0)}}, max_workers=4)
        self.assertEqual(calls, [(2026, 2, False), (2026, 3, False)])
        self.assertEqual(self.workers, [4, 4])


if __name__ == "__main__":
    unittest.main()
