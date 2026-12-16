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
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx

from newsroom import media_guard

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _kill_when_printed(child, ready_path: str, signal_number: int = signal.SIGTERM) -> None:
    """Kill a child the way the live run was killed, once it has printed the line under test.

    The child writes `ready_path` straight after its `print()`, so the signal cannot race a slow interpreter. A
    fixed sleep can fire before the child has printed at all: the parent's empty log would then be a false pass,
    and a healthy pin a false failure on a loaded machine. Never hangs the suite either way (P8-17 F6).
    """
    try:
        deadline = time.monotonic() + 15
        while not os.path.exists(ready_path):
            if child.poll() is not None:
                raise AssertionError(f"the child exited before it printed (exit {child.returncode})")
            if time.monotonic() > deadline:
                raise AssertionError("the child never reached its print")
            time.sleep(0.02)
        child.send_signal(signal_number)
        child.wait(timeout=15)
    finally:
        if child.poll() is None:                 # a regression that ignores SIGTERM must not hang the suite
            child.kill()
            child.wait(timeout=5)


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


class _StalledServer:
    """A real local TCP server that accepts connections and never answers, so a timeout can be observed.

    Not a mock of anything: the client under test opens a socket here and blocks reading the response, which is
    exactly the P8-17 shape (a model call that is connected but never returns).
    """

    def __enter__(self):
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self._held = []
        self._thread = threading.Thread(target=self._accept, name="stalled-server", daemon=True)
        self._thread.start()
        return self

    def _accept(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            self._held.append(conn)          # accepted, never answered

    def __exit__(self, *exc):
        for conn in self._held:
            conn.close()
        self._sock.close()
        return False


def _stalled_client(port: int):
    """`google.genai.Client` pointed at the stalled server, keeping every argument the caller gave it."""
    from google import genai
    from google.genai import types

    base = genai.Client
    base_url = f"http://127.0.0.1:{port}"

    class _Client(base):
        def __init__(self, *args, **kwargs):
            options = kwargs.get("http_options")
            if isinstance(options, types.HttpOptions):
                options = options.model_copy(update={"base_url": base_url})
            else:
                options = {**(options or {}), "base_url": base_url}
            super().__init__(*args, **{**kwargs, "http_options": options})

    return _Client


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

    def test_a_failed_write_ends_one_beat_not_the_heartbeat(self):
        """F4: an ENOSPC/EPIPE on one beat used to end the thread, so the rest of the run was silent again."""
        class _FullDisk:
            def __init__(self):
                self.writes = 0
                self.failed = False
                self.lines = []

            def write(self, text):
                self.writes += 1
                if "heartbeat" in text and not self.failed:     # the stage line lands; one beat fails
                    self.failed = True
                    raise OSError(28, "No space left on device")
                self.lines.append(text)
                return len(text)

            def flush(self):
                pass

            def reconfigure(self, **kwargs):
                pass

        out = _FullDisk()
        beat = media_guard.Heartbeat(interval=0.05, stream=out)
        with beat:
            beat.stage("national slate: writing the articles")
            time.sleep(0.4)
        self.assertGreaterEqual(beat.beats, 4)
        beats = [line for line in out.lines if "heartbeat: national slate" in line]
        self.assertGreaterEqual(len(beats), 2, out.lines)     # the loop is still beating after the failed write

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

    def test_the_client_call_gemini_builds_carries_the_default_timeout(self):
        """F1's root: `call_gemini` itself, which is what the takes call and every fallback reach."""
        from engines import llm_provider
        captured = {}

        def stop_before_the_network(**kwargs):
            captured.update(kwargs)
            raise RuntimeError("stop here")

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(media_guard.CALL_TIMEOUT_ENV, None)
            with mock.patch("google.genai.Client", stop_before_the_network):
                with self.assertRaises(RuntimeError):
                    llm_provider.call_gemini("a prompt", model="gemini-3.8-flash")
        self.assertEqual(captured["http_options"]["timeout"], 300_000)   # milliseconds, google-genai's unit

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


class RetryTests(unittest.TestCase):
    """U2: media-step clients carry google-genai's HttpRetryOptions, and the rate-limit text check works."""

    def test_http_options_carries_retry_options_with_the_five_status_codes(self):
        opts = media_guard.http_options()
        retry = opts["retry_options"]
        self.assertEqual(retry.http_status_codes, [429, 500, 502, 503, 504])
        self.assertEqual(retry.attempts, 4)              # the default
        self.assertEqual(retry.initial_delay, 2.0)
        self.assertEqual(retry.max_delay, 60.0)
        self.assertEqual(retry.exp_base, 2.0)
        self.assertEqual(retry.jitter, 1.0)

    def test_the_gemini_and_go_clients_carry_the_retry_options(self):
        from newsroom.tool_loop import go_transport

        def retry_of(options):
            """`retry_options` from the dict `gemini_client` passes or the `HttpOptions` `go_client` builds."""
            if hasattr(options, "retry_options"):
                return options.retry_options
            return options["retry_options"]

        with mock.patch.dict(os.environ, {go_transport.GO_KEY_ENV: "oc_sk_test"}), \
                mock.patch("google.genai.Client") as client:
            media_guard.gemini_client("KEY")
            go_transport.go_client(label="test")
        retries = [retry_of(call.kwargs["http_options"]) for call in client.call_args_list]
        self.assertEqual(len(retries), 2)
        for retry in retries:
            self.assertEqual(retry.http_status_codes, [429, 500, 502, 503, 504])
            self.assertEqual(retry.attempts, 4)

    def test_mu_media_retry_attempts_overrides_the_default(self):
        with mock.patch.dict(os.environ, {media_guard.RETRY_ATTEMPTS_ENV: "7"}):
            self.assertEqual(media_guard.retry_options().attempts, 7)
        with mock.patch.dict(os.environ, {media_guard.RETRY_ATTEMPTS_ENV: "nonsense"}):
            self.assertEqual(media_guard.retry_options().attempts, media_guard.DEFAULT_RETRY_ATTEMPTS)

    def test_retry_attempts_one_turns_retries_off(self):
        with mock.patch.dict(os.environ, {media_guard.RETRY_ATTEMPTS_ENV: "1"}):
            self.assertEqual(media_guard.retry_options().attempts, 1)

    def test_is_rate_limit_text_names_a_transient_throttle(self):
        cases = [
            ("per-minute 429", True),
            ("RESOURCE_EXHAUSTED", True),
            ("429 too many requests", True),
            ("rate limit exceeded", True),
            ("weekly usage limit 429", False),      # the spent Go allowance, never a retry
            ("400", False),                          # a malformed request
            ("monthly quota reached", False),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(media_guard.is_rate_limit_text(text), expected)


class GoogleRateLimitTextTests(unittest.TestCase):
    """AUDIT NP-H1: Google's two real 429 bodies are transient throttles, not the spent Go allowance.

    The bodies are the ones `repro_u2_retry.py` saw from the SDK (`GOOGLE_429` / `GOOGLE_429_SHORT`), flattened
    exactly as the two callers flatten them: `"Gemini error: {e}"` (weekly_run's requeue predicate) and
    `"ClientError: {e}"` (_publish's retry pass). Both used to come back False, so neither retry ever fired.
    """

    GOOGLE_429_QUOTA = {"error": {
        "code": 429,
        "message": "You exceeded your current quota, please check your plan and billing details. For more "
                   "information on this error, head to: https://ai.google.dev/gemini-api/docs/rate-limits.",
        "status": "RESOURCE_EXHAUSTED",
        "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                     "violations": [{"quotaMetric": "generativelanguage.googleapis.com/"
                                                   "generate_content_paid_tier_input_token_count",
                                     "quotaId": "GenerateContentPaidTierInputTokensPerModelPerMinute"}]},
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "30s"}]}}
    GOOGLE_429_EXHAUSTED = {"error": {"code": 429, "message": "Resource has been exhausted (e.g. check quota).",
                                      "status": "RESOURCE_EXHAUSTED"}}
    GO_ALLOWANCE_429 = {"error": {"code": 429, "message": "You have reached your weekly usage limit",
                                  "status": "RESOURCE_EXHAUSTED"}}

    def test_both_real_google_bodies_are_rate_limits(self):
        from google.genai import errors
        for body in (self.GOOGLE_429_QUOTA, self.GOOGLE_429_EXHAUSTED):
            with self.subTest(message=body["error"]["message"][:40]):
                self.assertTrue(media_guard.is_rate_limit_text(
                    "Gemini error: " + str(errors.ClientError(429, body))))
                self.assertTrue(media_guard.is_rate_limit_text(
                    f"ClientError: {errors.ClientError(429, body)}"))

    def test_a_go_allowance_behind_a_429_is_still_not_a_rate_limit(self):
        from google.genai import errors
        self.assertFalse(media_guard.is_rate_limit_text(
            "Gemini error: " + str(errors.ClientError(429, self.GO_ALLOWANCE_429))))

    def test_a_column_number_that_only_looks_like_a_429_is_not_a_rate_limit(self):
        self.assertFalse(media_guard.is_rate_limit_text(
            "Gemini error: Expecting ',' delimiter: line 1 column 4291 (char 4290)"))

    def test_the_shared_allowance_rule_matches_too(self):
        """The same rule decides `go_allowance_error`, so a per-minute throttle never spends a paid Gemini call."""
        from google.genai import errors
        from engines import llm_provider
        self.assertFalse(llm_provider.go_allowance_error(
            errors.ClientError(429, self.GOOGLE_429_QUOTA)))
        self.assertTrue(llm_provider.go_allowance_error(
            errors.ClientError(429, self.GO_ALLOWANCE_429)))

    def test_retry_attempts_is_clamped(self):
        """AUDIT (newsroom LOW): 0 and -3 used to mean one attempt silently, and 50 was allowed."""
        cases = [("0", 1), ("-3", 1), ("abc", media_guard.DEFAULT_RETRY_ATTEMPTS), ("50", 8), ("7", 7)]
        for raw, expected in cases:
            with self.subTest(value=raw):
                with mock.patch.dict(os.environ, {media_guard.RETRY_ATTEMPTS_ENV: raw}):
                    self.assertEqual(media_guard.retry_options().attempts, expected)


