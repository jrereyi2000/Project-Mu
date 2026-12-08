"""Offline tests for the Madden pilot Windows driver (tools/madden_pilot/win.py, win_agent.py).

The modules are loaded by file path (tools/madden_pilot/__init__.py belongs to another unit), and
win_agent's Windows-only modules are stubbed in sys.modules. No Windows, no Madden, no database.
"""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import stat
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

PILOT = Path(__file__).resolve().parents[1] / "tools" / "madden_pilot"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- win.call

FAKE_PY = """#!{exe}
import json, sys, time
args = sys.argv[1:]
mode = ""
for value in args[1:]:
    if value in ("fail", "exit3", "nojson", "sleep"):
        mode = value
if mode == "fail":
    print(json.dumps({{"ok": False, "error": "nope"}})); sys.exit(1)
elif mode == "exit3":
    print(json.dumps({{"ok": True}})); sys.exit(3)
elif mode == "nojson":
    print("hello")
elif mode == "sleep":
    time.sleep(10)
else:
    print("some native library noise")
    print(json.dumps({{"ok": True, "argv": args}}))
"""

FAKE_WSLPATH = """#!/bin/sh
# fake `wslpath -w PATH`: C:\\fake + the path with backslashes
p="$2"
printf 'C:\\\\fake%s\\n' "$(printf '%s' "$p" | tr '/' '\\\\')"
"""


