"""pipeline/weekly_capture.py: step order, stopping on a failed step, resuming, shrinking. No console,
no database: every step is replaced."""
import json, os, tempfile, unittest
from unittest import mock

from PIL import Image

import pipeline.weekly_capture as wc

ORIG_STEP_CAPTURE = wc.step_capture


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.calls = []
        self.optional_steps = []   # Step 7e (shadow ballots): run, but not part of the `calls` ordering
        self.notices = []
        p = mock.patch.multiple(
            wc, CAPTURES=self.tmp, LOCK_PATH=os.path.join(self.tmp, ".lock"),
            notify=lambda msg, **kw: self.notices.append((kw.get("title"), msg)),
            step_connect=lambda log_path: self.calls.append("connect"),
            step_capture=self.fake_capture,
            step_extract=self.fake_extract,
            load_status=lambda folder: self.status,
            step_load=self.fake_load,
            league_state=lambda: getattr(self, "league_state_val", (2035, 18)),
            step_engines=lambda season: self.calls.append(f"engines {season}"),
            step_gm=lambda season: self.calls.append(f"gm {season}"),   # GM trade proposals (step 3)
            step_scouting=lambda season: self.calls.append(f"scouting {season}"),   # Step 7c (step 4)
            step_coach_hot_seat=lambda season: None,   # Step 7d: never the live coaching carousel
            step_gm_hot_seat=lambda season: None,      # Step 7d: never the live GM hot seat
            step_season_archive=lambda season: None,   # Step 7d: never the live season archive
            step_street_fa=lambda season, week=None: None,   # Step 7b: never opens a live DB here
            # Step 7e: never the live shadow ballots (they connect to award_ballots themselves); recorded apart
            # from `calls`, which stays the ordering of the capture/load/engines/articles steps.
            step_media_voters=lambda season, week=None: self.optional_steps.append((season, week)),
            step_preseason_engines=lambda season: self.calls.append(f"preseason_engines {season}"),
            step_rookie_headshots=lambda season: self.calls.append(f"rookie_headshots {season}"),
            step_articles=lambda season, week=None: (self.calls.append(f"articles {week}" if week else "articles"),
                                                   {"status": "published", "week": week or 19})[1],
            set_current_week=lambda week: self.calls.append(f"current {week}"),
            set_league_state=lambda s, w: (setattr(self, "league_state_val", (s, w)), self.calls.append(f"set_state {s} {w}")),
            # League Transactions (team management step 2): no database here
            since_heading=lambda season, weekly=True: None,
            step_ir_returns=lambda **kw: "",
        )
        p.start()
        self.addCleanup(p.stop)
        self.status = None
        self.load_error = None

    def start(self, name):
        """A new run named `name` (run() takes a name only to resume, so the folder is made first)."""
        os.makedirs(os.path.join(self.tmp, name))
        return wc.run(name)

    def fake_capture(self, folder, log_path, mode="weekly", week_label=None):
        self.calls.append("capture")
        self.capture_mode = mode
        self.week_label = week_label
        os.makedirs(os.path.join(folder, "stats"), exist_ok=True)
        Image.new("RGB", (40, 20), "red").save(os.path.join(folder, "stats", "01_passing_000.png"))
        os.makedirs(os.path.join(folder, "stop_debug"), exist_ok=True)
        json.dump({"current": "SEASON WEEK 19", "captured": "SEASON WEEK 18"}, open(os.path.join(folder, "week.json"), "w"))
        open(os.path.join(folder, ".capture_done"), "w").close()

    def fake_extract(self, folder, log_path, mode="weekly"):
        self.calls.append("extract")
        if mode in ("games", "playoff"):
            open(os.path.join(folder, "game_scores.csv"), "w").write("x\n")
        elif mode == "roster":
            open(os.path.join(folder, "roster_cards.csv"), "w").write("x\n")
            open(os.path.join(folder, "roster_list.csv"), "w").write("x\n")
        elif mode == "prospects":
            open(os.path.join(folder, "prospects.csv"), "w").write("x\n")
        elif mode in ("draft-results", "draft_results"):
            open(os.path.join(folder, "draft_results.csv"), "w").write("x\n")
        for f in ("schedule.csv", "stats_passing.csv"):
            open(os.path.join(folder, f), "w").write("x\n")

    def fake_load(self, folder, replace=False, mode="weekly", **kwargs):
        self.replace = replace
        self.load_mode = mode
        self.calls.append("load")
        if self.load_error:
            raise wc.WeekStopped(self.load_error)
        return {"mode": mode, "week": 18}

    def test_full_run_in_order_and_shrunk(self):
        self.assertEqual(self.start("r1"), 0)
        self.assertEqual(self.capture_mode, "weekly")
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load", "engines 2035", "gm 2035", "scouting 2035", "articles"])
        folder = os.path.join(self.tmp, "r1")
        self.assertTrue(os.path.exists(os.path.join(folder, "stats", "01_passing_000.webp")))
        self.assertFalse(os.path.exists(os.path.join(folder, "stats", "01_passing_000.png")))
        self.assertFalse(os.path.exists(os.path.join(folder, "stop_debug")))
        self.assertTrue(os.path.exists(os.path.join(folder, "schedule.csv")))
        titles = [t for t, _ in self.notices]
        self.assertEqual(titles, ["Mu: capture starting", "Mu: your turn", "Mu: week done"])

    def test_weekly_run_reaches_the_shadow_ballot_step_without_a_database(self):
        """Step 7e (shadow ballots) runs on a weekly run: it is the step that connects on its own, so the mock
        above is what keeps this suite offline. It asks for the league week itself (week=None)."""
        self.assertEqual(self.start("r6"), 0)
        self.assertEqual(self.optional_steps, [(2035, None)])

    def test_roster_scan_runs_capture_extract_load_and_skips_articles(self):
        os.makedirs(os.path.join(self.tmp, "ros1"))
        self.assertEqual(wc.run("ros1", articles=True, mode="roster"), 0)
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load", "rookie_headshots 2035"])
        self.assertEqual(self.capture_mode, "roster")
        self.assertEqual(self.notices[0][0], "Mu: capture starting")
        self.assertIn("Roster scan", self.notices[0][1])
        self.assertEqual(self.notices[-1][0], "Mu: roster scan done")
        self.assertIn("Rosters loaded for Season 2035", self.notices[-1][1])

    def test_prospects_scan_runs_capture_extract_load_and_skips_articles(self):
        os.makedirs(os.path.join(self.tmp, "prosp1"))
        self.assertEqual(wc.run("prosp1", articles=True, mode="prospects"), 0)
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load"])
        self.assertEqual(self.capture_mode, "prospects")
        self.assertEqual(self.notices[0][0], "Mu: capture starting")
        self.assertIn("Draft prospect scan", self.notices[0][1])
        self.assertEqual(self.notices[-1][0], "Mu: prospects scan done")
        self.assertIn("Draft prospects loaded for Season 2035", self.notices[-1][1])

    def test_draft_results_scan_runs_capture_extract_load_and_skips_articles(self):
        os.makedirs(os.path.join(self.tmp, "dr1"))
        self.assertEqual(wc.run("dr1", articles=True, mode="draft-results"), 0)
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load"])
        self.assertEqual(self.capture_mode, "draft-results")
        self.assertEqual(self.notices[0][0], "Mu: capture starting")
        self.assertIn("Draft results scan", self.notices[0][1])
        self.assertEqual(self.notices[-1][0], "Mu: draft-results scan done")
        self.assertIn("Draft results loaded for Season 2035", self.notices[-1][1])

    def test_season_scan_runs_preseason_engines_and_skips_articles_when_no_articles(self):
        os.makedirs(os.path.join(self.tmp, "seas1"))
        self.assertEqual(wc.run("seas1", articles=False, mode="season"), 0)
        self.assertEqual(self.calls, ["set_state 2036 1", "connect", "capture", "extract", "load", "rookie_headshots 2036", "preseason_engines 2036"])
        self.assertEqual(self.capture_mode, "season")
        self.assertEqual(self.notices[0][0], "Mu: capture starting")
        self.assertIn("Season scan", self.notices[0][1])
        self.assertEqual(self.notices[-1][0], "Mu: season scan done")
        self.assertIn("Season setup, preseason engines, and Week 1 projections loaded for Season 2036", self.notices[-1][1])

    def test_season_scan_runs_preseason_articles_when_requested(self):
        os.makedirs(os.path.join(self.tmp, "seas1_art"))
        self.assertEqual(wc.run("seas1_art", articles=True, mode="season"), 0)
        self.assertEqual(self.calls, ["set_state 2036 1", "connect", "capture", "extract", "load", "rookie_headshots 2036", "preseason_engines 2036", "articles 1"])

    def test_game_scan_replaces_and_never_writes_articles(self):
        os.makedirs(os.path.join(self.tmp, "g1"))
        self.assertEqual(wc.run("g1", articles=True, mode="games"), 0)
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load", "engines 2035"])
        self.assertTrue(self.replace)
        self.assertEqual(self.notices[0][0], "Mu: capture starting")
        self.assertIn("Game scan", self.notices[0][1])

    def test_postseason_week_is_a_playoff_run_with_articles(self):
        """League current week 19+: the round this run captures is a playoff round, so no Season Stats."""
        with mock.patch.object(wc, "league_state", lambda: (2035, 19)):
            self.assertEqual(self.start("p1"), 0)
        self.assertEqual(self.capture_mode, "playoff")
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load", "engines 2035", "gm 2035", "scouting 2035", "articles"])
        self.assertFalse(self.replace)
        self.assertIn("Playoff capture", self.notices[0][1])

    def test_week_18_results_run_is_a_weekly_run(self):
        with mock.patch.object(wc, "league_state", lambda: (2035, 18)):   # the run captures Week 18
            self.start("w18")
        self.assertEqual(self.capture_mode, "weekly")

    def test_week_22_is_articles_only(self):
        """Pro Bowl week: no capture or folder; engines, the Week 23 slate, then the league moves to week 23."""
        with mock.patch.object(wc, "league_state", lambda: (2035, 22)):
            self.assertEqual(wc.run(), 0)
        self.assertEqual(self.calls, ["engines 2035", "articles 23", "current 23"])
        self.assertEqual(os.listdir(self.tmp), [".lock"])

    def test_week_22_without_articles_stays_at_22(self):
        with mock.patch.object(wc, "league_state", lambda: (2035, 22)):
            self.assertEqual(wc.run(articles=False), 0)
        self.assertEqual(self.calls, ["engines 2035"])

    def test_super_bowl_capture_names_the_week(self):
        """Madden is in the offseason after the Super Bowl: the last capture names the Super Bowl week."""
        with mock.patch.object(wc, "league_state", lambda: (2035, 23)):
            self.assertEqual(self.start("sb"), 0)
        self.assertEqual((self.capture_mode, self.week_label), ("playoff", "POST SEASON SUPER BOWL"))

    def test_wild_card_capture_reads_the_week_itself(self):
        with mock.patch.object(wc, "league_state", lambda: (2035, 19)):
            self.start("wc")
        self.assertEqual((self.capture_mode, self.week_label), ("playoff", None))

    def test_super_bowl_step_capture_calls_postgame(self):
        with mock.patch.object(wc, "run_cmd", return_value=(0, "ok")) as mock_cmd:
            f = os.path.join(self.tmp, "sb_step")
            os.makedirs(f, exist_ok=True)
            with open(os.path.join(f, "week.json"), "w") as fh:
                fh.write("{}")
            ORIG_STEP_CAPTURE(f, "log.txt", mode="playoff", week_label=wc.SUPER_BOWL_LABEL)
            cmd = mock_cmd.call_args[0][0]
            self.assertIn("--only", cmd)
            self.assertIn("postgame", cmd)

    def test_folder_modes(self):
        f = os.path.join(self.tmp, "m")
        os.makedirs(os.path.join(f, "games"))
        self.assertEqual(wc.folder_mode(f), "games")
        os.makedirs(os.path.join(f, "schedule"))
        self.assertEqual(wc.folder_mode(f), "playoff")
        for name in ("game_scores.csv", "schedule.csv"):
            self.assertFalse(wc.extract_done(f, "playoff"))
            open(os.path.join(f, name), "w").close()
        self.assertTrue(wc.extract_done(f, "playoff"))

    def test_resumed_playoff_folder_stays_a_playoff_run(self):
        f = os.path.join(self.tmp, "p2")
        os.makedirs(os.path.join(f, "games"))
        os.makedirs(os.path.join(f, "schedule"))
        self.assertEqual(wc.playoff_or_weekly("p2"), "playoff")

    def test_failed_load_stops_the_week(self):
        self.load_error = "Load stopped, nothing written: bad CSV"
        self.assertEqual(self.start("r2"), 1)
        self.assertEqual(self.calls, ["connect", "capture", "extract", "load"])     # no engines, no articles
        title, msg = self.notices[-1]
        self.assertEqual(title, "Mu: week stopped")
        self.assertIn("bad CSV", msg)
        self.assertIn("--resume r2", msg)
        folder = os.path.join(self.tmp, "r2")
        self.assertTrue(os.path.exists(os.path.join(folder, "stats", "01_passing_000.png")))  # kept for a retry

    def test_resume_skips_finished_steps(self):
        self.start("r3")
        self.calls.clear()
        self.status = "loaded"
        self.assertEqual(wc.run("r3"), 0)
        self.assertEqual(self.calls, ["engines 2035", "gm 2035", "scouting 2035", "articles"])

    def test_resume_of_a_missing_folder_is_refused(self):
        self.assertEqual(wc.run("nope"), 1)
        self.assertEqual(self.calls, [])

    def test_resume_auto_detects_draft_results_mode(self):
        f = os.path.join(self.tmp, "dr_resume")
        os.makedirs(os.path.join(f, "draft_results"))
        self.assertEqual(wc.run("dr_resume"), 0)
        self.assertEqual(self.load_mode, "draft-results")
        self.assertEqual(self.notices[-1][0], "Mu: draft-results scan done")

    def test_engine_failure_stops_before_articles(self):
        def boom(season):
            self.calls.append("engines")
            raise wc.WeekStopped("Backfill / engines failed")
        with mock.patch.object(wc, "step_engines", boom):
            self.assertEqual(self.start("r4"), 1)
        self.assertNotIn("articles", self.calls)

    def test_one_run_at_a_time(self):
        import fcntl
        lock = open(wc.LOCK_PATH, "w")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            self.assertEqual(self.start("r5"), 1)
            self.assertEqual(self.calls, [])
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def test_season_mode_auto_rolls_over_league_state(self):
        self.league_state_val = (2035, 23)
        folder = os.path.join(self.tmp, "s1")
        os.makedirs(folder)
        def fake_extract_season(f, log_path, mode="weekly"):
            self.calls.append("extract")
            open(os.path.join(f, "season_schedule.csv"), "w").write("x\n")
            open(os.path.join(f, "roster_cards.csv"), "w").write("x\n")
            open(os.path.join(f, "roster_list.csv"), "w").write("x\n")
            open(os.path.join(f, "prospects.csv"), "w").write("x\n")
        with mock.patch.object(wc, "step_extract", fake_extract_season):
            self.assertEqual(wc.run("s1", mode="season"), 0)
        self.assertIn("set_state 2036 1", self.calls)
        self.assertIn("preseason_engines 2036", self.calls)

    def test_season_extract_done_requires_injuries_csv_if_injuries_folder_exists(self):
        f = os.path.join(self.tmp, "s2")
        os.makedirs(f)
        for name in ("season_schedule.csv", "roster_cards.csv", "roster_list.csv", "prospects.csv"):
            open(os.path.join(f, name), "w").close()
        self.assertTrue(wc.extract_done(f, "season"))
        os.makedirs(os.path.join(f, "injuries"))
        self.assertFalse(wc.extract_done(f, "season"))
        open(os.path.join(f, "injuries.csv"), "w").close()
        self.assertTrue(wc.extract_done(f, "season"))