class MediaClientRetryCoverageTests(unittest.TestCase):
    """AUDIT NP-M2: the clients the article pool reaches outside media_guard carry the retry policy too."""

    def test_the_takes_extraction_client_carries_the_retry_policy(self):
        from engines import llm_provider
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "KEY"}), \
                mock.patch("google.genai.Client") as client:
            llm_provider.call_gemini("a headline and an article", "gemini-3.8-flash", label="takes")
        opts = client.call_args.kwargs["http_options"]
        self.assertEqual(opts["retry_options"].http_status_codes, [429, 500, 502, 503, 504])
        self.assertEqual(opts["retry_options"].attempts, media_guard.DEFAULT_RETRY_ATTEMPTS)
        self.assertEqual(opts["timeout"], llm_provider.call_timeout_ms())

    def test_the_league_memory_embedder_carries_the_retry_policy_with_its_own_timeout(self):
        from newsroom import league_memory
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "KEY"}), \
                mock.patch.object(league_memory, "_MOCK_EMBEDDER", None), \
                mock.patch.object(league_memory, "_LOCAL_EMBEDDER", None), \
                mock.patch("db.llm_usage.log_usage"), \
                mock.patch("google.genai.Client") as client:
            client.return_value.models.embed_content.return_value = mock.Mock(
                embeddings=[mock.Mock(values=[0.1, 0.2])])
            vectors = league_memory.embed_text(["hello"])
        self.assertEqual(vectors, [[0.1, 0.2]])
        opts = client.call_args.kwargs["http_options"]
        self.assertEqual(opts["timeout"], 30_000)
        self.assertEqual(opts["retry_options"].http_status_codes, [429, 500, 502, 503, 504])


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

            def plan_weekly_national(self, brief, season, week, article_count=None):
                statements.append("national")
                return []

            def plan_weekly_fantasy(self, season, week):
                statements.append("fantasy")
                return []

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
        self.assertIn("[Newsroom] stage: articles: national + Mu Fantasy (Season 2026 Week 2)", out.text)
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


