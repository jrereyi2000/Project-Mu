"""P8-17: the weekly media step's observability and its timeouts (newsroom/media_guard.py, newsroom/weekly_run.py).

On 2026-11-12 a live weekly run reached `Step 8: newsroom articles`, printed nothing for twelve minutes, wrote no
`llm_usage` row and had to be killed. These tests pin the four things that made the silence possible:

* a stage name and a heartbeat line, so a blocked stage is named in the log instead of being silent;
* a per-request timeout on every media-step model client (without one, google-genai hands httpx
  `timeout=None`, so a stalled response holds its worker thread for ever);
* a bounded database connect (and, where the media step opens its own connection, a bounded lock wait);
* a logged start/finish and duration for the step as a whole.

Every test here fails on the parent commit: the module does not exist there, the clients carry no timeout, and
`run_weekly_swarm` prints no stage line.

Run: python3 -m unittest tests.test_media_guard
"""
import contextlib
import io
import os
import re
import time
import unittest
from unittest import mock

from newsroom import media_guard


class _Capture:
    """A stdout stand-in that keeps every line so a test can read them in order."""

    def __init__(self):
        self.lines = []

    def write(self, text):
        if text:
            self.lines.extend(text.splitlines())
        return len(text)

    def flush(self):
        pass

    @property
    def text(self):
        return "\n".join(self.lines)


class HeartbeatTests(unittest.TestCase):
    def test_a_stage_is_logged_the_moment_it_starts(self):
        out = _Capture()
        with contextlib.redirect_stdout(out):
            with media_guard.Heartbeat(interval=30):
                pass
            beat = media_guard.Heartbeat(interval=30, stream=out)
            beat.stage("national slate: writing the articles")
        self.assertIn("[Newsroom] stage: national slate: writing the articles", out.text)

    def test_a_blocked_stage_does_not_go_silent(self):
        """The P8-17 shape: a stage that blocks must keep logging itself while it blocks."""
        out = _Capture()
        beat = media_guard.Heartbeat(interval=0.05, stream=out)
        with beat:
            beat.stage("agent season summaries")
            time.sleep(0.2)                     # a step that blocks, like a stalled model call
        self.assertGreaterEqual(beat.beats, 1)
        heartbeats = [line for line in out.lines if "heartbeat: agent season summaries" in line]
        self.assertTrue(heartbeats, out.text)
        self.assertRegex(heartbeats[0], r"still running after \d+s")

    def test_the_heartbeat_stops_when_the_stage_ends(self):
        out = _Capture()
        beat = media_guard.Heartbeat(interval=0.05, stream=out)
        with beat:
            beat.stage("brief")
        beats = beat.beats
        time.sleep(0.2)
        self.assertEqual(beat.beats, beats)     # no line after the run left the stage
        self.assertFalse([t for t in __import__("threading").enumerate() if t.name == "media-heartbeat"])

    def test_the_interval_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {media_guard.HEARTBEAT_ENV: "5"}):
            self.assertEqual(media_guard.heartbeat_seconds(), 5.0)
        with mock.patch.dict(os.environ, {media_guard.HEARTBEAT_ENV: "nonsense"}):
            self.assertEqual(media_guard.heartbeat_seconds(), media_guard.DEFAULT_HEARTBEAT_S)

    def test_the_line_buffered_stream_that_a_log_file_needs(self):
        class _Stream:
            def __init__(self):
                self.kwargs = None

            def reconfigure(self, **kwargs):
                self.kwargs = kwargs

        stream = _Stream()
        self.assertTrue(media_guard.line_buffer_stdout(stream))
        self.assertEqual(stream.kwargs, {"line_buffering": True})
        self.assertFalse(media_guard.line_buffer_stdout(io.StringIO()))    # a stream without reconfigure