class CoachingCarouselSeasonsTest(unittest.TestCase):
    """Step 7d decides league_state's season and the one before, but only seasons coaching_carousel.owns: never one
    the offseason manifest staffed (2035), as the 2036 Wild Card run decided 2035 and its hiring cycle broke on 2036's
    coordinators (owns itself is tested in tests/test_coach_hot_seat.py)."""

    def test_skips_seasons_before_the_carousel(self):
        from engines import coaching_carousel as cc
        seasons = []
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        rep = lambda cur, s, log=None, **kw: (seasons.append(s), {"season": s, "hires": None, "coordinators_fired": [],
                                                             "hot_seat": {"status": "up to date", "fired": []}})[1]
        with mock.patch("psycopg.connect", return_value=conn), \
                mock.patch.object(cc, "installed", return_value=True), mock.patch.object(cc, "run", side_effect=rep), \
                mock.patch.object(cc, "owns", lambda cur, s: s != 2035), \
                mock.patch.object(wc, "log", lambda m: None):
            wc.step_coach_hot_seat(2036)
            self.assertEqual(seasons, [2036])
            wc.step_coach_hot_seat(2037)
            self.assertEqual(seasons, [2036, 2036, 2037])


if __name__ == "__main__":
    unittest.main()


class StepGmTest(unittest.TestCase):
    """The GM step never stops the week, and it runs only in weekly and playoff runs (RunTest covers the order)."""

    def test_failure_only_warns(self):
        logs = []
        with mock.patch.object(wc, "log", logs.append), \
             mock.patch("engines.gm_trade_engine.run_week", side_effect=RuntimeError("boom")), \
             mock.patch("engines.gm_llm.make_llm", lambda *a, **k: None), \
             mock.patch("psycopg.connect", side_effect=RuntimeError("no db")):
            self.assertEqual(wc.step_gm(2036), 0)
        self.assertTrue(any("[WARN] GM trade proposals skipped" in m for m in logs))

    def run_step(self, run_week, log_fn=lambda m: None):
        made, flushed, runs = [], [], []
        sentinels = {"gm_rationale": object(), "gm_talks": object()}

        def fake_make(label, *a, **k):
            made.append(label)
            return sentinels.get(label)                    # gm_persona stays off: no bio backfill
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.cursor.return_value.fetchone.return_value = (True,)     # gm_trade_proposals installed
        with mock.patch.object(wc, "log", log_fn), \
             mock.patch("engines.gm_llm.make_llm", fake_make), \
             mock.patch("engines.gm_llm.flush", lambda llm: flushed.append(llm)), \
             mock.patch("psycopg.connect", return_value=conn), \
             mock.patch("engines.gm_trade_engine.league_window", return_value=(2036, 4, "IN_SEASON")), \
             mock.patch.object(wc, "trade_request_signals", lambda *a, **k: None), \
             mock.patch("engines.gm_trade_engine.run_week", run_week(runs)):
            result = wc.step_gm(2036)
        return result, made, flushed, runs, sentinels

    def test_passes_the_gm_talks_llm_and_flushes_it(self):
        def run_week(runs):
            return lambda *a, **k: runs.append(k) or {"proposals": [], "expired": [], "rechecked": [], "talks": {}}
        result, made, flushed, runs, sentinels = self.run_step(run_week)
        self.assertEqual(result, 0)
        self.assertEqual(made[:2], ["gm_rationale", "gm_talks"])
        self.assertIs(runs[0]["talk_llm"], sentinels["gm_talks"])
        self.assertIs(runs[0]["llm"], sentinels["gm_rationale"])
        self.assertEqual(flushed, [sentinels["gm_rationale"], sentinels["gm_talks"]])

    def test_a_talk_failure_only_warns(self):
        def run_week(runs):
            def boom(*a, **k):
                raise RuntimeError("talk boom")
            return boom
        logs = []
        result, *_ = self.run_step(run_week, log_fn=logs.append)
        self.assertEqual(result, 0)
        self.assertTrue(any("[WARN] GM trade proposals skipped" in m and "talk boom" in m for m in logs))


