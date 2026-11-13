"""The steering wiring in the pilot: the dead-ball gate, the crossing guard, the capture.

These are the job-level halves of `/steer` that used to be judgement calls in a board message:
`_wait_dead_ball` (resume and wait for THAT play to end), `sim_to`'s refusal to let a coarse sim
cross a quarter, and `_record_during_hold` (the capture a caller used to hand-roll).

Each fails on the parent, where the dead-ball waiter and `sim_to` do not exist and
`_record_during_hold` is absent.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from tools.madden_pilot import capture, jobs
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import Frame, load_catalog


def frame_with(*lines) -> Frame:
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(None, words)


class FakePilot:
    """Just enough pilot for these helpers: a scripted list of frames, and what it pressed."""

    def __init__(self, frames, screen="GAME_PLAY_CALL", run_dir="/tmp/opencode/fake-run"):
        self.frames = list(frames)
        self.screen = screen
        self.frame = self.frames[0] if self.frames else None
        self.keys = []
        self.run_dir = run_dir
        self.dry_run = False
        self.slept = 0.0
        self.stopped = None
        self.unknown_limit = 20

    def look(self):
        if len(self.frames) > 1:
            self.frame = self.frames.pop(0)
        else:
            self.frame = self.frames[0]
        return self.frame, self.screen

    def press(self, key, **kw):
        self.keys.append(key)
        return None

    def confirm_on(self, *a, **kw):
        self.keys.append("confirm")
        return None

    def sleep(self, seconds):
        self.slept += float(seconds)

    def clock(self):
        return time.monotonic()

    def stop(self, reason, kind=None):
        self.stopped = reason
        raise kind(reason) if kind else AssertionError(reason)


# --------------------------------------------------------------- the dead-ball gate
def test_the_dead_ball_waiter_presses_nothing_and_returns_when_the_clock_settles():
    """JR: resume, wait for THAT play to end, then pause again — never press a football key."""
    still = frame_with("2ND 0:40", "1ST & 10")
    pilot = FakePilot([still, still, still])
    screen = jobs._wait_dead_ball(pilot, timeout=5, poll=0)
    assert screen == "GAME_PLAY_CALL"
    assert pilot.keys == []                       # nothing pressed: no snap, no menu


def test_the_dead_ball_waiter_does_not_mistake_a_running_clock_for_a_stop():
    """Two different clocks are a live play; the waiter keeps waiting rather than acting on one."""
    running = frame_with("2ND 0:42", "1ST & 10")
    still = frame_with("2ND 0:40", "1ST & 10")
    pilot = FakePilot([running, still, still, still])
    assert jobs._wait_dead_ball(pilot, timeout=5, poll=0) == "GAME_PLAY_CALL"
    assert pilot.keys == []


# --------------------------------------------------------------- the crossing guard
def test_sim_to_stops_when_the_clock_is_already_inside_the_window():
    clock = frame_with("2ND 0:25")
    pilot = FakePilot([clock])
    frame, got, screen = jobs.sim_to(pilot, quarter=2, stop_before_s=30)
    assert got == {"quarter": 2, "seconds": 25}
    assert screen == "GAME_PLAY_CALL"


def test_a_sim_that_crosses_the_quarter_stops_the_run(monkeypatch):
    """A sim that crosses Q2 never plays the show, so the run must not claim the segment played."""
    before = frame_with("2ND 0:40")
    after = frame_with("3RD 9:00")
    pilot = FakePilot([before, after, after])
    monkeypatch.setattr(jobs, "_supersim_press", lambda pilot, label, timeout=None: (before, "SIM_LIVE"))
    monkeypatch.setattr(jobs, "_supersim_jump", lambda pilot, label, timeout=None: (before, "SIM_LIVE"))
    with pytest.raises(jobs.Stuck):
        jobs.sim_to(pilot, quarter=2, stop_before_s=30)
    assert "boundary was crossed" in str(pilot.stopped)


def test_a_play_by_play_press_is_the_only_step_inside_the_last_minute(monkeypatch):
    pressed = []
    before = frame_with("2ND 0:70")
    after = frame_with("2ND 0:62")
    stop_frame = frame_with("2ND 0:20")
    pilot = FakePilot([before, after, after, stop_frame, stop_frame])
    monkeypatch.setattr(jobs, "_supersim_press",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (before, "SIM_LIVE")))
    monkeypatch.setattr(jobs, "_supersim_jump",
                        lambda pilot, label, timeout=None: (pressed.append(label + " (coarse)") or (before, "SIM_LIVE")))
    jobs.sim_to(pilot, quarter=2, stop_before_s=30)
    assert pressed, "the sim never pressed anything"
    assert all("coarse" not in p for p in pressed)       # inside 90 s it is one play per press


# --------------------------------------------------------------- the capture
def test_the_record_helper_is_off_in_a_dry_run():
    pilot = FakePilot([frame_with("2ND 0:40")])
    pilot.dry_run = True
    assert jobs._record_during_hold(pilot, 600, 480) is None


def test_the_record_helper_starts_a_capture_and_stops_it_with_the_hold(monkeypatch):
    seen = {}

    def fake_capture(directory, seconds, should_stop=None, **kw):
        seen["dir"] = str(directory)
        seen["seconds"] = seconds
        seen["fps"] = kw.get("fps")
        while not should_stop(0):
            time.sleep(0.01)
        return {"frames": 0, "seconds": 0, "error": None}

    monkeypatch.setattr(capture, "capture", fake_capture)
    pilot = FakePilot([frame_with("2ND 0:40")], run_dir="/tmp/opencode/fake-run")
    holder = jobs._record_during_hold(pilot, 600, 480)
    assert holder is not None and holder["seconds"] == 600
    for _ in range(200):
        if "seconds" in seen:
            break
        time.sleep(0.01)
    assert seen["seconds"] == 600
    assert seen["dir"].endswith("clips")
    holder["stop"].set()
    holder["thread"].join(timeout=5)
    assert not holder["thread"].is_alive()
    assert holder["box"].get("result", {}).get("error") is None


def test_the_record_helper_refuses_a_length_off_the_scale():
    pilot = FakePilot([frame_with("2ND 0:40")])
    with pytest.raises(Exception):
        jobs._record_during_hold(pilot, jobs.RECORD_MAX_S + 1, 480)
    assert "1-" in str(pilot.stopped)


# ------------------------------------------------- M-1284 H2: sim_to can do its documented job
def clock_frame(*lines) -> Frame:
    return frame_with(*lines)


def test_sim_to_crosses_into_the_quarter_it_was_asked_for(monkeypatch):
    """Q1 2:00 → Q2 9:00 is the crossing the caller ASKED for: NEXT QUARTER, not a stop."""
    pressed = []
    q1 = clock_frame("1ST 2:00")
    q2 = clock_frame("2ND 9:00")
    inside = clock_frame("2ND 0:20")
    pilot = FakePilot([q1, q2, q2, inside, inside, inside])
    monkeypatch.setattr(jobs, "_supersim_jump",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (q2, "SIM_LIVE")))
    monkeypatch.setattr(jobs, "_supersim_press",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (q2, "SIM_LIVE")))
    frame, got, screen = jobs.sim_to(pilot, quarter=2, stop_before_s=30)
    assert got == {"quarter": 2, "seconds": 20}
    assert pressed == ["NEXT QUARTER", "JUMP TO NEXT PLAY"]
    assert pilot.stopped is None


def test_sim_to_refuses_a_clock_already_past_the_target(monkeypatch):
    pressed = []
    pilot = FakePilot([clock_frame("3RD 10:00")] * 3)
    monkeypatch.setattr(jobs, "_supersim_jump",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (None, "SIM_LIVE")))
    with pytest.raises(jobs.Stuck):
        jobs.sim_to(pilot, quarter=2)
    assert "past the target" in str(pilot.stopped)
    assert pressed == []


def test_sim_to_reads_overtime_as_a_quarter_and_never_raises_a_value_error():
    pilot = FakePilot([clock_frame("OT 4:00")] * 3)
    with pytest.raises(jobs.Stuck):
        jobs.sim_to(pilot, quarter=4)
    assert "past the target" in str(pilot.stopped)          # a PilotStop, not a ValueError
    pilot = FakePilot([clock_frame("OT 4:00")] * 3)
    frame, got, _ = jobs.sim_to(pilot, quarter=5, stop_before_s=300)
    assert got == {"quarter": "OT", "seconds": 240}


def test_sim_to_stops_when_the_clock_is_unreadable_instead_of_reporting_success():
    pilot = FakePilot([clock_frame("CHI 0 CAR 0")] * 3)
    with pytest.raises(jobs.Stuck):
        jobs.sim_to(pilot, quarter=2)
    assert "clock is unreadable" in str(pilot.stopped)


def test_sim_to_never_takes_a_whole_drive_with_1_31_left(monkeypatch):
    """M-1284 E: 1:31 is below the drive budget, so it is one play per press, never a drive."""
    pressed = []
    q2 = clock_frame("2ND 1:31")
    inside = clock_frame("2ND 0:25")
    pilot = FakePilot([q2, inside, inside, inside])
    monkeypatch.setattr(jobs, "_supersim_jump",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (q2, "SIM_LIVE")))
    monkeypatch.setattr(jobs, "_supersim_press",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (q2, "SIM_LIVE")))
    jobs.sim_to(pilot, quarter=2)
    assert pressed == ["JUMP TO NEXT PLAY"]


def test_sim_to_stops_at_fast_speed_inside_the_play_window(monkeypatch):
    """M-1284 F: at FAST one press chained 1:27 to 0:45, so it presses nothing there."""
    pressed = []
    fast = clock_frame("2ND 1:00", "SPEED: FAST")
    pilot = FakePilot([fast] * 3)
    monkeypatch.setattr(jobs, "_supersim_press",
                        lambda pilot, label, timeout=None: (pressed.append(label) or (fast, "SIM_LIVE")))
    with pytest.raises(jobs.Stuck):
        jobs.sim_to(pilot, quarter=2)
    assert "SPEED: FAST" in str(pilot.stopped)
    assert pressed == []


# ------------------------------------------------- M-1284 M2: the dead-ball gate
class TickPilot(FakePilot):
    """A FakePilot whose clock moves with its sleeps, so a timeout is testable in no real time."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(float(seconds), 0.001)


