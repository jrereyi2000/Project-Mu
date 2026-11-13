"""Synthetic tests for the stepped advance engine (PILOT_STEP_ADVANCE_PLAN §4 Unit 1).

Everything here is offline: synthetic OCR `Frame` payloads, a scripted fake PC behind the same
driver interface `Pilot`/`jobs` use, and a fake clock. Nothing launches Madden, presses a real
key, reads a save folder, connects to a database or calls a model.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.madden_pilot import navigate, step_advance
from tools.madden_pilot.screens import UNKNOWN, Frame, load_catalog
from tools.madden_pilot.step_advance import (
    HANDBACK_FILE, READY_FILE, RESULT_FILE, STATE_FILE, STOP_FILE, StepGuard, StepRunner,
    StepState, execute_step, session_status, start_step_session, suggest_next_step,
)

CATALOG = load_catalog()

TABS = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS"]
LINES = {
    "HUB_GAMEDAY": TABS + ["MATCHUP", "ADVANCE WEEK", "PLAY SEASON GAME"],
    "ADVANCE_MENU": TABS + ["READY TO ADVANCE", "FORCE ADVANCE", "STATUS REPORT", "NEXT WEEK",
                            "JUMP AHEAD", "SIM TO MIDSEASON", "ADVANCE WEEK", "PLAY SEASON GAME"],
    "HUB_WEEKLY": TABS + ["2026. WEEK 1", "VS BEARS (0-0-0)", "BEARS WEEK", "CREATE SAVEPOINT",
                          "BACK"],
    "FRANCHISE_LIST": ["CURRENT FRANCHISES", "ALLUSER-AUTOSAVE", "TUNE-TEST", "ALLUSER",
                       "CREATE NEW LEAGUE", "0 LEAGUES", "ACCEPT", "DELETE", "BACK"],
    "GAME_PLAY_CALL": ["COACH SUGGESTIONS", "PLAYSHEETS", "FORMATION", "CONCEPT", "SELECT",
                       "BACK", "1ST 7:42"],
    "GAME_PREGAME_READY": ["READY", "VIEW SUPERSTAR X-FACTORS", "ADVANCED SETTINGS",
                           "EDIT UNIFORMS", "BACK"],
    "PAUSE_MENU": ["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT", "CHALLENGEPLAY",
                   "SUPER SIM", "CELEBRATIONS", "STATS", "COACHING", "OPTIONS", "QUIT GAME",
                   "2nd", "2:54", "SELECT", "BACK"],
    "SUPERSIM_MENU": ["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD", "SPEED: FAST",
                      "BACK"],
    "QUIT_CONFIRM": TABS + ["WARNING", "Are you sure you want to quit?", "YES", "NO", "SELECT"],
    "QUIT_GAME_CONFIRM": ["EXIT GAME", "Are you sure you want to exit the game?",
                          "YES - EXIT TO DESKTOP", "YES - EXIT TO MENU"],
    "ROSTER_DECISION_PROMPT": ["PLACE ON INJURED RESERVE", "KEEP ON ACTIVE ROSTER",
                               "ROSTER DECISION LOOMS", "SELECT", "BACK"],
    "EXIT_MADDEN": ["EXIT MADDEN", "YES EXIT TO DESKTOP",
                    "ARE YOU SURE YOU WANT TO EXIT MADDEN"],
    "BLANK": [],                                  # a transient empty frame: classifies UNKNOWN
}
OPTIONS = {
    "HUB_GAMEDAY": (["ADVANCE WEEK", "PLAY SEASON GAME"], 0),
    "ADVANCE_MENU": (["READY TO ADVANCE", "FORCE ADVANCE", "SIM TO MIDSEASON"], 0),
    "FRANCHISE_LIST": (["ALLUSER-AUTOSAVE", "TUNE-TEST", "ALLUSER"], 1),
    "PAUSE_MENU": (["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT", "CHALLENGE PLAY",
                    "SUPER", "CELEBRATIONS", "STATS", "COACHING", "OPTIONS", "QUIT GAME"], 0),
    "SUPERSIM_MENU": (["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD"], 0),
    "QUIT_CONFIRM": (["YES", "NO"], 1),
    "QUIT_GAME_CONFIRM": (["YES - EXIT TO DESKTOP", "YES - EXIT TO MENU", "NO"], 2),
    "GAME_PREGAME_READY": (["READY", "VIEW SUPERSTAR X-FACTORS", "ADVANCED SETTINGS",
                            "EDIT UNIFORMS"], 0),
}
MOVES = {
    ("HUB_GAMEDAY", "space"): lambda h: ("GAME_PREGAME_READY" if h == "PLAY SEASON GAME"
                                         else "ADVANCE_MENU" if h == "ADVANCE WEEK"
                                         else "HUB_GAMEDAY"),
    ("ADVANCE_MENU", "space"): lambda h: "HUB_WEEKLY",
    ("HUB_WEEKLY", "backspace"): "QUIT_CONFIRM",
    ("QUIT_CONFIRM", "space"): lambda h: "FRANCHISE_LIST" if h == "YES" else "HUB_WEEKLY",
    ("GAME_PLAY_CALL", "esc"): "PAUSE_MENU",
    ("PAUSE_MENU", "space"): lambda h: "SUPERSIM_MENU" if h in ("SUPER", "SUPER SIM") else "PAUSE_MENU",
}


def frame_of(lines):
    """A synthetic OCR frame: one box per word, rows 40 px apart (as Windows OCR returns them)."""
    words = []
    for row, line in enumerate(lines):
        for column, word in enumerate(line.split()):
            words.append({"text": word, "box": [100 + 120 * column, 40 * row, 100, 30],
                          "line": row})
    return Frame(None, words, list(lines), [2560, 1440])


class Clock:
    """A monotonic clock the pilot's sleeps advance, so no test waits on real time."""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(float(seconds), 0.01)