class StepScoutingTest(unittest.TestCase):
    """Scouting (Step 7c) never stops the week."""

    def test_failure_only_warns(self):
        logs = []
        with mock.patch.object(wc, "log", logs.append), mock.patch("psycopg.connect", side_effect=RuntimeError("no db")), \
             mock.patch("engines.gm_llm.make_llm", lambda *a, **k: None):
            self.assertEqual(wc.step_scouting(2036), [])
        self.assertTrue(any("[WARN] Scouting skipped" in m for m in logs))

    def run_step(self, board, scouted):
        from engines import scouting_engine as se
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.cursor.return_value.fetchone.return_value = (board, scouted)
        calls = []
        with mock.patch("psycopg.connect", return_value=conn), mock.patch.object(wc, "log", lambda m: None), \
                mock.patch("engines.gm_llm.make_llm", lambda *a, **k: None), mock.patch("engines.gm_llm.flush"), \
                mock.patch.object(se, "installed", return_value=True), \
                mock.patch.object(se, "current_step", return_value=(2026, 1)), \
                mock.patch.object(se, "init", side_effect=lambda cur, d, step, log=None: calls.append(("init", d, step))), \
                mock.patch.object(se, "catch_up", side_effect=lambda cur, d, step, **k: calls.append(("catch_up", d, step)) or [step]):
            wc.step_scouting(2026)
        return calls

    def test_class_with_a_board_but_no_scouting_rows_is_initialized(self):
        # a PC franchise: load_save wrote the 2027 board from the save and no Season scan initializes the class
        self.assertEqual(self.run_step(389, 0), [("init", 2027, 1), ("catch_up", 2027, 1)])

    def test_initialized_or_boardless_class_is_not_reinitialized(self):
        self.assertEqual(self.run_step(389, 389), [("catch_up", 2027, 1)])
        self.assertEqual(self.run_step(0, 0), [("catch_up", 2027, 1)])


