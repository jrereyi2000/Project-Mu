"""The steering wiring in the pilot: the dead-ball gate, the crossing guard, the capture.

These are the job-level halves of `/steer` that used to be judgement calls in a board message:
`_wait_dead_ball` (resume and wait for THAT play to end), `sim_to`'s refusal to let a coarse sim
cross a quarter, and `_record_during_hold` (the capture a caller used to hand-roll).

Each fails on the parent, where the dead-ball waiter and `sim_to` do not exist and
`_record_during_hold` is absent.
"""
from __future__ import annotations

import threading
import time

import pytest

from tools.madden_pilot import capture, jobs
from tools.madden_pilot.screens import Frame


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
