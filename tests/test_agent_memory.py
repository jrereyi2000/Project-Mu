"""Unit tests for evolving agent memory (newsroom/agent_memory.py). No database required.

Run: python3 -m unittest tests.test_agent_memory
"""
import os
import unittest
from unittest import mock

from newsroom import agent_memory
from newsroom.agent_memory import (
    build_memory_block, fetch_predictions, format_memory_block, grade_call, grade_prediction, llm_text, memory_text,
    model_provider, parse_score_predictions, parse_takes_json, refresh_season_summaries, summaries_enabled,
    summary_prompt,
)

TEAMS = [(1, "Bills", "Buffalo", "BUF"), (2, "Dolphins", "Miami", "MIA"), (3, "Chiefs", "Kansas City", "KC"),
         (4, "Eagles", "Philadelphia", "PHI")]


class PredictionParsingTests(unittest.TestCase):
    def test_projected_final_lines(self):
        text = "Some analysis.\n**Projected Final: Buffalo Bills 27, Miami Dolphins 24**\nProjected Final: Chiefs 31, Eagles 17"
        preds = parse_score_predictions(text, TEAMS)
        self.assertEqual([(p["team_a"], p["score_a"], p["team_b"], p["score_b"]) for p in preds],
                         [(1, 27, 2, 24), (3, 31, 4, 17)])

    def test_prose_scores_are_ignored(self):
        text = "Last week the Bills beat the Dolphins, Bills 27, Dolphins 24, in overtime."
        self.assertEqual(parse_score_predictions(text, TEAMS), [])

    def test_roundtable_panellist_lines(self):
        text = "## Official Super Bowl Picks\nMina Kimes: Chiefs 27, Eagles 24\n- Bill Simmons: Eagles 30, Chiefs 20\n**Panel Consensus: Chiefs 3-1**"
        preds = parse_score_predictions(text, TEAMS, panel=True)
        self.assertEqual([(p["label"], p["team_a"], p["score_a"]) for p in preds],
                         [("Mina Kimes", 3, 27), ("Bill Simmons", 4, 30)])

    def test_unresolvable_or_same_team_skipped(self):
        self.assertEqual(parse_score_predictions("Projected Final: Jets 20, Bills 17", TEAMS), [])
        self.assertEqual(parse_score_predictions("Projected Final: Bills 20, Bills 17", TEAMS), [])

    def test_duplicate_game_counted_once(self):
        text = "Projected Final: Bills 27, Dolphins 24\nProjected Final: Bills 27, Dolphins 24"
        self.assertEqual(len(parse_score_predictions(text, TEAMS)), 1)


class TakesAndGradingTests(unittest.TestCase):
    def test_takes_json_tolerates_fences(self):
        raw = '```json\n[{"take": "The Bills are frauds.", "team": "Bills", "player": ""}, {"take": " "}]\n```'
        self.assertEqual(parse_takes_json(raw), [{"take": "The Bills are frauds.", "team": "Bills", "player": ""}])

    def test_takes_json_garbage(self):
        self.assertEqual(parse_takes_json("no json here"), [])
        self.assertEqual(parse_takes_json("[not json"), [])

    def test_takes_capped(self):
        raw = "[" + ",".join('{"take": "t%d"}' % i for i in range(6)) + "]"
        self.assertEqual(len(parse_takes_json(raw)), 3)

    def test_grading(self):
        base = {"score_a": 27, "score_b": 24}
        self.assertEqual(grade_prediction({**base, "actual_a": 30, "actual_b": 10})["result"], "correct")
        self.assertEqual(grade_prediction({**base, "actual_a": 10, "actual_b": 30})["result"], "wrong")
        self.assertEqual(grade_prediction({**base, "actual_a": None, "actual_b": None})["result"], "pending")
        self.assertEqual(grade_prediction({**base, "actual_a": 20, "actual_b": 20})["result"], "push")


