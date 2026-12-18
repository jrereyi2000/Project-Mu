"""The stepped CLI (PILOT_STEP_ADVANCE_PLAN §4 Unit 3 `jobs-cli`).

`step-start` / `step-do` / `step-status` plus `--step` / `--resume` / `--auto` on the three jobs:
the default is one step and a hand-back (D3=A), a batch caller asks for the bounded route with
`--auto`, and a non-safety stop under `--auto` is a `handback.json` with exit 2, not a crash.

Offline: every walk here is a `--dry-run` on `ScriptedMadden` or a patched job body, so nothing
launches Madden, presses a key or sends a notice. `unittest`-style like the rest of the pilot
tests, so both `python3 -m unittest` and `pytest` run it.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.madden_pilot import __main__ as cli
from tools.madden_pilot import jobs, navigate, step_advance
from tools.madden_pilot.screens import UNKNOWN, Frame
from tools.madden_pilot.step_advance import (
    HANDBACK_FILE, RESULT_FILE, STATE_FILE, STOP_FILE, StepState, suggest_next_step,
)


def _read(path):
    return json.loads(Path(path).read_text())


def _frame(rows, size=(2560, 1440)):
    """A synthetic OCR frame: one box per row entry, `line` index = its position."""
    words = []
    for index, (text, x, y) in enumerate(rows):
        words.append({"text": text, "box": [x, y, 60, 30], "line": index})
    return Frame(None, words, [row[0] for row in rows], list(size))


class StepCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self._tmp.name) / "run"
        self.run_dir.mkdir()
        self._notice = navigate.send_notice
        navigate.send_notice = lambda message, title="Madden pilot": None   # no ntfy in a test
        self.out = io.StringIO()

    def tearDown(self):
        navigate.send_notice = self._notice
        self._tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def cli(self, *argv):
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return cli.main(list(argv))

    def job(self, name, *argv):
        return self.cli(name, *argv, "--run-dir", str(self.run_dir), "--dry-run")

    def handback(self):
        path = self.run_dir / HANDBACK_FILE
        self.assertTrue(path.is_file(), f"{path} was not written")
        return _read(path)

    def steps(self):
        return sorted((self.run_dir / "steps").glob("*.json"))

    # ------------------------------------------------------------------ step-start
    def test_step_start_writes_the_session_and_hands_back(self):
        rc = self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-X",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        self.assertTrue((self.run_dir / STATE_FILE).is_file())
        steps = self.steps()
        self.assertEqual(len(steps), 1)
        self.assertTrue(steps[0].name.startswith("0001_"))
        handback = self.handback()
        self.assertEqual(handback["status"], "handback")
        self.assertEqual(handback["mode"], "sim-season")
        self.assertEqual(handback["step"], 1)
        self.assertEqual(handback["session_dir"], str(self.run_dir))
        # every boot-game hand-back key survives (plan D2=A: a compatible superset)
        for key in ("kind", "reason", "screen", "last_known", "screenshot", "step", "next", "time"):
            self.assertIn(key, handback)
        state = StepState.load(self.run_dir)
        self.assertEqual(state.get("status"), "handback")
        self.assertEqual(state.get("target"), "regular-season-end")

    def test_step_start_accepts_boundary_and_watch_targets(self):
        rc = self.cli("step-start", "--mode", "watch-game", "--save", "CAREER-TUNE-X",
                      "--to", "halftime", "--boundary", "clock", "--hold-seconds", "30",
                      "--ready-token", "tok", "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        state = StepState.load(self.run_dir)
        self.assertEqual(state.get("boundary"), "clock")
        self.assertEqual(state.get("target"), "halftime")
        self.assertEqual(state.get("hold_seconds"), 30)
        self.assertEqual(state.get("ready_token"), "tok")
        self.assertTrue(state.get("allow_play_season_game"))      # watch-game's own policy

    def test_step_start_refuses_career_mubase_before_any_look(self):
        rc = self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-MUBASE",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 1)
        stop = _read(self.run_dir / STOP_FILE)
        self.assertIn("MUBASE", str(stop.get("reason")))
        self.assertEqual(self.steps(), [])

    def test_step_start_refuses_a_run_dir_that_already_holds_a_session(self):
        """M-1281 H4: a second start on the same dir would overwrite steps/0001."""
        self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4")
        rc = self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-X",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 1)
        self.assertEqual(len(self.steps()), 1)

    # ------------------------------------------------------------------ step-do / step-status
    def test_step_do_advances_the_step_number_and_step_status_reads_it(self):
        self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-X",
                 "--run-dir", str(self.run_dir), "--dry-run")
        rc = self.cli("step-do", "--run-dir", str(self.run_dir), "--action", "look", "--dry-run")
        self.assertEqual(rc, 2)
        prefixes = [path.name.split("_")[0] for path in self.steps()]
        self.assertEqual(prefixes, ["0001", "0002"])
        self.out = io.StringIO()
        rc = self.cli("step-status", "--run-dir", str(self.run_dir))
        self.assertEqual(rc, 0)
        status = json.loads(self.out.getvalue())
        self.assertEqual(status["status"], "handback")
        self.assertEqual(status["step"], 2)
        self.assertEqual(status["mode"], "sim-season")

    def test_step_do_refuses_a_bad_argument_without_stopping_the_session(self):
        self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-X",
                 "--run-dir", str(self.run_dir), "--dry-run")
        rc = self.cli("step-do", "--run-dir", str(self.run_dir), "--action", "wait",
                      "--seconds", "99", "--dry-run")
        self.assertEqual(rc, 1)
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertEqual(StepState.load(self.run_dir).get("status"), "handback")

    def test_step_do_without_a_session_refuses(self):
        rc = self.cli("step-do", "--run-dir", str(self.run_dir), "--action", "look", "--dry-run")
        self.assertEqual(rc, 1)
        self.assertFalse((self.run_dir / STATE_FILE).exists())

    def test_step_status_without_a_session_says_missing(self):
        rc = self.cli("step-status", "--run-dir", str(self.run_dir))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(self.out.getvalue())["status"], "missing")

    # ------------------------------------------------------------------ the three jobs
    def test_sim_season_without_a_flag_is_one_step_and_hands_back(self):
        rc = self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4")
        self.assertEqual(rc, 2)
        self.assertTrue((self.run_dir / HANDBACK_FILE).is_file())
        self.assertFalse((self.run_dir / RESULT_FILE).exists())
        self.assertEqual(len(self.steps()), 1)                  # one baseline look

    def test_sim_season_auto_runs_the_route_to_a_result(self):
        rc = self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4", "--auto")
        self.assertEqual(rc, 0)
        result = _read(self.run_dir / RESULT_FILE)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["job"], "sim-season")

    def test_watch_game_auto_runs_the_route_to_a_result(self):
        rc = self.job("watch-game", "--save", "CAREER-TUNE-X", "--hold-seconds", "2", "--auto")
        self.assertEqual(rc, 0)
        self.assertEqual(_read(self.run_dir / RESULT_FILE)["status"], "ok")

    def test_auto_turns_a_non_safety_stop_into_a_handback(self):
        """A screen the route cannot pass is a hand-back under --auto (exit 2), so the caller
        resumes instead of losing the route. A safety stop still stops."""
        def stuck(pilot, *args, **kwargs):
            raise navigate.Unknown("advance: UNKNOWN is not a hub", {"screen": UNKNOWN})

        original = jobs._sim_one_week
        jobs._sim_one_week = stuck
        try:
            rc = self.job("advance", "--save", "CAREER-TUNE-X", "--auto")
        finally:
            jobs._sim_one_week = original
        self.assertEqual(rc, 2)
        handback = self.handback()
        self.assertEqual(handback["kind"], "Unknown")
        self.assertIn("not a hub", handback["reason"])
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertEqual(_read(self.run_dir / RESULT_FILE)["status"], "handback")

    def test_auto_keeps_a_safety_stop_a_stop(self):
        def forbidden(pilot, *args, **kwargs):
            raise navigate.Forbidden("delete is forbidden", {"screen": "ROSTER_DECISION_PROMPT"})

        original = jobs._sim_one_week
        jobs._sim_one_week = forbidden
        try:
            rc = self.job("advance", "--save", "CAREER-TUNE-X", "--auto")
        finally:
            jobs._sim_one_week = original
        self.assertEqual(rc, 1)
        self.assertEqual(_read(self.run_dir / RESULT_FILE)["status"], "stopped")
        self.assertFalse((self.run_dir / HANDBACK_FILE).exists())

    def test_resume_continues_a_stepped_run(self):
        rc = self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4")
        self.assertEqual(rc, 2)
        before = self.steps()
        self.assertEqual(len(before), 1)                            # one baseline look
        rc = self.job("sim-season", "--resume", str(self.run_dir))
        self.assertEqual(rc, 2)
        # Audit M-1396 LOW-B: the resume's own work is pinned, not just "more steps than
        # before" (that passed on the parent too, where the resume was a bare look). A tile load
        # is the border walk plus the confirm: 0002/0003 look and move, 0004 confirms the save's
        # tile on CURRENT FRANCHISES and lands on the progression dialog.
        self.assertEqual(len(self.steps()), 4)
        state = StepState.load(self.run_dir)
        self.assertEqual(state.step_count, 4)
        self.assertEqual(state.get("last_action", {}).get("action"), "confirm")
        self.assertEqual(state.get("last_action", {}).get("arg"), "TUNE-X")
        self.assertEqual(state.get("last_action", {}).get("screen_before"), "FRANCHISE_LIST")
        self.assertEqual(state.get("last_action", {}).get("screen_after"), "PROGRESSION_WARNING")
        self.assertEqual(self.handback()["screen"], "PROGRESSION_WARNING")

    def test_done_session_is_not_reopened(self):
        step_advance.start_step_session("advance", "CAREER-TUNE-X", self.run_dir,
                                        watcher=lambda: False)
        state = StepState.load(self.run_dir)
        state.set(status="done")
        state.save()
        rc = self.job("advance", "--resume", str(self.run_dir))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.out.getvalue())["status"], "done")

    # ------------------------------------------------------------------ M-1349 fixes
    def test_auto_refuses_resume_and_step_before_making_a_run_dir(self):
        """M-1349 MED-2 (JR 2026-11-13): `--auto` is the old measured scripted route, so it
        cannot continue a stepped session or take a single step; `--step` is the opposite of
        `--auto`. Each is exit 1 with a reason on stderr, no traceback and no run dir — a
        `--auto --resume` without `--save` used to crash in `jobs.tile_name`."""
        rc = self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4")
        self.assertEqual(rc, 2)
        steps = len(self.steps())
        state = StepState.load(self.run_dir).step_count
        for argv in (["sim-season", "--save", "CAREER-TUNE-X", "--auto", "--resume",
                      str(self.run_dir), "--dry-run"],
                     ["sim-season", "--auto", "--resume", str(self.run_dir), "--dry-run"],
                     ["advance", "--step", "--auto", "--dry-run"],
                     # `--year` is the batch advance's season guard (M-4446 run-driver MED): a
                     # stepped session reads its own stop, so the flag is refused, never ignored.
                     ["advance", "--save", "CAREER-TUNE-X", "--year", "2027", "--dry-run"]):
            with self.subTest(argv=argv):
                self.out = io.StringIO()
                with mock.patch.object(cli, "run_dir_for",
                                       side_effect=AssertionError("a refused call made a run dir")):
                    rc = self.cli(*argv)
                said = self.out.getvalue()
                self.assertEqual(rc, 1, said)
                self.assertNotIn("Traceback", said)
                self.assertTrue("refused" in said or "not allowed" in said, said)
        self.assertEqual(len(self.steps()), steps)                   # the session was not stepped
        self.assertEqual(StepState.load(self.run_dir).step_count, state)

    def test_resume_on_the_franchise_list_loads_the_tile_then_walks_the_weeks(self):
        """M-1349 MED-3 and audit M-1396 MED-A: `step-start` lands on CURRENT FRANCHISES; a
        `--resume` loads the save's own tile through the guarded confirm (so `last_screen`
        leaves the list), and the run then walks the weeks — a simmed week's COACH_PROGRESS
        recap is confirmed with CONTINUE instead of dead-ending on it (the finding: the engine
        had no exit for that screen, so this walk Stalled on the first recap and the old test
        passed only because of the dead-end)."""
        rc = self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-P2A",
                      "--to", "week 3", "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        self.assertEqual(self.handback()["screen"], "FRANCHISE_LIST")
        screens, hubs = [], []
        for _ in range(12):
            rc = self.job("sim-season", "--resume", str(self.run_dir))
            self.assertEqual(rc, 2)
            handback = self.handback()
            self.assertIsNone(handback.get("stall"), screens)        # never a dead-end
            screens.append(handback["screen"])
            if handback["screen"] == "HUB_WEEKLY":
                hubs.append((StepState.load(self.run_dir).get("last_week") or {}).get("week_index"))
            if len(hubs) >= 2:
                break
        self.assertNotEqual(screens[0], "FRANCHISE_LIST")            # the tile loaded on resume 1
        self.assertIn("COACH_PROGRESS", screens)                     # the recap was walked
        self.assertEqual(len(hubs), 2, screens)                      # the hub reached twice
        self.assertGreater(hubs[1], hubs[0])                         # at a later week
        self.assertEqual(hubs, [1, 2], screens)                      # one simmed week per hub

    def test_a_genuine_look_loop_is_a_stall_that_presses_nothing(self):
        """M-1349 MED-3's stall rule, on a real dead end: a watch-game session has no tile to
        load, so on CURRENT FRANCHISES its suggestion is a look that changes nothing. The second
        identical look is a Stall — exit 2, no key, no step file written, no stop.json."""
        rc = self.cli("step-start", "--mode", "watch-game", "--save", "CAREER-TUNE-X",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        self.assertEqual(self.handback()["screen"], "FRANCHISE_LIST")
        rc = self.job("watch-game", "--resume", str(self.run_dir))   # one look: no change yet
        self.assertEqual(rc, 2)
        self.assertIsNone(self.handback().get("stall"))
        steps = len(self.steps())
        rc = self.job("watch-game", "--resume", str(self.run_dir))   # the identical look again
        self.assertEqual(rc, 2)
        stall = self.handback()
        self.assertEqual(stall["kind"], "Stall")
        self.assertTrue(stall["stall"])
        self.assertIn("two identical looks", stall["reason"])
        self.assertEqual(len(self.steps()), steps)                   # the stall wrote no frame
        self.assertFalse((self.run_dir / STOP_FILE).exists())

    def test_an_auto_handback_names_a_fresh_run_dir_and_auto_refuses_a_used_dir(self):
        """M-1349 MED-5 (JR 2026-11-13): an `--auto` hand-back is not resumable in place. Its
        resume line must not name the used dir, and `--auto` refuses a `--run-dir` that already
        holds `steps/` (like `step-start`), so the evidence frames are never overwritten."""
        def stuck(pilot, *args, **kwargs):
            raise navigate.Unknown("advance: UNKNOWN is not a hub", {"screen": UNKNOWN})

        original = jobs._sim_one_week
        jobs._sim_one_week = stuck
        try:
            rc = self.job("advance", "--save", "CAREER-TUNE-X", "--auto")
        finally:
            jobs._sim_one_week = original
        self.assertEqual(rc, 2)
        resume = self.handback()["resume"]
        self.assertIn("fresh", resume.lower())
        self.assertNotIn(f"--run-dir {self.run_dir}", resume)     # never offered as the destination
        before = len(self.steps())
        self.out = io.StringIO()
        jobs._sim_one_week = stuck
        try:
            rc = self.job("advance", "--save", "CAREER-TUNE-X", "--auto")
        finally:
            jobs._sim_one_week = original
        self.assertEqual(rc, 1)
        self.assertIn("fresh run dir", self.out.getvalue())
        self.assertEqual(len(self.steps()), before)                 # nothing was overwritten

    def test_auto_keeps_a_wrong_save_refusal_a_stop(self):
        """MED-1: `_verify_loaded`'s wrong-save refusal is a `Stuck`, but it is a *safety*
        refusal: under `--auto` it must stay a stop (stop.json, exit 1), never a hand-back."""
        def wrong_save(pilot, *args, **kwargs):
            original = (jobs.read_header, jobs._save_header, jobs._latest_save)
            jobs.read_header = lambda frame: {"year": 2026, "phase": "WEEK", "week": 2}
            jobs._save_header = lambda *paths: {"year": 2026, "phase": "WEEK", "week": 5}
            jobs._latest_save = lambda *paths: Path("synthetic")
            was_dry = getattr(pilot, "dry_run", False)
            pilot.dry_run = False
            try:
                jobs._verify_loaded(pilot, "CAREER-TUNE-X", self.run_dir)
            finally:
                jobs.read_header, jobs._save_header, jobs._latest_save = original
                pilot.dry_run = was_dry

        original = jobs._sim_one_week
        jobs._sim_one_week = wrong_save
        try:
            rc = self.job("advance", "--save", "CAREER-TUNE-X", "--auto")
        finally:
            jobs._sim_one_week = original
        self.assertEqual(rc, 1)
        self.assertEqual(_read(self.run_dir / RESULT_FILE)["status"], "stopped")
        stop = _read(self.run_dir / STOP_FILE)
        self.assertTrue(stop.get("safety"))
        self.assertIn("wrong save", stop["reason"])
        self.assertFalse((self.run_dir / HANDBACK_FILE).exists())

    def test_auto_handback_next_is_not_boot_games_advice(self):
        """MED-6: a stepped job's `--auto` hand-back must not tell the agent to press PLAY
        SEASON GAME (`advance` must never start a game) or to call a play (`watch-game`)."""
        cases = (("advance", "HUB_GAMEDAY", "_sim_one_week"),
                 ("watch-game", "GAME_PLAY_CALL", "_start_game"))
        for job, screen, hook in cases:
            with self.subTest(job=job):
                run_dir = Path(self._tmp.name) / f"run_{job}"
                run_dir.mkdir()

                def stuck(pilot, *args, _screen=screen, **kwargs):
                    raise navigate.Stuck("couldn't pass the screen",
                                         {"screen": _screen, "last_known": _screen})

                argv = [job, "--save", "CAREER-TUNE-X", "--auto",
                        "--run-dir", str(run_dir), "--dry-run"]
                if job == "watch-game":
                    argv[3:3] = ["--hold-seconds", "1"]
                original = getattr(jobs, hook)
                setattr(jobs, hook, stuck)
                try:
                    rc = self.cli(*argv)
                finally:
                    setattr(jobs, hook, original)
                self.assertEqual(rc, 2)
                nxt = _read(run_dir / HANDBACK_FILE)["next"].lower()
                for advice in ("play season game", "call your first play", "kick off"):
                    self.assertNotIn(advice, nxt)
                self.assertIn("pressed nothing more", nxt)

    def test_resume_refuses_another_jobs_run_dir(self):
        """LOW-7: an `advance` must not step a `sim-season` session (nor another save's)."""
        rc = self.job("sim-season", "--save", "CAREER-TUNE-X", "--to", "week 4")
        self.assertEqual(rc, 2)
        before = StepState.load(self.run_dir).step_count
        self.out.seek(0)
        self.out.truncate(0)
        rc = self.cli("advance", "--resume", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("sim-season session", json.loads(self.out.getvalue())["why"])
        self.assertEqual(StepState.load(self.run_dir).step_count, before)
        self.out.seek(0)
        self.out.truncate(0)
        rc = self.cli("sim-season", "--save", "CAREER-TUNE-Y", "--resume", str(self.run_dir),
                      "--dry-run")
        self.assertEqual(rc, 1)
        self.assertIn("CAREER-TUNE-X", json.loads(self.out.getvalue())["why"])
        # the same command twice is still a lossless continuation, not a mismatch
        rc = self.job("sim-season", "--resume", str(self.run_dir))
        self.assertEqual(rc, 2)

    def test_a_dry_walk_keeps_the_saves_tile_across_calls(self):
        """MED-4: each `step-*` call is a new process, and the rehydrated fake used to lose the
        save's tile (taken only from `--save`) and the highlight position."""
        rc = self.cli("step-start", "--mode", "sim-season", "--save", "CAREER-TUNE-P2A",
                      "--to", "week 2", "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        self.assertEqual(self.handback()["screen"], "FRANCHISE_LIST")
        rc = self.cli("step-do", "--action", "key", "--key", "right",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        rc = self.cli("step-do", "--action", "confirm", "--target", "TUNE-P2A",
                      "--run-dir", str(self.run_dir), "--dry-run")
        self.assertEqual(rc, 2)
        handback = self.handback()
        self.assertEqual(handback["screen"], "PROGRESSION_WARNING")
        self.assertGreaterEqual(StepState.load(self.run_dir).step_count, 3)
        names = [p.name for p in self.steps()]
        self.assertEqual(len(names), len(set(names)))       # no frame was overwritten

    def test_a_usage_error_exits_1_not_the_handback_code(self):
        """F9: exit 2 means "resume the run dir". A mistyped flag is a caller error (1)."""
        rc = self.cli("boot-game")
        self.assertEqual(rc, 1)
        rc = self.cli("boot-game", "--save", "CAREER-TUNE-BOOTA", "--resume", "x", "--dry-run")
        self.assertEqual(rc, 1)

    # ------------------------------------------------------------------ the clock
    def test_read_game_clock_reads_the_stacked_scorebug_through_extract_clock(self):
        """U3: `jobs.read_game_clock` delegates to `screens.extract_clock`, keeping its own
        `(quarter, seconds)` contract — the stacked `HudFranchiseNative` frame used to read None."""
        stacked = _frame([("7:42", 1180, 60), ("1ST", 1180, 130), ("1ST 14:53", 1000, 1380)])
        self.assertEqual(jobs.read_game_clock(stacked), {"quarter": 1, "seconds": 462})
        self.assertEqual(jobs.read_game_clock(_frame([("1st 10:21", 900, 100)])),
                         {"quarter": 1, "seconds": 621})
        self.assertEqual(jobs.read_game_clock(_frame([("OT 4:12", 900, 100)])),
                         {"quarter": "OT", "seconds": 252})
        self.assertIsNone(jobs.read_game_clock(_frame([("1ST 14:53", 1000, 1380)])))
        self.assertIsNone(jobs.read_game_clock(None))

    # ------------------------------------------------------------------ the halftime decision
    def _suggest(self, screen, clock, state=None):
        state = state or StepState({
            "mode": "watch-game", "target": "halftime", "status": "handback", "step_count": 5,
            "last_screen": "SUPERSIM_MENU", "save": "CAREER-TUNE-X", "boundary": "action",
        }, self.run_dir)
        return suggest_next_step(state, {"screen": screen, "clock": clock})

    def test_halftime_suggestion_never_sims_past_the_half(self):
        """M-1281 M7: the sim decision is `sim.sim_step_for`'s. A clock already past Q2 hands over
        instead of pressing another coarse sim (which is how a run simmed past halftime)."""
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "3RD", "quarter_num": 3, "seconds": 600}),
                         {"action": "step-status"})
        self.assertEqual(self._suggest("SUPERSIM_MENU", None), {"action": "step-status"})
        self.assertEqual(self._suggest("SUPERSIM_MENU", {"quarter_num": None, "seconds": None}),
                         {"action": "step-status"})

    def test_halftime_suggestion_follows_the_crossing_rule(self):
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "1ST", "quarter_num": 1, "seconds": 700}),
                         {"action": "sim-chunk", "kind": "supersim-quarter"})   # far out: coarse
        # M-1281 M7: inside the target quarter a coarse step is a whole drive, never NEXT QUARTER
        # — that press is the one that crosses the half and skips the segment being captured.
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 700}),
                         {"action": "sim-chunk", "kind": "supersim-cop"})       # > budget: a drive
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 120}),
                         {"action": "sim-chunk", "kind": "supersim-play"})      # > 90 s: one play
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 60}),
                         {"action": "sim-chunk", "kind": "supersim-play"})      # < 90 s: one play
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 8}),
                         {"action": "write-ready"})                            # < 30 s: hold
        # at the last snap on the field nothing is pressed: the run hands over (JR's Q1)
        self.assertEqual(self._suggest("GAME_PLAY_CALL",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 8}),
                         {"action": "step-status"})

    def test_step_start_stops_when_persisted_franchise_disagrees(self):
        """N1: `step-start --franchise MU2026` must refuse/stop before driving when another
        process persisted `"MUBASE"` into `.loaded_franchise.json`."""
        from tools.madden_pilot.__main__ import ScriptedMadden
        from tools.madden_pilot.screens import load_catalog

        cat = load_catalog()
        fake1 = ScriptedMadden(cat, start="FRANCHISE_LIST", tiles=("MUBASE",))
        p1 = navigate.Pilot(cat, Path(self._tmp.name) / "p1", driver=fake1,
                            sleep=fake1.sleep, clock=fake1.clock,
                            highlight_reader=lambda frame, labels, spec: fake1.highlight)
        jobs._allow_tile(p1, "MUBASE")
        p1.look()
        p1.confirm_on("FRANCHISE_LIST", "MUBASE")

        fake2 = ScriptedMadden(cat, start="HUB_WEEKLY", tiles=("MUBASE",))
        res = step_advance.start_step_session(
            "sim-season", "CAREER-MU2026", self.run_dir,
            managed=True, franchise="MU2026",
            driver=fake2, catalog=cat, watcher=lambda: False,
            highlight_reader=lambda frame, labels, spec: fake2.highlight,
            sleep=fake2.sleep, clock=fake2.clock, dry_run=False,
        )
        self.assertEqual(res["status"], "refused")
        self.assertTrue(res.get("stopped"))
        self.assertEqual(res["kind"], "Stuck")
        self.assertEqual(fake2.keys, [])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertFalse((self.run_dir / HANDBACK_FILE).exists())
        self.assertFalse((self.run_dir / STATE_FILE).exists())

    def test_step_start_records_franchise_verified_in_step_state(self):
        """N7: `start_step_session(..., franchise=...)` persists `franchise_verified` (`False`
        without a confirming record or under `dry_run`, `True` when a live session agrees)."""
        from tools.madden_pilot.__main__ import ScriptedMadden
        from tools.madden_pilot.screens import load_catalog

        cat = load_catalog()
        # 1. No persisted record -> False
        r1 = Path(self._tmp.name) / "r1"
        f1 = ScriptedMadden(cat, start="HUB_WEEKLY", tiles=("TUNE-X",))
        res1 = step_advance.start_step_session(
            "advance", "CAREER-TUNE-X", r1, franchise="TUNE-X",
            driver=f1, catalog=cat, watcher=lambda: False,
            highlight_reader=lambda frame, labels, spec: f1.highlight,
            sleep=f1.sleep, clock=f1.clock, dry_run=False,
        )
        self.assertEqual(res1["status"], "handback")
        self.assertIs(StepState.load(r1).get("franchise_verified"), False)

        # 2. Agreeing record, live -> True; dry_run with agreeing record -> still False
        p_rec = navigate.Pilot(cat, Path(self._tmp.name) / "rec",
                               driver=ScriptedMadden(cat, start="FRANCHISE_LIST", tiles=("TUNE-X",)),
                               sleep=lambda s: None, clock=lambda: 0.0,
                               highlight_reader=lambda frame, labels, spec: "TUNE-X")
        p_rec.look()
        p_rec.confirm_on("FRANCHISE_LIST", "TUNE-X")

        r2 = Path(self._tmp.name) / "r2"
        f2 = ScriptedMadden(cat, start="HUB_WEEKLY", tiles=("TUNE-X",))
        res2 = step_advance.start_step_session(
            "advance", "CAREER-TUNE-X", r2, franchise="TUNE-X",
            driver=f2, catalog=cat, watcher=lambda: False,
            highlight_reader=lambda frame, labels, spec: f2.highlight,
            sleep=f2.sleep, clock=f2.clock, dry_run=False,
        )
        self.assertEqual(res2["status"], "handback")
        self.assertIs(StepState.load(r2).get("franchise_verified"), True)

        r3 = Path(self._tmp.name) / "r3"
        f3 = ScriptedMadden(cat, start="HUB_WEEKLY", tiles=("TUNE-X",))
        res3 = step_advance.start_step_session(
            "advance", "CAREER-TUNE-X", r3, franchise="TUNE-X",
            driver=f3, catalog=cat, watcher=lambda: False,
            highlight_reader=lambda frame, labels, spec: f3.highlight,
            sleep=f3.sleep, clock=f3.clock, dry_run=True,
        )
        self.assertEqual(res3["status"], "handback")
        self.assertIs(StepState.load(r3).get("franchise_verified"), False)


