"""Unit tests for Seat 2 HTTP bridge routing in ``tools/madden_pilot/win.py`` and ``jobs.py``.

The second half tests ``seat2_bridge.py`` itself: it must wrap ``win_agent.serve`` on Seat 2's port,
keep its state file out of ``%LOCALAPPDATA%``, and require the same token. Windows-only modules are
stubbed; the server binds an ephemeral loopback port, never 17420 (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.1).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tools.madden_pilot import jobs, win

PILOT = Path(__file__).resolve().parents[1] / "tools" / "madden_pilot"


def _start_fake_seat(handler_cls):
    srv = HTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_seat_url_reads_env(monkeypatch):
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    assert win.seat_url() is None
    monkeypatch.setenv(win.SEAT_URL_ENV, "  http://127.0.0.1:17420/  ")
    assert win.seat_url() == "http://127.0.0.1:17420"


def test_seat_url_defaults_to_virtual_seat_when_bridge_healthy(monkeypatch):
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    monkeypatch.setattr(win, "under_test", lambda: False)
    monkeypatch.setattr(win, "_probe_seat", lambda url: url == win.DEFAULT_SEAT_URL)
    assert win.seat_url() == win.DEFAULT_SEAT_URL

    monkeypatch.setattr(win, "_probe_seat", lambda url: False)
    assert win.seat_url() is None


def test_seat_url_local_opt_out_skips_probe(monkeypatch):
    probed = []
    monkeypatch.setattr(win, "under_test", lambda: False)
    monkeypatch.setattr(win, "_probe_seat", lambda url: probed.append(url) or True)

    monkeypatch.setenv(win.SEAT_LOCAL_ENV, "1")
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    assert win.seat_url() is None

    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    monkeypatch.setenv(win.SEAT_URL_ENV, "local")
    assert win.seat_url() is None
    assert probed == []


def test_win_call_routes_to_seat_bridge_and_converts_paths(monkeypatch, tmp_path):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen["req"] = json.loads(raw.decode())
            body = json.dumps({"ok": True, "windows": [{"title": "Madden NFL 27"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, url = _start_fake_seat(Handler)
    try:
        monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
        monkeypatch.setenv(win.SEAT_URL_ENV, url)
        monkeypatch.setattr(win, "to_windows_path", lambda p: f"W:\\{Path(p).name}")
        out_png = tmp_path / "frame.png"
        res = win.call(["look", "--title", "^Madden NFL 27$", "--out", str(out_png)])
        assert res["ok"] is True
        assert seen["req"]["args"] == ["look", "--title", "^Madden NFL 27$", "--out", "W:\\frame.png"]
        assert seen["req"]["timeout"] == win.DEFAULT_TIMEOUT_S
    finally:
        srv.shutdown()
        srv.server_close()


def test_win_call_raises_winerror_on_seat_failure(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            body = json.dumps({"ok": False, "error": "no matching window"}).encode()
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, url = _start_fake_seat(Handler)
    try:
        monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
        monkeypatch.setenv(win.SEAT_URL_ENV, url)
        with pytest.raises(win.WinError, match="no matching window"):
            win.call(["windows"])
    finally:
        srv.shutdown()
        srv.server_close()


def test_refuse_under_test_blocks_kill_and_run_even_with_seat_url(monkeypatch):
    monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
    monkeypatch.setenv(win.SEAT_URL_ENV, "http://127.0.0.1:17420")
    with pytest.raises(win.WinError, match="refusing win_agent 'kill'"):
        win.call(["kill", "--name", "Madden27.exe"])
    with pytest.raises(win.WinError, match="refusing win_agent 'run'"):
        win.call(["run", "--exe", "C:\\foo.exe"])


def test_default_launch_runner_uses_seat_bridge_when_configured(monkeypatch):
    monkeypatch.setenv(win.SEAT_URL_ENV, "http://127.0.0.1:17420")
    monkeypatch.setattr(jobs, "manager_dir", lambda: "/mnt/c/Madden27Modding/MMC")
    monkeypatch.setattr(win, "to_windows_path", lambda p: "C:\\Madden27Modding\\MMC\\MMCModManager.exe")
    calls = []
    monkeypatch.setattr(win, "call", lambda cmd, timeout=None: calls.append(cmd) or {"ok": True})
    runner = jobs._default_launch_runner("Mu Tune")
    runner(["ignored"])
    assert calls == [["run", "--exe", "C:\\Madden27Modding\\MMC\\MMCModManager.exe", "--args", "-launch", "Mu Tune"]]


# ---------------------------------------------------------------- the bridge is win_agent.serve

def _load_by_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def seat_agent(monkeypatch):
    """``win_agent`` loaded with its Windows-only modules stubbed (the bridge imports it by path)."""
    win32api = types.ModuleType("win32api")
    win32api.GetCursorPos = lambda: (500, 500)
    win32api.GetSystemMetrics = lambda i: 0
    win32api.keybd_event = lambda *a: None
    win32con = types.ModuleType("win32con")
    win32con.GWL_STYLE = -16
    win32con.GWL_EXSTYLE = -20
    win32con.SW_RESTORE = 9
    win32con.SW_SHOW = 5
    for name, mod in {"win32api": win32api, "win32con": win32con,
                      "win32gui": types.ModuleType("win32gui"),
                      "win32process": types.ModuleType("win32process")}.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return _load_by_path("madden_pilot_win_agent_seat_under_test", PILOT / "win_agent.py")


def _bridge():
    return _load_by_path("madden_pilot_seat2_bridge_under_test", PILOT / "seat2_bridge.py")


def _post_json(url: str, path: str, payload: dict, token: str | None = None, timeout: float = 10.0):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Mu-Token"] = token
    req = urllib.request.Request(url + path, data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _fake_interpreter(monkeypatch, bridge, stdout: str = '{"ok": true}', rc: int = 0, raises=None):
    """A fake child interpreter for the bridge's one-shot path; returns the argv each spawn got."""
    calls = []

    def run(argv, capture_output=True, text=True, timeout=None):
        calls.append(list(argv))
        if raises is not None:
            raise raises(argv, timeout)
        return types.SimpleNamespace(returncode=rc, stdout=stdout, stderr="")

    monkeypatch.setattr(bridge, "subprocess", types.SimpleNamespace(
        run=run, TimeoutExpired=subprocess.TimeoutExpired))
    return calls