class MemoryBlockTests(unittest.TestCase):
    def test_empty_memory_is_empty(self):
        self.assertEqual(format_memory_block("", [], [], [], (0, 0)), "")

    def test_block_has_takes_and_owns_misses(self):
        pred = {"week": 6, "label": "", "name_a": "Buffalo Bills", "name_b": "Miami Dolphins",
                "score_a": 27, "score_b": 24, "actual_a": 17, "actual_b": 31, "result": "wrong"}
        block = format_memory_block("I've doubted Buffalo all year.", [{"week": 6, "text": "The Bills are frauds."}],
                                    [], [pred], (3, 1))
        self.assertIn("YOUR SEASON SO FAR", block)
        self.assertIn("Week 6: The Bills are frauds.", block)
        self.assertIn("3-1 picking winners", block)
        self.assertIn("you were WRONG", block)

    def test_pending_predictions_not_listed(self):
        pred = {"week": 9, "label": "", "name_a": "A", "name_b": "B", "score_a": 1, "score_b": 0,
                "actual_a": None, "actual_b": None, "result": "pending"}
        self.assertNotIn("TRACK RECORD", format_memory_block("", [], [], [pred], (0, 0)))


class FakeCursor:
    """Like a DB-API cursor, a new execute() replaces the pending result set."""
    def __init__(self, results):
        self.results, self._rows = results, []

    def execute(self, sql, params=None):
        key = "teams" if "FROM teams" in sql else "predictions"
        self._rows = list(self.results[key])

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


class FetchPredictionsTests(unittest.TestCase):
    def test_predictions_survive_the_team_name_lookup(self):
        # Regression: the team-name query used to run before the predictions were read, so this returned [].
        cur = FakeCursor({
            "predictions": [(6, "", 1, 27, 2, 24, 17, 31)],
            "teams": [(1, "Buffalo Bills"), (2, "Miami Dolphins")],
        })
        preds = fetch_predictions(cur, "agent", 2035, 7)
        self.assertEqual(len(preds), 1)
        self.assertEqual((preds[0]["name_a"], preds[0]["name_b"], preds[0]["result"]),
                         ("Buffalo Bills", "Miami Dolphins", "wrong"))


class WinnerPickTests(unittest.TestCase):
    BASE = {"pick_type": "WINNER", "score_a": None, "score_b": None, "team_a_id": 1, "team_b_id": 2,
            "name_a": "Buffalo Bills", "name_b": "Miami Dolphins", "week": 4, "label": ""}

    def test_graded_by_winner_only(self):
        self.assertEqual(grade_prediction({**self.BASE, "winner_team_id": 1, "actual_a": 21, "actual_b": 20})["result"], "correct")
        self.assertEqual(grade_prediction({**self.BASE, "winner_team_id": 2, "actual_a": 21, "actual_b": 20})["result"], "wrong")
        self.assertEqual(grade_prediction({**self.BASE, "winner_team_id": 2, "actual_a": 20, "actual_b": 20})["result"], "push")
        self.assertEqual(grade_prediction({**self.BASE, "winner_team_id": 2, "actual_a": None, "actual_b": None})["result"], "pending")
        self.assertEqual(grade_prediction({**self.BASE, "winner_team_id": 9, "actual_a": 21, "actual_b": 20})["result"], "pending")

    def test_winner_pick_in_memory_block_and_summary(self):
        p = grade_prediction({**self.BASE, "winner_team_id": 2, "actual_a": 30, "actual_b": 10})
        block = format_memory_block("", [], [], [p], (0, 1))
        self.assertIn("you picked the Miami Dolphins to beat the Buffalo Bills", block)
        self.assertIn("you were WRONG", block)
        self.assertNotIn("None", block)
        self.assertIn("you picked the Miami Dolphins", summary_prompt("X", "", "", [], [p], 4))