def _call_with_deadline(call, limit: float):
    """Run `call` in a thread and return `(exception or None, seconds)`; a call still blocked at `limit` is None.

    Running the real call on a thread is what keeps a regression honest *and* fast: a client that lost its
    timeout would otherwise hang the whole suite on the stalled socket, so the test fails after `limit` instead.
    """
    outcome = {}

    def run():
        started = time.monotonic()
        try:
            call()
        except BaseException as e:          # the timeout under test, or anything else the SDK raises
            outcome["error"] = e
            outcome["elapsed"] = time.monotonic() - started

    started = time.monotonic()
    thread = threading.Thread(target=run, name="stalled-call", daemon=True)
    thread.start()
    thread.join(limit)
    if thread.is_alive():
        return None, time.monotonic() - started
    return outcome.get("error"), outcome.get("elapsed", time.monotonic() - started)


class StalledResponseTests(unittest.TestCase):
    """F1: the client `call_gemini` builds itself is timed, so a stalled response raises instead of hanging.

    These are real calls to a real (local, stalled) socket, not assertions about a mock's keyword arguments:
    a google-genai upgrade that changed the unit or dropped the field fails here (auditor F6).
    """

    def test_the_takes_extraction_call_times_out(self):
        """`_record_agent_memory` calls `agent_memory.gemini_text` with no client on a Gemini route (F1)."""
        from newsroom import agent_memory
        with _StalledServer() as server, \
                mock.patch.dict(os.environ, {media_guard.CALL_TIMEOUT_ENV: "2",
                                             # retries off (NP-M2 gave this client the retry policy): this test
                                             # is about the per-request timeout alone, not the backoff times it
                                             media_guard.RETRY_ATTEMPTS_ENV: "1",
                                             "GEMINI_API_KEY": "dummy-key"}), \
                mock.patch("google.genai.Client", _stalled_client(server.port)):
            error, elapsed = _call_with_deadline(
                lambda: agent_memory.gemini_text("dummy-key", "gemini-3.8-flash", "a headline and an article",
                                                 label="takes #1", provider="gemini"),
                limit=5)
        self.assertIsInstance(error, httpx.ReadTimeout, f"no timeout: still blocked after {elapsed:.1f}s")
        self.assertGreaterEqual(elapsed, 1.5)
        self.assertLess(elapsed, 4.0)

    def test_an_ollama_error_raises_at_once_and_never_builds_a_gemini_client(self):
        """F1's other half, as JR ruled on 2026-11-29: an Ollama failure is not answered through Gemini, so no
        Gemini client is built at all — nothing can then stall, and nothing can be bought."""
        import requests
        from engines import llm_provider
        with mock.patch.dict(os.environ, {media_guard.CALL_TIMEOUT_ENV: "2",
                                          # retries off (NP-M2), as above
                                          media_guard.RETRY_ATTEMPTS_ENV: "1",
                                          "GEMINI_API_KEY": "dummy-key"}), \
                mock.patch.object(llm_provider, "call_ollama",
                                  side_effect=requests.exceptions.ConnectionError("no ollama here")), \
                mock.patch("google.genai.Client") as gemini_client:
            error, elapsed = _call_with_deadline(
                lambda: llm_provider.generate_text("a headline and an article", source="agent_memory",
                                                   provider="ollama", log_tokens=False),
                limit=5)
        self.assertIsInstance(error, requests.exceptions.ConnectionError,
                              f"the Ollama error must raise directly (got {error!r} after {elapsed:.1f}s)")
        self.assertLess(elapsed, 2.0)
        gemini_client.assert_not_called()

    def test_the_guarded_clients_really_time_out(self):
        """The clients `gemini_client` and `go_client` build, against the same stalled socket."""
        from newsroom.tool_loop import go_transport
        with _StalledServer() as server, \
                mock.patch.dict(os.environ, {media_guard.CALL_TIMEOUT_ENV: "1",
                                             # retries off (U2): this test is about the per-request timeout
                                             # alone, not the retry backoff that multiplies it
                                             media_guard.RETRY_ATTEMPTS_ENV: "1",
                                             go_transport.GO_KEY_ENV: "oc_sk_test",
                                             "GEMINI_API_KEY": "dummy-key"}), \
                mock.patch("google.genai.Client", _stalled_client(server.port)):
            for name, build in (("gemini_client", lambda: media_guard.gemini_client("dummy-key")),
                                ("go_client", lambda: go_transport.go_client(label="test"))):
                with self.subTest(client=name):
                    client = build()
                    error, elapsed = _call_with_deadline(
                        lambda: client.models.generate_content(model="gemini-3.8-flash", contents="hello"),
                        limit=4)
                    self.assertIsInstance(error, httpx.ReadTimeout,
                                          f"{name}: no timeout, still blocked after {elapsed:.1f}s")
                    self.assertLess(elapsed, 3.0)