def _executable(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture
def win(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    _executable(bindir / "wslpath", FAKE_WSLPATH)
    py = _executable(tmp_path / "python.exe", FAKE_PY.format(exe=sys.executable))
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("MU_WIN_PYTHON", str(py))
    # A FAKE Windows interpreter, declared: without this the suite-wide guard refuses every `win.call`
    # from a test, and `kill`/`run` are refused even with it (audit-11 M-1440/M-1442 F1).
    monkeypatch.setenv("MU_ALLOW_WIN_IN_TESTS", "1")
    # The daemon is opt-in in this file (a daemon test sets it back to 1): a test that only wants the
    # one-shot path must not spend `DAEMON_START_S` trying to start an agent. Both state files are
    # pointed at paths that do not exist, so nothing on the box can answer.
    monkeypatch.setenv("MU_PILOT_DAEMON", "0")
    monkeypatch.setenv("MU_PILOT_DAEMON_STATE", str(tmp_path / "no-daemon-state.json"))
    monkeypatch.setenv("MU_SEAT2_STATE", str(tmp_path / "no-seat2-state.json"))
    monkeypatch.delenv("MU_PILOT_SEAT_URL", raising=False)
    monkeypatch.delenv("MU_PILOT_LOCAL", raising=False)
    return _load("madden_pilot_win_under_test", PILOT / "win.py")


def test_call_converts_paths_and_parses_last_json_line(win, tmp_path):
    out = tmp_path / "shots" / "new.png"  # parent doesn't exist yet
    res = win.call(["echo", "--title", "Madden NFL 27", "--out", str(out), "--ocr",
                    "--small", tmp_path / "s.png", "--args", "/not/a/path", "-x"])
    argv = res["argv"]
    assert argv[0] == win.to_windows_path(win.AGENT)
    assert argv[0].startswith("C:\\fake\\") and argv[0].endswith("\\win_agent.py")
    assert argv[1:4] == ["echo", "--title", "Madden NFL 27"]
    assert argv[4] == "--out"
    assert argv[5] == "C:\\fake" + str(tmp_path).replace("/", "\\") + "\\shots\\new.png"
    assert argv[6] == "--ocr"
    assert argv[7:9] == ["--small", "C:\\fake" + str(tmp_path / "s.png").replace("/", "\\")]
    assert argv[9:] == ["--args", "/not/a/path", "-x"]  # passed to the started process untouched


def test_windows_paths_pass_through(win):
    assert win.convert_args(["run", "--exe", r"C:\Games\Madden27.exe"]) == ["run", "--exe", r"C:\Games\Madden27.exe"]


def test_convert_args_converts_dir(win, tmp_path):
    out = tmp_path / "clips" / "001"
    args = win.convert_args(["record", "--title", "Madden", "--dir", str(out),
                             "--seconds", "5", "--fps", "2"])
    assert args == ["record", "--title", "Madden", "--dir",
                    "C:\\fake" + str(out).replace("/", "\\"), "--seconds", "5", "--fps", "2"]


def test_ok_false_raises_with_result(win):
    with pytest.raises(win.WinError, match="nope") as e:
        win.call(["fail"])
    assert e.value.result == {"ok": False, "error": "nope"}


def test_nonzero_exit_raises(win):
    with pytest.raises(win.WinError, match="exited 3"):
        win.call(["exit3"])


def test_no_json_raises(win):
    with pytest.raises(win.WinError, match="no JSON"):
        win.call(["nojson"])


def test_timeout_raises(win):
    with pytest.raises(win.WinError, match="timed out"):
        win.call(["sleep"], timeout=0.5)


@pytest.mark.parametrize("value", ["inf", "-inf", "nan", "-5", "0"])
def test_timeout_ignores_a_non_finite_or_non_positive_seconds(win, value):
    """`--seconds inf` must not disable the subprocess timeout."""
    assert win.record_seconds(["record", "--seconds", value]) is None
    assert win.record_seconds(["record", "--seconds=" + value]) is None
    assert win.timeout_for(["record", "--seconds", value]) == win.DEFAULT_TIMEOUT_S


def test_missing_interpreter_raises(win, tmp_path, monkeypatch):
    monkeypatch.setenv("MU_WIN_PYTHON", str(tmp_path / "nope" / "python.exe"))
    with pytest.raises(win.WinError, match="not found"):
        win.call(["windows"])


def test_default_interpreter(win, monkeypatch):
    monkeypatch.delenv("MU_WIN_PYTHON")
    assert win.python_path() == "/mnt/c/Madden27Modding/MuPilot/venv/Scripts/python.exe"


# ---------------------------------------------- the WSL interop flake (WSL_VSOCK_INTEROP.md §5.3)
INTEROP_STDERR = ("<3>WSL (12345 - relay) ERROR: CreateProcessCommon:559: execvpe(/bin/true) failed: "
                  "No such file or directory\n<3>WSL (12345) ERROR: UtilAcceptVsock:281: "
                  "accept4 failed 110")


class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


@pytest.fixture
def fake_run(win, monkeypatch):
    """A fake `subprocess.run` that walks `script` (one _Proc per call) and records every call."""
    calls = []
    sleeps = []
    # The wrapper converts its own agent path before running anything; pin that so the fake sees
    # only the win_agent calls this test is about.
    monkeypatch.setattr(win, "to_windows_path", lambda path: "C:\\fake\\" + str(path).rsplit("/", 1)[-1])

    def install(script):
        def run(argv, **_kw):
            calls.append(argv)
            item = script[min(len(calls) - 1, len(script) - 1)]
            if isinstance(item, Exception):
                raise item
            return item
        monkeypatch.setattr(win.subprocess, "run", run)
        monkeypatch.setattr(win.time, "sleep", sleeps.append)
        return calls, sleeps

    return install


def test_an_interop_failure_on_a_read_is_retried_and_succeeds(win, fake_run):
    """`accept4 failed 110` with no JSON is WSL's relay, not the command: a `look` changes nothing by
    running twice, so it is sent again after the backoff and its result is returned."""
    calls, sleeps = fake_run([_Proc(stderr=INTEROP_STDERR, returncode=1),
                              _Proc(stdout=json.dumps({"ok": True, "windows": []}))])
    out = win.call(["look", "--title", "Madden NFL 27"])
    assert out == {"ok": True, "windows": []}
    assert len(calls) == 2 and sleeps == [win.RETRY_BACKOFF_S]


@pytest.mark.parametrize("verb", ["key", "run", "record", "echo"])
def test_an_interop_failure_on_a_key_a_launch_or_a_record_is_never_retried(win, fake_run, verb):
    """A press may already have happened and a `run` may already have launched: a retry could
    double-press or double-launch (the doc's idempotency rule). `record` would overwrite frames."""
    if verb in win.TEST_FORBIDDEN_VERBS:
        pytest.skip(f"{verb} is refused inside a test before any fake run")
    calls, sleeps = fake_run([_Proc(stderr=INTEROP_STDERR, returncode=1)])
    with pytest.raises(win.WinError, match="no JSON") as error:
        win.call([verb])
    assert len(calls) == 1 and sleeps == []
    assert error.value.interop is True


def test_a_key_is_never_retried_even_though_a_read_is(win, fake_run):
    calls, sleeps = fake_run([_Proc(stderr=INTEROP_STDERR, returncode=1),
                              _Proc(stdout=json.dumps({"ok": True}))])
    with pytest.raises(win.WinError, match="accept4 failed 110"):
        win.call(["key", "--key", "space"])
    assert len(calls) == 1 and sleeps == []


def test_the_retry_is_bounded_and_hands_back_the_last_error(win, fake_run):
    calls, sleeps = fake_run([_Proc(stderr=INTEROP_STDERR, returncode=1)])
    with pytest.raises(win.WinError, match="no JSON"):
        win.call(["windows"])
    assert len(calls) == win.RETRY_ATTEMPTS
    assert len(sleeps) == win.RETRY_ATTEMPTS - 1


def test_a_plain_no_json_failure_is_not_retried(win, fake_run):
    """A broken agent is not the interop relay: only the marker's own failure class is retried."""
    calls, sleeps = fake_run([_Proc(stdout="hello", returncode=1)])
    with pytest.raises(win.WinError, match="no JSON"):
        win.call(["look", "--mode", "nojson"])
    assert len(calls) == 1 and sleeps == []


def test_only_the_idempotent_verbs_are_retryable(win):
    for verb in ("windows", "focus", "look", "kill"):
        assert win.retryable([verb]) is True
    for verb in ("key", "run", "record", "step-do", ""):
        assert win.retryable([verb]) is False


def test_a_retry_stays_inside_the_call_s_own_deadline(win, fake_run, monkeypatch):
    """The retry may not outlive the step: once the call's budget is spent, the last error goes back
    instead of another attempt."""
    clock = {"now": 0.0}
    calls = []
    monkeypatch.setattr(win.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(win.time, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))
    def run(argv, **_kw):
        calls.append(argv)
        clock["now"] += 20.0                     # each relay failure costs its measured ~10-20 s
        return _Proc(stderr=INTEROP_STDERR, returncode=1)
    monkeypatch.setattr(win.subprocess, "run", run)
    with pytest.raises(win.WinError, match="no JSON"):
        win.call(["look"], timeout=30)
    assert len(calls) < win.RETRY_ATTEMPTS        # the deadline, not the attempt count, ended it


# ---------------------------------------------------------------- the test interlock (audit-11 F1)
def test_a_test_can_never_kill_or_start_madden(win, monkeypatch):
    """Not even with the opt-in: ending or starting the live game is never a test's business."""
    monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
    for cmd in (["kill", "--name", "Madden27.exe"],
                ["kill", "--name", "Madden27.exe", "--graceful"],
                ["run", "--exe", "C:\\Games\\Madden27.exe", "--args", "-launch"]):
        with pytest.raises(win.WinError, match="from inside a test"):
            win.call(cmd)


def test_a_test_needs_the_opt_in_before_any_command_reaches_the_pc(win, monkeypatch):
    """A fake interpreter is a deliberate choice; reaching the real PC by accident is not."""
    monkeypatch.delenv(win.ALLOW_IN_TESTS_ENV)
    with pytest.raises(win.WinError, match="live PC"):
        win.call(["windows"])
    assert win.under_test() is True
    monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
    assert win.call(["echo"])["ok"] is True


# ---------------------------------------------------------------- win_agent (Windows modules stubbed)

@pytest.fixture
def agent(monkeypatch):
    win32api = types.ModuleType("win32api")
    win32api.GetCursorPos = lambda: (500, 500)
    win32api.GetSystemMetrics = lambda i: 0
    win32api.keybd_event = lambda *a: None
    win32con = types.ModuleType("win32con")
    win32con.GWL_STYLE = -16
    win32con.SW_RESTORE = 9
    win32con.SW_SHOW = 5
    for name, mod in {"win32api": win32api, "win32con": win32con,
                      "win32gui": types.ModuleType("win32gui"),
                      "win32process": types.ModuleType("win32process")}.items():
        monkeypatch.setitem(sys.modules, name, mod)
    mod = _load("madden_pilot_win_agent_under_test", PILOT / "win_agent.py")
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    return mod


def _window(foreground=True, elevated=False):
    return {"hwnd": 7, "title": "Madden NFL 27", "pid": 1, "exe": "Madden27.exe", "rect": [0, 0, 2560, 1440],
            "foreground": foreground, "minimized": not foreground, "elevated": elevated, "style": "0x14000000"}


def _run(agent, capsys, argv):
    code = agent.main(argv)
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _fast_wait(agent, monkeypatch):
    """Fake agent clock: each sleep jumps 10 s, so ensure_foreground's 20 s wait ends at once."""
    clock = {"now": 0.0}
    monkeypatch.setattr(agent, "time", types.SimpleNamespace(
        sleep=lambda s: clock.__setitem__("now", clock["now"] + 10.0),
        monotonic=lambda: clock["now"]))


def test_keys_map(agent):
    required = ["up", "down", "left", "right", "space", "backspace", "enter", "esc", "tab",
                "pgup", "pgdn", "lshift", "lctrl"]
    required += [chr(c) for c in range(ord("a"), ord("z") + 1)]
    required += [str(d) for d in range(10)] + [f"f{n}" for n in range(1, 13)]
    assert sorted(agent.KEYS) == sorted(required)
    extended = {n for n, (_, ext) in agent.KEYS.items() if ext}
    assert extended == {"up", "down", "left", "right", "pgup", "pgdn"}
    codes = [sc for sc, _ in agent.KEYS.values()]
    assert len(codes) == len(set(codes))
    spot = {"up": 0x48, "down": 0x50, "left": 0x4B, "right": 0x4D, "space": 0x39, "backspace": 0x0E,
            "enter": 0x1C, "esc": 0x01, "tab": 0x0F, "a": 0x1E, "e": 0x12, "q": 0x10, "z": 0x2C, "c": 0x2E,
            "1": 0x02, "9": 0x0A, "0": 0x0B, "f1": 0x3B, "f10": 0x44, "f11": 0x57, "f12": 0x58,
            "pgup": 0x49, "pgdn": 0x51, "lshift": 0x2A, "lctrl": 0x1D}
    assert {n: agent.KEYS[n][0] for n in spot} == spot


@pytest.mark.parametrize("name", ["Madden27.exe", "madden27.EXE", "MMCModManager.exe", "mmcmodmanager.exe",
                                  "EALaunchHelper.exe", "ealaunchhelper.exe", "EALauncher.exe",
                                  "EADesktop.exe", "eadesktop.EXE"])
def test_kill_allow_list_accepts(agent, name):
    assert agent.check_kill_allowed(name).lower() == name.lower()


# `EADesktop.exe` moved from this list to the allowed one on JR's word (2026-11-19): the splash
# dismissal kills the three EA processes once `Madden27.exe` exists. The anti-cheat launcher, the
# service and everything else are still refused — a wider list is a bigger blast radius.
@pytest.mark.parametrize("name", ["notepad.exe", "explorer.exe", "Madden27.exe.bak", "Madden27",
                                  "EAAntiCheat.GameServiceLauncher.exe", "EABackgroundService.exe",
                                  "EACefSubProcess.exe", "python.exe", ""])
def test_kill_refuses_other_exes(agent, capsys, monkeypatch, name):
    with pytest.raises(agent.AgentError):
        agent.check_kill_allowed(name)

    def boom(*a, **k):
        raise AssertionError("must not run any process")

    monkeypatch.setattr(agent.subprocess, "run", boom)
    code, res = _run(agent, capsys, ["kill", "--name", name])
    assert code == 1 and res["ok"] is False and "refusing" in res["error"]


@pytest.fixture
def keyrig(agent, monkeypatch):
    """Mocks the window/focus/input layer; records presses and focus attempts."""
    state = {"foreground": True, "refocus_works": True, "corner": False, "elevated": False,
             "sent": [], "focus_calls": 0}

    def find_window(title_re):
        w = _window(state["foreground"], state["elevated"])
        if w["elevated"] is not False:
            raise agent.AgentError("refusing window: elevated", window=w)
        return w

    def focus_window(hwnd):
        state["focus_calls"] += 1
        if state["refocus_works"]:
            state["foreground"] = True
        return state["foreground"]

    monkeypatch.setattr(agent, "find_window", find_window)
    monkeypatch.setattr(agent, "focus_window", focus_window)
    monkeypatch.setattr(agent, "in_abort_corner", lambda: state["corner"])
    monkeypatch.setattr(agent, "send_scan", lambda name, hold: state["sent"].append((name, hold)))
    return state


def test_key_sends_when_foreground(agent, capsys, keyrig):
    code, res = _run(agent, capsys, ["key", "--name", "Down", "--times", "3", "--hold", "0.1"])
    assert code == 0 and res == {"ok": True, "name": "down", "sent": 3}
    assert keyrig["sent"] == [("down", 0.1)] * 3
    assert keyrig["focus_calls"] == 0


def test_key_refocuses_then_sends(agent, capsys, keyrig):
    keyrig["foreground"] = False
    code, res = _run(agent, capsys, ["key", "--name", "space"])
    assert code == 0 and res["ok"] is True
    assert keyrig["focus_calls"] == 1 and keyrig["sent"] == [("space", 0.08)]


def test_key_refuses_when_still_not_foreground(agent, capsys, keyrig, monkeypatch):
    keyrig["foreground"] = False
    keyrig["refocus_works"] = False
    _fast_wait(agent, monkeypatch)
    code, res = _run(agent, capsys, ["key", "--name", "space"])
    assert code == 1 and res["ok"] is False and "foreground" in res["error"]
    assert res["sent"] == 0
    assert keyrig["focus_calls"] >= 2 and keyrig["sent"] == []  # retries until the wait is over


def test_key_refuses_in_abort_corner(agent, capsys, keyrig):
    keyrig["corner"] = True
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and res["ok"] is False and res.get("aborted") is True
    assert keyrig["sent"] == [] and keyrig["focus_calls"] == 0


def test_key_checks_before_every_press(agent, capsys, keyrig, monkeypatch):
    def send(name, hold):
        keyrig["sent"].append(name)
        if len(keyrig["sent"]) == 2:
            keyrig["corner"] = True  # JR moves the mouse to the corner mid-run

    monkeypatch.setattr(agent, "send_scan", send)
    code, res = _run(agent, capsys, ["key", "--name", "down", "--times", "5"])
    assert code == 1 and res["sent"] == 2 and keyrig["sent"] == ["down", "down"]


def test_key_refuses_elevated_window(agent, capsys, keyrig):
    keyrig["elevated"] = True
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and "elevated" in res["error"] and keyrig["sent"] == []


def test_key_rejects_unknown_key_and_bad_counts(agent, capsys, keyrig):
    assert _run(agent, capsys, ["key", "--name", "f13"])[1]["ok"] is False
    assert _run(agent, capsys, ["key", "--name", "down", "--times", "0"])[1]["ok"] is False
    assert _run(agent, capsys, ["key", "--name", "down", "--hold", "60"])[1]["ok"] is False
    assert keyrig["sent"] == []


@pytest.mark.parametrize("elevated", [True, None])
def test_find_window_refuses_elevated_or_unknown(agent, monkeypatch, elevated):
    monkeypatch.setattr(agent, "list_windows", lambda t: [_window(elevated=elevated)])
    with pytest.raises(agent.AgentError, match="elevated"):
        agent.find_window("Madden")


def test_find_window_prefers_madden_exe(agent, monkeypatch):
    term = {**_window(), "hwnd": 9, "exe": "WindowsTerminal.exe", "title": "...\\Madden NFL 27\\x.exe"}
    monkeypatch.setattr(agent, "list_windows", lambda t: [term, _window()])
    assert agent.find_window("Madden NFL 27")["hwnd"] == 7


def test_look_refuses_when_not_foreground(agent, capsys, keyrig, monkeypatch, tmp_path):
    keyrig["foreground"] = False
    keyrig["refocus_works"] = False
    _fast_wait(agent, monkeypatch)
    monkeypatch.setattr(agent, "capture", lambda *a: (_ for _ in ()).throw(AssertionError("no capture")))
    code, res = _run(agent, capsys, ["look", "--title", "Madden", "--out", str(tmp_path / "x.png")])
    assert code == 1 and res["ok"] is False and keyrig["focus_calls"] >= 2


@pytest.mark.parametrize("pos,virtual,expected", [
    ((0, 0), (0, 0), True), ((5, 5), (0, 0), True), ((6, 0), (0, 0), False), ((500, 500), (0, 0), False),
    ((-1918, 3), (-1920, 0), True), ((-1900, 3), (-1920, 0), False),
])
def test_abort_corner(agent, monkeypatch, pos, virtual, expected):
    monkeypatch.setattr(agent.win32api, "GetCursorPos", lambda: pos)
    monkeypatch.setattr(agent.win32api, "GetSystemMetrics", lambda i: {76: virtual[0], 77: virtual[1]}[i])
    assert agent.in_abort_corner() is expected


# ---------------------------------------------------------------- win_agent record

def _fake_mss(monkeypatch, size=(1600, 900), on_grab=None):
    """Install a fake ``mss`` module. Returns the grab regions; ``on_grab(n)`` runs after each."""
    grabs = []

    class Session:
        def grab(self, region):
            grabs.append(region)
            if on_grab:
                on_grab(len(grabs))
            im = Image.new("RGB", size, (10, 80, 140))
            return types.SimpleNamespace(size=size, bgra=im.tobytes("raw", "BGRX"))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    mod = types.ModuleType("mss")
    mod.mss = Session
    monkeypatch.setitem(sys.modules, "mss", mod)
    return grabs


@pytest.mark.parametrize("value", ["0", "601"])
def test_record_refuses_bad_seconds(agent, capsys, keyrig, value):
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", "D",
                                     "--seconds", value, "--fps", "5"])
    assert code == 1 and res["ok"] is False and "--seconds" in res["error"]