class SeasonCallTests(unittest.TestCase):
    FACTS = {"awards": {"MVP": {17}, "ROY": {40, 41}}, "champion": 3, "playoff_teams": {1, 2, 3},
             "division_winners": {1}, "division_undecided": set(), "fired_teams": {8}, "fired_coaches": {80},
             "season_final": False}

    def call(self, ctype, stype, sid):
        return {"call_type": ctype, "subject_type": stype, "subject_id": sid}

    def test_awards(self):
        self.assertEqual(grade_call(self.call("MVP", "player", 17), self.FACTS), "RIGHT")
        self.assertEqual(grade_call(self.call("MVP", "player", 18), self.FACTS), "WRONG")
        self.assertEqual(grade_call(self.call("ROY", "player", 41), self.FACTS), "RIGHT")   # OROY or DROY
        self.assertIsNone(grade_call(self.call("DPOY", "player", 5), self.FACTS))          # not awarded yet
        self.assertEqual(grade_call(self.call("MVP", "team", 1), self.FACTS), "VOID")

    def test_super_bowl_and_standings(self):
        self.assertEqual(grade_call(self.call("SUPER_BOWL", "team", 3), self.FACTS), "RIGHT")
        self.assertEqual(grade_call(self.call("SUPER_BOWL", "team", 2), self.FACTS), "WRONG")
        self.assertEqual(grade_call(self.call("PLAYOFF_TEAM", "team", 2), self.FACTS), "RIGHT")
        self.assertEqual(grade_call(self.call("PLAYOFF_TEAM", "team", 9), self.FACTS), "WRONG")
        self.assertEqual(grade_call(self.call("MISSES_PLAYOFFS", "team", 9), self.FACTS), "RIGHT")
        self.assertEqual(grade_call(self.call("DIVISION_WINNER", "team", 1), self.FACTS), "RIGHT")
        self.assertIsNone(grade_call(self.call("DIVISION_WINNER", "team", 1), {**self.FACTS, "division_undecided": {1}}))
        self.assertIsNone(grade_call(self.call("PLAYOFF_TEAM", "team", 2), {"season_final": False}))

    def test_coach_fired(self):
        self.assertEqual(grade_call(self.call("COACH_FIRED", "team", 8), self.FACTS), "RIGHT")
        self.assertEqual(grade_call(self.call("COACH_FIRED", "coach", 80), self.FACTS), "RIGHT")
        self.assertIsNone(grade_call(self.call("COACH_FIRED", "team", 1), self.FACTS))
        self.assertEqual(grade_call(self.call("COACH_FIRED", "team", 1), {**self.FACTS, "season_final": True}), "WRONG")

    def test_open_and_graded_calls_in_memory_block(self):
        open_calls = [{"made_week": 1, "call_type": "MVP", "subject_name": "Josh Allen", "detail": "book it", "result": "PENDING"}]
        graded = [{"made_week": 1, "call_type": "COACH_FIRED", "subject_name": "Dallas Cowboys", "detail": None, "result": "RIGHT"},
                  {"made_week": 1, "call_type": "PLAYOFF_TEAM", "subject_name": "New York Jets", "detail": None, "result": "WRONG"}]
        block = format_memory_block("", [], [], [], (0, 0), open_calls, graded)
        self.assertIn("YOUR OPEN SEASON CALLS", block)
        self.assertIn("Week 1: MVP: Josh Allen (book it)", block)
        self.assertIn("YOUR SEASON CALL RECORD: 1 right, 1 wrong", block)
        self.assertIn("New York Jets: you were WRONG", block)


class PersonMemoryCursor:
    """Records every query; answers just enough for build_memory_block over a two-account person."""
    def __init__(self, press_rows=None, press_installed=True, take_rows=None):
        self.calls, self._rows = [], []
        self.press_rows = list(press_rows or [])
        self.press_installed = press_installed
        self.take_rows = take_rows

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        self.calls.append((s, params))
        if s.startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
            self._rows = []
        elif "to_regclass('public.agent_memory_entries')" in s:
            self._rows = [(True,)]
        elif "to_regclass('public.agent_season_calls')" in s:
            self._rows = [(True,)]
        elif "to_regclass('public.press_conferences')" in s:
            self._rows = [(self.press_installed,)]
        elif "information_schema.columns" in s:
            self._rows = [(1,)]
        elif s.startswith("SELECT agent_id FROM agent_memories"):
            self._rows = [("Skip_Bayless_National",), ("Skip_Bayless",)]
        elif "FROM agent_memory_entries" in s and "kind = 'PRESS'" in s:
            self._rows = list(self.press_rows)
        elif "FROM agent_memory_entries" in s:
            if self.take_rows is not None:
                self._rows = list(self.take_rows)
            else:
                self._rows = [(2, "Skip's tweet take")] if "Skip_Bayless" in params[0] else []
        elif "FROM agent_predictions" in s:
            self._rows = []
        elif "FROM agent_season_calls" in s:
            self._rows = [(1, "MVP", None, "PENDING", None, "Josh Allen")]
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