class StepStreetFaTest(unittest.TestCase):
    """Step 7b street FA without league_office is retired (M-3358 H1): never stores phantom offers or connects."""

    def test_step_street_fa_is_noop_and_never_connects(self):
        from engines import transactions_engine as te
        with mock.patch("psycopg.connect", side_effect=AssertionError("must not connect")), \
                mock.patch.object(te, "street_offers", side_effect=AssertionError("must not run street_offers")):
            self.assertEqual(wc.step_street_fa(2028, week=6), [])
            self.assertEqual(wc.step_street_fa(2028, week=26), [])

    def test_run_weekly_engines_does_not_call_step_street_fa(self):
        seen = []
        steps = ("step_engines", "step_gm", "step_inbox", "step_street_fa", "step_scouting", "step_season_archive",
                 "step_gm_hot_seat", "step_coach_hot_seat", "step_media_voters")
        patchers = [mock.patch.object(wc, n, side_effect=lambda *a, _n=n, **k: seen.append(_n)) for n in steps]
        for p in patchers:
            p.start()
        try:
            wc.run_weekly_engines(2028, mode="weekly", log_fn=lambda m: None, street_fa=True)
            self.assertNotIn("step_street_fa", seen)
            self.assertEqual(seen.index("step_inbox") + 1, seen.index("step_scouting"))
        finally:
            for p in patchers:
                p.stop()