def _lock_dsn():
    """The Postgres DSN for a real lock test: a `mu_scratch_*` database, else None (never madden_test)."""
    dsn = os.environ.get("DATABASE_URL", "")
    match = re.search(r"dbname=([^\s'\"]+)", dsn) or re.search(r"postgres(?:ql)?://[^/]+/([^\s?]+)", dsn)
    return dsn if match and match.group(1).startswith("mu_scratch_") else None


class DatabaseEnvironmentTests(unittest.TestCase):
    """F2: the run bounds every connection it opens through libpq's environment, and puts it back."""

    def test_the_guard_sets_and_restores_the_libpq_environment(self):
        with mock.patch.dict(os.environ, {"PGOPTIONS": "-c statement_timeout=90000",
                                          media_guard.LOCK_TIMEOUT_ENV: "2",
                                          media_guard.CONNECT_TIMEOUT_ENV: "7"}):
            os.environ.pop("PGCONNECT_TIMEOUT", None)
            with media_guard.bounded_db_environment():
                self.assertEqual(os.environ["PGCONNECT_TIMEOUT"], "7")
                self.assertEqual(os.environ["PGOPTIONS"], "-c statement_timeout=90000 -c lock_timeout=2000")
            self.assertEqual(os.environ["PGOPTIONS"], "-c statement_timeout=90000")
            self.assertNotIn("PGCONNECT_TIMEOUT", os.environ)

    def test_the_environment_is_restored_when_the_run_raises(self):
        with mock.patch.dict(os.environ, {media_guard.LOCK_TIMEOUT_ENV: "2"}):
            os.environ.pop("PGOPTIONS", None)
            os.environ.pop("PGCONNECT_TIMEOUT", None)
            with self.assertRaises(RuntimeError):
                with media_guard.bounded_db_environment():
                    raise RuntimeError("a stalled call gave up")
            self.assertNotIn("PGOPTIONS", os.environ)
            self.assertNotIn("PGCONNECT_TIMEOUT", os.environ)

    def test_an_existing_lock_timeout_is_replaced_by_this_run_s(self):
        with mock.patch.dict(os.environ, {"PGOPTIONS": "-c lock_timeout=999999", media_guard.LOCK_TIMEOUT_ENV: "2"}):
            with media_guard.bounded_db_environment():
                self.assertEqual(os.environ["PGOPTIONS"], "-c lock_timeout=2000")

    def test_an_operator_connect_timeout_is_kept_and_zero_is_not(self):
        with mock.patch.dict(os.environ, {"PGCONNECT_TIMEOUT": "5", media_guard.CONNECT_TIMEOUT_ENV: "30"}):
            with media_guard.bounded_db_environment():
                self.assertEqual(os.environ["PGCONNECT_TIMEOUT"], "5")
        with mock.patch.dict(os.environ, {"PGCONNECT_TIMEOUT": "0", media_guard.CONNECT_TIMEOUT_ENV: "30"}):
            with media_guard.bounded_db_environment():
                self.assertEqual(os.environ["PGCONNECT_TIMEOUT"], "30")


