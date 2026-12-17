"""Synthetic tests for the stepped advance engine (PILOT_STEP_ADVANCE_PLAN §4 Unit 1).

Everything here is offline: synthetic OCR `Frame` payloads, a scripted fake PC behind the same
driver interface `Pilot`/`jobs` use, and a fake clock. Nothing launches Madden, presses a real
key, reads a save folder, connects to a database or calls a model.
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools.madden_pilot import jobs, navigate, step_advance
from tools.madden_pilot.screens import UNKNOWN, Frame, load_catalog
from tools.madden_pilot.step_advance import (
    HANDBACK_FILE, READY_FILE, RESULT_FILE, STATE_FILE, STOP_FILE, StepGuard, StepRunner,
    StepState, execute_step, session_status, start_step_session, suggest_next_step,
)

CATALOG = load_catalog()

TABS = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS"]
LINES = {
    "HUB_GAMEDAY": TABS + ["MATCHUP", "ADVANCE WEEK", "PLAY SEASON GAME"],    "ADVANCE_MENU": TABS + ["READY TO ADVANCE", "FORCE ADVANCE", "STATUS REPORT", "NEXT WEEK",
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
    # S-1's jump modal: CHANGE OF POSSESSION is the top row and what an arrival selects.
    "SUPERSIM_JUMP_FORWARD": ["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME", "BACK"],
    # A sim that never clears: the animating super-sim view, where a chunk's wait times out.
    "SIM_LIVE": ["JUMP TO NEXT PLAY", "SPEED: FAST", "BACK OPTIONS"],
    "PROGRESSION_WARNING": ["PROGRESSION WARNING", "PROCEED WITHOUT PROGRESSION", "CANCEL"],
    "QUIT_CONFIRM": TABS + ["WARNING", "Are you sure you want to quit?", "YES", "NO", "SELECT"],
    "QUIT_GAME_CONFIRM": ["EXIT GAME", "Are you sure you want to exit the game?",
                          "YES - EXIT TO DESKTOP", "YES - EXIT TO MENU"],
    "ROSTER_DECISION_PROMPT": ["PLACE ON INJURED RESERVE", "KEEP ON ACTIVE ROSTER",
                               "ROSTER DECISION LOOMS", "SELECT", "BACK"],
    "EXIT_MADDEN": ["EXIT MADDEN", "YES EXIT TO DESKTOP",
                    "ARE YOU SURE YOU WANT TO EXIT MADDEN"],
    "GAME_PREGAME_PIVOT": ["OVR", "BACK", "AWAY", "HOME", "CHIEFS", "BEARS"],
    "GAME_KICKOFF": ["KICKOFF", "DEEP KICK", "PLACEMENT", "POWER SQUIB", "1ST 11:00"],
    # the MMC warning a cold boot lands on: its only control is the focused OK (catalog: dismiss)
    "ACCOUNT_ERROR": ["ACCOUNT ERROR", "Mods require being offline", "OK"],
    "TITLE_SCREEN": ["MADDEN NFL 27", "PRESS ANY BUTTON"],
    # the franchise landing page's own CONTINUE card (measured 2026-11-17, M-1905 FINDING 2)
    "FRANCHISE_LANDING": ["FRANCHISE", "BILLS (2-0)", "Joe Brady", "CONTINUE",
                          "WEEK 1 VS BEARS", "CAREER-TUNE-TEST-AUTOSAVE", "CREATE / LOAD",
                          "SEARCH"],
    "NOISE": ["CalendarYear", "HUD"],             # words on the frame, but no catalogued screen
    "BLANK": [],                                  # a transient empty frame: classifies UNKNOWN
}
OPTIONS = {
    "HUB_GAMEDAY": (["ADVANCE WEEK", "PLAY SEASON GAME"], 0),
    "ADVANCE_MENU": (["READY TO ADVANCE", "FORCE ADVANCE", "SIM TO MIDSEASON"], 0),
    "FRANCHISE_LIST": (["ALLUSER-AUTOSAVE", "TUNE-TEST", "ALLUSER"], 1),
    "PAUSE_MENU": (["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT", "CHALLENGE PLAY",
                    "SUPER", "CELEBRATIONS", "STATS", "COACHING", "OPTIONS", "QUIT GAME"], 0),
    "SUPERSIM_MENU": (["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD"], 0),
    "SUPERSIM_JUMP_FORWARD": (["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME"], 0),
    "PROGRESSION_WARNING": (["PROCEED WITHOUT PROGRESSION", "CANCEL"], 0),
    "QUIT_CONFIRM": (["YES", "NO"], 1),
    "QUIT_GAME_CONFIRM": (["YES - EXIT TO DESKTOP", "YES - EXIT TO MENU", "NO"], 2),
    "GAME_PREGAME_READY": (["READY", "VIEW SUPERSTAR X-FACTORS", "ADVANCED SETTINGS",
                            "EDIT UNIFORMS"], 0),
    "FRANCHISE_LANDING": (["CONTINUE", "CREATE / LOAD", "SEARCH"], 0),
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
    ("ACCOUNT_ERROR", "space"): "TITLE_SCREEN",
    ("FRANCHISE_LANDING", "space"): lambda h: ("HUB_WEEKLY" if h == "CONTINUE"
                                               else "FRANCHISE_LIST"),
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

    def __init__(self, screen="HUB_GAMEDAY", moves=None, lines=None):
        self.lines = dict(LINES if lines is None else lines)
        self.screen = screen
        self.idx = 0
        self.go(screen)
        self.moves = dict(MOVES if moves is None else moves)
        self.queue = []
        self.keys = []
        self.calls = []
        self.looks = 0
        # Only the frozen-frame tests set this: a picture digest a real driver returns on every
        # look, which is what the frozen rule needs to prove a frame static. None keeps every
        # other test's looks digest-less, exactly as the fake PC has always answered.
        self.digest = None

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
                    "digest": self.digest,
                    "words": list(frame_of(self.lines[self.screen]).words)}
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


class BackStateAcrossStepDoCallsTests(Harness):
    """M-2527 F1: `step-do` builds a fresh Pilot per call, so a confirm's Back block must persist.

    `_back_cleared`/`_back_cleared_on` lived only on the per-call Pilot. A `step-do confirm` on
    ADVANCE_MENU followed by a separate `step-do goto` therefore lost them, and the frozen advance
    frame took one Back — audit-c1's original M1, reached through the step engine's `goto`. The two
    fields now ride in `step_state.json`.
    """

    def _moves(self):
        return {("HUB_GAMEDAY", "space"): lambda h: "ADVANCE_MENU",
                # the game has not drawn the advance yet: the after-look still reads the menu
                ("ADVANCE_MENU", "space"): lambda h: "ADVANCE_MENU"}

    def _confirmed_advance_menu(self):
        pc = FakePC("HUB_GAMEDAY", moves=self._moves())
        pc.lines["FROZEN"] = ["ZZZ UNMAPPED FRAME", "NOT A CATALOG SCREEN"]
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        self.assertEqual(self.step("confirm", pc, target="ADVANCE WEEK")["screen"], "ADVANCE_MENU")
        pc.idx = 1                                    # FORCE ADVANCE, as the engine suggests
        result = self.step("confirm", pc, target="FORCE ADVANCE")
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["screen"], "ADVANCE_MENU", "the transition has not been drawn")
        self.assertEqual(pc.keys, ["space", "space"])
        return pc

    def test_the_confirm_persists_its_back_block_in_the_state_file(self):
        pc = self._confirmed_advance_menu()
        state = self.state()
        self.assertTrue(state.get("back_cleared"),
                        f"back_cleared was not persisted: {state.get('back_cleared')!r}")
        self.assertEqual(state.get("back_cleared_on"), "ADVANCE_MENU")

    def test_a_goto_in_the_next_call_takes_no_back_on_the_frozen_advance_frame(self):
        """Red at the parent: the fresh Pilot had `_back_cleared` False, so the frozen frame took
        one Back (`keys == ['space', 'space', 'backspace']`)."""
        pc = self._confirmed_advance_menu()
        pc.go("FROZEN")                               # the advance's static, unrecognised frame
        pc.digest = "d2"
        result = self.step("goto", pc, target="HUB_GAMEDAY")
        self.assertEqual(result["status"], "handback")
        self.assertEqual(result["kind"], "Unknown")
        self.assertIn("frozen", result["reason"])
        self.assertEqual(pc.keys, ["space", "space"], "the frozen advance frame took no Back")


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
                               ("sim-chunk", {"kind": "week"}),
                               ("write-ready", {}),
                               ("finish", {})):
            with self.subTest(action=action):
                result = self.step(action, pc, **kwargs)
                self.assertEqual(result["status"], "refused")
                self.assertIn("stopped", result["why"])
                self.assertEqual(pc.keys, pressed, "a stopped session presses nothing")
                self.assertEqual(len(pc.calls), calls)
        self.assertTrue((self.run_dir / STOP_FILE).is_file(), "a refused input keeps stop.json")
        self.assertFalse((self.run_dir / READY_FILE).exists())
        self.assertFalse((self.run_dir / RESULT_FILE).exists())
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
        headers = lambda path: {"year": 2026, "phase": "WEEK",
                                "week": 2 if Path(path).name.endswith("-AUTOSAVE") else 1}
        pc, _ = self.start("advance", save)
        with mock.patch.object(jobs, "_save_header", headers):
            result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertEqual(result["status"], "handback")
        self.assertTrue(result["chunk"]["copy"]["save"])
        self.assertEqual((self.saves / save).read_bytes(), b"new autosave")
        # a copy is never taken twice from an older autosave
        with mock.patch.object(jobs, "_save_header", headers):
            result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertFalse(result["chunk"]["copy"]["save"])

    def test_autosave_copy_refuses_an_unchanged_or_unreadable_autosave(self):
        save = "CAREER-TUNE-COPY"
        (self.saves / save).write_bytes(b"old save")
        (self.saves / f"{save}-AUTOSAVE").write_bytes(b"new autosave")
        os.utime(self.saves / save, (1000, 1000))
        os.utime(self.saves / f"{save}-AUTOSAVE", (2000, 2000))
        pc, _ = self.start("advance", save)
        same = lambda path: {"year": 2026, "phase": "WEEK", "week": 3}
        with mock.patch.object(jobs, "_save_header", same):
            result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertFalse(result["chunk"]["copy"]["save"])
        self.assertEqual(result["chunk"]["copy"]["code"], "unchanged")
        self.assertEqual((self.saves / save).read_bytes(), b"old save")
        with mock.patch.object(jobs, "_save_header", lambda path: None):
            result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertFalse(result["chunk"]["copy"]["save"])
        self.assertEqual(result["chunk"]["copy"]["code"], "before_unreadable")
        self.assertEqual((self.saves / save).read_bytes(), b"old save")

    def test_autosave_copy_keeps_the_newer_file_rule_outside_advance_mode(self):
        """F5 (audit-c5 M-5468): the save-first verdict is an advance-mode rule only;
        sim-season keeps the older copy-when-newer rule, including same-stop in-week progress."""
        save = "CAREER-TUNE-COPY"
        (self.saves / save).write_bytes(b"old save")
        (self.saves / f"{save}-AUTOSAVE").write_bytes(b"newer same stop")
        os.utime(self.saves / save, (1000, 1000))
        os.utime(self.saves / f"{save}-AUTOSAVE", (2000, 2000))
        pc, _ = self.start("sim-season", save)
        same = lambda path: {"year": 2026, "phase": "WEEK", "week": 3}
        with mock.patch.object(jobs, "_save_header", same):
            result = self.step("sim-chunk", pc, kind="autosave-copy")
        self.assertEqual(result["status"], "handback", result)
        self.assertTrue(result["chunk"]["copy"]["save"])
        self.assertEqual((self.saves / save).read_bytes(), b"newer same stop")
        # the direct call without a mode (the old helper signature) also uses the older rule
        (self.saves / save).write_bytes(b"old save")
        os.utime(self.saves / save, (1000, 1000))
        with mock.patch.object(jobs, "_save_header", same):
            out = step_advance._copy_autosave(save, self.saves)
        self.assertTrue(out["save"], out)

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
        headers = lambda path: {"year": 2026, "phase": "WEEK",
                                "week": 2 if Path(path).name.endswith("-AUTOSAVE") else 1}
        with mock.patch.object(jobs, "_save_header", headers):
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
        # No clock on the observation: nothing is simmed (M-1281 M7 — a suggestion that pressed a
        # coarse sim with no clock is how a run simmed blind and past halftime). A readable Q1
        # clock is the same coarse step it always was.
        self.assertEqual(suggest_next_step(state, {"screen": "GAME_PLAY_CALL"}),
                         {"action": "step-status"})
        suggestion = suggest_next_step(state, {"screen": "GAME_PLAY_CALL",
                                               "clock": {"quarter_num": 1, "seconds": 700}})
        self.assertEqual(suggestion, {"action": "sim-chunk", "kind": "supersim-quarter"})
        suggestion = suggest_next_step(state, {"screen": UNKNOWN})
        self.assertEqual(suggestion["action"], "wait")
        suggestion = suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                               "clock": {"quarter_num": 1, "seconds": 0}})
        self.assertEqual(suggestion, {"action": "sim-chunk", "kind": "supersim-quarter"})
        suggestion = suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                               "clock": {"quarter_num": 2, "seconds": 12}})
        self.assertEqual(suggestion, {"action": "write-ready"})

    def test_the_recap_after_a_simmed_week_is_confirmed_not_looked_at_again(self):
        """MED-A: COACH_PROGRESS had no entry in the next-step table, so it fell through to a
        `look` — and a resumed sim-season looked, looked again and Stalled on the ability recap
        after one week. The catalog's one measured exit is `confirm CONTINUE`."""
        self.start("sim-season", "CAREER-TUNE-TEST")
        state = self.state()
        self.assertEqual(suggest_next_step(state, {"screen": "COACH_PROGRESS"}),
                         {"action": "confirm", "target": "CONTINUE"})
        # the hand-back's own command list names it, so an agent reading `next` can take it
        handback = step_advance._next_commands(state, {"screen": "COACH_PROGRESS"})
        self.assertEqual(handback[0], f'step-do --run-dir {self.run_dir} --action '
                                      f'confirm --target "CONTINUE"')

    def test_a_screen_with_exactly_one_confirm_exit_is_never_only_looked_at(self):
        """MED-A's second half: the default is the catalog's, not a hard-coded list, so another
        screen cannot fall into the same gap. BOOT_SPLASH, TITLE_SCREEN and MAIN_MENU each have
        one exit, a single confirm whose label they allow; a screen without one still gets the
        plain look."""
        self.start("sim-season", "CAREER-TUNE-TEST")
        state = self.state()
        for screen, label in (("BOOT_SPLASH", "PRESS ANY BUTTON"),
                              ("TITLE_SCREEN", "PRESS ANY BUTTON"),
                              ("MAIN_MENU", "FRANCHISE")):
            with self.subTest(screen=screen):
                self.assertEqual(suggest_next_step(state, {"screen": screen}),
                                 {"action": "confirm", "target": label})
        self.assertEqual(suggest_next_step(state, {"screen": "CHOOSE_TEAM"}),
                         {"action": "look"})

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