class FakePC:
    """A scripted Madden behind the driver interface: one screen, its OCR lines and its keys.

    `queue` scripts the screens the next looks show (a blank/UNKNOWN frame is `"BLANK"`), which
    is how a transient transition frame is reproduced without a screenshot.
    """

    def __init__(self, screen="HUB_GAMEDAY", moves=None):
        self.screen = screen
        self.idx = 0
        self.go(screen)
        self.moves = dict(MOVES if moves is None else moves)
        self.queue = []
        self.keys = []
        self.calls = []
        self.looks = 0

    def go(self, screen):
        self.screen = screen
        self.idx = OPTIONS.get(screen, ([], 0))[1]

    @property
    def options(self):
        return OPTIONS.get(self.screen, ([], 0))[0]

    @property
    def highlight(self):
        return self.options[self.idx] if self.options else None

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "look":
            self.looks += 1
            if self.queue:
                self.go(self.queue.pop(0))
            out = cmd[cmd.index("--out") + 1]
            with open(out, "wb") as handle:
                handle.write(b"png")
            return {"ok": True, "png": out, "size": [2560, 1440],
                    "words": list(frame_of(LINES[self.screen]).words)}
        if cmd[0] == "key":
            name = cmd[cmd.index("--name") + 1]
            times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
            for _ in range(times):
                self.keys.append(name)
                self.on_key(name)
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}

    def on_key(self, key):
        nav = {"down": 1, "right": 1, "up": -1, "left": -1}
        if key in nav and self.options:
            self.idx = max(0, min(len(self.options) - 1, self.idx + nav[key]))
            return
        nxt = self.moves.get((self.screen, key))
        if callable(nxt):
            nxt = nxt(self.highlight)
        if nxt:
            self.go(nxt)