class TimeoutTests(unittest.TestCase):
    def test_the_gemini_client_carries_a_per_request_timeout(self):
        with mock.patch.dict(os.environ, {media_guard.CALL_TIMEOUT_ENV: "42"}), \
                mock.patch("google.genai.Client") as client:
            media_guard.gemini_client("KEY")
        options = client.call_args.kwargs["http_options"]
        self.assertEqual(options["timeout"], 42_000)      # google-genai takes milliseconds
        self.assertEqual(client.call_args.kwargs["api_key"], "KEY")

    def test_the_go_client_carries_the_same_timeout(self):
        """The default writer is a Go model, so the Go transport is the client most likely to stall."""
        from newsroom.tool_loop import go_transport
        with mock.patch.dict(os.environ, {go_transport.GO_KEY_ENV: "oc_sk_test",
                                          media_guard.CALL_TIMEOUT_ENV: "90"}), \
                mock.patch("google.genai.Client") as client:
            go_transport.go_client(label="test")
        options = client.call_args.kwargs["http_options"]
        self.assertEqual(options.timeout, 90_000)

    def test_every_media_client_builder_passes_the_timeout(self):
        from newsroom import fact_gate, social_publish
        with mock.patch.dict(os.environ, {media_guard.CALL_TIMEOUT_ENV: "11"}), \
                mock.patch("google.genai.Client") as client, \
                mock.patch("newsroom.social_writer.load_api_key", lambda: "KEY"), \
                mock.patch.object(fact_gate, "_env", lambda name: "KEY"):
            fact_gate.client_for_model("gemini-3.8-flash")
            social_publish._gemini_client()
        self.assertEqual(client.call_count, 2)
        for call in client.call_args_list:
            self.assertEqual(call.kwargs["http_options"]["timeout"], 11_000)

    def test_a_database_connect_is_bounded(self):
        with mock.patch.dict(os.environ, {media_guard.CONNECT_TIMEOUT_ENV: "7"}):
            self.assertEqual(media_guard.db_connect_kwargs()["connect_timeout"], 7)
        self.assertEqual(media_guard.DEFAULT_CONNECT_TIMEOUT_S,
                         media_guard._seconds("MU_MEDIA_DB_CONNECT_TIMEOUT_S",
                                              media_guard.DEFAULT_CONNECT_TIMEOUT_S, 1.0))

    def test_a_lock_wait_is_bounded_too(self):
        with mock.patch.dict(os.environ, {media_guard.LOCK_TIMEOUT_ENV: "2"}):
            self.assertEqual(media_guard.db_lock_timeout_options(), "-c lock_timeout=2000")
            self.assertEqual(media_guard.db_connect_kwargs(lock_timeout=True)["options"], "-c lock_timeout=2000")


class _Cur:
    """A cursor that answers the weekly run's own queries: nothing published, lock taken."""

    def __init__(self, statements):
        self.statements = statements
        self._sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._sql = sql
        self.statements.append(" ".join(sql.split()))

    def fetchone(self):
        if "pg_try_advisory_lock" in self._sql:
            return (True,)
        return None

    def fetchall(self):
        return []


class _Conn:
    def __init__(self, statements):
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cur(self.statements)

    def commit(self):
        pass