class AllowSpaceGateTests(Harness):
    """H1: `confirm --allow-space` presses Space only on the measured allow-list screens."""

    # (screen, highlighted row, a word that is genuinely on that frame)
    OFF_THE_ALLOW_LIST = (
        ("FRANCHISE_LIST", 0, ["CURRENT FRANCHISES"]),      # a foreign tile is highlighted
        ("QUIT_CONFIRM", None, ["WARNING"]),                # NO is highlighted on the modal
        ("QUIT_GAME_CONFIRM", 0, ["EXIT GAME"]),            # EXIT TO DESKTOP is highlighted
        ("EXIT_MADDEN", None, ["EXIT MADDEN"]),
        ("HUB_GAMEDAY", None, ["MATCHUP"]),
        ("GAME_PLAY_CALL", None, ["COACH SUGGESTIONS"]),    # the no-play-call invariant
        ("NOISE", None, ["CalendarYear"]),
    )

    def test_allow_space_is_refused_before_any_key_off_the_allow_list(self):
        for screen, idx, words in self.OFF_THE_ALLOW_LIST:
            with self.subTest(screen=screen):
                run = self.root / f"run-{screen}"
                pc = FakePC(screen)
                if idx is not None:
                    pc.idx = idx
                kwargs = self.harness_kwargs(pc)
                started = start_step_session("watch-game", "CAREER-TUNE-TEST", run, **kwargs)
                self.assertEqual(started["status"], "handback")
                result = execute_step(run, "confirm", allow_space=True, on_words=words, **kwargs)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "Forbidden")
                self.assertEqual(pc.keys, [], "the refusal must come before any key")
                self.assertTrue((run / STOP_FILE).is_file())

    def test_allow_space_still_presses_on_the_two_measured_screens(self):
        pivot = FakePC("GAME_PREGAME_PIVOT")
        self.start("watch-game", "CAREER-TUNE-TEST", pc=pivot)
        result = self.step("confirm", pivot, allow_space=True, on_words=["OVR", "BACK"])
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(pivot.keys, ["space"], "the OCR-less SELECT card takes exactly one Space")
        self.assertFalse((self.run_dir / STOP_FILE).exists())

        kickoff = FakePC("GAME_KICKOFF")
        run = self.root / "kickoff"
        kwargs = self.harness_kwargs(kickoff)
        start_step_session("watch-game", "CAREER-TUNE-TEST", run, **kwargs)
        result = execute_step(run, "confirm", allow_space=True, on_words=["KICKOFF"],
                              hold=1.5, **kwargs)
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(kickoff.keys, ["space"])
        holds = [call[call.index("--hold") + 1] for call in kickoff.calls
                 if call[:2] == ["key", "--name"]]
        self.assertEqual(holds, ["1.5"], "the kickoff's 1.5 s hold must reach the driver")