class T22SteppedTileGuardTests(unittest.TestCase):
    """M-5898 MED-1: the stepped engine refuses a crossed or unconfirmed --franchise tile."""

    def setUp(self):
        from tools.madden_pilot.__main__ import ScriptedMadden
        from tools.madden_pilot.screens import load_catalog
        from tests.test_madden_pilot_jobs import _file_header, _saves_folder
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cat = load_catalog()
        self.saves = _saves_folder(self.root, {"CAREER-TUNE-X": b"w1", "CAREER-TUNE-Y": b"w1"})
        self.patches = [
            mock.patch.object(jobs, "_save_header", _file_header),
            mock.patch.object(jobs, "saves_dir", lambda: self.saves),
            mock.patch.object(navigate, "send_notice", lambda *a, **k: None),
        ]
        for p in self.patches:
            p.start()
        self.fake_cls = ScriptedMadden

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self._tmp.cleanup()

    def _kw(self, fake):
        return dict(driver=fake, catalog=self.cat, watcher=lambda: False,
                    sleep=fake.sleep, clock=fake.clock,
                    highlight_reader=lambda frame, labels, spec: fake.highlight)

    def _fake(self, start="HUB_GAMEDAY", week=1, tiles=("TUNE-X", "TUNE-Y")):
        return self.fake_cls(self.cat, start=start, year=2026, week=week, tiles=tiles,
                             out=lambda *a: None)

    def test_step_start_refuses_a_crossed_tune_pair_with_no_state_or_keys(self):
        for persisted in (None, "TUNE-Y"):
            with self.subTest(persisted=persisted):
                run = self.root / f"crossed-{persisted}"
                if persisted:
                    navigate.write_loaded_franchise(navigate.loaded_state_path(run), persisted)
                fake = self._fake()
                res = step_advance.start_step_session(
                    "advance", "CAREER-TUNE-X", run, franchise="TUNE-Y",
                    folder=str(self.saves), **self._kw(fake))
                self.assertEqual(res["status"], "refused", res)
                self.assertIn("crossed save and franchise", res["why"])
                self.assertEqual(fake.keys, [])
                self.assertFalse((run / STATE_FILE).exists())

    def test_hand_written_crossed_state_refuses_every_action_and_keeps_files(self):
        run = self.root / "tampered"
        state = StepState.new(run, "advance", "CAREER-TUNE-X")
        state.set(loaded_franchise="TUNE-Y", franchise_verified=True)
        state.save()
        before = {p.name: p.read_bytes() for p in self.saves.iterdir()}
        auto = self.saves / "CAREER-TUNE-X-AUTOSAVE"
        auto.write_bytes(b"w2")
        fake = self._fake()
        for action, opts in (("sim-chunk", {"kind": "week"}),
                             ("sim-chunk", {"kind": "autosave-copy"}),
                             ("finish", {})):
            with self.subTest(action=action, opts=opts):
                res = step_advance.execute_step(run, action, folder=str(self.saves),
                                                **opts, **self._kw(fake))
                self.assertEqual(res["status"], "refused", res)
                self.assertIn("crossed save and franchise", res["why"])
        self.assertEqual(fake.keys, [])
        self.assertEqual({p.name: p.read_bytes() for p in self.saves.iterdir()
                          if p.name != auto.name}, before)
        self.assertEqual(auto.read_bytes(), b"w2")

    def test_cli_advance_default_and_auto_and_step_start_all_refuse_crossed_pair(self):
        import os
        with mock.patch.dict(os.environ, {"MADDEN_SAVES_DIR": str(self.saves)}):
            for argv in (
                ["advance", "--save", "CAREER-TUNE-X", "--franchise", "TUNE-Y", "--dry-run",
                 "--run-dir", str(self.root / "cli-step")],
                ["advance", "--save", "CAREER-TUNE-X", "--franchise", "TUNE-Y", "--dry-run",
                 "--auto", "--run-dir", str(self.root / "cli-auto")],
                ["step-start", "--mode", "advance", "--save", "CAREER-TUNE-X",
                 "--franchise", "TUNE-Y", "--dry-run", "--run-dir", str(self.root / "cli-start")],
            ):
                with self.subTest(argv=argv):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        rc = cli.main(argv)
                    self.assertEqual(rc, 1, out.getvalue())
                    self.assertIn("refused", out.getvalue().lower())

    def test_unverified_in_place_advance_refuses_to_sim_before_any_key(self):
        run = self.root / "unverified"
        fake = self._fake()
        res = step_advance.start_step_session(
            "advance", "CAREER-TUNE-X", run, franchise="TUNE-X",
            folder=str(self.saves), **self._kw(fake))
        self.assertEqual(res["status"], "handback", res)
        self.assertIs(StepState.load(run).get("franchise_verified"), False)
        keys_before = list(fake.keys)
        with mock.patch.object(jobs, "_sim_one_week",
                               side_effect=AssertionError("simmed an unconfirmed tile")):
            out = step_advance.execute_step(run, "sim-chunk", kind="week",
                                            folder=str(self.saves), **self._kw(fake))
        self.assertEqual(out["status"], "refused", out)
        self.assertIn("no confirmed tile for TUNE-X", out["why"])
        self.assertEqual(fake.keys, keys_before)

    def test_confirmed_matching_tile_sims_once_and_tile_spellings_match(self):
        for franchise in ("TUNE-X", "CAREER-TUNE-X", "career-tune-x"):
            with self.subTest(franchise=franchise):
                run = self.root / f"ok-{franchise.replace('-', '_')}"
                navigate.write_loaded_franchise(navigate.loaded_state_path(run), "TUNE-X")
                fake = self._fake()
                res = step_advance.start_step_session(
                    "advance", "CAREER-TUNE-X", run, franchise=franchise,
                    folder=str(self.saves), **self._kw(fake))
                self.assertEqual(res["status"], "handback", res)
                self.assertIs(StepState.load(run).get("franchise_verified"), True)
                calls = []
                with mock.patch.object(jobs, "_sim_one_week",
                                       side_effect=lambda *a, **k: calls.append(1) or 1.0):
                    out = step_advance.execute_step(run, "sim-chunk", kind="week",
                                                    folder=str(self.saves), **self._kw(fake))
                self.assertEqual(out["status"], "handback", out)
                self.assertEqual(calls, [1])

    def test_session_without_franchise_flag_still_sims(self):
        run = self.root / "self-load"
        fake = self._fake(start="HUB_WEEKLY")
        res = step_advance.start_step_session(
            "advance", "CAREER-TUNE-X", run, folder=str(self.saves), **self._kw(fake))
        self.assertEqual(res["status"], "handback", res)
        calls = []
        with mock.patch.object(jobs, "_sim_one_week",
                               side_effect=lambda *a, **k: calls.append(1) or 1.0):
            out = step_advance.execute_step(run, "sim-chunk", kind="week",
                                            folder=str(self.saves), **self._kw(fake))
        self.assertEqual(out["status"], "handback", out)
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
