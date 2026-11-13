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
        rc = self.job("sim-season", "--resume", str(self.run_dir))
        self.assertEqual(rc, 2)
        self.assertEqual(len(self.steps()), len(before) + 1)
        self.assertEqual(StepState.load(self.run_dir).step_count, 2)

    def test_done_session_is_not_reopened(self):
        step_advance.start_step_session("advance", "CAREER-TUNE-X", self.run_dir,
                                        watcher=lambda: False)
        state = StepState.load(self.run_dir)
        state.set(status="done")
        state.save()
        rc = self.job("advance", "--resume", str(self.run_dir))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.out.getvalue())["status"], "done")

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
        self.assertEqual(self._suggest("SUPERSIM_MENU",
                                       {"quarter": "2ND", "quarter_num": 2, "seconds": 120}),
                         {"action": "sim-chunk", "kind": "supersim-quarter"})   # > 90 s: coarse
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


if __name__ == "__main__":
    unittest.main()