class StoppedFinishTests(Harness):
    """H2: a safety-stopped session sends no key, even on `finish`/`write-ready`."""

    def stopped_session(self):
        pc = FakePC("ROSTER_DECISION_PROMPT")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("confirm", pc, target="KEEP ON ACTIVE ROSTER")
        self.assertEqual(result["status"], "refused")
        return pc

    def test_finish_is_refused_on_a_stopped_session(self):
        pc = self.stopped_session()
        state = self.state()
        stopped, pressed = state.get("stopped"), list(pc.keys)
        stop_bytes = (self.run_dir / STOP_FILE).read_bytes()
        pc.go("HUB_WEEKLY")                     # the game moved on; finish must still refuse
        result = self.step("finish", pc)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Forbidden")
        self.assertIn("stopped", result["why"])
        self.assertEqual(pc.keys, pressed)
        state = self.state()
        self.assertEqual(state.get("stopped"), stopped)
        self.assertEqual(state.get("status"), "stopped")
        self.assertFalse((self.run_dir / RESULT_FILE).exists())
        self.assertEqual((self.run_dir / STOP_FILE).read_bytes(), stop_bytes)

    def test_write_ready_is_refused_on_a_stopped_session(self):
        pc = self.stopped_session()
        pressed = list(pc.keys)
        result = self.step("write-ready", pc)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(pc.keys, pressed)
        self.assertFalse((self.run_dir / READY_FILE).exists())


class ManagedFranchiseTests(Harness):
    """H3: a managed run drives only the save's own MU-* tile (M-0814)."""

    def test_a_managed_sim_season_refuses_a_foreign_or_base_tile(self):
        for franchise in ("MU2036", "MUBASE"):
            with self.subTest(franchise=franchise):
                run = self.root / f"run-{franchise}"
                pc = FakePC("HUB_WEEKLY")
                result = start_step_session("sim-season", "CAREER-MU2026", run, managed=True,
                                            franchise=franchise, **self.harness_kwargs(pc))
                self.assertEqual(result["status"], "refused", result)
                self.assertIn("own MU-* tile", result["why"])
                self.assertFalse((run / STATE_FILE).exists())
                self.assertEqual(pc.calls, [])

    def test_a_managed_sim_season_accepts_its_own_tile(self):
        pc = FakePC("HUB_WEEKLY")
        result = start_step_session("sim-season", "CAREER-MU2026", self.run_dir, managed=True,
                                    franchise="MU2026", **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(self.state().get("loaded_franchise"), "MU2026")

    def test_a_tampered_loaded_franchise_is_refused_on_every_call(self):
        pc = FakePC("HUB_WEEKLY")
        start_step_session("sim-season", "CAREER-MU2026", self.run_dir, managed=True,
                           **self.harness_kwargs(pc))
        path = self.run_dir / STATE_FILE
        data = json.loads(path.read_text())
        data["loaded_franchise"] = "MUBASE"
        path.write_text(json.dumps(data))
        pressed, calls = list(pc.keys), len(pc.calls)
        result = self.step("sim-chunk", pc, kind="week")
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(result["kind"], "Forbidden")
        self.assertEqual(pc.keys, pressed)
        self.assertEqual(len(pc.calls), calls)


class RestartRefusalTests(Harness):
    """H4: `step-start` never re-initialises a used run dir."""

    def test_step_start_refuses_a_used_run_dir_and_writes_nothing(self):
        pc = FakePC("ROSTER_DECISION_PROMPT")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        self.step("confirm", pc, target="KEEP ON ACTIVE ROSTER")
        frame = self.step_files()[0]
        frame_bytes = frame.read_bytes()
        stop_bytes = (self.run_dir / STOP_FILE).read_bytes()
        stopped = self.state().get("stopped")
        calls = len(pc.calls)
        result = start_step_session("advance", "CAREER-TUNE-TEST", self.run_dir,
                                    **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Argument")
        self.assertEqual(len(pc.calls), calls)
        self.assertEqual(frame.read_bytes(), frame_bytes)
        self.assertEqual((self.run_dir / STOP_FILE).read_bytes(), stop_bytes)
        self.assertEqual(self.state().get("stopped"), stopped)

    def test_a_refused_start_leaves_a_dir_a_corrected_start_may_use(self):
        _, refused = self.start("advance", "CAREER-MUBASE")
        self.assertEqual(refused["status"], "refused")
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertFalse((self.run_dir / STATE_FILE).exists())
        pc = FakePC("HUB_GAMEDAY")
        retried = start_step_session("advance", "CAREER-TUNE-TEST", self.run_dir,
                                     **self.harness_kwargs(pc))
        self.assertEqual(retried["status"], "handback", retried)
        self.assertFalse((self.run_dir / STOP_FILE).exists())


class StopRecordTests(Harness):
    """M1: a `look`/`wait` taken to inspect a stop keeps `stop.json`."""

    def test_a_look_and_wait_keep_the_stop_record(self):
        pc = FakePC("ROSTER_DECISION_PROMPT")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        self.step("confirm", pc, target="KEEP ON ACTIVE ROSTER")
        first = json.loads((self.run_dir / STOP_FILE).read_text())
        for action, kwargs in (("look", {}), ("wait", {"seconds": 1})):
            with self.subTest(action=action):
                result = self.step(action, pc, **kwargs)
                self.assertEqual(result["status"], "handback")
                self.assertTrue((self.run_dir / STOP_FILE).is_file())
                again = json.loads((self.run_dir / STOP_FILE).read_text())
                self.assertEqual((again["kind"], again["reason"]),
                                 (first["kind"], first["reason"]))
                self.assertIsNotNone(session_status(self.run_dir)["stop"])


class DoneLockTests(Harness):
    """M2: a finished session stays done and refuses input without a safety stop."""
    def test_a_done_session_stays_done_and_refuses_input_without_a_stop(self):
        pc = FakePC("FRANCHISE_LIST")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("finish", pc)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.state().get("status"), "done")
        result = self.step("look", pc)
        self.assertEqual(result["status"], "handback")
        self.assertEqual(self.state().get("status"), "done",
                         "a look must not reopen a done session")
        pressed = list(pc.keys)
        result = self.step("key", pc, key="down")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Argument")
        self.assertEqual(pc.keys, pressed)
        self.assertEqual(self.state().get("status"), "done")
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertTrue((self.run_dir / RESULT_FILE).is_file())


class StepNumberSyncTests(Harness):
    """M3: every exit path syncs the step counter, so evidence frames are never overwritten."""
    def test_a_refused_key_keeps_its_evidence_frame(self):
        pc = FakePC("EXIT_MADDEN")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("key", pc, key="up")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(self.state().step_count, 2)
        stop = json.loads((self.run_dir / STOP_FILE).read_text())
        self.assertEqual(stop["step"], 2)
        evidence = self.run_dir / "steps" / "0002_EXIT_MADDEN.json"
        self.assertTrue(evidence.is_file())
        evidence_bytes = evidence.read_bytes()
        self.step("look", pc)
        self.assertTrue((self.run_dir / "steps" / "0003_EXIT_MADDEN.json").is_file())
        self.assertEqual(evidence.read_bytes(), evidence_bytes)
        numbers = self.step_numbers()
        self.assertEqual(numbers, sorted(set(numbers)))
        self.assertEqual(self.state().step_count, 3)

    def test_an_unexpected_exception_hands_back_with_an_error_and_synced_steps(self):
        pc = FakePC("HUB_GAMEDAY")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)

        def boom(pilot, **kwargs):
            pilot.look()
            raise RuntimeError("boom")

        with mock.patch("tools.madden_pilot.jobs._sim_one_week", boom):
            result = self.step("sim-chunk", pc, kind="week")
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(result["kind"], "Error")
        self.assertIn("RuntimeError", result["reason"])
        self.assertEqual(self.state().step_count, 3)
        self.assertEqual(self.step_numbers(), [1, 2, 3])
        self.step("look", pc)
        self.assertEqual(self.step_numbers(), [1, 2, 3, 4])