def test_record_accepts_the_ten_minute_boundary(agent, capsys, keyrig, monkeypatch, tmp_path):
    """600 s is inside MAX_RECORD_S; the run gets past validation and stops on the abort gesture."""
    _fake_mss(monkeypatch, on_grab=lambda n: keyrig.__setitem__("corner", True))
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", str(tmp_path / "clip"),
                                     "--seconds", "600", "--fps", "1"])
    assert code == 1 and res["ok"] is False and res.get("aborted") is True
    assert res["frames"] == 1 and "seconds" not in res["error"]


def test_record_refuses_non_numeric_seconds(agent, capsys):
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", "D",
                                     "--seconds", "soon", "--fps", "5"])
    assert code == 2 and res["ok"] is False


@pytest.mark.parametrize("value", ["0", "11"])
def test_record_refuses_bad_fps(agent, capsys, keyrig, value):
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", "D",
                                     "--seconds", "1", "--fps", value])
    assert code == 1 and res["ok"] is False and "--fps" in res["error"]


def test_record_writes_expected_jpegs(agent, capsys, keyrig, monkeypatch, tmp_path):
    grabs = _fake_mss(monkeypatch)
    out = tmp_path / "clip"
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", str(out),
                                     "--seconds", "1", "--fps", "3", "--width", "320"])
    assert code == 0 and res["ok"] is True
    assert res["dir"] == str(out) and res["frames"] == 3
    assert res["size"] == [320, 180]
    assert isinstance(res["fps_actual"], float) and res["fps_actual"] > 0
    files = sorted(out.glob("frame_*.jpg"))
    assert [f.name for f in files] == ["frame_0000.jpg", "frame_0001.jpg", "frame_0002.jpg"]
    for f in files:
        with Image.open(f) as im:
            assert im.format == "JPEG" and im.size == (320, 180)
    assert grabs == [{"left": 0, "top": 0, "width": 2560, "height": 1440}] * 3


def test_record_refocuses_before_grabbing(agent, capsys, keyrig, monkeypatch, tmp_path):
    keyrig["foreground"] = False
    _fake_mss(monkeypatch)
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", str(tmp_path / "clip"),
                                     "--seconds", "1", "--fps", "1"])
    assert code == 0 and res["frames"] == 1 and keyrig["focus_calls"] == 1


def test_record_aborts_partway(agent, capsys, keyrig, monkeypatch, tmp_path):
    grabs = _fake_mss(monkeypatch, on_grab=lambda n: keyrig.__setitem__("corner", n >= 2))
    out = tmp_path / "clip"
    code, res = _run(agent, capsys, ["record", "--title", "Madden", "--dir", str(out),
                                     "--seconds", "2", "--fps", "5"])
    assert code == 1 and res["ok"] is False and res.get("aborted") is True
    assert res["frames"] == 2 and res["dir"] == str(out)
    assert [f.name for f in sorted(out.glob("frame_*.jpg"))] == ["frame_0000.jpg", "frame_0001.jpg"]
    assert len(grabs) == 2


def test_find_window_ignores_the_elevated_mod_manager(agent, monkeypatch):
    """The manager's title embeds the game's name and is elevated under the launch task: it is not
    the game, so the caller reads "no window yet" and keeps waiting (P4-06, 2026-11-13)."""
    mgr = {**_window(), "hwnd": 11, "title": "Frosty Mod Manager: MMC Edition - 1.1.0.7 (Madden NFL 27\u2122)",
           "exe": "MMCModManager.exe", "elevated": True}
    monkeypatch.setattr(agent, "list_windows", lambda t: [mgr])
    with pytest.raises(agent.AgentError, match="no window matches"):
        agent.find_window("Madden NFL 27")


# ---------------------------------------------------------------- the vanished window (P4-06)

def _clock(agent, monkeypatch, step=0.25):
    """A fake agent clock: each sleep advances it by `step` seconds."""
    clock = {"now": 0.0}
    monkeypatch.setattr(agent, "time", types.SimpleNamespace(
        sleep=lambda s: clock.__setitem__("now", clock["now"] + step),
        monotonic=lambda: clock["now"]))
    return clock