class PersonMemoryTests(unittest.TestCase):
    def test_memory_reads_across_the_persons_accounts(self):
        cur = PersonMemoryCursor()
        block = build_memory_block(cur, "Skip_Bayless_National", 2036, 5)
        self.assertIn("Skip's tweet take", block)
        self.assertIn("YOUR OPEN SEASON CALLS", block)
        reads = [p for s, p in cur.calls if "ANY(%s)" in s]
        self.assertTrue(reads)
        for params in reads:
            self.assertIn(["Skip_Bayless_National", "Skip_Bayless"], list(params))


class PressMemoryTests(unittest.TestCase):
    """PRESS rows (press_room.close_effects) show in their own section, before the publication week, never as takes."""

    def test_press_section_lists_the_newest_rows_before_the_week(self):
        cur = PersonMemoryCursor(take_rows=[], press_rows=[
            (5, "Coach Whitfield's presser after the loss to Atlanta."),
            (4, "Coach Whitfield's presser after the win over Tampa."),
            (3, "Coach Whitfield's presser after the loss to New Orleans.")])
        block = build_memory_block(cur, "Skip_Bayless_National", 2036, 6)
        self.assertIn("YOUR RECENT PRESS CONFERENCES (you were in the room):", block)
        self.assertIn("Week 5: Coach Whitfield's presser after the loss to Atlanta.", block)
        self.assertNotIn("YOUR RECENT TAKES", block)          # PRESS rows are not takes
        press_sql = [s for s, _ in cur.calls if "kind = 'PRESS'" in s]
        self.assertTrue(press_sql)
        self.assertIn("week < %s", press_sql[0])
        self.assertIn("kind = 'TAKE'", " ".join(s for s, _ in cur.calls if "FROM agent_memory_entries" in s))

    def test_press_section_absent_without_the_press_tables(self):
        cur = PersonMemoryCursor(press_rows=[(5, "Week 5: Coach Whitfield's presser.")], press_installed=False)
        block = build_memory_block(cur, "Skip_Bayless_National", 2036, 6)
        self.assertNotIn("YOUR RECENT PRESS CONFERENCES", block)
        self.assertNotIn("kind = 'PRESS'", " ".join(s for s, _ in cur.calls))

    def test_press_rows_do_not_leak_into_the_takes(self):
        cur = PersonMemoryCursor(press_rows=[(5, "Week 5: Coach Whitfield's presser.")])
        cur.press_installed = True
        # the TAKE queries still carry kind = 'TAKE' and never the PRESS row's text
        block = build_memory_block(cur, "Skip_Bayless_National", 2036, 6)
        self.assertIn("Skip's tweet take", block)
        take_lines = [s for s, _ in cur.calls if "kind = 'TAKE'" in s]
        self.assertTrue(take_lines)
        self.assertTrue(all("PRESS" not in s for s in take_lines))

    def test_off_record_press_memory_kind_is_never_selected_or_rendered(self):
        cur = PersonMemoryCursor(take_rows=[], press_rows=[(5, "Week 5: Injury update? He is day to day.")])
        block = build_memory_block(cur, "Skip_Bayless_National", 2036, 6)
        self.assertIn("He is day to day.", block)
        self.assertNotIn("off the record", block.lower())
        all_sql = " ".join(s for s, _ in cur.calls)
        self.assertNotIn("PRESS_OFF_RECORD", all_sql)
        press_sql = [s for s, _ in cur.calls if "kind = 'PRESS'" in s]
        self.assertTrue(press_sql and "'PRESS_OFF_RECORD'" not in press_sql[0])
        # format_memory_block is defensive too: labelled off-record entries never render into a prompt
        filtered = format_memory_block("", [], [], [], (0, 0), press=[
            {"week": 5, "text": "Week 5: on-record exchange.", "kind": agent_memory.PRESS_KIND},
            {"week": 5, "text": "OFF THE RECORD secret answer.", "kind": agent_memory.PRESS_OFF_RECORD_KIND},
            {"week": 5, "text": "OFF THE RECORD secret answer 2.", "off_record": True},
        ])
        self.assertIn("Week 5: on-record exchange.", filtered)
        self.assertNotIn("secret answer", filtered)
        self.assertNotIn("off the record", filtered.lower())