class PlaySeasonGameModeTests(Harness):
    """M4: PLAY SEASON GAME needs watch-game mode AND the stored flag."""

    def test_start_refuses_the_flag_on_a_mode_that_is_not_watch_game(self):
        pc = FakePC("HUB_GAMEDAY")
        result = start_step_session("advance", "CAREER-TUNE-TEST", self.run_dir,
                                    allow_play_season_game=True, **self.harness_kwargs(pc))
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Argument")
        self.assertIn("watch-game", result["why"])
        self.assertFalse((self.run_dir / STATE_FILE).exists())
        self.assertEqual(pc.calls, [])

    def test_a_tampered_flag_still_refuses_play_season_game(self):
        pc = FakePC("HUB_GAMEDAY")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        path = self.run_dir / STATE_FILE
        data = json.loads(path.read_text())
        data["allow_play_season_game"] = True
        path.write_text(json.dumps(data))
        pc.idx = 1                                   # PLAY SEASON GAME is the highlighted row
        result = self.step("confirm", pc, target="PLAY SEASON GAME")
        self.assertEqual(result["status"], "refused")
        self.assertIn("watch-game", result["why"])
        self.assertEqual(pc.keys, [])


class DryRunTests(Harness):
    """M5: a stored `dry_run` never skips the watcher, and needs the scripted driver."""

    def test_a_dry_run_does_not_skip_the_watcher_check(self):
        pc = FakePC("HUB_GAMEDAY")
        result = start_step_session("advance", "CAREER-TUNE-TEST", self.run_dir, dry_run=True,
                                    **{**self.harness_kwargs(pc), "watcher": lambda: True})
        self.assertEqual(result["status"], "refused")
        self.assertIn("pipeline.watch_save", result["why"])
        self.assertEqual(pc.calls, [])

    def test_a_dry_run_session_needs_the_scripted_driver(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", dry_run=True)
        calls = len(pc.calls)
        result = self.step("key", pc, key="down", driver=None)
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["kind"], "Argument")
        self.assertIn("scripted driver", result["why"])
        self.assertEqual(len(pc.calls), calls)