@unittest.skipUnless(_lock_dsn(), "needs a mu_scratch_* database in DATABASE_URL "
                                  "(run with MADDEN_TEST_DB_NAME=mu_scratch_p817_test)")
class DatabaseLockBoundTests(unittest.TestCase):
    """A plain writer inside the run's environment fails at the lock timeout (real Postgres, scratch DB only)."""

    TABLE = "media_guard_lock_probe"

    def setUp(self):
        import psycopg
        self.dsn = _lock_dsn()
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {self.TABLE}")
            conn.execute(f"CREATE TABLE {self.TABLE} (id int PRIMARY KEY, v text)")
            conn.execute(f"INSERT INTO {self.TABLE} VALUES (1, 'a')")

    def tearDown(self):
        import psycopg
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {self.TABLE}")

    def test_a_plain_writer_fails_within_the_lock_timeout(self):
        """`swarm_dispatcher.py:2237` opens a plain connection: the bound has to reach it too (F2)."""
        import psycopg
        holder = psycopg.connect(self.dsn)
        holder.execute(f"SELECT * FROM {self.TABLE} WHERE id = 1 FOR UPDATE")
        try:
            with mock.patch.dict(os.environ, {media_guard.LOCK_TIMEOUT_ENV: "2"}), \
                    media_guard.bounded_db_environment():
                with psycopg.connect(self.dsn) as desk:
                    self.assertEqual(desk.execute("SHOW lock_timeout").fetchone()[0], "2s")
                started = time.monotonic()
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    with psycopg.connect(self.dsn) as writer:
                        writer.execute(f"UPDATE {self.TABLE} SET v = 'b' WHERE id = 1")
                        writer.commit()
                elapsed = time.monotonic() - started
            self.assertGreaterEqual(elapsed, 1.5)
            self.assertLess(elapsed, 3.5)
        finally:
            holder.rollback()
            holder.close()