class RunOffseasonStartEnginesTest(unittest.TestCase):
    """M-3830 #1: OFFSEASON_START runs archive -> GM hot seat -> coaching carousel -> media_voters in order."""

    def test_run_offseason_start_engines_order(self):
        seen = []
        steps = ("step_season_archive", "step_gm_hot_seat", "step_coach_hot_seat", "step_media_voters")
        patchers = [
            mock.patch.object(wc, n, side_effect=lambda *a, _n=n, **k: seen.append((_n, a, k)))
            for n in steps
        ]
        for p in patchers:
            p.start()
        try:
            wc.run_offseason_start_engines(2026, log_fn=lambda m: None)
        finally:
            for p in patchers:
                p.stop()
        self.assertEqual(
            seen,
            [
                ("step_season_archive", (2026,), {}),
                ("step_gm_hot_seat", (2026,), {}),
                ("step_coach_hot_seat", (2026,), {}),
                ("step_media_voters", (2026,), {"week": 24}),
            ],
        )

    def test_step_scouting_season_passes_step_one_when_league_state_is_prior_season(self):
        from engines import fo_quality, scouting_engine as se
        cur = mock.MagicMock()
        cur.fetchone.side_effect = [
            (True,),   # to_regclass('gm_team_seasons')
            None,      # information_schema.columns dev_quality
            (389,),    # draft_prospects count
        ]
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        conn.cursor.return_value = cur
        with mock.patch("psycopg.connect", return_value=conn), \
                mock.patch.object(fo_quality, "recompute", return_value={}), \
                mock.patch.object(se, "installed", return_value=True), \
                mock.patch.object(se, "current_step", return_value=(2026, 27)), \
                mock.patch.object(se, "init", return_value={"first_step": 1}) as mock_init, \
                mock.patch.object(wc, "log") as mock_log:
            out = wc.step_scouting_season(2027)
        mock_init.assert_called_once_with(cur, 2028, step=1, log=mock_log)
        self.assertEqual(out["scouting_init"], {"first_step": 1})