class M1349TailTests(Harness):
    """M-1349 M3: an error in `execute_step`'s success tail hands back; it never escapes."""

    def test_an_error_reading_the_final_frame_hands_back(self):
        pc = FakePC("HUB_GAMEDAY")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        with mock.patch.object(step_advance, "_observation", side_effect=KeyError("boom")):
            result = self.step("look", pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(result["kind"], "Error")
        self.assertIn("KeyError", result["reason"])
        self.assertEqual(self.handback()["kind"], "Error")
        self.assertIn("KeyError", self.handback()["reason"])
        self.assertEqual(self.state().step_count, 2)

    def test_an_error_writing_the_finish_result_hands_back(self):
        pc = FakePC("FRANCHISE_LIST")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        with mock.patch.object(step_advance, "_write_result", side_effect=OSError("disk full")):
            result = self.step("finish", pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(result["kind"], "Error")
        self.assertIn("OSError", result["reason"])
        self.assertNotEqual(self.state().get("status"), "done")


class M1349DoneLockTests(Harness):
    """M-1349 N1: a finished session sends no key and writes no marker, only observes."""

    def test_finish_and_write_ready_are_refused_on_a_done_session(self):
        pc = FakePC("FRANCHISE_LIST")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        self.assertEqual(self.step("finish", pc)["status"], "ok")
        self.assertEqual(self.state().get("status"), "done")
        result_bytes = (self.run_dir / RESULT_FILE).read_bytes()
        pc.go("HUB_WEEKLY")                       # the game moved on; the lock still holds
        pressed = list(pc.keys)
        for action in ("finish", "write-ready"):
            with self.subTest(action=action):
                result = self.step(action, pc)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "Argument")
                self.assertEqual(pc.keys, pressed, "no key may be sent on a done session")
                self.assertFalse((self.run_dir / READY_FILE).exists())
                self.assertEqual(self.state().get("status"), "done")
                self.assertFalse((self.run_dir / STOP_FILE).exists())
                self.assertEqual((self.run_dir / RESULT_FILE).read_bytes(), result_bytes)


class M1349PivotShadowTests(Harness):
    """M-1349 N2: an in-game frame that also reads OVR must not classify as the pivot."""

    AMBIGUOUS = {
        "SIM_LIVE": ["BACK OPTIONS", "JUMP TO NEXT PLAY", "SPEED: FAST", "OVR"],
        "PENALTY": ["OVR", "BACK", "ACCEPT", "DECLINE"],
        "GAME_PLAY_MODES": ["OVR", "BACK", "PLAY KEY MOMENTS", "PLAY FULL GAME",
                            "PLAY ALL OFFENSE", "PLAY ALL DEFENSE"],
        "EA_MUSIC": ["OVR", "BACK", "MUSIC", "FILTERS", "SONGS"],
    }

    def test_an_in_game_frame_with_ovr_classifies_as_its_own_screen(self):
        from tools.madden_pilot.screens import classify
        for expected, lines in self.AMBIGUOUS.items():
            with self.subTest(screen=expected):
                self.assertEqual(classify(frame_of(lines), CATALOG), expected)
        # the real pivot and kickoff shapes still match, including the probe overlay's flag line
        pivot = frame_of(["OVR", "BACK", "AWAY", "HOME", "CHIEFS", "BEARS",
                          "CBS layout flag"])
        self.assertEqual(classify(pivot, CATALOG), "GAME_PREGAME_PIVOT")

    def test_allow_space_is_refused_on_an_in_game_frame_that_reads_ovr(self):
        class OvroLive(FakePC):
            def call(self, cmd):
                if cmd[0] == "look":
                    out = cmd[cmd.index("--out") + 1]
                    with open(out, "wb") as handle:
                        handle.write(b"png")
                    lines = ["BACK OPTIONS", "JUMP TO NEXT PLAY", "SPEED: FAST", "OVR"]
                    return {"ok": True, "png": out, "size": [2560, 1440],
                            "words": list(frame_of(lines).words)}
                return super().call(cmd)

        pc = OvroLive("SIM_LIVE")
        self.start("watch-game", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("confirm", pc, allow_space=True, on_words=["OVR", "BACK"])
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(pc.keys, [], "an in-game frame must take no allow-space Space")


# --------------------------------------------------------------------------------------------
# M-1281's deferred tail (M6-M10, L1-L13). One test per finding; each fails on the parent code.
SPACED_LINES = ["CUSTOM PLAY OPTIONS", "JUMP", "2 : 12", "2ND", "WEEK 10"]
# The sim never clears: a confirmed sim control lands in SIM_LIVE and stays there, so `_wait_sim`
# runs its whole budget on a live (never a settled supersim) frame. JUMP FORWARD is the modal;
# the play jump starts the sim itself, which is the frame that animates.
SIM_NEVER_CLEARS = {
    ("SUPERSIM_MENU", "space"): lambda h: ("SUPERSIM_JUMP_FORWARD"
                                           if h == "JUMP FORWARD" else "SIM_LIVE"),
    ("SUPERSIM_JUMP_FORWARD", "space"): "SIM_LIVE",
}


class M6SimChunkTimeoutTests(Harness):
    """M6: a supersim chunk gives up at 30 s instead of the pilot's 180 s block.

    Each test starts on SUPERSIM_MENU so `start` succeeds, then lets the sim run and never
    settle: the chunk must enter `_wait_sim`, spend only `SIM_CHUNK_TIMEOUT` there, press no
    Escape and wait no second `PAUSE_TIMEOUT` afterwards. On the parent these block for the
    helper's own 180 s, and the reopened menu adds its 30 s on top.
    """

    def _chunk(self, kind):
        pc = FakePC("SUPERSIM_MENU", moves={**MOVES, **SIM_NEVER_CLEARS})
        self.start("watch-game", "CAREER-TUNE-V043", pc=pc)
        looks, pressed = pc.looks, len(pc.keys)
        started = self.clock.t
        result = self.step("sim-chunk", pc, kind=kind)
        return pc, result, self.clock.t - started, looks, pressed

    def test_a_supersim_quarter_chunk_gives_up_inside_the_chunk_budget(self):
        pc, result, elapsed, looks, pressed = self._chunk("supersim-quarter")
        self.assertEqual(result["status"], "handback", result)
        self.assertGreater(pc.looks, looks, "the chunk never looked at the sim it was waiting out")
        # Startup looks + 30 s of chunk + the menu settles, never another 30 s pause wait.
        self.assertLessEqual(elapsed, 45, f"the chunk blocked {elapsed:.0f}s")
        self.assertEqual(step_advance.SIM_CHUNK_TIMEOUT, 30)
        self.assertNotIn("esc", pc.keys[pressed:],
                         "a timed-out chunk pressed Escape after its budget")

    def test_a_whole_drive_chunk_uses_the_same_budget(self):
        pc, result, elapsed, looks, pressed = self._chunk("supersim-cop")
        self.assertEqual(result["status"], "handback", result)
        self.assertGreater(pc.looks, looks, "the chunk never looked at the sim it was waiting out")
        self.assertLessEqual(elapsed, 45, f"the chunk blocked {elapsed:.0f}s")
        self.assertNotIn("esc", pc.keys[pressed:])

    def test_one_play_chunk_uses_the_same_budget(self):
        pc, result, elapsed, looks, pressed = self._chunk("supersim-play")
        self.assertEqual(result["status"], "handback", result)
        self.assertGreater(pc.looks, looks, "the chunk never looked at the sim it was waiting out")
        self.assertLessEqual(elapsed, 45, f"the chunk blocked {elapsed:.0f}s")
        self.assertNotIn("esc", pc.keys[pressed:])


class M7SuggestNeverSimsBlindTests(Harness):
    """M7: no sim on a frame without a clock, and none past the target."""

    def _state(self, target, mode="watch-game"):
        return StepState.new(self.run_dir, mode, "CAREER-TUNE-TEST", target=target)

    def test_a_halftime_run_never_sims_blind_or_past_the_half(self):
        state = self._state("halftime")
        cases = [
            (None, {"action": "step-status"}),
            ({"quarter_num": 1, "seconds": 400},
             {"action": "sim-chunk", "kind": "supersim-quarter"}),
            ({"quarter_num": 2, "seconds": 10}, {"action": "write-ready"}),
            ({"quarter_num": 2, "seconds": 0}, {"action": "step-status"}),
            ({"quarter_num": 3, "seconds": 600}, {"action": "step-status"}),
            ({"quarter_num": "OT", "seconds": 300}, {"action": "step-status"}),
            # Q2 with a quarter's clock left: a drive, never NEXT QUARTER (which crosses the half)
            ({"quarter_num": 2, "seconds": 900},
             {"action": "sim-chunk", "kind": "supersim-cop"}),
            ({"quarter_num": 2, "seconds": 60},
             {"action": "sim-chunk", "kind": "supersim-play"}),
        ]
        for clock, expected in cases:
            with self.subTest(clock=clock):
                self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                                           "clock": clock}), expected)

    def test_the_jump_list_is_not_pressed_past_the_half_or_inside_one_play(self):
        state = self._state("halftime")
        # Every clock inside SIM_DRIVE_BUDGET_S of Q2 (91..600 s included) is one play at a time:
        # a CHANGE OF POSSESSION there is a whole drive that can run through the half (M7).
        for clock in ({"quarter_num": 3, "seconds": 600},
                      {"quarter_num": 2, "seconds": 600},
                      {"quarter_num": 2, "seconds": 300},
                      {"quarter_num": 2, "seconds": 120},
                      {"quarter_num": 2, "seconds": 60}, None):
            with self.subTest(clock=clock):
                self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_JUMP_FORWARD",
                                                           "clock": clock}),
                                 {"action": "step-status"})
        self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_JUMP_FORWARD",
                                                   "clock": {"quarter_num": 2, "seconds": 900}}),
                         {"action": "confirm", "target": "CHANGE OF POSSESSION"})

    def test_a_quarter_without_its_seconds_never_suggests_a_quarter_sim(self):
        state = self._state("halftime")
        half_read = {"quarter_num": 1, "seconds": None}
        for screen in ("SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD"):
            with self.subTest(screen=screen):
                self.assertEqual(suggest_next_step(state, {"screen": screen,
                                                           "clock": half_read}),
                                 {"action": "step-status"})
        # A whole clock in the same quarter still sims, and `sim-chunk` is still the answer.
        self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                                   "clock": {"quarter_num": 1, "seconds": 400}}),
                         {"action": "sim-chunk", "kind": "supersim-quarter"})

    def test_a_stale_state_clock_is_not_used_when_the_frame_has_none(self):
        state = self._state("halftime")
        state.set(last_clock={"quarter": "1ST", "clock": "7:42", "quarter_num": 1,
                              "seconds": 462})
        self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_MENU", "clock": None}),
                         {"action": "step-status"})

    def test_a_kickoff_run_does_not_sim_once_the_game_is_under_way(self):
        state = self._state("kickoff")
        self.assertEqual(suggest_next_step(state, {"screen": "GAME_PLAY_CALL",
                                                   "clock": {"quarter_num": 1,
                                                             "seconds": 600}}),
                         {"action": "step-status"})

    def test_a_supersim_run_never_presses_on_an_unreadable_clock(self):
        state = self._state("supersim")
        self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_MENU", "clock": None}),
                         {"action": "step-status"})
        self.assertEqual(suggest_next_step(state, {"screen": "SUPERSIM_MENU",
                                                   "clock": {"quarter_num": 1, "seconds": 600}}),
                         {"action": "sim-chunk", "kind": "supersim-play"})