def test_the_dead_ball_gate_returns_at_a_play_call_with_no_clock():
    """The real play-call frames carry no scorebug clock: the gate cannot be the clock (M-1284 M2)."""
    play_call = frame_with("COACH SUGGESTIONS", "FORMATION", "PLAYSHEETS")
    pilot = TickPilot([play_call])
    assert jobs._wait_dead_ball(pilot, timeout=30, poll=1) == "GAME_PLAY_CALL"
    assert pilot.t == 0.0 and pilot.keys == []


def test_the_first_play_pause_stops_at_once_instead_of_three_resumes(monkeypatch):
    """M-1267 (2): SUPER SIM is absent until a snap; resuming a play call that never advances is
    three seconds-free minutes of nothing. The job stops with the real cause and presses nothing."""
    pause = frame_with("RESUME", "CALL TIMEOUT", "STATS", "COACHING", "OPTIONS", "QUIT GAME", "1ST 11:00")
    pilot = TickPilot([pause], screen="PAUSE_MENU")
    with pytest.raises(jobs.Stuck):
        jobs._supersim_menu(pilot)
    assert "no play has run yet" in str(pilot.stopped)
    assert pilot.keys == []


def test_the_midplay_retry_counts_the_resumes_it_made(monkeypatch):
    """L4/M2: the message said 4 resumes for 3. Three Escapes, then "after 3 resumes"."""
    pause = frame_with("RESUME", "CALL TIMEOUT", "STATS", "COACHING", "OPTIONS", "QUIT GAME", "2ND 5:00")
    pilot = TickPilot([pause], screen="PAUSE_MENU")
    monkeypatch.setattr(jobs, "_wait_dead_ball", lambda pilot, **kw: "GAME_PLAY_CALL")
    with pytest.raises(jobs.Stuck):
        jobs._supersim_menu(pilot)
    assert pilot.keys.count("esc") == jobs.MIDPLAY_PAUSE_RETRIES
    assert f"after {jobs.MIDPLAY_PAUSE_RETRIES} resumes" in str(pilot.stopped)