@pytest.fixture
def running_bridge(seat_agent, monkeypatch, tmp_path):
    """Seat 2's bridge, through its real ``main``, on an ephemeral loopback port."""
    bridge = _bridge()
    state = tmp_path / "seat2" / "agent.json"
    monkeypatch.setenv(bridge.STATE_ENV, str(state))
    monkeypatch.setattr(bridge, "PORT", 0)
    monkeypatch.setattr(bridge, "load_win_agent", lambda: seat_agent)
    thread = threading.Thread(target=bridge.main, daemon=True)
    thread.start()
    for _ in range(100):
        if state.exists():
            break
        time.sleep(0.05)
    assert state.exists()
    info = json.loads(state.read_text())
    url = f"http://127.0.0.1:{info['port']}"
    try:
        yield bridge, state, url, info["token"]
    finally:
        if thread.is_alive():
            try:
                _post_json(url, "/shutdown", {}, token=info["token"])
            except Exception:  # noqa: BLE001 - a failed cleanup must not mask the test
                pass
        thread.join(5)
    assert not thread.is_alive()


def test_bridge_calls_win_agent_serve_on_its_port_and_seat2_state_file(seat_agent, monkeypatch):
    bridge = _bridge()
    seen = {}

    def serve(**kwargs):
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(bridge, "load_win_agent", lambda: types.SimpleNamespace(
        serve=serve, default_state_file=seat_agent.default_state_file,
        _DaemonHandler=seat_agent._DaemonHandler))
    monkeypatch.setattr(bridge, "PORT", 17420)
    monkeypatch.delenv(bridge.STATE_ENV, raising=False)
    assert bridge.main() == 0
    assert seen["port"] == 17420
    # Seat 2's state is NOT under `%LOCALAPPDATA%`: the WSL user cannot read MuAgent's AppData (R4).
    assert seen["state_file"] == seat_agent.default_state_file(base=bridge.SEAT2_STATE_DIR)
    assert seen["state_file"].startswith(r"C:\Madden27Modding\MuPilot\state\agent-")
    assert seen["state_file"].endswith(".json")