class M8WriteReadyTests(Harness):
    """M8: `write-ready` takes no look and carries the hold's deadline."""

    def test_write_ready_takes_no_look_and_stamps_the_hold(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-V043", pc=FakePC("GAME_PLAY_CALL"),
                           target="kickoff", ready_token="tok-1", hold_seconds=45)
        self.step("look", pc)
        state = self.state()
        looks = pc.looks
        before = time.time()
        result = self.step("write-ready", pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertEqual(pc.looks, looks, "write-ready took a look and refocused Madden")
        marker = json.loads((self.run_dir / READY_FILE).read_text())
        self.assertEqual(marker["screen"], state.get("last_screen"))
        self.assertEqual(marker["clock"], state.get("last_clock"))
        self.assertEqual(marker["hold_seconds"], 45)
        self.assertIn("hold_until_epoch", marker)
        self.assertGreaterEqual(marker["hold_until_epoch"], before + 44)
        self.assertIn("hold_until", marker)
        # the marker describes the last frame, so the step's own sync must not erase it
        self.assertEqual(self.state().get("last_screen"), state.get("last_screen"))
        self.assertEqual(self.state().get("last_clock"), state.get("last_clock"))

    def test_write_ready_without_a_screen_is_an_argument_refusal(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-V043", pc=FakePC("GAME_PLAY_CALL"),
                           target="kickoff", hold_seconds=30)
        state = self.state()
        state.set(last_screen=None)
        state.save()
        result = self.step("write-ready", pc)
        self.assertEqual(result["status"], "refused", result)
        self.assertEqual(result["kind"], "Argument")
        self.assertFalse((self.run_dir / READY_FILE).exists())


class L1WholeNumberTests(Harness):
    """L1: `wait --seconds` / `goto --max-steps` take whole numbers only."""

    def test_a_fractional_or_non_finite_number_is_an_argument_refusal(self):
        pc, _ = self.start()
        for action, kwargs in (
                ("wait", {"seconds": 2.9}),
                ("wait", {"seconds": float("inf")}),
                ("wait", {"seconds": float("nan")}),
                ("wait", {"seconds": True}),
                ("wait", {"seconds": "2.9"}),
                ("goto", {"target": "HUB_WEEKLY", "max_steps": 2.9}),
                ("goto", {"target": "HUB_WEEKLY", "max_steps": float("inf")}),
                ("goto", {"target": "HUB_WEEKLY", "max_steps": True})):
            with self.subTest(action=action, kwargs=kwargs):
                looks, keys = pc.looks, list(pc.keys)
                result = self.step(action, pc, **kwargs)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "Argument", result)
                self.assertEqual(pc.looks, looks, "a refused argument still looked at the PC")
                self.assertEqual(pc.keys, keys)
                self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertFalse(self.state().get("stopped"))

    def test_a_whole_number_and_a_numeric_string_are_still_accepted(self):
        pc, _ = self.start()
        for seconds in (5, 5.0, "5"):
            with self.subTest(seconds=seconds):
                result = self.step("wait", pc, seconds=seconds)
                self.assertEqual(result["status"], "handback", result)
        self.assertEqual(self.step("goto", pc, target="HUB_WEEKLY", max_steps="2")["status"],
                         "handback")


class L2GotoSameWalkTests(Harness):
    """L2: `goto` is `Pilot.goto`'s walk, so a screen that never changes stops at stuck_limit."""

    def test_a_screen_that_never_changes_stops_at_the_stuck_limit(self):
        pc = FakePC("HUB_GAMEDAY", moves={})     # nothing the pilot presses changes the screen
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("goto", pc, target="HUB_WEEKLY", max_steps=8)
        self.assertEqual(result["status"], "handback", result)
        self.assertLessEqual(len(pc.keys), 4,
                             f"goto pressed {len(pc.keys)} keys toward a screen it never left")


class L6ModeGateTests(Harness):
    """L6: a `sim-chunk` kind or `goto` target belongs to one mode; a cross-mode call presses none."""

    def test_a_watch_game_session_refuses_the_season_chunks_and_goto(self):
        pc, _ = self.start("watch-game", "CAREER-TUNE-V043", pc=FakePC("SUPERSIM_MENU"))
        for kwargs in ({"action": "sim-chunk", "kind": "week"},
                       {"action": "sim-chunk", "kind": "autosave-copy"},
                       {"action": "goto", "target": "ADVANCE_MENU"}):
            with self.subTest(**kwargs):
                looks, keys = pc.looks, list(pc.keys)
                result = self.step(pc=pc, **kwargs)
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "Argument", result)
                self.assertEqual(pc.looks, looks)
                self.assertEqual(pc.keys, keys)

    def test_a_season_session_refuses_the_in_game_chunks_and_goto(self):
        other = self.root / "season"
        pc = FakePC("HUB_GAMEDAY")
        start_step_session("advance", "CAREER-TUNE-TEST", other, **self.harness_kwargs(pc))
        for kwargs in ({"action": "sim-chunk", "kind": "supersim-play"},
                       {"action": "sim-chunk", "kind": "supersim-quarter"},
                       {"action": "goto", "target": "GAME_PLAY_CALL"}):
            with self.subTest(**kwargs):
                looks, keys = pc.looks, list(pc.keys)
                result = execute_step(other, **kwargs, **self.harness_kwargs(pc))
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "Argument", result)
                self.assertEqual(pc.looks, looks)
                self.assertEqual(pc.keys, keys)


class L7RunDirLockTests(Harness):
    """L7: one call at a time per run dir, and a busy lock touches nothing."""

    def test_a_held_step_lock_is_an_argument_refusal(self):
        import fcntl
        pc, _ = self.start()
        lock = self.run_dir / ".step.lock"
        with open(lock, "a+") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            looks, keys = pc.looks, list(pc.keys)
            result = self.step("look", pc)
            self.assertEqual(result["status"], "refused", result)
            self.assertEqual(result["kind"], "Argument", result)
            self.assertIn("lock", result["why"])
            self.assertEqual(pc.looks, looks, "a locked run dir still touched the PC")
            self.assertEqual(pc.keys, keys)
        # the lock is released with the call: the next one runs normally
        self.assertEqual(self.step("look", pc)["status"], "handback")


class L8StateVersionTests(Harness):
    """L8: a state of another version, or with an unknown mode, is never driven."""

    def test_a_state_this_engine_cannot_read_is_not_loaded(self):
        for field, value in (("version", 99), ("mode", "teleport")):
            with self.subTest(field=field):
                run = self.root / f"bad-{field}"
                pc = FakePC("HUB_GAMEDAY")
                start_step_session("advance", "CAREER-TUNE-TEST", run,
                                   **self.harness_kwargs(pc))
                data = json.loads((run / STATE_FILE).read_text())
                data[field] = value
                (run / STATE_FILE).write_text(json.dumps(data))
                looks, keys = pc.looks, list(pc.keys)
                result = execute_step(run, "look", **self.harness_kwargs(pc))
                self.assertEqual(result["status"], "refused", result)
                self.assertEqual(result["kind"], "NoSession", result)
                self.assertEqual(pc.looks, looks)
                self.assertEqual(pc.keys, keys)
                self.assertIsNone(StepState.load(run))