@pytest.fixture
def vanish(agent, monkeypatch):
    """A driver whose window can be missing for a while: nothing is sent, nothing is enumerated."""
    state = {"missing_until": 0.0, "calls": 0, "sent": [], "raised": 0, "showed": []}
    clock = _clock(agent, monkeypatch)

    def find_window(title_re):
        state["calls"] += 1
        if clock["now"] < state["missing_until"]:
            raise agent.AgentError(f"no window matches {title_re!r}", window_missing=True)
        return _window()

    monkeypatch.setattr(agent, "find_window", find_window)
    monkeypatch.setattr(agent, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(agent, "send_scan", lambda name, hold: state["sent"].append(name))
    monkeypatch.setattr(agent, "in_abort_corner", lambda: False)
    monkeypatch.setattr(agent, "raise_window",
                        lambda title_re: state.__setitem__("raised", state["raised"] + 1))
    state["clock"] = clock
    return state


def test_key_retries_a_press_whose_window_vanished(agent, capsys, vanish):
    """The P4-06 failure: the press found no window, the window was back a moment later. One retry
    of an *unsent* press carries it, and the run says how many retries it needed."""
    vanish["missing_until"] = 1.6          # one 1.5 s wait runs out, the next attempt finds it
    code, res = _run(agent, capsys, ["key", "--name", "down", "--times", "2"])
    assert code == 0
    assert res == {"ok": True, "name": "down", "sent": 2, "window_retries": 1}
    assert vanish["sent"] == ["down", "down"]       # one press per requested press, no double
    assert vanish["raised"] == 2                    # one hidden-window sweep per attempt
    assert vanish["clock"]["now"] == 2.0            # one exhausted wait, one short one, the gap


def test_key_hands_back_exactly_as_before_when_the_window_stays_away(agent, capsys, vanish):
    """Never unbounded: the same error as before the retry, after a small, fixed number of tries."""
    vanish["missing_until"] = 1e9
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and res["ok"] is False
    assert res["error"] == "not sending 'down': no window matches '^Madden NFL 27$'"
    assert res["sent"] == 0 and vanish["sent"] == []
    assert res["window_retries"] == agent.KEY_WINDOW_ATTEMPTS - 1
    assert vanish["raised"] == agent.KEY_WINDOW_ATTEMPTS        # one sweep per attempt, no more
    assert vanish["clock"]["now"] == agent.WINDOW_RETRY_S * agent.KEY_WINDOW_ATTEMPTS
    assert vanish["calls"] <= 40


def test_key_does_not_retry_any_other_refusal(agent, capsys, monkeypatch):
    """An abort or an elevated window is the caller's answer, not something to wait out."""
    calls = {"n": 0, "raised": 0, "sent": []}

    def elevated(title_re):
        calls["n"] += 1
        raise agent.AgentError("refusing window: elevated", window=_window(elevated=True))

    monkeypatch.setattr(agent, "find_window", elevated)
    monkeypatch.setattr(agent, "raise_window", lambda t: calls.__setitem__("raised", calls["raised"] + 1))
    monkeypatch.setattr(agent, "in_abort_corner", lambda: False)
    monkeypatch.setattr(agent, "send_scan", lambda n, h: calls["sent"].append(n))
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and "elevated" in res["error"] and res["sent"] == 0
    assert calls == {"n": 1, "raised": 0, "sent": []}          # no retry, no window sweep


def test_wait_for_window_raises_the_same_error_after_its_budget(agent, monkeypatch):
    state = {"calls": 0}

    def missing(title_re):
        state["calls"] += 1
        raise agent.AgentError(f"no window matches {title_re!r}", window_missing=True)

    monkeypatch.setattr(agent, "find_window", missing)
    monkeypatch.setattr(agent, "raise_window", lambda t: None)
    _clock(agent, monkeypatch, step=0.5)
    with pytest.raises(agent.AgentError, match="no window matches"):
        agent.wait_for_window("x", wait_s=1.0)
    assert state["calls"] == 3                     # 0.0 s, 0.5 s, 1.0 s — then out
    with pytest.raises(agent.AgentError, match="no window matches"):
        agent.wait_for_window("x", wait_s=0)       # no budget still looks once
    assert state["calls"] == 4


def test_hidden_windows_lists_only_the_games_hidden_windows(agent, monkeypatch):
    """A game window hidden with SW_HIDE is invisible to `list_windows`; it is still ours to re-show.
    Another program's hidden window that carries the game's name in its title is not."""
    frames = {5: ("Madden NFL 27", False), 6: ("Frosty Mod Manager (Madden NFL 27\u2122)", False),
              7: ("Madden NFL 27", True), 8: ("", False)}
    monkeypatch.setattr(agent.win32gui, "EnumWindows",
                        lambda cb, arg: [cb(h, arg) for h in frames], raising=False)
    monkeypatch.setattr(agent.win32gui, "GetWindowText", lambda h: frames[h][0], raising=False)
    monkeypatch.setattr(agent.win32gui, "IsWindowVisible", lambda h: frames[h][1], raising=False)
    monkeypatch.setattr(agent.win32gui, "IsIconic", lambda h: h == 5, raising=False)
    monkeypatch.setattr(agent.win32process, "GetWindowThreadProcessId", lambda h: (0, 1000 + h), raising=False)
    monkeypatch.setattr(agent, "exe_name", lambda pid: {1005: "Madden27.exe", 1006: "MMCModManager.exe",
                                                        1007: "Madden27.exe"}.get(pid))
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    assert agent.hidden_windows("^Madden NFL 27$") == [
        {"hwnd": 5, "title": "Madden NFL 27", "pid": 1005, "minimized": True, "elevated": False}]


def test_raise_window_shows_the_hidden_game_and_skips_an_elevated_one(agent, monkeypatch):
    showed = []
    monkeypatch.setattr(agent.win32gui, "ShowWindow", lambda h, how: showed.append((h, how)), raising=False)
    hidden = [{"hwnd": 3, "title": "Madden NFL 27", "pid": 1, "minimized": False, "elevated": True},
              {"hwnd": 5, "title": "Madden NFL 27", "pid": 1, "minimized": True, "elevated": False}]
    monkeypatch.setattr(agent, "hidden_windows", lambda t: hidden)
    assert agent.raise_window("Madden NFL 27")["hwnd"] == 5
    assert showed == [(5, agent.win32con.SW_RESTORE)]      # restored, not merely shown

    monkeypatch.setattr(agent, "hidden_windows", lambda t: [
        {"hwnd": 3, "title": "Madden NFL 27", "pid": 1, "minimized": False, "elevated": True}])
    assert agent.raise_window("Madden NFL 27") is None and showed == [(5, agent.win32con.SW_RESTORE)]


def test_raise_window_shows_a_hidden_window_that_is_not_minimised(agent, monkeypatch):
    showed = []
    monkeypatch.setattr(agent.win32gui, "ShowWindow", lambda h, how: showed.append((h, how)), raising=False)
    monkeypatch.setattr(agent, "hidden_windows", lambda t: [
        {"hwnd": 5, "title": "Madden NFL 27", "pid": 1, "minimized": False, "elevated": False}])
    assert agent.raise_window("Madden NFL 27")["hwnd"] == 5
    assert showed == [(5, agent.win32con.SW_SHOW)]



def test_kill_graceful_closes_the_window_without_force(agent, capsys, monkeypatch):
    """`--graceful` is taskkill without /F: the game and its anti-cheat shut down in order, which the
    next launch needs (P4-06, 2026-11-13). The default stays the hard terminate."""
    import types
    seen = []
    monkeypatch.setattr(agent, "_pids_of", lambda name: [4242])
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    monkeypatch.setattr(agent.subprocess, "run",
                        lambda argv, **k: (seen.append(list(argv)), types.SimpleNamespace(returncode=0))[1])
    code, res = _run(agent, capsys, ["kill", "--name", "Madden27.exe", "--graceful"])
    assert code == 0 and res["ok"] is True and res["killed"] == [4242]
    assert seen == [["taskkill", "/PID", "4242"]]
    seen.clear()
    _run(agent, capsys, ["kill", "--name", "Madden27.exe"])
    assert seen == [["taskkill", "/PID", "4242", "/F"]]


def test_a_pid_that_had_already_exited_is_stale_not_a_failure(agent, capsys, monkeypatch):
    """F7 (measured live 2026-11-19): EA's short-lived `compatibility32\\EADesktop.exe` child shares
    the image name, so a PID read a moment earlier can be gone by the time `taskkill` runs. That is
    the kill doing what was asked: recorded on `stale`, no error, and the other PIDs are still
    ended. Before the fix the first stale PID raised and the caller lost every PID that died."""
    import types
    replies = {1: (0, ""), 2: (1, 'ERROR: The process "2" not found.'), 3: (0, "")}
    seen = []

    def run(argv, **k):
        pid = int(argv[2])
        seen.append(pid)
        code, err = replies[pid]
        return types.SimpleNamespace(returncode=code, stdout="", stderr=err)

    monkeypatch.setattr(agent, "_pids_of", lambda name: [1, 2, 3])
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    monkeypatch.setattr(agent.subprocess, "run", run)
    code, res = _run(agent, capsys, ["kill", "--name", "EADesktop.exe"])
    assert code == 0 and res["ok"] is True
    assert res["killed"] == [1, 3] and res["stale"] == [2]
    assert seen == [1, 2, 3]                    # the stale PID does not stop the set


def test_a_genuine_kill_failure_still_carries_the_pids_that_died(agent, capsys, monkeypatch):
    """A real refusal (an access error) is still an error, and the PIDs ended before it ride on it,
    so a partly successful pass never loses them (F7)."""
    import types

    def run(argv, **k):
        pid = int(argv[2])
        if pid == 2:
            return types.SimpleNamespace(returncode=1, stdout="", stderr="Access is denied.")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(agent, "_pids_of", lambda name: [1, 2])
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    monkeypatch.setattr(agent.subprocess, "run", run)
    code, res = _run(agent, capsys, ["kill", "--name", "EADesktop.exe"])
    assert code == 1 and res["ok"] is False
    assert res["killed"] == [1] and res["stale"] == []
    assert "Access is denied" in res["error"]


def test_processes_reports_pids_and_the_oldest_age(agent, capsys, monkeypatch):
    """The splash clear's read: is each image running, with its PIDs and how long the **oldest** has
    been up — the age that tells a stale helper from one whose launch is still in flight — plus the
    youngest, because a set can hold a launch in flight beside a stale sibling (audit-10 N2)."""
    monkeypatch.setattr(agent, "_pids_of", lambda name: {
        "EALaunchHelper.exe": [11, 12], "EADesktop.exe": []}[name])
    monkeypatch.setattr(agent.time, "time", lambda: 1000.0)
    monkeypatch.setattr(agent, "process_started", lambda pid: {11: 880.0, 12: 940.0}.get(pid))
    code, res = _run(agent, capsys, ["processes", "--names", "EALaunchHelper.exe,EADesktop.exe"])
    assert code == 0 and res["ok"] is True
    assert res["processes"]["EALaunchHelper.exe"] == {
        "alive": True, "pids": [11, 12], "age_s": 120.0, "youngest_age_s": 60.0}
    assert res["processes"]["EADesktop.exe"] == {
        "alive": False, "pids": [], "age_s": None, "youngest_age_s": None}


def test_a_pid_that_exits_before_the_elevation_check_is_stale(agent, capsys, monkeypatch):
    """audit-10 N3: EA's short-lived child can exit between `tasklist` and the `OpenProcess` probe,
    which reads as unreadable. That used to refuse the whole kill as `access_denied` and nothing
    died. A PID no longer in the re-read list is `stale`, and the rest of the set still runs."""
    import types
    reads = [[111, 222], [111]]
    monkeypatch.setattr(agent, "_pids_of", lambda name: reads.pop(0) if reads else [111])
    monkeypatch.setattr(agent, "elevated", lambda pid: False if pid == 111 else None)
    seen = []
    monkeypatch.setattr(agent.subprocess, "run",
                        lambda argv, **k: (seen.append(int(argv[2])),
                                           types.SimpleNamespace(returncode=0, stdout="",
                                                                 stderr=""))[1])
    code, res = _run(agent, capsys, ["kill", "--name", "EADesktop.exe"])
    assert code == 0 and res["ok"] is True, res
    assert res["killed"] == [111] and res["stale"] == [222]
    assert seen == [111]


def test_a_listed_but_unreadable_pid_still_refuses_the_kill(agent, capsys, monkeypatch):
    """The other half of N3: a PID that is still listed and still cannot be read is not a race. The
    kill refuses before `taskkill`, as F7's `access_denied` rule always did."""
    monkeypatch.setattr(agent, "_pids_of", lambda name: [111, 222])
    monkeypatch.setattr(agent, "elevated", lambda pid: None if pid == 222 else False)
    monkeypatch.setattr(agent.subprocess, "run", lambda argv, **k: pytest.fail("must not kill"))
    code, res = _run(agent, capsys, ["kill", "--name", "EADesktop.exe"])
    assert code == 1 and res["ok"] is False
    assert "refusing to kill elevated" in res["error"] and "222" in res["error"]


# ---------------------------------------------------------------- audit-11 F2/F3/F5 (07638d25)
def _timeline(agent, monkeypatch, *, missing=(), focus_cost=1.0, foreground_at=None, step=0.01):
    """A fake agent clock on a timeline: the window is missing inside each `(a, b)` of `missing`,
    focus costs `focus_cost`, and it becomes the foreground window at `foreground_at` (never, when
    None). Returns the clock, the sent keys and every find_window call's time."""
    clock = {"now": 0.0}
    state = {"sent": [], "calls": []}

    def sleep(seconds):
        clock["now"] += max(float(seconds), step)

    monkeypatch.setattr(agent, "time", types.SimpleNamespace(sleep=sleep,
                                                             monotonic=lambda: clock["now"]))

    def find_window(title_re):
        state["calls"].append(clock["now"])
        if any(a <= clock["now"] < b for a, b in missing):
            raise agent.AgentError(f"no window matches {title_re!r}", window_missing=True)
        return _window(foreground=foreground_at is not None and clock["now"] >= foreground_at)

    def focus_window(hwnd):
        clock["now"] += focus_cost
        return False

    monkeypatch.setattr(agent, "find_window", find_window)
    monkeypatch.setattr(agent, "focus_window", focus_window)
    monkeypatch.setattr(agent, "send_scan", lambda name, hold: state["sent"].append(name))
    monkeypatch.setattr(agent, "in_abort_corner", lambda: False)
    monkeypatch.setattr(agent, "raise_window", lambda title_re: None)
    return clock, state


def test_one_press_has_one_deadline_however_many_window_retries(agent, capsys, monkeypatch):
    """F2: each retry used to be a fresh `ensure_foreground`, so a window that vanished late in
    every focus wait stretched one `key` to ~3 × 20 s — past `win.call`'s 60 s kill, which turns
    into a Stuck stop while the Windows side is still working. Now every attempt shares
    `KEY_DEADLINE_S`, and no key is sent when the window never comes forward."""
    clock, state = _timeline(agent, monkeypatch, missing=[(19.5, 21.0), (39.5, 41.0), (59.5, 61.0)])
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and res["ok"] is False and res["sent"] == 0
    assert state["sent"] == []
    assert clock["now"] <= agent.KEY_DEADLINE_S + 2, clock["now"]      # ~40 s, not ~60
    assert res["window_retries"] >= 1                                   # it really did retry


def test_a_window_that_comes_forward_inside_the_deadline_still_gets_its_press(agent, capsys, monkeypatch):
    """The deadline is a bound, not a reason to give up: a window back at 24 s on a press that
    started at 0 has 16 s left, so the press goes out."""
    clock, state = _timeline(agent, monkeypatch, missing=[(19.5, 21.0)], foreground_at=24.0)
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 0 and res["sent"] == 1 and state["sent"] == ["down"], res
    assert clock["now"] < agent.KEY_DEADLINE_S


def test_a_window_that_comes_back_after_the_deadline_gets_no_key(agent, capsys, monkeypatch):
    """F2's twin: past the deadline the press is gone — the screen it was meant for is not the one
    it would land on, so the caller gets the old error instead of a late key."""
    clock, state = _timeline(agent, monkeypatch, missing=[(0.0, 45.0)], foreground_at=45.0)
    code, res = _run(agent, capsys, ["key", "--name", "down"])
    assert code == 1 and state["sent"] == []
    assert clock["now"] <= agent.KEY_DEADLINE_S + 2, clock["now"]
    assert "no window matches" in res["error"]


def test_the_attempt_count_and_the_deadline_are_pinned(agent):
    """M2: the retry count and the time bound are literals, not the constant compared with itself."""
    assert agent.KEY_WINDOW_ATTEMPTS == 3
    assert agent.KEY_DEADLINE_S == 40.0
    assert agent.WINDOW_RETRY_S == 1.5


def test_no_window_retry_sends_once_and_hands_back_at_once(agent, capsys, monkeypatch):
    """F3: Space is never re-sent onto a window re-created under it — the screen it lands on was
    never classified. `--no-window-retry` gives the caller that, and the old error."""
    clock, state = _timeline(agent, monkeypatch, missing=[(0.0, 1e9)])
    code, res = _run(agent, capsys, ["key", "--name", "space", "--no-window-retry"])
    assert code == 1 and state["sent"] == [] and res["sent"] == 0
    assert res["window_retries"] == 0
    assert clock["now"] <= agent.WINDOW_RETRY_S + 1, clock["now"]   # one wait, no retries


def test_find_window_marks_a_missing_game_window_and_refuses_an_elevated_one(agent, monkeypatch):
    """M1: the retry only fires on `window_missing`, and the flag comes from the real
    `find_window`, which every retry test stubs — so a mutant that drops the flag runs unnoticed."""
    monkeypatch.setattr(agent, "list_windows", lambda t: [])
    with pytest.raises(agent.AgentError) as missing:
        agent.find_window("Madden NFL 27")
    assert missing.value.window_missing is True

    manager = {**_window(), "hwnd": 11, "title": "Frosty Mod Manager (Madden NFL 27\u2122)",
               "exe": "MMCModManager.exe"}
    monkeypatch.setattr(agent, "list_windows", lambda t: [manager])
    with pytest.raises(agent.AgentError) as other:
        agent.find_window("Madden NFL 27")
    assert other.value.window_missing is True          # another program's window is "no window yet"

    monkeypatch.setattr(agent, "list_windows", lambda t: [_window(elevated=True)])
    with pytest.raises(agent.AgentError) as elevated:
        agent.find_window("Madden NFL 27")
    assert not elevated.value.window_missing           # elevated is the caller's answer, not a retry


def test_hidden_windows_ignores_a_manager_window_titled_exactly_like_the_game(agent, monkeypatch):
    """M4: the exe filter is what keeps another program's hidden window out, not its title — which
    the whole test suite happens to spell differently from the game's."""
    frames = {5: ("Madden NFL 27", False), 6: ("Madden NFL 27", False)}
    monkeypatch.setattr(agent.win32gui, "EnumWindows",
                        lambda cb, arg: [cb(h, arg) for h in frames], raising=False)
    monkeypatch.setattr(agent.win32gui, "GetWindowText", lambda h: frames[h][0], raising=False)
    monkeypatch.setattr(agent.win32gui, "IsWindowVisible", lambda h: frames[h][1], raising=False)
    monkeypatch.setattr(agent.win32gui, "IsIconic", lambda h: False, raising=False)
    monkeypatch.setattr(agent.win32process, "GetWindowThreadProcessId", lambda h: (0, 1000 + h), raising=False)
    monkeypatch.setattr(agent, "exe_name", lambda pid: {1005: "Madden27.exe",
                                                        1006: "MMCModManager.exe"}.get(pid))
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    assert [w["hwnd"] for w in agent.hidden_windows("^Madden NFL 27$")] == [5]


# ---------------------------------------------------------------- audit-16 LOW-2 / audit-h5 F3
def test_every_times_press_shares_one_deadline(agent, capsys, monkeypatch):
    """LOW-2: the 40 s deadline used to be re-armed for every `--times` press, so `--times 2` could
    spend ~2 × 40 s against `win.call`'s 60 s wrapper timeout. It is one budget for the command."""
    clock = {"now": 0.0}
    monkeypatch.setattr(agent, "time", types.SimpleNamespace(
        sleep=lambda s: clock.__setitem__("now", clock["now"] + max(float(s), 0.01)),
        monotonic=lambda: clock["now"]))
    seen = []

    def ensure(title_re, wait_s=20.0, deadline=None):
        seen.append(deadline)
        return _window()

    monkeypatch.setattr(agent, "ensure_foreground", ensure)
    monkeypatch.setattr(agent, "send_scan", lambda name, hold: None)
    monkeypatch.setattr(agent, "in_abort_corner", lambda: False)

    code, res = _run(agent, capsys, ["key", "--name", "down", "--times", "3", "--gap", "1"])
    assert code == 0 and res["sent"] == 3
    assert len(seen) == 3 and len(set(seen)) == 1, seen      # one budget, not one per press
    assert clock["now"] <= agent.KEY_DEADLINE_S


def test_find_window_drops_the_mod_manager_when_another_exe_is_unreadable(agent, monkeypatch):
    """F3: `[MMCModManager.exe (elevated), exe=None]` used to keep the manager (`all(...)` False) and
    refuse the manager as elevated instead of the unreadable window next to it."""
    mgr = {**_window(), "hwnd": 11, "title": "Frosty Mod Manager: MMC Edition - 1.1.0.7 (Madden NFL 27\u2122)",
           "exe": "MMCModManager.exe", "elevated": True}
    unknown = {**_window(), "hwnd": 12, "title": "Madden NFL 27", "exe": None, "elevated": None}
    monkeypatch.setattr(agent, "list_windows", lambda t: [mgr, unknown])
    with pytest.raises(agent.AgentError) as refused:
        agent.find_window("Madden NFL 27")
    assert "Frosty" not in str(refused.value)      # the manager is dropped, not refused
    assert refused.value.window_missing is not True


def test_find_window_reports_no_window_when_every_match_names_another_exe(agent, monkeypatch):
    mgr = {**_window(), "hwnd": 11, "exe": "MMCModManager.exe", "elevated": True}
    term = {**_window(), "hwnd": 9, "exe": "WindowsTerminal.exe"}
    monkeypatch.setattr(agent, "list_windows", lambda t: [mgr, term])
    with pytest.raises(agent.AgentError) as missing:
        agent.find_window("Madden NFL 27")
    assert missing.value.window_missing is True


def test_find_window_prefers_a_non_minimised_game_window(agent, monkeypatch):
    """F3: `_wait_window` prefers a restored window; `find_window` used to take `matches[0]`."""
    iconic = {**_window(foreground=False), "hwnd": 8, "minimized": True}
    restored = {**_window(), "hwnd": 7, "minimized": False}
    monkeypatch.setattr(agent, "list_windows", lambda t: [iconic, restored])
    assert agent.find_window("Madden NFL 27")["hwnd"] == 7


def test_window_info_reports_the_extended_style(agent, monkeypatch):
    """audit A2 F3: without `exstyle` the pilot cannot tell an overlay from a splash.

    `covering_window` skips a window whose extended style carries `WS_EX_TRANSPARENT` (NVIDIA's
    click-through overlay) and one whose style carries `WS_DISABLED`; `_window_info` recorded
    `GWL_STYLE` only, so the extended read was never available on the wire.
    """
    agent.win32con.GWL_STYLE = -16
    agent.win32con.GWL_EXSTYLE = -20
    monkeypatch.setattr(agent.win32process, "GetWindowThreadProcessId", lambda h: (0, 4242),
                        raising=False)
    monkeypatch.setattr(agent.win32gui, "GetClientRect", lambda h: (0, 0, 1920, 1080), raising=False)
    monkeypatch.setattr(agent.win32gui, "ClientToScreen", lambda h, pt: (8, 31), raising=False)
    monkeypatch.setattr(agent.win32gui, "GetWindowText", lambda h: "Madden NFL 27", raising=False)
    monkeypatch.setattr(agent.win32gui, "GetForegroundWindow", lambda: 7, raising=False)
    monkeypatch.setattr(agent.win32gui, "IsIconic", lambda h: False, raising=False)
    styles = {-16: 0x14000000, -20: 0x00080020}
    monkeypatch.setattr(agent.win32gui, "GetWindowLong",
                        lambda h, which: styles[which], raising=False)
    monkeypatch.setattr(agent, "exe_name", lambda pid: "Madden27.exe")
    monkeypatch.setattr(agent, "elevated", lambda pid: False)
    info = agent._window_info(7)
    assert info["style"] == "0x14000000"
    assert info["exstyle"] == "0x80020"                  # WS_EX_LAYERED | WS_EX_TRANSPARENT


def test_kill_documents_every_process_the_driver_allows(agent):
    """`cmd_kill`'s docstring is where a user learns what `kill` may end.

    `EALaunchHelper.exe` joined `KILL_ALLOW` with the `ea-helper` refusal (audit-c1 F3,
    `4739eadd`, M-2011) and the docstring still named only two exes (builder-77, M-2101 item 2).
    Red on the parent: the helper's name was missing."""
    assert "EALaunchHelper.exe" in agent.KILL_ALLOW
    for name in agent.KILL_ALLOW:
        assert name in agent.cmd_kill.__doc__, name


# ---------------------------------------- the Seat 1 daemon and the Seat 2 token (plan §2.2)
# Everything here is loopback on an ephemeral port plus a fake interpreter: the real daemon (`serve`
# is forbidden under test) is never started and 17420/17421 are never touched.
TOKEN = "X-Mu-Token"


class _FakeDaemon:
    """One fake loopback agent, as its state file and its answers describe it."""

    def __init__(self, sha, token="daemon-token"):
        self.sha = sha
        self.token = token
        self.mode = "ok"                 # ok | one_shot | drop | bad_token | busy_not_run
        self.reply = {"ok": True, "via": "daemon"}
        self.busy_s = 0.0                # what `/health` reports the command lock has held (F2)
        self.alive = True                # a shut-down fake stops answering `/health`
        self.healths = 0
        self.calls = []                  # decoded /call bodies
        self.tokens = []                 # X-Mu-Token seen on every POST
        self.shutdowns = 0
        self.shutdown_tokens = []
        self.on_shutdown = lambda: None


def _serve(state: _FakeDaemon):
    """A threaded loopback server for `state`; returns the server (close it in the test)."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def do_GET(self):
            if self.path == "/health" and state.alive:
                state.healths += 1
                self._send(200, {"ok": True, "agent_sha256": state.sha, "pid": 4242,
                                 "session_id": 1, "user": "jrere", "python": "pythonw.exe",
                                 "busy_s": state.busy_s})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            state.tokens.append(self.headers.get(TOKEN))
            if self.path == "/shutdown":
                state.shutdowns += 1
                state.shutdown_tokens.append(self.headers.get(TOKEN))
                state.on_shutdown()
                self._send(200, {"ok": True})
                return
            if self.path != "/call":
                self._send(404, {"ok": False, "error": "not found"})
                return
            state.calls.append(json.loads(raw or b"{}"))
            if state.mode == "drop":
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.connection.close()
                self.close_connection = True
                return
            if state.mode == "one_shot":
                self._send(409, {"ok": False, "error": "one-shot verb", "one_shot": True})
                return
            if state.mode == "busy_not_run":
                self._send(503, {"ok": False, "busy_not_run": True,
                                 "error": "command not run: the agent stayed busy for 0.3s"})
                return
            if state.mode == "bad_token" and self.headers.get(TOKEN) != state.token:
                self._send(403, {"ok": False, "error": "bad token"})
                return
            self._send(200, state.reply)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _stop(srv) -> None:
    srv.shutdown()
    srv.server_close()


def _write_state(path: Path, srv, sha: str, token: str = "daemon-token") -> None:
    path.write_text(json.dumps({"port": srv.server_port, "token": token, "pid": 4242,
                                "session_id": 1, "agent_sha256": sha,
                                "started": "2026-11-21T00:00:00"}))


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _fake_popen(win, monkeypatch, on_start=None, exited=False):
    """A Popen recorder. `on_start(argv, kwargs)` may stand in for the daemon's own start.

    `win.subprocess` is replaced by a shim rather than patching the stdlib module in place: patching
    `subprocess.Popen` itself would also be seen by `subprocess.run` in the one-shot path.
    `exited` makes the process report an immediate death (a lost bind, audit-c1 L3)."""
    started = []

    def popen(argv, *args, **kwargs):
        started.append(([str(a) for a in argv], kwargs))
        if on_start:
            on_start(argv, kwargs)
        return types.SimpleNamespace(pid=4242, returncode=1 if exited else None,
                                     poll=lambda: 1 if exited else None)

    import subprocess as stdlib
    monkeypatch.setattr(win, "subprocess", types.SimpleNamespace(
        Popen=popen, run=stdlib.run, DEVNULL=stdlib.DEVNULL,
        TimeoutExpired=stdlib.TimeoutExpired))
    return started


def _no_spawn(win, monkeypatch):
    """Assert the one-shot path never runs."""
    def run(*args, **kwargs):
        raise AssertionError("a one-shot process must not run")

    monkeypatch.setattr(win.subprocess, "run", run)


@pytest.fixture
def daemon(win, monkeypatch, tmp_path):
    """A fake Seat 1 daemon: a loopback server, a state file, and the daemon switched on."""
    servers = []

    def make(sha=None, token="daemon-token"):
        state = _FakeDaemon(sha or win.local_agent_sha256(), token)
        srv = _serve(state)
        servers.append(srv)
        path = tmp_path / "daemon-state.json"
        _write_state(path, srv, state.sha, token)
        monkeypatch.setenv(win.DAEMON_STATE_ENV, str(path))
        monkeypatch.setenv(win.DAEMON_ENV, "1")
        return state, srv

    yield make
    for srv in servers:
        _stop(srv)


def test_the_daemon_and_the_bridge_share_the_token_header(win):
    assert win.TOKEN_HEADER == TOKEN
    assert "serve" in win.TEST_FORBIDDEN_VERBS
    assert win.DAEMON_START_S == 8
    assert win.DAEMON_HEALTH_TIMEOUT_S == 0.5
    # The audit-c1 fix constants (F1 retry, F2 busy limit, F5 derivation).
    assert win.DAEMON_REPROBE_ATTEMPTS >= 2
    assert win.daemon_busy_stale_s(60) == 2 * (60 + 5)
    assert win.DAEMON_DIGEST_CHARS == 8


def test_call_prefers_the_bridge_over_the_daemon(win, daemon, monkeypatch):
    state, srv = daemon()
    bridge = _FakeDaemon(win.local_agent_sha256(), token="seat-token")
    bridge.reply = {"ok": True, "via": "bridge"}
    bsrv = _serve(bridge)
    try:
        monkeypatch.setenv(win.SEAT_URL_ENV, f"http://127.0.0.1:{bsrv.server_port}")
        out = win.call(["windows"])
        assert out == {"ok": True, "via": "bridge"}
        assert state.calls == [] and bridge.calls[0]["args"] == ["windows"]
        assert win.transport_info() == {"transport": "bridge",
                                        "url": f"http://127.0.0.1:{bsrv.server_port}",
                                        "agent_sha256": None}
    finally:
        _stop(bsrv)


def test_a_bridge_call_carries_the_seat2_token(win, monkeypatch, tmp_path):
    bridge = _FakeDaemon("x", token="s3cret")
    bsrv = _serve(bridge)
    try:
        state_file = tmp_path / "seat2.json"
        state_file.write_text(json.dumps({"port": bsrv.server_port, "token": "s3cret"}))
        monkeypatch.setenv(win.SEAT2_STATE_ENV, str(state_file))
        monkeypatch.setenv(win.SEAT_URL_ENV, f"http://127.0.0.1:{bsrv.server_port}")
        assert win.call(["windows"])["ok"] is True
        assert bridge.tokens == ["s3cret"]
        assert win.seat2_token() == "s3cret"
    finally:
        _stop(bsrv)


def test_a_bridge_without_a_readable_token_is_still_called(win, monkeypatch, tmp_path):
    """The token requirement is the bridge's: no readable file means no header, and its 403 answers."""
    bridge = _FakeDaemon("x", token="s3cret")
    bridge.mode = "bad_token"
    bsrv = _serve(bridge)
    try:
        monkeypatch.setenv(win.SEAT2_STATE_ENV, str(tmp_path / "missing.json"))
        monkeypatch.setenv(win.SEAT_URL_ENV, f"http://127.0.0.1:{bsrv.server_port}")
        assert win.seat2_token() == ""
        with pytest.raises(win.WinError, match="bad token"):
            win.call(["windows"])
        assert bridge.tokens == [None]
    finally:
        _stop(bsrv)


def test_call_uses_the_daemon_when_no_bridge_answers(win, daemon):
    state, srv = daemon()
    out = win.call(["look", "--title", "Madden NFL 27"])
    assert out == {"ok": True, "via": "daemon"}
    assert state.calls == [{"args": ["look", "--title", "Madden NFL 27"], "timeout": win.DEFAULT_TIMEOUT_S}]
    assert state.tokens == ["daemon-token"]
    assert win.transport_info() == {"transport": "daemon",
                                    "url": f"http://127.0.0.1:{srv.server_port}",
                                    "agent_sha256": win.local_agent_sha256()}


def test_a_stale_daemon_is_shut_down_and_a_new_one_starts(win, daemon, monkeypatch, tmp_path):
    """A daemon on other code exits on `/shutdown`, and the replacement answers the call."""
    state, srv = daemon(sha="a" * 64)
    state.on_shutdown = lambda: setattr(state, "alive", False)   # a real daemon stops answering
    fresh = _FakeDaemon(win.local_agent_sha256())
    fsrv = _serve(fresh)
    state_file = tmp_path / "daemon-state.json"
    try:
        started = _fake_popen(win, monkeypatch,
                              on_start=lambda argv, kw: _write_state(state_file, fsrv, fresh.sha))

        out = win.call(["windows"])

        assert out == {"ok": True, "via": "daemon"}
        assert state.shutdowns == 1                       # the stale one was asked to exit
        assert state.shutdown_tokens == ["daemon-token"]
        assert len(started) == 1                          # and a fresh `serve` was started
        assert started[0][0][-1] == "serve"
        assert started[0][1]["start_new_session"] is True
        assert fresh.calls == [{"args": ["windows"], "timeout": win.DEFAULT_TIMEOUT_S}]
        assert win.transport_info() == {"transport": "daemon",
                                        "url": f"http://127.0.0.1:{fsrv.server_port}",
                                        "agent_sha256": fresh.sha}
    finally:
        _stop(fsrv)


def test_no_answer_within_the_start_budget_falls_back_to_one_shot(win, monkeypatch, tmp_path, capsys):
    state_file = tmp_path / "daemon-state.json"
    state_file.write_text(json.dumps({"port": _closed_port(), "token": "t"}))
    monkeypatch.setenv(win.DAEMON_STATE_ENV, str(state_file))
    monkeypatch.setenv(win.DAEMON_ENV, "1")
    monkeypatch.setattr(win, "DAEMON_START_S", 0.05)
    monkeypatch.setattr(win, "DAEMON_POLL_S", 0.01)
    started = _fake_popen(win, monkeypatch)

    out = win.call(["windows"])

    assert out["ok"] is True and out["argv"][1] == "windows"   # the fake interpreter ran it
    assert len(started) == 1
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "did not answer" in lines[0]
    assert win.transport_info()["transport"] == "spawn"


def test_a_serve_that_exits_at_once_falls_back_without_the_start_budget(win, monkeypatch, tmp_path,
                                                                       capsys):
    """L3 (audit-c1): a lost bind must not cost the whole `DAEMON_START_S` on every call.

    `17421 + digest % 8` gives two checkouts a 1-in-8 chance of the same port; the loser's `serve`
    prints `port_in_use` and exits at once, and the old loop still polled `/health` for 8 s. Red on
    the parent: this test would wait out `DAEMON_START_S` and log "did not answer"."""
    state_file = tmp_path / "daemon-state.json"
    state_file.write_text(json.dumps({"port": _closed_port(), "token": "t"}))
    monkeypatch.setenv(win.DAEMON_STATE_ENV, str(state_file))
    monkeypatch.setenv(win.DAEMON_ENV, "1")
    monkeypatch.setattr(win, "DAEMON_START_S", 30.0)      # an early exit must not spend it
    monkeypatch.setattr(win, "DAEMON_POLL_S", 0.01)
    started = _fake_popen(win, monkeypatch, exited=True)

    began = time.monotonic()
    out = win.call(["windows"])
    elapsed = time.monotonic() - began

    assert out["ok"] is True and out["argv"][1] == "windows"
    assert len(started) == 1
    assert elapsed < 10.0                                  # far below the 30 s budget
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "exited" in lines[0], lines
    assert win.transport_info()["transport"] == "spawn"


def test_a_503_busy_not_run_is_a_failure_that_is_never_re_sent(win, daemon, monkeypatch):
    """H1's client half: `503 busy_not_run` means the command never ran, and is never re-sent.

    A `key` must not go to the one-shot fallback (nothing was pressed here, but a caller retrying a
    key on its own is the higher-level decision this error text names)."""
    state, srv = daemon()
    state.mode = "busy_not_run"
    with pytest.raises(win.WinError, match="was not run") as caught:
        win.call(["key", "--name", "down", "--hold", "0.4"], timeout=0.3)
    assert caught.value.result["busy_not_run"] is True
    assert caught.value.connection is False
    assert len(state.calls) == 1                     # sent once, never re-sent
    assert win.transport_info()["transport"] == "spawn"


def test_an_autostart_uses_the_state_file_the_new_daemon_writes(win, monkeypatch, tmp_path):
    local = win.local_agent_sha256()
    state = _FakeDaemon(local)
    srv = _serve(state)
    state_file = tmp_path / "daemon-state.json"
    try:
        monkeypatch.setenv(win.DAEMON_STATE_ENV, str(state_file))
        monkeypatch.setenv(win.DAEMON_ENV, "1")
        started = _fake_popen(win, monkeypatch,
                              on_start=lambda argv, kw: _write_state(state_file, srv, local))
        out = win.call(["windows"])
        assert out == {"ok": True, "via": "daemon"}
        assert len(started) == 1 and started[0][0][-1] == "serve"
        assert started[0][1]["stdin"] is win.subprocess.DEVNULL
        assert started[0][1]["stdout"] is win.subprocess.DEVNULL
        assert started[0][1]["stderr"] is win.subprocess.DEVNULL
        assert win.transport_info()["transport"] == "daemon"
    finally:
        _stop(srv)


def test_mu_pilot_daemon_zero_skips_the_daemon(win, daemon, monkeypatch):
    state, srv = daemon()
    monkeypatch.setenv(win.DAEMON_ENV, "0")
    out = win.call(["windows"])
    assert out["ok"] is True and out["argv"][1] == "windows"
    assert state.calls == []
    assert win.transport_info() == {"transport": "spawn", "url": None,
                                    "agent_sha256": win.local_agent_sha256()}


def test_a_key_is_never_resent_after_a_daemon_connection_failure(win, daemon, monkeypatch):
    state, srv = daemon()
    state.mode = "drop"
    _no_spawn(win, monkeypatch)
    with pytest.raises(win.WinError) as error:
        win.call(["key", "--name", "space"])
    assert error.value.connection is True
    assert state.calls and state.calls[0]["args"] == ["key", "--name", "space"]


@pytest.mark.parametrize("verb", ["look", "wait_change"])
def test_a_read_goes_once_to_the_fallback_after_a_connection_failure(win, daemon, monkeypatch, capsys, verb):
    state, srv = daemon()
    state.mode = "drop"
    seen = []

    def run(argv, **kwargs):
        seen.append([str(a) for a in argv])
        return _Proc(stdout=json.dumps({"ok": True, "via": "spawn"}))

    monkeypatch.setattr(win.subprocess, "run", run)
    monkeypatch.setattr(win, "to_windows_path", lambda path: "C:\\fake\\" + str(path).rsplit("/", 1)[-1])
    out = win.call([verb])

    assert out == {"ok": True, "via": "spawn"}
    assert len(seen) == 1                       # one fallback, never a second daemon attempt
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "one-shot process" in lines[0]
    assert win.transport_info()["transport"] == "spawn"


def test_a_one_shot_answer_goes_to_the_spawn(win, daemon, capsys):
    state, srv = daemon()
    state.mode = "one_shot"
    out = win.call(["windows"])
    assert out["ok"] is True and out["argv"][1] == "windows"
    assert len(state.calls) == 1                # asked once, never re-sent
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "one-shot verb" in lines[0]
    assert win.transport_info()["transport"] == "spawn"


def test_a_daemon_command_failure_does_not_fall_back(win, daemon, monkeypatch):
    """An `ok: false` answer means the command ran and failed; it is not a transport problem."""
    state, srv = daemon()
    state.reply = {"ok": False, "error": "no window matches"}
    _no_spawn(win, monkeypatch)
    with pytest.raises(win.WinError, match="no window matches") as error:
        win.call(["look", "--title", "Madden NFL 27"])
    assert error.value.result == {"ok": False, "error": "no window matches"}


def test_the_daemon_spawn_is_refused_under_test_without_the_allow_flag(win, monkeypatch, tmp_path):
    monkeypatch.setenv(win.DAEMON_ENV, "1")
    monkeypatch.setenv(win.DAEMON_STATE_ENV, str(tmp_path / "none.json"))
    monkeypatch.delenv(win.ALLOW_IN_TESTS_ENV)
    with pytest.raises(win.WinError, match="serve"):
        win.refuse_under_test(["serve"])
    started = _fake_popen(win, monkeypatch)
    with pytest.raises(win.WinError, match="live PC"):
        win.call(["windows"])
    assert started == []                        # the guarded start never ran

    monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
    win.refuse_under_test(["serve"])            # a fake interpreter may be started


# ---------------------------------------- the audit-c1 wave-1 fixes (F1, F2, F4, F5)

def test_the_state_file_is_per_checkout_and_the_override_wins(win, monkeypatch):
    """Two checkouts must not share one state file (audit-c1 F5).

    Red on the parent: the default was `agent-1.json`, so a second checkout's daemon either found
    the first one's state file (a sha mismatch, so a restart on every call) or overwrote its token."""
    monkeypatch.delenv(win.DAEMON_STATE_ENV, raising=False)
    digest = win.agent_path_digest()
    assert len(digest) == win.DAEMON_DIGEST_CHARS and int(digest, 16) >= 0
    path = win.daemon_state_path()
    assert path == win.DAEMON_STATE_NAME.format(session_id=win.DAEMON_SESSION, digest=digest)
    assert path.endswith(f"agent-1-{digest}.json") and path != win.DAEMON_STATE
    assert win.legacy_daemon_state_path() == win.DAEMON_STATE     # the pre-F5 name is still readable
    monkeypatch.setenv(win.DAEMON_STATE_ENV, r"C:\elsewhere\state.json")
    assert win.daemon_state_path() == r"C:\elsewhere\state.json"   # the override names one file
    assert win.legacy_daemon_state_path() == r"C:\elsewhere\state.json"


def test_the_client_and_the_daemon_compute_the_same_path_digest(win, agent):
    """The Windows side hashes its `__file__`; this side hashes `wslpath -w` of the same file."""
    windows_path = win.to_windows_path(win.AGENT)
    assert win.agent_path_digest() == agent.path_digest(windows_path)


def test_a_daemon_started_before_the_rename_is_still_used(win, daemon, monkeypatch, tmp_path):
    """The pre-F5 state file is read for one release, so an upgrade does not lose a running daemon."""
    state, srv = daemon()
    monkeypatch.delenv(win.DAEMON_STATE_ENV, raising=False)
    legacy = tmp_path / "legacy-agent-1.json"
    _write_state(legacy, srv, state.sha)
    monkeypatch.setattr(win, "DAEMON_STATE", str(legacy))
    monkeypatch.setattr(win, "daemon_state_path", lambda: str(tmp_path / "nothing-here.json"))
    out = win.call(["windows"])
    assert out == {"ok": True, "via": "daemon"}
    assert win.transport_info()["transport"] == "daemon"


def test_a_port_held_by_an_unusable_agent_starts_no_second_daemon(win, daemon, monkeypatch, capsys):
    """A daemon this checkout cannot use is left alone: no second `serve`, one-shot for the call.

    Red on the parent: `_start_daemon` spawned regardless, and on Windows `SO_REUSEADDR` let the
    second daemon bind the same port (audit-c1 F1)."""
    state, srv = daemon(sha="a" * 64)
    monkeypatch.setattr(win, "DAEMON_STOP_WAIT_S", 0.05)
    started = _fake_popen(win, monkeypatch)

    out = win.call(["windows"])

    assert out["ok"] is True and out["argv"][1] == "windows"       # the one-shot path ran it
    assert started == []                                           # never a second `serve`
    assert state.shutdowns == 1                                    # the stale one was asked to stop
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert any("not starting a second one" in line for line in lines)
    assert win.transport_info()["transport"] == "spawn"


def test_start_daemon_adopts_an_answering_daemon_instead_of_spawning(win, daemon, monkeypatch,
                                                                     capsys):
    """If `/health` answers with this code, the daemon is used rather than duplicated (F1)."""
    state, srv = daemon()
    started = _fake_popen(win, monkeypatch)

    client = win._start_daemon(win.local_agent_sha256())

    assert client == (f"http://127.0.0.1:{srv.server_port}", "daemon-token",
                      win.local_agent_sha256())
    assert started == []
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "already answers" in lines[0]


def test_a_single_health_miss_does_not_start_a_second_daemon(win, daemon, monkeypatch):
    """One 0.5 s `/health` miss used to make `_start_daemon` race a live daemon for the port (F1)."""
    state, srv = daemon()
    real = win._probe_health
    misses = {"left": 1}

    def flaky(url, timeout):
        if misses["left"] and url == f"http://127.0.0.1:{srv.server_port}":
            misses["left"] -= 1
            return None                     # the first look at a live daemon misses
        return real(url, timeout)

    monkeypatch.setattr(win, "_probe_health", flaky)
    started = _fake_popen(win, monkeypatch)

    assert win.call(["windows"]) == {"ok": True, "via": "daemon"}
    assert started == []                    # the retry found it; nothing was spawned
    assert state.calls and state.calls[0]["args"] == ["windows"]


def test_a_wedged_daemon_is_shut_down_and_the_call_runs_in_its_own_process(win, daemon, monkeypatch,
                                                                          capsys):
    """A daemon busy past the limit is unusable: ask it to stop, run this call one-shot, send no call.

    Red on the parent: `/health` carried no `busy_s`, so every later call got a 504 from a daemon
    that looked healthy (audit-c1 F2). The `key` sent here is never re-sent because it is never
    sent at all."""
    state, srv = daemon()
    state.busy_s = 999.0
    out = win.call(["key", "--name", "space"])

    assert out["ok"] is True and out["argv"][1] == "key"           # one-shot path ran the press
    assert state.calls == []                                        # /call was never sent
    assert state.shutdowns == 1                                     # it was asked to stop instead
    assert state.shutdown_tokens == ["daemon-token"]
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] daemon:")]
    assert len(lines) == 1 and "wedged" in lines[0]
    assert win.transport_info()["transport"] == "spawn"