class StepPreseasonEnginesTest(unittest.TestCase):
    """M-3849 N1: the continuity/GM/scouting tail still runs when the fantasy block fails, then WeekStopped raises."""

    def _run_with(self, *, adp_side_effect=None, proj_side_effect=None):
        order = []
        with mock.patch("engines.fantasy_adp_engine.generate_preseason_adp",
                        side_effect=adp_side_effect) as m_adp, \
                mock.patch("engines.excitement_projection.project_scheduled_games",
                           side_effect=lambda s: order.append("excitement")) as m_exc, \
                mock.patch("engines.fantasy_projection_engine.project_weeks",
                           side_effect=proj_side_effect) as m_proj, \
                mock.patch("engines.napper_weekly.run_napper_week",
                           side_effect=lambda *a, **k: order.append("napper")) as m_nap, \
                mock.patch.object(wc, "step_season_ledger",
                                  side_effect=lambda s: order.append(("ledger", s))) as m_ledger, \
                mock.patch.object(wc, "step_gm_rollover",
                                  side_effect=lambda s: order.append(("gm_rollover", s))) as m_gm, \
                mock.patch.object(wc, "step_scouting_season",
                                  side_effect=lambda s: order.append(("scouting_season", s))) as m_scout, \
                mock.patch.object(wc, "log", lambda m: None):
            try:
                wc.step_preseason_engines(2027)
                raised = None
            except BaseException as exc:
                raised = exc
        return raised, order, m_adp, m_exc, m_proj, m_nap, m_ledger, m_gm, m_scout

    def test_adp_failure_still_runs_tail_and_reraises(self):
        raised, order, _m_adp, m_exc, m_proj, m_nap, m_ledger, m_gm, m_scout = self._run_with(
            adp_side_effect=RuntimeError("no ADP pool")
        )
        self.assertIsInstance(raised, wc.WeekStopped)
        self.assertIn("no ADP pool", str(raised))
        m_exc.assert_not_called()
        m_proj.assert_not_called()
        m_nap.assert_not_called()
        m_ledger.assert_called_once_with(2027)
        m_gm.assert_called_once_with(2027)
        m_scout.assert_called_once_with(2027)
        self.assertEqual(order, [("ledger", 2027), ("gm_rollover", 2027), ("scouting_season", 2027)])

    def test_projection_failure_still_runs_tail_and_reraises(self):
        raised, order, m_adp, m_exc, m_proj, m_nap, m_ledger, m_gm, m_scout = self._run_with(
            proj_side_effect=RuntimeError("proj boom")
        )
        self.assertIsInstance(raised, wc.WeekStopped)
        self.assertIn("proj boom", str(raised))
        m_adp.assert_called_once_with(season=2027, redraft=True)
        m_exc.assert_called_once_with(2027)
        m_proj.assert_called_once_with(2027, [1])
        m_nap.assert_not_called()
        m_ledger.assert_called_once_with(2027)
        m_gm.assert_called_once_with(2027)
        m_scout.assert_called_once_with(2027)
        self.assertEqual(order, ["excitement", ("ledger", 2027), ("gm_rollover", 2027), ("scouting_season", 2027)])

    def test_keyboard_interrupt_propagates_without_running_tail(self):
        raised, order, *_rest, m_ledger, m_gm, m_scout = self._run_with(
            adp_side_effect=KeyboardInterrupt()
        )
        self.assertIsInstance(raised, KeyboardInterrupt)
        m_ledger.assert_not_called()
        m_gm.assert_not_called()
        m_scout.assert_not_called()
        self.assertEqual(order, [])

    def test_success_runs_all_steps_and_tail_in_order(self):
        raised, order, m_adp, m_exc, m_proj, m_nap, m_ledger, m_gm, m_scout = self._run_with()
        self.assertIsNone(raised)
        m_adp.assert_called_once_with(season=2027, redraft=True)
        m_exc.assert_called_once_with(2027)
        m_proj.assert_called_once_with(2027, [1])
        m_nap.assert_called_once()
        m_ledger.assert_called_once_with(2027)
        m_gm.assert_called_once_with(2027)
        m_scout.assert_called_once_with(2027)
        self.assertEqual(
            order,
            ["excitement", "napper", ("ledger", 2027), ("gm_rollover", 2027), ("scouting_season", 2027)],
        )