# ------------------------------------------------- M-1284 M3: the recorder
def test_the_record_helper_uses_the_pilots_own_driver(monkeypatch):
    import types
    seen = {}

    def fake_capture(directory, seconds, should_stop=None, **kw):
        seen.update(kw)
        while not should_stop(0):
            time.sleep(0.01)
        return {"frames": 0, "seconds": 0, "error": None}

    monkeypatch.setattr(capture, "capture", fake_capture)
    pilot = FakePilot([frame_with("2ND 0:40")], run_dir="/tmp/opencode/fake-run")
    pilot.driver = types.SimpleNamespace(call=lambda cmd: {"ok": True})
    holder = jobs._record_during_hold(pilot, 5, 5)
    for _ in range(200):
        if seen:
            break
        time.sleep(0.01)
    holder["stop"].set()
    holder["thread"].join(timeout=5)
    assert seen["call"] == pilot.driver.call


def test_the_record_length_is_validated_before_anything_runs():
    for value, needle in ((0, "outside 1-"), (-5, "outside 1-"), (601, "outside 1-"),
                          (1.5, "whole seconds"), (True, "whole number")):
        assert needle in (jobs._record_seconds_refusal(value) or ""), value
    assert jobs._record_seconds_refusal(None) is None
    assert jobs._record_seconds_refusal(600) is None