def test_a_busy_daemon_inside_its_own_timeout_is_still_used(win, daemon):
    """The limit scales with the call's timeout, so a slow command is not mistaken for a wedged one."""
    state, srv = daemon()
    state.busy_s = 30.0                     # a 60 s call may wait: limit is 2 × (60 + 5)
    assert win.call(["windows"]) == {"ok": True, "via": "daemon"}
    assert len(state.calls) == 1 and state.shutdowns == 0


def test_a_stale_seat2_bridge_is_logged_once_and_never_restarted(win, monkeypatch, tmp_path, capsys):
    """The bridge's `agent_sha256` is compared once, and a mismatch is a log line, not a restart (F4).

    Red on the parent: `_call_seat` never looked at `/health`, so a bridge running old
    `win_agent.py` was invisible in a run's log."""
    bridge = _FakeDaemon("b" * 64, token="seat-token")
    bsrv = _serve(bridge)
    try:
        monkeypatch.setenv(win.SEAT2_STATE_ENV, str(tmp_path / "missing.json"))
        monkeypatch.setenv(win.SEAT_URL_ENV, f"http://127.0.0.1:{bsrv.server_port}")
        assert win.call(["windows"])["ok"] is True
        assert win.call(["windows"])["ok"] is True
        lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[pilot] seat2:")]
        assert len(lines) == 1 and "different win_agent.py" in lines[0]
        assert bridge.shutdowns == 0                   # Seat 2 owns its bridge
        assert len(bridge.calls) == 2
    finally:
        _stop(bsrv)


