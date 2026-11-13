"""Long driver captures: the 600 s cap, the wrapper timeout, and the burst chain.

JR, 2026-11-13: a segment worth inspecting does not fit in a 30 s burst (Madden's halftime show
runs over three minutes), so the cap rises to ten minutes and `capture.capture` chains bursts.

Each test here fails on the parent: the cap was 30 s in both the driver and `spike.py`, `win.call`
always timed out at 60 s, and there was no `capture` module at all.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.madden_pilot import capture, win

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------- the caps
def test_the_driver_cap_is_ten_minutes():
    """`win_agent.py` is Windows-only (win32api at import), so its constant is pinned from source."""
    source = (ROOT / "tools/madden_pilot/win_agent.py").read_text()
    found = re.search(r"^MAX_RECORD_S = (\d+)$", source, re.MULTILINE)
    assert found, "MAX_RECORD_S is not a plain module constant any more"
    assert int(found.group(1)) == 600
    assert win.MAX_RECORD_S == 600 == capture.MAX_TOTAL_S


def test_the_spike_brief_may_ask_for_a_long_clip():
    from tools.madden_pilot import spike

    assert spike.MAX_RECORD_S == 600
    assert spike.MAX_RECORD_FPS == 10


# --------------------------------------------------------------- the wrapper timeout
def test_a_record_burst_gets_a_timeout_from_its_own_seconds():
    """The 60 s default killed any burst longer than a minute; a capture must not be cut off."""
    cmd = ["record", "--title", "Madden NFL 27", "--dir", "/tmp/x", "--seconds", "600", "--fps", "5"]
    assert win.record_seconds(cmd) == 600
    assert win.timeout_for(cmd) == 600 + win.RECORD_TIMEOUT_SLACK_S
    assert win.timeout_for(["record", "--seconds", "30"]) == 60          # never below the default
    assert win.timeout_for(["look", "--title", "Madden NFL 27"]) == 60   # other commands unchanged
    assert win.timeout_for(cmd, timeout=5) == 5                          # a caller still wins


def test_call_passes_the_derived_timeout_to_the_subprocess(monkeypatch, tmp_path):
    seen = {}

    class Done:
        returncode = 0
        stdout = '{"ok": true, "frames": 3}'
        stderr = ""

    def fake_run(argv, **kw):
        seen.update(kw)
        return Done()

    monkeypatch.setattr(win.subprocess, "run", fake_run)
    monkeypatch.setattr(win, "python_path", lambda: __file__)            # any existing file
    win.call(["record", "--dir", str(tmp_path), "--seconds", "300", "--fps", "5"])
    assert seen["timeout"] == 300 + win.RECORD_TIMEOUT_SLACK_S


# --------------------------------------------------------------- the chain
def _fake_driver(root: Path, frames_per_burst: int = 3, fail_on: int | None = None):
    calls = []

    def call(cmd):
        index = len(calls)
        calls.append(list(cmd))
        if fail_on is not None and index == fail_on:
            raise win.WinError("record failed: abort")
        out = Path(cmd[cmd.index("--dir") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for i in range(frames_per_burst):
            (out / f"frame_{i:04d}.jpg").write_bytes(b"jpeg")
        return {"ok": True, "frames": frames_per_burst}

    return call, calls


def test_a_ten_minute_capture_is_twenty_thirty_second_bursts(tmp_path):
    call, calls = _fake_driver(tmp_path)
    result = capture.capture(tmp_path / "clips", seconds=600, fps=5, width=960, call=call)
    assert result["bursts"] == 20
    assert result["seconds"] == 600
    assert result["frames"] == 60
    assert [c[c.index("--seconds") + 1] for c in calls] == ["30"] * 20
    assert result["error"] is None
    assert Path(result["first"]).name == "frame_0000.jpg"
    assert Path(result["last"]).parent.name == "b019"


def test_the_remainder_is_its_own_shorter_burst(tmp_path):
    call, calls = _fake_driver(tmp_path)
    result = capture.capture(tmp_path / "clips", seconds=75, call=call)
    assert [c[c.index("--seconds") + 1] for c in calls] == ["30", "30", "15"]
    assert result["bursts"] == 3


def test_a_long_capture_can_request_a_single_held_burst(tmp_path):
    call, calls = _fake_driver(tmp_path)
    capture.capture(tmp_path / "clips", seconds=600, burst_s=600, call=call)
    assert [c[c.index("--seconds") + 1] for c in calls] == ["600"]


def test_a_failed_burst_keeps_the_frames_already_written(tmp_path):
    call, _ = _fake_driver(tmp_path, fail_on=2)
    result = capture.capture(tmp_path / "clips", seconds=120, call=call)
    assert result["bursts"] == 2
    assert result["frames"] == 6
    assert result["error"] and "WinError" in result["error"]


def test_should_stop_cuts_a_capture_early(tmp_path):
    call, calls = _fake_driver(tmp_path)
    result = capture.capture(tmp_path / "clips", seconds=600, call=call,
                             should_stop=lambda bursts: bursts >= 3)
    assert len(calls) == 3 and result["seconds"] == 90


def test_the_capture_refuses_a_length_off_the_scale(tmp_path):
    call, calls = _fake_driver(tmp_path)
    for bad in (0, 601, -5):
        with pytest.raises(ValueError):
            capture.capture(tmp_path / "clips", seconds=bad, call=call)
    with pytest.raises(ValueError):
        capture.capture(tmp_path / "clips", seconds=30, fps=11, call=call)
    assert calls == []


def test_frames_walk_the_bursts_in_time_order(tmp_path):
    call, _ = _fake_driver(tmp_path, frames_per_burst=2)
    capture.capture(tmp_path / "clips", seconds=90, call=call)
    names = [p.parent.name + "/" + p.name for p in capture.frames(tmp_path / "clips")]
    assert names == ["b000/frame_0000.jpg", "b000/frame_0001.jpg",
                     "b001/frame_0000.jpg", "b001/frame_0001.jpg",
                     "b002/frame_0000.jpg", "b002/frame_0001.jpg"]
    assert capture.newest_burst(tmp_path / "clips").name == "b002"
    assert capture.total_bytes(tmp_path / "clips") == 6 * len(b"jpeg")