def test_the_dead_ball_gate_also_returns_when_the_picture_stops_changing():
    """The hash is the cheap "did the play end?" reading (`framediff`); two equal hashes are a stop.

    The frame gives no clock (a live field whose scorebug OCR failed) and is no play-call row, so
    neither the clock nor `between_plays` can return: only the repeated picture can. The test
    fails if the hash step is missing, because the wait then runs its whole timeout.
    """
    first = frame_with("CBS", "MADDEN 27")
    first.hash = "aaa"
    again = frame_with("CBS", "MADDEN 27")
    again.hash = "aaa"
    pilot = TickPilot([first, first, again, again])
    assert jobs._wait_dead_ball(pilot, timeout=30, poll=1) == "GAME_PLAY_CALL"
    assert pilot.keys == []
    assert pilot.t == 1.0                      # one poll, not the 30 s timeout


# ------------------------------- audit-h4 L2: the real catalog against the real captures
CATALOG = load_catalog()
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def capture_frame(name):
    """A real Windows OCR capture as a driver `look` result (`pilot_sim/`, `visual_mod_check/`)."""
    data = json.loads((FIXTURES / name).read_text())
    return {"ok": True, "words": data["words"], "lines": data.get("lines"),
            "size": data.get("size"), "hash": data.get("hash")}


def without_supersim(frame):
    """The mid-play pause menu: the real between-plays capture minus its SUPER SIM row.

    No capture of the mid-play menu survives (each `drive.py` run restarted its step numbering and
    overwrote it), so this is the real frame with the one row that only exists between plays taken
    out — the case JR's rule is about.
    """
    out = dict(frame)
    out["words"] = [w for w in frame["words"] if "SUPER" not in w["text"].upper()]
    if frame.get("lines"):
        out["lines"] = [line for line in frame["lines"] if "SUPER" not in line.upper()]
    return out


class SimSeconds:
    """Fake seconds: the gate's waits must not spend real ones in a test."""

    t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(float(seconds), 0.001)