class Harness(unittest.TestCase):
    """Base: one temp run dir + saves folder per test, a scripted PC and a fake clock."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.run_dir = self.root / "run"
        self.saves = self.root / "saves"
        self.saves.mkdir()
        self.clock = Clock()
        self.old_notice = navigate.send_notice
        navigate.send_notice = lambda message, title="Madden pilot": None   # no ntfy in a test

    def tearDown(self):
        navigate.send_notice = self.old_notice
        self._tmp.cleanup()

    # ----------------------------------------------------------------- helpers
    def harness_kwargs(self, pc):
        return {"driver": pc, "watcher": lambda: False,
                "highlight_reader": lambda frame, labels, spec: pc.highlight,
                "sleep": self.clock.sleep, "clock": self.clock, "folder": str(self.saves)}

    def start(self, mode="advance", save="CAREER-TUNE-TEST", pc=None, **over):
        pc = pc or FakePC()
        kwargs = {**self.harness_kwargs(pc), **over}
        result = start_step_session(mode, save, self.run_dir, **kwargs)
        return pc, result

    def step(self, action, pc, **kwargs):
        return execute_step(self.run_dir, action, **{**self.harness_kwargs(pc), **kwargs})

    def state(self):
        state = StepState.load(self.run_dir)
        self.assertIsNotNone(state)
        return state

    def handback(self):
        path = self.run_dir / HANDBACK_FILE
        self.assertTrue(path.is_file(), f"{path} was not written")
        return json.loads(path.read_text())

    def step_files(self):
        return sorted((self.run_dir / "steps").glob("*.json"))

    def step_numbers(self):
        return [int(path.name.split("_")[0]) for path in self.step_files()]


class StepStartTests(Harness):
    def test_step_start_writes_state_handback_and_the_first_step(self):
        pc, result = self.start("watch-game", "CAREER-TUNE-V043")
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["kind"], "StepHandback")
        self.assertEqual(result["screen"], "HUB_GAMEDAY")
        self.assertIn("HUB_GAMEDAY", result["reason"])
        self.assertTrue((self.run_dir / STATE_FILE).is_file())
        self.assertEqual(self.step_numbers(), [1])
        self.assertEqual(self.step_files()[0].name, "0001_HUB_GAMEDAY.json")
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertFalse((self.run_dir / RESULT_FILE).exists())
        # the state file is replaced atomically: no temp file is left behind
        self.assertFalse((self.run_dir / (STATE_FILE + ".tmp")).exists())
        state = self.state()
        self.assertEqual(state.get("mode"), "watch-game")
        self.assertEqual(state.get("save"), "CAREER-TUNE-V043")
        self.assertEqual(state.get("target"), "kickoff")
        self.assertEqual(state.get("phase"), "OPEN_GAME")
        self.assertEqual(state.step_count, 1)
        self.assertTrue(state.get("allow_play_season_game"))
        self.assertEqual(state.get("last_screen"), "HUB_GAMEDAY")
        self.assertEqual(state.get("last_known"), "HUB_GAMEDAY")
        self.assertEqual(state.get("last_clock"), None)
        self.assertEqual(pc.looks, 1)

    def test_handback_is_a_superset_of_boot_games_schema(self):
        self.start("watch-game", "CAREER-TUNE-V043")
        handback = self.handback()
        boot_keys = {"status", "kind", "reason", "screen", "last_known", "screenshot", "step",
                     "next", "time"}
        step_keys = {"session_dir", "mode", "phase", "target", "last_action", "clock",
                     "time_words", "week", "ocr", "stopped"}
        self.assertLessEqual(boot_keys | step_keys, set(handback))
        self.assertEqual(handback["status"], "handback")
        self.assertEqual(handback["screen"], "HUB_GAMEDAY")
        self.assertEqual(handback["step"], 1)
        self.assertEqual(handback["mode"], "watch-game")
        self.assertEqual(handback["target"], "kickoff")
        self.assertFalse(handback["stopped"])
        self.assertIsInstance(handback["next"], list)
        self.assertTrue(all("step-do" in command or "step-status" in command
                            for command in handback["next"]))
        self.assertTrue(Path(handback["screenshot"]).is_file())
        self.assertEqual(handback["ocr"]["lines"], LINES["HUB_GAMEDAY"])

    def test_the_pinned_baseline_is_refused_and_leaves_no_session(self):
        _, result = self.start("advance", "CAREER-MUBASE")
        self.assertEqual(result["status"], "refused")
        self.assertIn("CAREER-MUBASE", result["why"])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertFalse((self.run_dir / STATE_FILE).exists())
        self.assertFalse((self.run_dir / HANDBACK_FILE).exists())

    def test_watch_game_and_advance_accept_only_tune_saves(self):
        for mode in ("watch-game", "advance"):
            with self.subTest(mode=mode):
                run = self.root / f"run-{mode}"
                result = start_step_session(mode, "CAREER-MU2026", run,
                                            **self.harness_kwargs(FakePC()))
                self.assertEqual(result["status"], "refused")
                self.assertIn("CAREER-TUNE-*", result["why"])
                self.assertFalse((run / STATE_FILE).exists())

    def test_a_managed_save_needs_managed_on_sim_season(self):
        pc = FakePC("FRANCHISE_LIST")
        refused = start_step_session("sim-season", "CAREER-MU2026", self.run_dir,
                                     **self.harness_kwargs(pc))
        self.assertEqual(refused["status"], "refused")
        self.assertFalse((self.run_dir / STATE_FILE).exists())
        run = self.root / "managed"
        result = start_step_session("sim-season", "CAREER-MU2026", run, managed=True,
                                   **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "handback")
        self.assertTrue((run / STATE_FILE).is_file())
        state = StepState.load(run)
        self.assertTrue(state.get("managed"))
        self.assertFalse(state.get("allow_play_season_game"))
        self.assertEqual(state.get("target"), "regular-season-end")

    def test_a_running_watcher_blocks_the_start(self):
        for mode in ("watch-game", "sim-season", "advance"):
            with self.subTest(mode=mode):
                run = self.root / f"run-{mode}"
                result = start_step_session(mode, "CAREER-TUNE-TEST", run,
                                            driver=FakePC(), watcher=lambda: True,
                                            highlight_reader=lambda frame, labels, spec: None,
                                            sleep=self.clock.sleep, clock=self.clock)
                self.assertEqual(result["status"], "refused")
                self.assertIn("pipeline.watch_save", result["why"])
                self.assertTrue((run / STOP_FILE).is_file())
                self.assertFalse((run / STATE_FILE).exists())

    def test_a_watcher_check_that_cannot_run_fails_closed(self):
        def broken():
            raise OSError("ps is gone")
        result = start_step_session("advance", "CAREER-TUNE-TEST", self.run_dir,
                                    driver=FakePC(), watcher=broken,
                                    highlight_reader=lambda frame, labels, spec: None,
                                    sleep=self.clock.sleep, clock=self.clock)
        self.assertEqual(result["status"], "refused")
        self.assertIn("can't check", result["why"])


class CrossCallTests(Harness):
    def test_steps_number_on_across_separate_calls(self):
        pc, started = self.start("watch-game", "CAREER-TUNE-TEST")
        self.assertEqual(started["step"], 1)
        calls = []
        result = self.step("look", pc)
        calls.append((result["step"], self.state().step_count))
        result = self.step("key", pc, key="down")
        calls.append((result["step"], self.state().step_count))
        pc.queue.append("ADVANCE_MENU")
        result = self.step("wait", pc, seconds=2, until_change=True)
        calls.append((result["step"], self.state().step_count))
        self.assertEqual(result["screen"], "ADVANCE_MENU")
        pc.idx = 0                                   # READY TO ADVANCE is the highlighted row
        result = self.step("confirm", pc, target="READY TO ADVANCE")
        calls.append((result["step"], self.state().step_count))
        self.assertEqual(result["screen"], "HUB_WEEKLY")
        self.assertIn("space", pc.keys)
        result = self.step("finish", pc)
        calls.append((result["step"], self.state().step_count))
        self.assertEqual(result["status"], "ok")
        self.assertIn(("space" in pc.keys), (True,))
        numbers = self.step_numbers()
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))   # continuous, no overwrite
        self.assertEqual(len(numbers), len(set(numbers)))
        self.assertLessEqual({1, 2, 3, 4, 5}, set(numbers))
        self.assertEqual(self.state().step_count, max(numbers))
        # every call continued where the last one stopped, and none rewound the counter
        for index in range(1, len(calls)):
            self.assertGreaterEqual(calls[index][0], calls[index - 1][1] + 1)

    def test_loaded_franchise_and_last_known_hydrate_the_pilot(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-TEST", franchise="TUNE-TEST")
        self.assertEqual(self.state().get("loaded_franchise"), "TUNE-TEST")
        self.step("look", pc)
        profile = json.loads(self.step_files()[-1].read_text())
        self.assertEqual(profile["loaded_franchise"], "TUNE-TEST")
        for path in self.step_files():
            self.assertEqual(json.loads(path.read_text())["loaded_franchise"], "TUNE-TEST")

    def test_pilot_initial_keywords_keep_the_single_process_default(self):
        pc = FakePC("HUB_GAMEDAY")
        plain = navigate.Pilot(CATALOG, self.root / "plain", driver=pc,
                               highlight_reader=lambda frame, labels, spec: pc.highlight)
        self.assertEqual(plain.step, 0)
        self.assertIsNone(plain.last_known)
        self.assertIsNone(plain.loaded_franchise)
        hydrated = navigate.Pilot(CATALOG, self.root / "hydrated", driver=pc,
                                  highlight_reader=lambda frame, labels, spec: pc.highlight,
                                  initial_step=7, initial_last_known="HUB_WEEKLY",
                                  initial_loaded_franchise="TUNE-TEST")
        self.assertEqual(hydrated.step, 7)
        self.assertEqual(hydrated.last_known, "HUB_WEEKLY")
        self.assertEqual(hydrated.loaded_franchise, "TUNE-TEST")
        hydrated.look()
        names = sorted(path.name for path in (self.root / "hydrated" / "steps").glob("*.json"))
        self.assertEqual(names, ["0008_HUB_GAMEDAY.json"])


class TransientFrameTests(Harness):
    def test_a_blank_frame_hands_back_and_the_next_wait_recovers(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-TEST", pc=FakePC("GAME_PLAY_CALL"),
                           target="halftime")
        stale = self.run_dir / STOP_FILE
        stale.write_text(json.dumps({"kind": "Stuck", "reason": "an older event"}))
        pc.queue.append("BLANK")                     # a transition frame with no OCR at all
        result = self.step("look", pc)
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["kind"], "StepHandback")
        self.assertEqual(result["screen"], UNKNOWN)
        self.assertFalse(result["stopped"])
        self.assertFalse(stale.exists(), "a non-safety stop must remove a stale stop.json")
        self.assertFalse((self.run_dir / RESULT_FILE).exists())
        # the next call recovers from the same session, no restart and no new stop
        pc.go("GAME_PLAY_CALL")                      # the transition frame has passed
        result = self.step("wait", pc, seconds=5, until_change=True)
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["screen"], "GAME_PLAY_CALL")
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertEqual(self.state().get("last_known"), "GAME_PLAY_CALL")
        self.assertEqual(result["clock"]["quarter_num"], 1)
        self.assertEqual(result["clock"]["seconds"], 462)


class StoppedLockTests(Harness):
    def test_a_never_select_confirm_stops_the_session(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("ROSTER_DECISION_PROMPT"))
        result = self.step("confirm", pc, target="KEEP ON ACTIVE ROSTER")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Forbidden")
        self.assertEqual(pc.keys, [], "no key may be pressed on a never_select screen")
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertTrue(self.state().get("stopped"))
        self.assertEqual(self.state().get("status"), "stopped")

    def test_a_stopped_session_refuses_input_and_keeps_look_and_status(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("ROSTER_DECISION_PROMPT"))
        self.step("confirm", pc, target="KEEP ON ACTIVE ROSTER")
        pressed, calls = list(pc.keys), len(pc.calls)
        for action, kwargs in (("key", {"key": "up"}),
                               ("confirm", {"target": "KEEP ON ACTIVE ROSTER"}),
                               ("goto", {"target": "HUB_GAMEDAY"}),
                               ("sim-chunk", {"kind": "week"})):
            with self.subTest(action=action):
                result = self.step(action, pc, **kwargs)
                self.assertEqual(result["status"], "refused")
                self.assertIn("stopped", result["why"])
                self.assertEqual(pc.keys, pressed, "a stopped session presses nothing")
                self.assertEqual(len(pc.calls), calls)
        result = self.step("look", pc)
        self.assertEqual(result["status"], "handback")
        self.assertTrue(result["stopped"])
        status = session_status(self.run_dir)
        self.assertEqual(status["status"], "stopped")
        self.assertIn("never_select", status["stopped"])
        self.assertEqual(len(pc.calls), calls + 1, "step-status must not touch the PC")
        status = session_status(self.run_dir)        # reading it again changes nothing
        self.assertEqual(len(pc.calls), calls + 1)
        self.assertEqual(status["step"], self.state().step_count)

    def test_a_never_select_hub_refuses_a_confirm_across_calls(self):
        pc, _ = self.start("sim-season", "CAREER-TUNE-TEST", pc=FakePC("HUB_WEEKLY"))
        result = self.step("confirm", pc, target="ADVANCE WEEK")
        self.assertEqual(result["status"], "refused")
        self.assertIn("never_select", result["why"])
        self.assertEqual(pc.keys, [])

    def test_a_catalog_forbidden_key_stops_the_session(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("EXIT_MADDEN"))
        result = self.step("key", pc, key="up")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Forbidden")
        self.assertIn("forbidden", result["why"])
        self.assertEqual(pc.keys, [])

    def test_space_is_never_sent_through_the_key_action(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-TEST")
        result = self.step("key", pc, key="space")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(pc.keys, [])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())


class ConfirmGateTests(Harness):
    def test_exit_to_desktop_is_never_confirmed(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-TEST", pc=FakePC("QUIT_GAME_CONFIRM"))
        result = self.step("confirm", pc, target="YES - EXIT TO DESKTOP")
        self.assertEqual(result["status"], "refused")
        self.assertIn("DESKTOP", result["why"])
        self.assertEqual(pc.keys, [])

    def test_play_season_game_needs_watch_game_mode(self):
        advance_pc = FakePC("HUB_GAMEDAY")
        run = self.root / "advance"
        start_step_session("advance", "CAREER-TUNE-TEST", run,
                           **self.harness_kwargs(advance_pc))
        result = execute_step(run, "confirm", target="PLAY SEASON GAME",
                              **self.harness_kwargs(advance_pc))
        self.assertEqual(result["status"], "refused")
        self.assertIn("watch-game", result["why"])
        self.assertEqual(advance_pc.keys, [])
        self.assertFalse((run / RESULT_FILE).exists())

        watch_pc = FakePC("HUB_GAMEDAY")
        self.start("watch-game", "CAREER-TUNE-TEST", pc=watch_pc)
        watch_pc.idx = 1                             # PLAY SEASON GAME is the highlighted row
        result = self.step("confirm", watch_pc, target="PLAY SEASON GAME")
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["screen"], "GAME_PREGAME_READY")
        self.assertIn("space", watch_pc.keys)

    def test_an_unlisted_confirm_is_refused(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-TEST", pc=FakePC("ADVANCE_MENU"))
        result = self.step("confirm", pc, target="SIM TO MIDSEASON")
        self.assertEqual(result["status"], "refused")
        self.assertIn("allowed confirm", result["why"])
        self.assertEqual(pc.keys, [])

    def test_the_franchise_list_loads_only_this_sessions_save(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("FRANCHISE_LIST"))
        result = self.step("confirm", pc, target="ALLUSER-AUTOSAVE")
        self.assertEqual(result["status"], "refused")
        self.assertIn("would load another save", result["why"])
        self.assertEqual(pc.keys, [])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        # a fresh session confirming its own tile is allowed through
        other = self.root / "own-tile"
        pc = FakePC("FRANCHISE_LIST")
        start_step_session("advance", "CAREER-TUNE-TEST", other, **self.harness_kwargs(pc))
        result = execute_step(other, "confirm", target="TUNE-TEST", **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "handback")
        self.assertIn("space", pc.keys)


class ArgumentTests(Harness):
    def test_bad_arguments_are_refused_without_stopping_the_session(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST")
        for action, kwargs in (("wait", {"seconds": 0}),
                               ("wait", {"seconds": 31}),
                               ("key", {"key": "f13"}),
                               ("goto", {"target": "HUB_GAMEDAY", "max_steps": 9}),
                               ("sim-chunk", {"kind": "season"}),
                               ("confirm", {}),
                               ("dance", {})):
            with self.subTest(action=action, kwargs=kwargs):
                result = self.step(action, pc, **kwargs)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["kind"], "Argument")
                self.assertFalse((self.run_dir / STOP_FILE).exists())
                self.assertFalse(self.state().get("stopped"))
        result = self.step("look", pc)
        self.assertEqual(result["status"], "handback")

    def test_an_uncatalogued_goto_target_is_an_argument_error(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST")
        result = self.step("goto", pc, target="NOT_A_SCREEN")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Argument")
        self.assertFalse((self.run_dir / STOP_FILE).exists())

    def test_step_do_needs_a_started_session(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST")
        result = execute_step(self.root / "nowhere", "look", **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "NoSession")


class SimChunkTests(Harness):
    def test_autosave_copy_copies_only_a_newer_autosave(self):
        save = "CAREER-TUNE-COPY"
        (self.saves / save).write_bytes(b"old save")
        (self.saves / f"{save}-AUTOSAVE").write_bytes(b"new autosave")
        os.utime(self.saves / save, (1000, 1000))
        os.utime(self.saves / f"{save}-AUTOSAVE", (2000, 2000))
        pc, _ = self.start("advance", save)
        result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertEqual(result["status"], "handback")
        self.assertTrue(result["chunk"]["copy"]["save"])
        self.assertEqual((self.saves / save).read_bytes(), b"new autosave")
        # a copy is never taken twice from an older autosave
        result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertFalse(result["chunk"]["copy"]["save"])

    def test_write_ready_writes_the_mod_check_marker(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-V043", pc=FakePC("GAME_PLAY_CALL"),
                           target="kickoff", ready_token="tok-123", hold_seconds=60)
        result = self.step("write-ready", pc)
        self.assertEqual(result["status"], "handback")
        marker = json.loads((self.run_dir / READY_FILE).read_text())
        self.assertEqual(marker["ready_token"], "tok-123")
        self.assertEqual(marker["screen"], "GAME_PLAY_CALL")
        self.assertEqual(marker["anchor"], "kickoff")
        self.assertEqual(marker["hold_seconds"], 60)
        self.assertEqual(marker["pid"], os.getpid())
        self.assertEqual(marker["clock"]["seconds"], 462)


class FinishTests(Harness):
    def test_finish_writes_result_removes_the_handback_and_stops_input(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("FRANCHISE_LIST"))
        result = self.step("finish", pc)
        self.assertEqual(result["status"], "ok")
        result_file = json.loads((self.run_dir / RESULT_FILE).read_text())
        self.assertEqual(result_file["status"], "ok")
        self.assertEqual(result_file["mode"], "advance")
        self.assertEqual(result_file["save"], "CAREER-TUNE-TEST")
        self.assertFalse(result_file["quit"])
        self.assertFalse((self.run_dir / HANDBACK_FILE).exists())
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        state = self.state()
        self.assertEqual(state.get("status"), "done")
        self.assertEqual(state.get("phase"), "DONE")
        pressed = list(pc.keys)
        result = self.step("key", pc, key="up")
        self.assertEqual(result["status"], "refused")
        self.assertIn("finished", result["why"])
        self.assertEqual(pc.keys, pressed)

    def test_finish_quits_a_loaded_franchise_and_copies_the_autosave(self):
        save = "CAREER-TUNE-TEST"
        (self.saves / save).write_bytes(b"old save")
        (self.saves / f"{save}-AUTOSAVE").write_bytes(b"new autosave")
        os.utime(self.saves / save, (1000, 1000))
        os.utime(self.saves / f"{save}-AUTOSAVE", (2000, 2000))
        pc, _ = self.start("advance", save, pc=FakePC("HUB_WEEKLY"), franchise="TUNE-TEST")
        result = self.step("finish", pc)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["screen"], "FRANCHISE_LIST")
        self.assertTrue(result["leave"]["quit"])
        self.assertEqual(result["leave"]["copy"]["save"], True)
        self.assertEqual((self.saves / save).read_bytes(), b"new autosave")


class StatusTests(Harness):
    def test_status_reads_the_session_without_touching_the_pc(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-V043")
        calls = len(pc.calls)
        status = session_status(self.run_dir)
        self.assertEqual(status["status"], "handback")
        self.assertEqual(status["mode"], "watch-game")
        self.assertEqual(status["save"], "CAREER-TUNE-V043")
        self.assertEqual(status["step"], 1)
        self.assertEqual(status["screen"], "HUB_GAMEDAY")
        self.assertEqual(status["last_known"], "HUB_GAMEDAY")
        self.assertIsNone(status["stopped"])
        self.assertEqual(status["handback"]["screen"], "HUB_GAMEDAY")
        self.assertIsNone(status["result"])
        self.assertIsNone(status["stop"])
        self.assertEqual(len(pc.calls), calls)

    def test_status_of_a_missing_session_says_so(self):
        status = session_status(self.root / "missing")
        self.assertEqual(status["status"], "missing")
        self.assertIn(STATE_FILE, status["why"])


class NextStepTests(Harness):
    def test_suggest_next_step_is_a_pure_function_of_the_state(self):
        self.start("watch-game", "CAREER-TUNE-TEST", pc=FakePC("GAME_PLAY_CALL"),
                   target="halftime")
        state = self.state()
        suggestion = suggest_next_step(state, {"screen": "GAME_PLAY_CALL"})
        self.assertEqual(suggestion, {"action": "sim-chunk", "kind": "supersim-quarter"})
        suggestion = suggest_next_step(state, {"screen": UNKNOWN})
        self.assertEqual(suggestion["action"], "wait")
        suggestion = suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                               "clock": {"quarter_num": 1, "seconds": 0}})
        self.assertEqual(suggestion, {"action": "sim-chunk", "kind": "supersim-quarter"})
        suggestion = suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                               "clock": {"quarter_num": 2, "seconds": 12}})
        self.assertEqual(suggestion, {"action": "write-ready"})

    def test_the_runner_advances_a_bounded_number_of_steps(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST")
        runner = StepRunner(self.run_dir, **self.harness_kwargs(pc))
        result = runner.advance_to(max_steps=2, action_override="look")
        self.assertEqual(result["steps_performed"], 2)
        self.assertEqual(result["status"], "handback")
        self.assertEqual(self.state().step_count, 3)

    def test_the_runner_without_a_session_says_so(self):
        runner = StepRunner(self.root / "missing", watcher=lambda: False)
        self.assertEqual(runner.step_once("look")["kind"], "NoSession")


if __name__ == "__main__":
    unittest.main()