class ProviderRoutingTests(unittest.TestCase):
    """GLM_5_3_UNIFICATION_PLAN §2.3 + GEMINI_API_RETIREMENT_PLAN §2.2: a Go model id (or the default) reaches
    OpenCode Go; local Ollama is explicit; the retired Gemini provider/prefix/env/model is refused.

    Each test starts from a clean provider env (and puts the real value back, since these tests run in-process)."""

    ENV_KEYS = ("LLM_PROVIDER", "LLM_PROVIDER_AGENT_MEMORY", "LLM_PROVIDER_SUMMARY", "LLM_PROVIDER_PRESS",
                "LLM_PROVIDER_INBOX", "MU_GO_TEXT_MODEL")

    def setUp(self):
        saved = {key: os.environ.get(key) for key in self.ENV_KEYS}
        for key in self.ENV_KEYS:
            os.environ.pop(key, None)

        def restore():
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.addCleanup(restore)

    def test_memory_text_sends_a_go_model_through_the_go_provider(self):
        calls = []

        def fake_generate_text(prompt, **kwargs):
            calls.append((prompt, kwargs))
            return "summary text"

        with mock.patch("engines.llm_provider.generate_text", fake_generate_text):
            text = memory_text("glm-5.3-flash", "Summarize the season", label="summary 5")
        self.assertEqual(text, "summary text")
        prompt, kwargs = calls[0]
        self.assertEqual(prompt, "Summarize the season")
        self.assertEqual(kwargs["temperature"], 0.3)
        self.assertEqual(kwargs["provider"], "go")
        self.assertEqual(kwargs["model"], "glm-5.3-flash")
        self.assertEqual(kwargs["source"], "agent_memory")
        self.assertNotIn("api_key", kwargs)

    def test_llm_text_routes_by_model_id_and_env(self):
        self.assertEqual(model_provider(model="glm-5.3-flash"), "go")
        self.assertEqual(model_provider(model="go:glm-5.3-flash"), "go")
        self.assertEqual(model_provider(model="ollama:qwen2.5:14b"), "ollama")
        self.assertEqual(model_provider(model=None), "go")                   # the default provider is Go
        # an explicit choice still wins over the model prefix
        self.assertEqual(model_provider(model="glm-5.3-flash", provider="ollama"), "ollama")
        self.assertEqual(model_provider(model="ollama:qwen2.5:14b", provider="go"), "go")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_AGENT_MEMORY": "ollama"}):
            self.assertEqual(model_provider(model="glm-5.3-flash"), "ollama")
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_AGENT_MEMORY": "go"}):
            self.assertEqual(model_provider(model="glm-5.3-flash"), "go")
            self.assertEqual(model_provider(model=None), "go")

    def test_the_retired_gemini_provider_is_refused(self):
        for kwargs in ({"model": "gemini-pro"}, {"provider": "gemini"},
                       {"model": "gemini:some-model"}, {"model": "glm-5.3-flash", "provider": "gemini"}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                model_provider(**kwargs)
        with mock.patch.dict(os.environ, {"LLM_PROVIDER_AGENT_MEMORY": "gemini"}):
            with self.assertRaises(ValueError):
                model_provider(model="glm-5.3-flash")

    def test_llm_text_passes_the_same_prompt_and_temperature(self):
        sent = {}

        def fake_generate_text(prompt, **kwargs):
            sent.update(kwargs, prompt=prompt)
            return "takes"

        with mock.patch("engines.llm_provider.generate_text", fake_generate_text):
            self.assertEqual(llm_text("Extract takes", label="takes #9", model="glm-5.3-flash"), "takes")
        self.assertEqual(sent["prompt"], "Extract takes")
        self.assertEqual((sent["provider"], sent["model"], sent["temperature"]), ("go", "glm-5.3-flash", 0.3))
        self.assertNotIn("api_key", sent)

    def test_summaries_enabled_checks_the_go_key(self):
        with mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: "oc_sk_test"):
            self.assertTrue(summaries_enabled(model="glm-5.3-flash"))
            self.assertTrue(summaries_enabled(model="ollama:qwen2.5:14b"))   # local needs no key
        with mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: None):
            self.assertFalse(summaries_enabled(model="glm-5.3-flash"))
            self.assertTrue(summaries_enabled(model="ollama:qwen2.5:14b"))   # local is still keyless
            self.assertFalse(summaries_enabled("unused_key", "glm-5.3-flash"))

    def test_no_api_key_is_forwarded_to_a_go_model(self):
        sent = {}
        with mock.patch("engines.llm_provider.generate_text",
                        lambda prompt, **kw: sent.update(kw) or "takes"):
            memory_text("glm-5.3-flash", "Extract takes", label="takes #9", api_key="ignored_key")
        self.assertEqual(sent["provider"], "go")
        self.assertNotIn("api_key", sent)
        sent.clear()
        with mock.patch("engines.llm_provider.generate_text",
                        lambda prompt, **kw: sent.update(kw) or "takes"):
            llm_text("Extract takes", label="takes #9", model="glm-5.3-flash", api_key="ignored_key")
        self.assertEqual(sent["provider"], "go")
        self.assertNotIn("api_key", sent)

    def test_the_go_allowance_raises_through_this_modules_seam(self):
        """JR, 2026-11-29: `memory_text`'s Go allowance error raises to the caller instead of being answered
        by another provider, so a spent allowance is never spent again on a paid model."""
        import engines.llm_provider as provider

        class GoUsageLimit(Exception):
            code = 429

            def __init__(self):
                super().__init__("429 RESOURCE_EXHAUSTED: You have reached your weekly usage limit for "
                                 "glm-5.3-flash")

        go_client = mock.MagicMock()
        go_client.models.generate_content.side_effect = GoUsageLimit()
        with mock.patch.object(provider, "log_usage"), mock.patch("builtins.print"):
            with self.assertRaises(GoUsageLimit):
                memory_text("glm-5.3-flash", "Summarize the season", label="summary 5",
                            client=go_client, provider="go")

        self.assertEqual(len(go_client.models.generate_content.call_args_list), 1)   # the Go call, once

    def test_a_go_take_extraction_without_the_go_key_raises_instead_of_calling_out(self):
        """AUDIT R6 F1: with no OPENCODE_GO_API_KEY, the Go call fails loudly — it never makes a network request
        authenticated with another key."""
        import engines.llm_provider as provider
        with mock.patch.object(provider, "_GO_CLIENT", None), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: None), \
                mock.patch("google.genai.Client", side_effect=AssertionError("a client was built")) as built:
            with self.assertRaises(ValueError) as ctx:
                memory_text("glm-5.3-flash", "Extract takes", label="takes #9", api_key="ignored_key")
        self.assertEqual(str(ctx.exception), "OPENCODE_GO_API_KEY is not set")
        built.assert_not_called()

    def test_a_go_summary_run_opens_the_database_without_a_foreign_key(self):
        import psycopg
        with mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: "oc_sk_test"), \
                mock.patch.object(psycopg, "connect", side_effect=RuntimeError("reached")) as connect:
            with self.assertRaises(RuntimeError):
                refresh_season_summaries("dsn", "glm-5.3-flash", 2036, 5)
            connect.assert_called_once()                                   # the gate let the run through
        with mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: None), \
                mock.patch.object(psycopg, "connect", side_effect=RuntimeError("reached")) as connect:
            self.assertEqual(refresh_season_summaries("dsn", "glm-5.3-flash", 2036, 5), 0)
            connect.assert_not_called()                                    # a keyless Go run skips
        with mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: None), \
                mock.patch.object(psycopg, "connect", side_effect=RuntimeError("reached")) as connect:
            with self.assertRaises(RuntimeError):
                refresh_season_summaries("dsn", "ollama:qwen2.5:14b", 2036, 5)
            connect.assert_called_once()                                   # local Ollama needs no key