class Captures:
    """A driver replaying scripted captures, one per `look`; the last one repeats."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.keys = []

    def call(self, cmd):
        if cmd[0] == "look":
            out = cmd[cmd.index("--out") + 1]
            Path(out).write_bytes(b"png")
            data = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
            return dict(data, png=out)
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
        return {"ok": True}


def real_pilot(frames, highlight, tmp_path):
    """A real `Pilot` on the real catalog, fed scripted captures and one readable highlight.

    `highlight` is either a constant row name or a callable `(frame, labels, spec) -> row name`;
    R13's mid-play retry needs the dynamic form because SUPER SIM only exists between plays.
    """
    clock = SimSeconds()
    drv = Captures(frames)
    reader = highlight if callable(highlight) else (lambda frame, labels, spec: highlight)
    pilot = Pilot(CATALOG, tmp_path, driver=drv, sleep=clock.sleep, clock=clock,
                  highlight_reader=reader)
    return pilot, drv, clock


def super_sim_or_resume(frame, labels, spec):
    """R13's highlight reader: the between-plays pause shows SUPER SIM, the mid-play one doesn't."""
    return "SUPER SIM" if frame.has("SUPER SIM") else "RESUME"


def test_the_dead_ball_gate_resumes_out_of_a_mid_play_pause_menu_first(tmp_path):
    """jobs.py's PAUSE_MENU branch (M-1284 M1): a pause menu without the SUPER SIM row is a pause
    inside a play. Resume it, then wait for THAT play to end — never press Escape to hunt the row."""
    pause = without_supersim(capture_frame("pilot_sim/pause_with_super_sim.json"))
    pilot, drv, clock = real_pilot([pause, pause, capture_frame("pilot_sim/sim_live.json"),
                                    capture_frame("visual_mod_check/playcall_0004.json")],
                                   "RESUME", tmp_path)
    assert jobs._wait_dead_ball(pilot, timeout=30, poll=1) == "GAME_PLAY_CALL"
    assert drv.keys == ["up", "space"]          # pin RESUME, confirm RESUME: nothing else
    assert "esc" not in drv.keys                # the row is not hunted down with Escape
    assert clock.t < 30                         # the wait ended on the play call, not the timeout


def test_the_midplay_retry_against_the_real_captures(tmp_path):
    """The retry end to end, nothing mocked: the real live sim view, a pause with no SUPER SIM row
    (three looks, because the re-pause inside a live play must be read and resumed), the real play
    call, then the real between-plays pause and the real super-sim menu. The gate, the pin, the
    confirm and the waits all run against the real catalog.

    This is R13 (residuals-9909f1f G1). Between the mid-play pause and the play call there is no
    resume key: the frame `_wait_dead_ball` looks at first is still the pause menu, so its own
    PAUSE_MENU branch runs (`esc, up, space`), and only then does the play call arrive. The mutant
    that deletes the `_wait_dead_ball` retry call sends `esc, esc, esc, esc, up, space` instead.
    """
    pause = capture_frame("pilot_sim/pause_with_super_sim.json")
    no_row = without_supersim(pause)
    pilot, drv, clock = real_pilot([capture_frame("pilot_sim/sim_live.json"),
                                    no_row, no_row, no_row,
                                    capture_frame("pilot_sim/sim_live.json"),
                                    capture_frame("visual_mod_check/playcall_0004.json"),
                                    pause, pause,
                                    capture_frame("pilot_sim/sim_menu.json")],
                                   super_sim_or_resume, tmp_path)
    jobs._supersim_menu(pilot)
    assert pilot.screen == "SUPERSIM_MENU"
    assert drv.keys == ["esc", "up", "space", "esc", "up", "space"]


def test_sim_to_against_the_real_sim_live_capture(tmp_path):
    """G2 (residuals-9909f1f): `sim_to` on the real `sim_live.json` capture, no synthetic frames.

    The capture's clock reads 0:30 in Q2, already inside the 30 s window, so `sim_to` returns
    having pressed nothing. With the clock word changed to 1:00 the sim would need a small step,
    but the footer reads SPEED: FAST, so it refuses with the exact values audit-h4 measured.

    The capture itself has no `size` (a real `HudFranchiseNative` scorebug is 1920x1080), and the
    clock sits above the quarter word, so `extract_clock` only reads it through its vertical path.
    """
    live = capture_frame("pilot_sim/sim_live.json")
    live["size"] = [1920, 1080]
    pilot, drv, clock = real_pilot([live, live, live], "RESUME", tmp_path)
    frame, got, screen = jobs.sim_to(pilot, quarter=2)
    assert got == {"quarter": 2, "seconds": 30}
    assert drv.keys == []

    fast = dict(live)
    fast["words"] = [dict(w) for w in live["words"]]
    fast["lines"] = [l.replace("0:30", "1:00") for l in live["lines"]]
    for w in fast["words"]:
        if w["text"] == "0:30":
            w["text"] = "1:00"
    pilot2, drv2, _ = real_pilot([fast, fast, fast], "RESUME", tmp_path)
    with pytest.raises(jobs.Stuck) as e:
        jobs.sim_to(pilot2, quarter=2)
    assert "SPEED: FAST" in str(e.value.reason)
    assert "60s left in Q2" in str(e.value.reason)
    assert drv2.keys == []


def test_watch_game_refuses_an_occupied_record_clips_dir_before_the_pc_route(tmp_path):
    """capture recheck N1: `--record-seconds` with a `run_dir/clips` that already holds a burst is
    refused up front, so a live run does not drive the whole halftime route and then hold through
    the show with nothing recorded. The old run's frames must never be read as this run's."""
    clips = tmp_path / "clips" / "b000"
    clips.mkdir(parents=True)
    (clips / "frame_0000.jpg").write_bytes(b"old")
    pilot = FakePilot([], run_dir=str(tmp_path))
    out = jobs.watch_game(pilot, save="CAREER-TUNE-X", to="halftime", hold_seconds=5,
                          record_seconds=60, watcher=lambda: False)
    assert out["status"] == "refused"
    assert "clips" in out["why"] and "fresh --run-dir" in out["why"]
    assert pilot.keys == []                    # nothing pressed: the franchise was never loaded
    assert not (tmp_path / "steps").exists()   # no look ever ran