class MediaRunProgressTests(unittest.TestCase):
    """`run_weekly_swarm` names each stage as it starts it and logs how long the run took."""

    def _run(self, out):
        import newsroom.weekly_run as weekly_run
        import newsroom.swarm_dispatcher as swarm
        import newsroom.social_publish as social

        statements = []

        class _Dispatcher:
            api_key = "KEY"

            def __init__(self, debug_mode=False):
                statements.append("dispatcher")

            def dispatch_weekly_national(self, brief, **kw):
                statements.append("national")

            def dispatch_weekly_fantasy(self, season, week, **kw):
                statements.append("fantasy")

        def summaries(*a, **kw):
            out.lines.append("[test] summaries called")      # where the log says the stage is
            return 0

        with mock.patch("psycopg.connect", lambda *a, **kw: _Conn(statements)), \
                mock.patch.object(weekly_run, "national_slate_exists", lambda *a: False), \
                mock.patch.object(weekly_run, "fantasy_slate_exists", lambda *a: False), \
                mock.patch.object(social, "social_slate_exists", lambda *a: False), \
                mock.patch.object(weekly_run, "update_writer_relationships",
                                  lambda *a, **kw: {"graded": 0, "changed": 0}), \
                mock.patch("newsroom.agent_memory.refresh_season_summaries", summaries), \
                mock.patch.object(swarm, "SwarmDispatcher", _Dispatcher), \
                mock.patch.object(swarm, "build_weekly_assignment_brief", lambda *a, **kw: {}), \
                mock.patch.object(social, "run_social_week", lambda *a, **kw: {"status": "published"}):
            res = weekly_run.run_weekly_swarm(season=2026, week=2)
        return res

    def test_the_run_names_each_stage_and_how_long_it_took(self):
        out = _Capture()
        with contextlib.redirect_stdout(out):
            res = self._run(out)
        self.assertEqual(res["status"], "published")
        self.assertIn("[Newsroom] stage: agent season summaries (through Week 1)", out.text)
        self.assertIn("[Newsroom] stage: national slate: writing the articles (Season 2026 Week 2)", out.text)
        self.assertIn("[Newsroom] stage: Agent Wire posts (Season 2026 Week 2)", out.text)
        self.assertRegex(out.text, r"\[Newsroom\] weekly media run finished in \d+\.\d+s: season 2026, week 2")

    def test_the_stage_line_lands_before_the_work_it_names(self):
        """The point of the line: the log says what it is doing before it starts doing it."""
        out = _Capture()
        with contextlib.redirect_stdout(out):
            self._run(out)
        stage = out.text.index("[Newsroom] stage: agent season summaries")
        called = out.text.index("[test] summaries called")
        self.assertLess(stage, called)

    def test_a_failed_run_says_so_and_how_long_it_took(self):
        import newsroom.weekly_run as weekly_run
        out = _Capture()

        def boom(*a, **kw):
            raise RuntimeError("a stalled call gave up")

        with contextlib.redirect_stdout(out), \
                mock.patch("psycopg.connect", lambda *a, **kw: _Conn([])), \
                mock.patch.object(weekly_run, "national_slate_exists", lambda *a: False), \
                mock.patch.object(weekly_run, "fantasy_slate_exists", lambda *a: False), \
                mock.patch("newsroom.social_publish.social_slate_exists", lambda *a: False), \
                mock.patch("newsroom.agent_memory.refresh_season_summaries", boom):
            with self.assertRaises(RuntimeError):
                weekly_run.run_weekly_swarm(season=2026, week=2)
        self.assertRegex(out.text, r"weekly media run FAILED after \d+\.\d+s: RuntimeError: a stalled call gave up")

    def test_the_media_run_opens_the_database_with_a_bounded_connect(self):
        import newsroom.weekly_run as weekly_run
        seen = {}

        def connect(conn_info, **kwargs):
            seen.update(kwargs)
            raise RuntimeError("stop here")

        with mock.patch("psycopg.connect", connect):
            with self.assertRaises(RuntimeError):
                weekly_run.run_weekly_swarm(season=2026, week=2)
        self.assertEqual(seen.get("connect_timeout"), int(media_guard.connect_timeout_seconds()))
        self.assertTrue(seen.get("options", "").startswith("-c lock_timeout="))


class ArticleStepTests(unittest.TestCase):
    """`pipeline.weekly_capture.step_articles` puts the step's start and its wall time in the same log."""

    def test_the_articles_step_logs_its_start_and_its_duration(self):
        import pipeline.weekly_capture as wc
        out = _Capture()
        with contextlib.redirect_stdout(out), \
                mock.patch("newsroom.weekly_run.run_weekly_swarm",
                           lambda **kw: {"status": "published", "week": kw.get("week")}):
            res = wc.step_articles(2026, week=2)
        self.assertEqual(res["status"], "published")
        self.assertRegex(out.text, r"Articles: newsroom slate for Week 2 \(season 2026\) starting")
        self.assertRegex(out.text, r"Articles: newsroom finished in \d+\.\d+s \(published\)")

    def test_a_failing_media_step_still_stops_the_week_with_its_time_logged(self):
        import pipeline.weekly_capture as wc

        def boom(**kw):
            raise RuntimeError("a stalled call gave up")

        with mock.patch("newsroom.weekly_run.run_weekly_swarm", boom):
            with self.assertRaises(wc.WeekStopped) as ctx:
                wc.step_articles(2026, week=2)
        self.assertIn("Articles failed", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