class _Capture:
    """A stdout stand-in that keeps every line, so a test can read the log in order."""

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


class _Cursor:
    def __init__(self):
        self._sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._sql = sql

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor()

    def commit(self):
        pass


class SeasonSummaryProgressTests(unittest.TestCase):
    """P8-17: the season-summary refresh (the first thing the media step does) says what it is doing.

    On the live run this step could hold the media step for minutes inside a thread pool with no log line and no
    `llm_usage` row. It now logs the agents due before any call, logs its progress, and hands every call a client
    that carries a per-request timeout.
    """

    def _run(self, due, out, clients):
        import contextlib
        import newsroom.agent_memory as am

        def fake_memory_text(model, prompt, **kwargs):
            clients.append(kwargs)
            return f"summary {len(clients)}"

        with contextlib.redirect_stdout(out), \
                mock.patch.object(am, "tables_exist", lambda cur: True), \
                mock.patch.object(am, "agents_due_for_summary", lambda cur, s, w: list(due)), \
                mock.patch.object(am, "summary_inputs",
                                  lambda cur, agent_id, s, w, last: {"name": agent_id, "identity": "",
                                                                    "previous": None, "takes": [], "predictions": []}), \
                mock.patch.object(am, "store_summary", lambda *a, **kw: None), \
                mock.patch.object(am, "memory_text", fake_memory_text), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: "oc_sk_test"), \
                mock.patch("newsroom.media_guard.model_client", lambda *a, **kw: "TIMED-CLIENT"), \
                mock.patch("newsroom.media_guard.log", _logged), \
                mock.patch("psycopg.connect", lambda *a, **kw: _Conn()):
            return am.refresh_season_summaries("dsn", "glm-5.3-flash", 2036, 5, progress_every=2)

    def test_the_run_logs_how_many_agents_are_due_and_how_it_is_going(self):
        out = _Capture()
        clients = []
        written = self._run([("a1", None), ("a2", None), ("a3", None)], out, clients)
        self.assertEqual(written, 3)
        self.assertIn("[Newsroom] season summaries: 3 agent(s) due through Week 4", out.text)
        self.assertIn("[Newsroom] season summaries: 2/3 done, 2 written", out.text)
        self.assertIn("[Newsroom] season summaries: 3/3 done, 3 written", out.text)

    def test_every_call_gets_the_same_timed_client_and_provider(self):
        out = _Capture()
        clients = []
        self._run([("a1", None), ("a2", None)], out, clients)
        self.assertEqual(len(clients), 2)
        for kwargs in clients:
            self.assertEqual(kwargs["provider"], "go")             # the routing the step already chose
            self.assertEqual(kwargs["client"], "TIMED-CLIENT")

    def test_a_summary_that_fails_is_reported_and_the_rest_carry_on(self):
        import contextlib
        import newsroom.agent_memory as am
        out = _Capture()

        def sometimes(model, prompt, **kwargs):
            raise TimeoutError("ReadTimeout: a stalled model call")

        with contextlib.redirect_stdout(out), \
                mock.patch.object(am, "tables_exist", lambda cur: True), \
                mock.patch.object(am, "agents_due_for_summary", lambda cur, s, w: [("a1", None)]), \
                mock.patch.object(am, "memory_text", sometimes), \
                mock.patch("newsroom.tool_loop.go_transport.go_api_key", lambda: "oc_sk_test"), \
                mock.patch("newsroom.media_guard.model_client", lambda *a, **kw: "TIMED-CLIENT"), \
                mock.patch("newsroom.media_guard.log", _logged), \
                mock.patch("psycopg.connect", lambda *a, **kw: _Conn()):
            written = am.refresh_season_summaries("dsn", "glm-5.3-flash", 2036, 5)
        self.assertEqual(written, 0)
        self.assertIn("[MEMORY SUMMARY FAILED] a1", out.text)
        self.assertIn("a stalled model call", out.text)


def _logged(message, stream=None):
    """newsroom.media_guard.log, on the captured stream."""
    print(f"[Newsroom] {message}", flush=True)


if __name__ == "__main__":
    unittest.main()