class L13AfterLoadCheckTests(Harness):
    """L13: the stepped tile load checks the hub header against the save, as `jobs` does."""

    def _load(self, pc, **over):
        moves = {**MOVES, ("FRANCHISE_LIST", "space"): "HUB_WEEKLY"}
        pc.moves = moves
        self.start("advance", "CAREER-TUNE-TEST", pc=pc, **over)
        return self.step("confirm", pc, target="TUNE-TEST")

    def test_a_hub_whose_week_differs_from_the_save_does_not_stop_an_advance_load(self):
        """Save-first (T-22): the advance load keeps the tile identity and records the hub
        header as evidence, but the OCR week never stops it; the save files decide."""
        from tools.madden_pilot import jobs
        pc = FakePC("FRANCHISE_LIST")
        with mock.patch.object(jobs, "_latest_save", lambda *a, **k: Path("/nonexistent")), \
                mock.patch.object(jobs, "_save_header",
                                  lambda path: {"year": 2026, "phase": "WEEK", "week": 2}):
            result = self._load(pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertFalse(self.state().get("stopped"))

    def test_a_hub_whose_week_differs_from_the_save_is_a_safety_stop_for_sim_season(self):
        """`sim-season` keeps `_verify_loaded`'s hub-vs-save OCR check (T-22 is advance only)."""
        from tools.madden_pilot import jobs
        pc = FakePC("FRANCHISE_LIST")
        moves = {**MOVES, ("FRANCHISE_LIST", "space"): "HUB_WEEKLY"}
        pc.moves = moves
        self.start("sim-season", "CAREER-TUNE-TEST", pc=pc, target="week 3")
        with mock.patch.object(jobs, "_latest_save", lambda *a, **k: Path("/nonexistent")), \
                mock.patch.object(jobs, "_save_header",
                                  lambda path: {"year": 2026, "phase": "WEEK", "week": 2}):
            result = self.step("confirm", pc, target="TUNE-TEST")
        self.assertEqual(result["status"], "refused", result)
        self.assertTrue(result["stopped"], result)
        self.assertIn("wrong save", result["why"])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertTrue(self.state().get("stopped"))

    def test_a_hub_that_matches_the_save_loads_on(self):
        from tools.madden_pilot import jobs
        pc = FakePC("FRANCHISE_LIST")
        with mock.patch.object(jobs, "_latest_save", lambda *a, **k: Path("/nonexistent")), \
                mock.patch.object(jobs, "_save_header",
                                  lambda path: {"year": 2026, "phase": "WEEK", "week": 1}):
            result = self._load(pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertFalse((self.run_dir / STOP_FILE).exists())

    def test_the_warning_between_the_list_and_the_hub_does_not_stop_an_advance_load(self):
        """The real load route: FRANCHISE_LIST -> PROGRESSION_WARNING -> HUB_WEEKLY.

        In advance mode the hub's OCR mismatch is evidence only (save-first, T-22); the load
        lands on the hub and hands back. `sim-season` still stops on the same frame.
        """
        from tools.madden_pilot import jobs
        pc = FakePC("FRANCHISE_LIST", moves={
            **MOVES,
            ("FRANCHISE_LIST", "space"): "PROGRESSION_WARNING",
            ("PROGRESSION_WARNING", "space"): "HUB_WEEKLY",
        })
        with mock.patch.object(jobs, "_latest_save", lambda *a, **k: Path("/nonexistent")), \
                mock.patch.object(jobs, "_save_header",
                                  lambda path: {"year": 2026, "phase": "WEEK", "week": 2}):
            self.start("advance", "CAREER-TUNE-TEST", pc=pc)
            first = self.step("confirm", pc, target="TUNE-TEST")
            self.assertEqual(first["status"], "handback", first)
            self.assertEqual(first["screen"], "PROGRESSION_WARNING")
            self.assertFalse((self.run_dir / STOP_FILE).exists())
            second = self.step("confirm", pc, target="PROCEED WITHOUT PROGRESSION")
        self.assertEqual(second["status"], "handback", second)
        self.assertFalse((self.run_dir / STOP_FILE).exists())

    def test_the_warning_between_the_list_and_the_hub_still_verifies_a_sim_season_load(self):
        """L13's sim-season half: the check waits for the hub and stops a wrong save there."""
        from tools.madden_pilot import jobs
        pc = FakePC("FRANCHISE_LIST", moves={
            **MOVES,
            ("FRANCHISE_LIST", "space"): "PROGRESSION_WARNING",
            ("PROGRESSION_WARNING", "space"): "HUB_WEEKLY",
        })
        with mock.patch.object(jobs, "_latest_save", lambda *a, **k: Path("/nonexistent")), \
                mock.patch.object(jobs, "_save_header",
                                  lambda path: {"year": 2026, "phase": "WEEK", "week": 2}):
            self.start("sim-season", "CAREER-TUNE-TEST", pc=pc, target="week 3")
            first = self.step("confirm", pc, target="TUNE-TEST")
            self.assertEqual(first["status"], "handback", first)
            self.assertEqual(first["screen"], "PROGRESSION_WARNING")
            self.assertFalse((self.run_dir / STOP_FILE).exists())
            second = self.step("confirm", pc, target="PROCEED WITHOUT PROGRESSION")
        self.assertEqual(second["status"], "refused", second)
        self.assertTrue(second["stopped"], second)
        self.assertIn("wrong save", second["why"])
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        self.assertTrue(self.state().get("stopped"))

    def test_an_unreadable_saves_folder_after_space_is_a_safety_stop(self):
        """Space already went to the tile, so a failed saves read is not a caller error (L13)."""
        from tools.madden_pilot import jobs

        def boom():
            raise OSError("no saves folder")

        pc = FakePC("FRANCHISE_LIST", moves={**MOVES,
                                             ("FRANCHISE_LIST", "space"): "HUB_WEEKLY"})
        with mock.patch.object(jobs, "saves_dir", boom):
            result = self._load(pc, folder=None)
        self.assertEqual(result["status"], "refused", result)
        self.assertNotEqual(result["kind"], "Argument", result)
        self.assertTrue(result["stopped"], result)
        self.assertTrue((self.run_dir / STOP_FILE).is_file())


class AccountErrorTests(Harness):
    """`ACCOUNT_ERROR` is catalogued with a `dismiss` exit; a stepped run can now take it (M-1905).

    From a cold boot a stepped session died on the MMC warning: `confirm` refuses every label there
    (its `confirm_ok` is empty) and `key` refuses Space, so `next` offered only look/finish.
    """

    def test_a_stepped_session_dismisses_account_error_and_continues(self):
        pc, started = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("ACCOUNT_ERROR"))
        self.assertEqual(started["screen"], "ACCOUNT_ERROR")
        self.assertTrue(any("--action dismiss" in command for command in self.handback()["next"]),
                        self.handback()["next"])
        result = self.step("dismiss", pc)
        self.assertEqual(result["status"], "handback", result)
        self.assertIn("dismissed ACCOUNT_ERROR", result["reason"])
        self.assertEqual(result["screen"], "TITLE_SCREEN")
        self.assertEqual(pc.keys, ["space"])              # one Space, on the dialog's focused OK
        self.assertFalse((self.run_dir / STOP_FILE).exists())
        self.assertEqual(self.state().get("last_screen"), "TITLE_SCREEN")

    def test_dismiss_is_refused_on_a_screen_that_does_not_hold_one(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("HUB_GAMEDAY"))
        result = self.step("dismiss", pc)
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("not a screen whose exit is `dismiss`", result["why"])
        self.assertEqual(pc.keys, [], "no key may be pressed on a screen with no dismiss exit")

    def test_space_is_still_never_a_step_key(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=FakePC("ACCOUNT_ERROR"))
        result = self.step("key", pc, key="space")
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("--action confirm", result["why"])
        self.assertEqual(pc.keys, [])


class ContinueTests(Harness):
    """The guarded `CONTINUE` on FRANCHISE_LANDING (M-1907 option (a); M-1905 FINDING 2)."""

    CARD = LINES["FRANCHISE_LANDING"]

    def _landing(self, lines=None):
        return FakePC("FRANCHISE_LANDING", lines={**LINES, "FRANCHISE_LANDING": lines or self.CARD})

    def test_continue_is_refused_when_nothing_proves_the_target(self):
        other = ["FRANCHISE", "PANTHERS (0-2)", "Dave Canales", "CONTINUE", "WEEK 1 VS BEARS",
                 "CAREER-TUNE-OTHER-AUTOSAVE", "CREATE / LOAD", "SEARCH"]
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=self._landing(other))
        result = self.step("confirm", pc, target="CONTINUE")
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("refusing CONTINUE", result["why"])
        self.assertIn("CAREER-TUNE-OTHER-AUTOSAVE", result["why"] + " " + self.handback()["ocr"].__str__())
        self.assertEqual(pc.keys, [], "a guessed CONTINUE never presses")
        # a refused input stops the session (the engine's `_block`), exactly as the old
        # "'CONTINUE' isn't an allowed confirm" refusal did — nothing about the route changes
        self.assertTrue(result["stopped"], result)
        self.assertTrue((self.run_dir / STOP_FILE).is_file())

    def test_continue_is_allowed_when_the_card_reads_this_saves_name(self):
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=self._landing())
        result = self.step("confirm", pc, target="CONTINUE")
        self.assertEqual(result["status"], "handback", result)
        self.assertIn("confirmed", result["reason"])
        self.assertEqual(result["screen"], "HUB_WEEKLY")
        self.assertEqual(pc.keys, ["space"])

    def test_the_persisted_tile_record_can_be_the_proof(self):
        """The other read: a record this pilot confirmed, tied to the running game (never a guess)."""
        (self.root / ".loaded_franchise.json").write_text(
            json.dumps({"tile": "TUNE-TEST", "process": None}))
        pilot = navigate.Pilot(CATALOG, self.root / "plain", driver=FakePC("FRANCHISE_LANDING"),
                               sleep=self.clock.sleep, clock=self.clock)
        self.assertEqual(pilot.continue_proof("CAREER-TUNE-TEST")["source"], "record")
        self.assertIsNone(pilot.continue_proof("CAREER-TUNE-OTHER"))
        # a record may not be pressed on once a look on the landing page has cleared it: the card
        # is then the only proof, and an unproven target is still refused
        self.assertIsNone(navigate.Pilot(CATALOG, self.root / "plain2",
                                         driver=FakePC("FRANCHISE_LANDING", lines={
                                             **LINES,
                                             "FRANCHISE_LANDING": ["FRANCHISE", "CONTINUE",
                                                                  "CREATE / LOAD", "SEARCH"]}),
                                         sleep=self.clock.sleep, clock=self.clock,
                                         loaded_state_path=None)
                          .continue_proof("CAREER-TUNE-TEST"))

    def test_a_hub_that_names_another_week_is_a_safety_stop(self):
        """Never sim a wrong league: the card named WEEK 3, the hub that opened reads WEEK 1."""
        card = ["FRANCHISE", "BILLS (2-0)", "Joe Brady", "CONTINUE", "WEEK 3 VS BEARS",
                "CAREER-TUNE-TEST-AUTOSAVE", "CREATE / LOAD", "SEARCH"]
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=self._landing(card))
        result = self.step("confirm", pc, target="CONTINUE")
        self.assertEqual(result["status"], "refused", result)
        self.assertTrue(result["stopped"], result)
        self.assertIn("WEEK 3", result["why"])
        self.assertNotEqual(result["kind"], "StepHandback", "a wrong league is a stop, not a hand-back")
        self.assertTrue((self.run_dir / STOP_FILE).is_file())
        stop = json.loads((self.run_dir / STOP_FILE).read_text())
        self.assertIn("the league on screen is not the one the card offered", stop["reason"])
        self.assertTrue(self.state().get("stopped"))

    def test_a_hub_with_no_header_is_a_safety_stop(self):
        headerless = [ln for ln in LINES["HUB_WEEKLY"] if ln != "2026. WEEK 1"]
        pc = self._landing()
        pc.lines = {**LINES, "FRANCHISE_LANDING": self.CARD, "HUB_WEEKLY": headerless}
        pc, _ = self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        result = self.step("confirm", pc, target="CONTINUE")
        self.assertEqual(result["status"], "refused", result)
        self.assertTrue(result["stopped"], result)
        self.assertIn("no week or phase", result["why"])


    def test_a_truncated_autosave_name_is_not_a_proof(self):
        """Madden shortens `<save>-AUTOSAVE` for a long clone (M-1868), so that label proves nothing."""
        truncated = ["FRANCHISE", "PANTHERS (0-2)", "Dave Canales", "CONTINUE", "WEEK 1 VS BEARS",
                     "CAREER-TUNE-PTUNE-FACE-AUTOSAVE", "CREATE / LOAD", "SEARCH"]
        pc, _ = self.start("advance", "CAREER-TUNE-PTUNE-FACES", pc=self._landing(truncated))
        result = self.step("confirm", pc, target="CONTINUE")
        self.assertEqual(result["status"], "refused", result)
        self.assertIn("refusing CONTINUE", result["why"])
        self.assertEqual(pc.keys, [])

    def test_confirm_on_still_refuses_continue_without_a_target(self):
        """No `continue_for`, no new route: the old plain refusal, byte for byte."""
        pilot = navigate.Pilot(CATALOG, self.root / "direct", driver=self._landing(),
                               sleep=self.clock.sleep, clock=self.clock,
                               highlight_reader=lambda frame, labels, spec: "CONTINUE")
        pilot.look()
        with self.assertRaises(navigate.Forbidden) as raised:
            pilot.confirm_on("FRANCHISE_LANDING", "CONTINUE")
        self.assertEqual(raised.exception.reason,
                         "'CONTINUE' isn't an allowed confirm on FRANCHISE_LANDING")
        self.assertEqual(pilot.driver.keys, [])

    def test_continue_proof_names_the_read_it_used(self):
        pilot = navigate.Pilot(CATALOG, self.root / "direct2", driver=self._landing(),
                               sleep=self.clock.sleep, clock=self.clock,
                               highlight_reader=lambda frame, labels, spec: "CONTINUE")
        pilot.look()
        proof = pilot.continue_proof("CAREER-TUNE-TEST")
        self.assertEqual(proof["source"], "label")
        self.assertEqual(proof["label"], "CAREER-TUNE-TEST-AUTOSAVE")

    def test_the_landing_handback_offers_continue_and_create_load(self):
        _, started = self.start("advance", "CAREER-TUNE-TEST", pc=self._landing())
        next_commands = self.handback()["next"]
        self.assertTrue(any('--target "CONTINUE"' in command for command in next_commands),
                        next_commands)
        self.assertTrue(any('--target "CREATE / LOAD"' in command for command in next_commands),
                        next_commands)