def test_convert_args_forwards_mu_pilot_ocr_only_when_set(win, monkeypatch, tmp_path):
    out = tmp_path / "shot.png"
    monkeypatch.delenv("MU_PILOT_OCR", raising=False)
    base = win.convert_args(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert "--ocr-backend" not in base

    monkeypatch.setenv("MU_PILOT_OCR", "winrt")
    forwarded = win.convert_args(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert forwarded[-2:] == ["--ocr-backend", "winrt"]

    explicit = win.convert_args(["look", "--title", "Madden", "--out", str(out), "--ocr",
                                 "--ocr-backend", "cpu"])
    assert explicit.count("--ocr-backend") == 1 and explicit[-1] == "cpu"

    click_args = win.convert_args(["click", "--screen", "--phrase", "Continue", "--anchor", "Unable"])
    assert click_args[-2:] == ["--ocr-backend", "winrt"]

    key_args = win.convert_args(["key", "--name", "space"])
    assert "--ocr-backend" not in key_args


def test_local_agent_sha256_tracks_cpu_ocr_and_restarts_stale_daemon(win, daemon, monkeypatch, tmp_path):
    """LOW-4: win.local_agent_sha256 matches win_agent.agent_sha256 and detects cpu_ocr.py edits."""
    import importlib.util
    import types

    for name in ("win32api", "win32con", "win32gui", "win32process"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    agent_path = Path(win.AGENT)
    spec = importlib.util.spec_from_file_location("wa_hash_match", agent_path)
    agent_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent_mod)
    assert win.local_agent_sha256() == agent_mod.agent_sha256()

    old_sha = win.local_agent_sha256()
    state, _srv = daemon(sha=old_sha)
    state.on_shutdown = lambda: setattr(state, "alive", False)

    cpu_copy = tmp_path / "cpu_ocr.py"
    cpu_copy.write_text(Path(win.CPU_OCR).read_text() + "\n# edited cpu_ocr\n")
    monkeypatch.setattr(win, "CPU_OCR", cpu_copy)
    new_sha = win.local_agent_sha256()
    assert new_sha != old_sha

    fresh = _FakeDaemon(new_sha)
    fsrv = _serve(fresh)
    state_file = tmp_path / "daemon-state.json"
    try:
        _fake_popen(win, monkeypatch,
                    on_start=lambda argv, kw: _write_state(state_file, fsrv, fresh.sha))
        out = win.call(["windows"])
        assert out == {"ok": True, "via": "daemon"}
        assert state.shutdowns == 1
        assert fresh.calls == [{"args": ["windows"], "timeout": win.DEFAULT_TIMEOUT_S}]
    finally:
        _stop(fsrv)