def test_bridge_state_file_env_override(seat_agent, monkeypatch, tmp_path):
    bridge = _bridge()
    seen = {}
    monkeypatch.setattr(bridge, "load_win_agent", lambda: types.SimpleNamespace(
        serve=lambda **kw: seen.update(kw) or 0,
        default_state_file=seat_agent.default_state_file,
        _DaemonHandler=seat_agent._DaemonHandler))
    target = str(tmp_path / "seat2" / "agent.json")
    monkeypatch.setenv(bridge.STATE_ENV, target)
    assert bridge.main() == 0
    assert seen["state_file"] == target


def test_bridge_serves_daemon_verbs_through_win_agent_serve(running_bridge, seat_agent,
                                                            monkeypatch):
    bridge, _state, url, token = running_bridge
    monkeypatch.setattr(seat_agent, "list_windows", lambda title_re=None: [])

    with urllib.request.urlopen(url + "/health", timeout=5) as resp:
        health = json.loads(resp.read())
    # The bridge's old fields are all still there, plus the daemon's sha.
    for key in ("ok", "user", "session_id", "pid", "python"):
        assert key in health
    assert health["ok"] is True and "agent_sha256" in health

    assert _post_json(url, "/call", {"args": ["windows"]}) == (
        403, {"ok": False, "error": "bad token"})
    status, body = _post_json(url, "/call", {"args": ["windows"], "timeout": 10}, token=token)
    assert (status, body) == (200, {"ok": True, "windows": []})


@pytest.mark.parametrize("args", [
    ["run", "--exe", r"C:\Program Files\EA Games\Madden NFL 27\Madden27.exe"],
    ["record", "--title", "^Madden NFL 27$", "--dir", r"C:\clips\001",
     "--seconds", "1", "--fps", "2"],
])
def test_bridge_runs_a_one_shot_verb_as_its_own_child(running_bridge, monkeypatch, args):
    """`run`/`record` must never be the daemon's child (or answer 409): the bridge spawns them."""
    bridge, _state, url, token = running_bridge
    calls = _fake_interpreter(monkeypatch, bridge, stdout=json.dumps({"ok": True, "pid": 4242}))
    status, body = _post_json(url, "/call", {"args": args, "timeout": 5}, token=token)
    assert (status, body) == (200, {"ok": True, "pid": 4242})
    assert "one_shot" not in body
    assert calls == [[sys.executable, str(bridge.WIN_AGENT), *args]]


def test_bridge_answers_422_when_the_child_says_not_ok(running_bridge, monkeypatch):
    bridge, _state, url, token = running_bridge
    _fake_interpreter(monkeypatch, bridge,
                      stdout=json.dumps({"ok": False, "error": "no window matches"}))
    status, body = _post_json(url, "/call", {"args": ["run", "--exe", "X.exe"], "timeout": 5},
                              token=token)
    assert (status, body) == (422, {"ok": False, "error": "no window matches"})


def test_bridge_answers_504_on_the_bodys_timeout(running_bridge, monkeypatch):
    bridge, _state, url, token = running_bridge
    calls = _fake_interpreter(
        monkeypatch, bridge,
        raises=lambda argv, timeout: subprocess.TimeoutExpired(argv, timeout or 0))
    status, body = _post_json(url, "/call",
                              {"args": ["record", "--dir", "D", "--seconds", "1", "--fps", "1"],
                               "timeout": 0.25}, token=token)
    assert status == 504 and "timed out after 0.25s" in body["error"]
    assert calls and calls[0][2] == "record"


def test_a_one_shot_verb_needs_the_token_too(running_bridge, monkeypatch):
    bridge, _state, url, _token = running_bridge
    calls = _fake_interpreter(monkeypatch, bridge)
    assert _post_json(url, "/call", {"args": ["run", "--exe", "X.exe"], "timeout": 5}) == (
        403, {"ok": False, "error": "bad token"})
    assert _post_json(url, "/call", {"args": ["record"], "timeout": 5}, token="0" * 32) == (
        403, {"ok": False, "error": "bad token"})
    assert calls == []                       # nothing ran before the token was checked


def test_bridge_shutdown_clears_its_state_file_and_stops(running_bridge):
    _bridge_mod, state, url, token = running_bridge
    assert _post_json(url, "/shutdown", {}, token=token) == (200, {"ok": True})
    for _ in range(100):
        if not state.exists():
            break
        time.sleep(0.05)
    assert not state.exists()