class BackRecoveryStepStateTests(Harness):
    """M-3157 (b), L2, L3: what the stepped engine owes the advance's Back recovery.

    `sim-chunk week` opens on ADVANCE_MENU, whose cards can say "WILDCARD" or "WEEK 18", so the
    retry decision must not rest on OCR alone (b); a `back_to` Back still has to reach its hub after
    a fresh Pilot per `step-do` (L2); and a stepped hand-back deletes `stop.json`, the only other
    file that carried the recoveries (L3).
    """

    def test_sim_chunk_week_passes_the_saves_own_fingerprint(self):
        pc = FakePC("ADVANCE_MENU")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        named = self.saves / "CAREER-TUNE-TEST"
        autosave = self.saves / "CAREER-TUNE-TEST-AUTOSAVE"
        named.write_bytes(b"old")
        autosave.write_bytes(b"newer")
        os.utime(named, (1000, 1000))
        os.utime(autosave, (2000, 2000))
        seen = {}

        def fake(pilot, **kwargs):
            seen.update(kwargs)
            return "HUB_GAMEDAY"

        with mock.patch("tools.madden_pilot.jobs._sim_one_week", fake):
            result = self.step("sim-chunk", pc, kind="week")
        self.assertEqual(result["status"], "handback", result)
        self.assertIsNotNone(seen.get("fingerprint"), "sim-chunk week passed no fingerprint")
        self.assertEqual(seen["fingerprint"](), jobs._save_stamp(autosave))

    def test_back_to_pending_survives_a_stepped_call(self):
        """L2: a fresh Pilot per `step-do` still knows which hub the Back was for. A look that lands
        on a recognised non-hub screen hands back, exactly as it would in one process."""
        pc = FakePC("HUB_GAMEDAY")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        state = self.state()
        state.set(back_to_pending="HUB_WEEKLY")
        state.save()
        pc.queue.append("ADVANCE_MENU")
        result = self.step("look", pc)
        self.assertEqual(result["kind"], "Stuck", result)
        self.assertIn("HUB_WEEKLY", result["reason"])

    def test_the_stepped_handback_carries_both_recoveries(self):
        pc = FakePC("HUB_GAMEDAY")
        self.start("advance", "CAREER-TUNE-TEST", pc=pc)
        state = self.state()
        state.set(back_recoveries=[{"from": "ADVANCE_MENU", "why": "stuck", "at": 1.0}],
                  week_recoveries=[{"before": {"year": 2026, "phase": "WEEK", "week": 5},
                                    "after": {"year": 2026, "phase": "WEEK", "week": 5},
                                    "branch": "retried"}])
        state.save()

        def boom(pilot):
            pilot.look()
            raise RuntimeError("boom")

        with mock.patch("tools.madden_pilot.jobs._sim_one_week", boom):
            result = self.step("sim-chunk", pc, kind="week")
        self.assertEqual(result["status"], "handback", result)
        handback = self.handback()
        self.assertEqual(handback["back_recoveries"][0]["from"], "ADVANCE_MENU")
        self.assertEqual(handback["week_recoveries"][0]["branch"], "retried")
        self.assertFalse((self.run_dir / STOP_FILE).exists())


if __name__ == "__main__":
    unittest.main()


def test_the_post_event_live_event_page_counts_as_a_hub_screen():
    """M-3297 NEW-HIGH-1: the page a clear lands on is where the load check must run.

    `LIVE_EVENT_PAGE_ENDED` is the ended LIVE EVENT tab (the `OHRS` board). A stepped run that
    lands on it while `pending_continue_verify` is set used to defer `_verify_loaded` to the next
    hub screen; it is a hub screen, and the vision bench grades it as one.
    """
    from tools.madden_pilot import vision_bench
    assert "LIVE_EVENT_PAGE_ENDED" in step_advance.HUB_SCREENS
    assert vision_bench.KIND_BY_SCREEN["LIVE_EVENT_PAGE_ENDED"] == "hub"