class IngestChildTests(unittest.TestCase):
    """F5: the ingest child prints Steps 1–7 before the media step line-buffers, so it needs unbuffered stdout."""

    def _ingest_child_env(self):
        """The exact environment `run_ingest` hands the ingest child, with the child itself mocked out.

        `PYTHONUNBUFFERED` is stripped from the environment the capture runs in, because the live weekly run
        starts from a plain shell that has none: the guard under test is the one `run_ingest` adds, not one a CI
        image or a Docker entrypoint happened to export. With it inherited, a runner that sets it makes the
        SIGTERM test below pass on the parent too, and the regression silently stops regressing (P8-17 F6).
        """
        import pipeline.watch_save as watch_save
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTHONUNBUFFERED", None)
            with tempfile.TemporaryDirectory() as folder:
                snapshot = os.path.join(folder, "snapshot.json")
                with open(snapshot, "w") as fh:
                    json.dump({"season": 2026}, fh)
                seen = {}

                def fake_run(cmd, **kwargs):
                    seen.update(kwargs.get("env") or {})
                    with open(os.path.join(folder, "ingest_result.json"), "w") as fh:
                        json.dump({"status": "success"}, fh)
                    return SimpleNamespace(returncode=0)

                with mock.patch.object(watch_save.subprocess, "run", side_effect=fake_run), \
                        mock.patch.object(watch_save, "log"):
                    watch_save.run_ingest(snapshot, "host=x dbname=mu_input_probe", 2026, 2,
                                          no_articles=True, no_engines=True)
        return seen

    def test_the_ingest_child_gets_unbuffered_stdout(self):
        self.assertEqual(self._ingest_child_env().get("PYTHONUNBUFFERED"), "1")

    def test_a_killed_ingest_child_keeps_the_line_it_printed(self):
        """The behaviour F5 is about, not just the env value: a bare `print()`, SIGTERM, and the line is still there.

        The live run was killed at 21 min 28 s and every line of Steps 1–7 was lost (P8-17). On the parent
        `run_ingest` passes no `PYTHONUNBUFFERED`, so the child's stdout is block-buffered and the file is empty.
        """
        env = self._ingest_child_env()
        code = (
            "import pathlib, sys, time\n"
            'print("Step 4: engines (a bare print before the media step)")\n'   # the line the live run lost
            'pathlib.Path(sys.argv[1]).write_text("printed")\n'                 # flushed by close(): proves the print ran
            "time.sleep(30)\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            log_path = os.path.join(folder, "weekly_engines.log")
            ready_path = os.path.join(folder, "printed")
            with open(log_path, "wb") as log:
                child = subprocess.Popen([sys.executable, "-c", code, ready_path],
                                         stdout=log, stderr=subprocess.STDOUT, cwd=ROOT, env=env)
                _kill_when_printed(child, ready_path)
            self.assertEqual(child.returncode, -signal.SIGTERM)      # killed, not exited
            with open(log_path, "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
        self.assertIn("Step 4: engines", text, f"the killed child's line was lost: {text!r}")

    def test_a_child_that_line_buffers_its_own_stdout_keeps_its_line(self):
        """The media step's own guard, with no `PYTHONUNBUFFERED` to lean on (audit-cp's `sigterm_repro.py`)."""
        env = {name: value for name, value in os.environ.items() if name != "PYTHONUNBUFFERED"}
        code = (
            "import pathlib, sys, time\n"
            "from newsroom import media_guard\n"
            "media_guard.line_buffer_stdout()\n"
            'print("[Newsroom] stage: national slate: writing the articles")\n'
            'pathlib.Path(sys.argv[1]).write_text("printed")\n'
            "time.sleep(30)\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            log_path = os.path.join(folder, "weekly_engines.log")
            ready_path = os.path.join(folder, "printed")
            with open(log_path, "wb") as log:
                child = subprocess.Popen([sys.executable, "-c", code, ready_path], stdout=log,
                                         stderr=subprocess.STDOUT, cwd=ROOT, env=env)
                _kill_when_printed(child, ready_path)
            self.assertEqual(child.returncode, -signal.SIGTERM)
            with open(log_path, "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
        self.assertIn("stage: national slate", text, f"the killed child's line was lost: {text!r}")


class ArticleStepTests(unittest.TestCase):
    """`pipeline.weekly_engines.step_articles` puts the step's start and its wall time in the same log."""

    def test_the_articles_step_logs_its_start_and_its_duration(self):
        import pipeline.weekly_engines as wc
        out = _Capture()
        with contextlib.redirect_stdout(out), \
                mock.patch("newsroom.weekly_run.run_weekly_swarm",
                           lambda **kw: {"status": "published", "week": kw.get("week")}):
            res = wc.step_articles(2026, week=2)
        self.assertEqual(res["status"], "published")
        self.assertRegex(out.text, r"Articles: newsroom slate for Week 2 \(season 2026\) starting")
        self.assertRegex(out.text, r"Articles: newsroom finished in \d+\.\d+s \(published\)")

    def test_a_failing_media_step_still_stops_the_week_with_its_time_logged(self):
        import pipeline.weekly_engines as wc

        def boom(**kw):
            raise RuntimeError("a stalled call gave up")

        out = _Capture()
        with contextlib.redirect_stdout(out), \
                mock.patch("newsroom.weekly_run.run_weekly_swarm", boom):
            with self.assertRaises(wc.WeekStopped) as ctx:
                wc.step_articles(2026, week=2)
        self.assertIn("Articles failed", str(ctx.exception))
        self.assertRegex(out.text, r"Articles: newsroom FAILED after \d+\.\d+s")   # not a silent stop


if __name__ == "__main__":
    unittest.main()
