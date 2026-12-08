"""Offline tests for the long-lived Windows agent (`win_agent.py serve`, PILOT_SPEED_AND_UNKNOWNS_PLAN §2.1).

Everything Windows-only is stubbed in ``sys.modules`` (win32*, mss, winrt OCR) and the HTTP servers
bind an ephemeral port on 127.0.0.1 — never 17420/17421. No Windows, no Madden, no database.
"""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from PIL import Image

PILOT = Path(__file__).resolve().parents[1] / "tools" / "madden_pilot"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def agent(monkeypatch):
    """win_agent loaded with its Windows-only modules stubbed."""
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
    mod = _load("madden_pilot_win_agent_serve_under_test", PILOT / "win_agent.py")
    monkeypatch.setattr(mod, "_OCR_ENGINE", None)
    if hasattr(mod, "_CPU_OCR_MOD"):
        monkeypatch.setattr(mod, "_CPU_OCR_MOD", None)
    if hasattr(mod, "_LAST_OCR_BACKEND"):
        monkeypatch.setattr(mod, "_LAST_OCR_BACKEND", None)
    monkeypatch.delenv("MU_PILOT_OCR", raising=False)
    return mod


def _window(foreground=True, elevated=False):
    return {"hwnd": 7, "title": "Madden NFL 27", "pid": 1, "exe": "Madden27.exe",
            "rect": [0, 0, 2560, 1440], "foreground": foreground, "minimized": not foreground,
            "elevated": elevated, "style": "0x14000000", "exstyle": "0x0"}


@pytest.fixture
def rig(agent, monkeypatch):
    """A window that is already in front, a no-op press sender and a clear abort corner."""
    state = {"foreground": True, "sent": [], "corner": False, "windows": []}

    def find_window(title_re):
        w = _window(state["foreground"])
        if not state["foreground"]:
            raise agent.AgentError("not the foreground window", window=w)
        return w

    monkeypatch.setattr(agent, "find_window", find_window)
    monkeypatch.setattr(agent, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(agent, "send_scan", lambda name, hold: state["sent"].append((name, hold)))
    monkeypatch.setattr(agent, "in_abort_corner", lambda: state["corner"])
    monkeypatch.setattr(agent, "list_windows", lambda title_re=None: list(state["windows"]))
    return state


def _one_shot(agent, capsys, argv):
    code = agent.main(argv)
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def install_mss(monkeypatch, image=None):
    """Fake ``mss``: every grab returns ``state["image"]``, which a test may swap."""
    state = {"image": image if image is not None else Image.new("RGB", (160, 90), (10, 20, 30)),
             "grabs": 0, "regions": []}

    class Session:
        def grab(self, region):
            state["grabs"] += 1
            state["regions"].append(region)
            im = state["image"]
            return types.SimpleNamespace(size=im.size, bgra=im.tobytes("raw", "BGRX"))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    mod = types.ModuleType("mss")
    mod.mss = Session
    monkeypatch.setitem(sys.modules, "mss", mod)
    return state


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__path__ = []
    for key, value in attrs.items():
        setattr(mod, key, value)
    return mod


def install_winrt(monkeypatch, lines=None):
    """Fake ``winrt`` OCR stack that records the image bytes the engine was given."""
    rec = {
        "engine_builds": 0,
        "seen": [],
        "lines": lines if lines is not None else [
            ("MAIN MENU", [("MAIN", (1, 2, 3, 4)), ("MENU", (5, 6, 7, 8))]),
            ("FRANCHISE", [("FRANCHISE", (9, 10, 11, 12))]),
        ],
    }

    class Ret:
        def __init__(self, x, y, w, h):
            self.x, self.y, self.width, self.height = x, y, w, h

    class Word:
        def __init__(self, text, box):
            self.text = text
            self.bounding_rect = Ret(*box)

    class Line:
        def __init__(self, text, words):
            self.text = text
            self.words = words

    class Result:
        def __init__(self, lines):
            self.lines = lines

    class Bitmap:
        def __init__(self, data):
            self.data = data

    class Decoder:
        def __init__(self, data):
            self.data = data

        async def get_software_bitmap_async(self):
            return Bitmap(self.data)

    class BitmapDecoder:
        @staticmethod
        async def create_async(stream):
            return Decoder(bytes(stream.data))

    class Stream:
        def __init__(self, data=b""):
            self.data = bytearray(data)
            self.pos = 0

        def seek(self, pos, whence=0):
            self.pos = pos

    class InMemoryRandomAccessStream(Stream):
        def __init__(self):
            super().__init__()

    class DataWriter:
        def __init__(self, stream):
            self.stream = stream
            self.buf = bytearray()

        def write_bytes(self, data):
            self.buf.extend(bytes(data))

        async def store_async(self):
            self.stream.data.extend(self.buf)
            self.buf.clear()

        async def flush_async(self):
            return None

    class Engine:
        async def recognize_async(self, bmp):
            rec["seen"].append(bmp.data)
            return Result([Line(text, [Word(t, box) for t, box in words])
                           for text, words in rec["lines"]])

    class OcrEngine:
        @staticmethod
        def try_create_from_user_profile_languages():
            rec["engine_builds"] += 1
            return Engine()

    class File:
        def __init__(self, path):
            self.path = path

        async def open_async(self, mode):
            return Stream(Path(self.path).read_bytes())

    class StorageFile:
        @staticmethod
        async def get_file_from_path_async(path):
            return File(path)

    imaging = _module("winrt.windows.graphics.imaging", BitmapDecoder=BitmapDecoder)
    ocr = _module("winrt.windows.media.ocr", OcrEngine=OcrEngine)
    storage = _module("winrt.windows.storage", FileAccessMode=types.SimpleNamespace(READ=0),
                      StorageFile=StorageFile)
    streams = _module("winrt.windows.storage.streams", DataWriter=DataWriter,
                      InMemoryRandomAccessStream=InMemoryRandomAccessStream)
    graphics = _module("winrt.windows.graphics", imaging=imaging)
    media = _module("winrt.windows.media", ocr=ocr)
    storage_pkg = _module("winrt.windows.storage", streams=streams)
    storage_pkg.FileAccessMode = storage.FileAccessMode
    storage_pkg.StorageFile = storage.StorageFile
    windows = _module("winrt.windows", graphics=graphics, media=media, storage=storage_pkg)
    winrt = _module("winrt", windows=windows)
    for name, mod in {
        "winrt": winrt,
        "winrt.windows": windows,
        "winrt.windows.graphics": graphics,
        "winrt.windows.graphics.imaging": imaging,
        "winrt.windows.media": media,
        "winrt.windows.media.ocr": ocr,
        "winrt.windows.storage": storage_pkg,
        "winrt.windows.storage.streams": streams,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return rec


# ---------------------------------------------------------------- the daemon's HTTP surface

def _url(srv) -> str:
    return f"http://127.0.0.1:{srv.server_port}"


def _post(url: str, path: str, payload: dict, token: str | None = None, timeout: float = 10.0):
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


def _get(url: str, path: str):
    with urllib.request.urlopen(url + path, timeout=5) as resp:
        return resp.status, json.loads(resp.read())


# Waits in this file's concurrency tests are deadlines, never fixed pauses followed by a threshold:
# the suite runs with ~1500 other tests on JR's PC and other work beside it, so a test that sampled
# `/health` after `sleep(0.15)` went red once under load. A handshake or a join gets a generous bound,
# and a state that must be *observed* is polled until it holds (audit-c1 F2/F3 load fix).
HANDSHAKE_S = 30.0
JOIN_S = 30.0
STATE_S = 20.0
POLL_S = 0.02


def _wait_health(url: str, predicate, timeout: float = STATE_S) -> dict:
    """Poll `/health` until `predicate(body)` holds; return the last body seen at the deadline.

    A probe that fails on a loaded box (a reset connection, a slow accept) is retried rather than
    failing the test: what the caller asserts is the daemon's *state*, not one round trip's luck."""
    deadline = time.monotonic() + timeout
    body: dict = {}
    while True:
        try:
            body = _get(url, "/health")[1]
        except Exception:                      # noqa: BLE001 - retried until the deadline
            body = {}
        if body and predicate(body):
            return body
        if time.monotonic() >= deadline:
            return body
        time.sleep(POLL_S)


def _wait_busy(url: str, busy: bool = True, timeout: float = STATE_S) -> dict:
    """`/health` once `busy_s` is above (or back at) zero, or at the deadline."""
    if busy:
        return _wait_health(url, lambda body: body.get("busy_s", 0) > 0, timeout)
    return _wait_health(url, lambda body: body.get("busy_s", 0) == 0, timeout)


@pytest.fixture
def daemon(agent, rig, tmp_path):
    srv = agent.create_server(port=0, state_file=str(tmp_path / "agent.json"))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield srv, _url(srv), srv.mu_token
    finally:
        srv.shutdown()
        srv.server_close()


def test_run_command_matches_one_shot_for_every_verb(agent, rig, capsys, monkeypatch, tmp_path):
    """A daemon call and `main()` answer identically because both go through `run_command`."""
    install_mss(monkeypatch)
    install_winrt(monkeypatch)
    monkeypatch.setattr(agent, "_pids_of", lambda name: [])
    fake_subprocess = types.SimpleNamespace(
        Popen=lambda argv, **kw: types.SimpleNamespace(pid=4242),
        DEVNULL=-3, DETACHED_PROCESS=0x8, CREATE_NEW_PROCESS_GROUP=0x200)
    monkeypatch.setattr(agent, "subprocess", fake_subprocess)
    clock = {"now": 0.0}
    monkeypatch.setattr(agent, "time", types.SimpleNamespace(
        sleep=lambda s: clock.__setitem__("now", clock["now"] + 10.0),
        monotonic=lambda: clock["now"]))

    out = tmp_path / "frame.png"
    cases = [
        ["windows"],
        ["focus", "--title", "Madden"],
        ["look", "--title", "Madden", "--out", str(out), "--hash", "--digest"],
        ["key", "--name", "down", "--times", "2", "--gap", "0.1"],
        ["processes", "--names", "Madden27.exe,EADesktop.exe"],
        ["kill", "--name", "Madden27.exe"],
        ["wait_change", "--title", "Madden", "--digest", "0" * 40, "--timeout", "1"],
        ["record", "--title", "Madden", "--dir", str(tmp_path / "clip"),
         "--seconds", "1", "--fps", "3", "--width", "320"],
        ["run", "--exe", r"C:\Games\Madden27.exe"],
    ]
    for argv in cases:
        one = _one_shot(agent, capsys, argv)
        via_daemon = agent.run_command(argv)
        assert via_daemon == one[1], argv
    # The output that was compared carries the digest/timing fields, not only `ok`.
    look = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--digest"])
    assert re.fullmatch(r"[0-9a-f]{40}", look["digest"])
    assert set(look["timing_ms"]) == {"capture", "ocr", "save"}


def test_missing_or_wrong_token_is_403(daemon):
    _srv, url, token = daemon
    assert _post(url, "/call", {"args": ["windows"]}) == (403, {"ok": False, "error": "bad token"})
    assert _post(url, "/call", {"args": ["windows"]}, token="0" * 32) == (
        403, {"ok": False, "error": "bad token"})
    assert _post(url, "/shutdown", {}, token="nope")[0] == 403


def test_one_shot_verbs_answer_409(daemon):
    _srv, url, token = daemon
    for verb in ("run", "record"):
        status, body = _post(url, "/call", {"args": [verb], "timeout": 60}, token=token)
        assert status == 409
        assert body == {"ok": False, "error": "one-shot verb", "one_shot": True}


def test_a_served_command_answers_the_one_shot_dict(daemon, agent, capsys):
    _srv, url, token = daemon
    one = _one_shot(agent, capsys, ["windows"])
    assert one[0] == 0
    status, body = _post(url, "/call", {"args": ["windows"], "timeout": 10}, token=token)
    assert (status, body) == (200, one[1])


def test_health_reports_the_bridge_fields(daemon):
    srv, url, _token = daemon
    status, body = _get(url, "/health")
    assert status == 200
    for key in ("ok", "pid", "session_id", "agent_sha256", "user", "python", "busy_s"):
        assert key in body
    assert body["ok"] is True and body["pid"] == os.getpid()
    assert body["busy_s"] == 0.0                       # nothing holds the command lock (F2)


def test_the_lock_serialises_two_concurrent_calls(agent, monkeypatch, rig, tmp_path):
    srv = agent.create_server(port=0, state_file=str(tmp_path / "agent.json"))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        entered = threading.Event()
        release = threading.Event()
        state = {"active": 0, "max": 0}
        guard = threading.Lock()

        def slow_ensure(title, wait_s=20.0, deadline=None):
            with guard:
                state["active"] += 1
                state["max"] = max(state["max"], state["active"])
            entered.set()
            release.wait(60)
            with guard:
                state["active"] -= 1
            return _window()

        monkeypatch.setattr(agent, "ensure_foreground", slow_ensure)
        results = []

        def call():
            results.append(_post(_url(srv), "/call", {"args": ["key", "--name", "down"],
                                                      "timeout": 30}, token=srv.mu_token))

        first = threading.Thread(target=call)
        first.start()
        assert entered.wait(HANDSHAKE_S), "the first call never reached the daemon"
        second = threading.Thread(target=call)
        second.start()
        time.sleep(0.2)                   # a pause, not a threshold: the assertion is "no overlap"
        assert state["max"] == 1 and state["active"] == 1     # the second waits for the lock
        release.set()
        first.join(JOIN_S)
        second.join(JOIN_S)
        assert [r[0] for r in results] == [200, 200]
        assert state["max"] == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_shutdown_answers_then_exits_and_clears_the_state_file(agent, tmp_path):
    path = tmp_path / "MuPilot" / "agent.json"
    thread = threading.Thread(target=agent.serve, kwargs={"port": 0, "state_file": str(path)},
                              daemon=True)
    thread.start()
    deadline = time.monotonic() + STATE_S             # a deadline, not a fixed count of sleeps
    while time.monotonic() < deadline and not path.exists():
        time.sleep(POLL_S)
    assert path.exists()
    info = json.loads(path.read_text())
    status, body = _post(f"http://127.0.0.1:{info['port']}", "/shutdown", {}, token=info["token"])
    assert (status, body) == (200, {"ok": True})
    thread.join(JOIN_S)
    assert not thread.is_alive()
    assert not path.exists()


def test_state_file_holds_port_token_pid_session_and_sha(agent, tmp_path):
    path = tmp_path / "MuPilot" / "agent-3.json"
    srv = agent.create_server(port=0, state_file=str(path))
    try:
        info = json.loads(path.read_text())
        assert info["port"] == srv.server_port
        assert info["pid"] == os.getpid()
        assert info["session_id"] == agent.session_id()
        assert re.fullmatch(r"[0-9a-f]{32}", info["token"])
        assert info["agent_sha256"] == agent.agent_sha256()
        assert isinstance(info["started"], str) and info["started"]
    finally:
        srv.server_close()


def test_default_state_file_is_local_app_data_and_overridable(agent, monkeypatch, tmp_path):
    monkeypatch.delenv(agent.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\jr\AppData\Local")
    digest = agent.path_digest()
    assert re.fullmatch(r"[0-9a-f]{8}", digest)
    assert agent.default_state_file(3) == \
        rf"C:\Users\jr\AppData\Local\MuPilot\agent-3-{digest}.json"
    monkeypatch.setenv(agent.STATE_DIR_ENV, str(tmp_path))
    assert agent.default_state_file(3) == f"{tmp_path}/agent-3-{digest}.json"
    # A caller may name the digest (a test, or a client that computed the same one).
    assert agent.default_state_file(3, digest="deadbeef") == f"{tmp_path}/agent-3-deadbeef.json"
    # Seat 2's explicit base always wins (it is not under `%LOCALAPPDATA%`; plan R4).
    assert agent.default_state_file(3, base=r"C:\Madden27Modding\MuPilot\state") == \
        rf"C:\Madden27Modding\MuPilot\state\agent-3-{digest}.json"


def test_the_state_file_name_and_port_carry_the_checkout_digest(agent, monkeypatch, tmp_path):
    """Two checkouts get their own state file and their own port (audit-c1 F5).

    Red on the parent: the name was `agent-<sid>.json` and the port a fixed 17421, so a second
    checkout shut down and replaced the first one's daemon on every call."""
    monkeypatch.delenv(agent.DAEMON_PORT_ENV, raising=False)
    monkeypatch.setenv(agent.STATE_DIR_ENV, str(tmp_path))
    digest = agent.path_digest()
    assert agent.default_state_file(1).endswith(f"agent-1-{digest}.json")
    assert agent.path_digest("C:\\a\\win_agent.py") != agent.path_digest("C:\\b\\win_agent.py")
    # The Windows path and the `wslpath` form of one file normalise to the same digest.
    assert agent.path_digest("C:\\A\\win_agent.py") == agent.path_digest("c:/a/win_agent.py")
    assert agent.default_daemon_port() == agent.DAEMON_PORT + int(digest, 16) % agent.DAEMON_PORT_SPAN
    assert agent.DAEMON_PORT_SPAN > 1                   # more than one checkout can coexist
    monkeypatch.setenv(agent.DAEMON_PORT_ENV, "17431")
    assert agent.default_daemon_port() == 17431         # the override always wins


def test_server_refuses_a_non_loopback_bind(agent, tmp_path):
    with pytest.raises(agent.AgentError, match="127.0.0.1 only"):
        agent.create_server(port=0, state_file=str(tmp_path / "a.json"), host="0.0.0.0")


# ---------------------------------------------------------------- the port is exclusive (audit-c1 F1)

def test_a_second_server_cannot_bind_a_port_a_first_one_holds(agent, tmp_path):
    """`SO_REUSEADDR` let a second daemon share the listening port on Windows (audit-c1 F1).

    Red on the parent: `allow_reuse_address = True`, so this second bind succeeded — two daemons,
    two command locks and two tokens on one port."""
    first = agent.create_server(port=0, state_file=str(tmp_path / "first.json"))
    try:
        with pytest.raises(OSError) as error:
            agent.create_server(port=first.server_port, state_file=str(tmp_path / "second.json"))
        assert agent.address_in_use(error.value)
        assert agent._DaemonServer.allow_reuse_address is False
    finally:
        first.server_close()


def test_serve_exits_nonzero_with_one_json_line_when_the_port_is_held(agent, tmp_path, capsys):
    """A bind failure is one clear line and a non-zero exit, never a traceback (audit-c1 F1)."""
    first = agent.create_server(port=0, state_file=str(tmp_path / "first.json"))
    try:
        code = agent.serve(port=first.server_port, state_file=str(tmp_path / "second.json"))
    finally:
        first.server_close()
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    body = json.loads(lines[0])
    assert code != 0
    assert body["ok"] is False and body["port_in_use"] is True
    assert str(first.server_port) in body["error"]
    assert not (tmp_path / "second.json").exists()      # a failed start writes no state file


def test_serve_names_the_derived_port_it_could_not_bind(agent, monkeypatch, capsys, tmp_path):
    """With no `--port`, the failure names the port the daemon actually tried (audit-c1 F1)."""
    first = agent.create_server(port=0, state_file=str(tmp_path / "first.json"))
    try:
        monkeypatch.setattr(agent, "default_daemon_port", lambda: first.server_port)
        code = agent.serve(state_file=str(tmp_path / "second.json"))
    finally:
        first.server_close()
    body = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code != 0 and body["port_in_use"] is True
    assert f"127.0.0.1:{first.server_port}" in body["error"]


# ---------------------------------------------------------------- a wedged command (audit-c1 F2)

def _blocking_command(agent, monkeypatch):
    """`run_command` that blocks until `release`, so one command can hold the lock.

    The block is bounded at a generous 60 s (a loaded box, not a fast one, is the worst case) and
    every caller releases it in a `finally`, so a failure never leaves a thread stuck."""
    entered, release = threading.Event(), threading.Event()
    real = agent.run_command

    def run(argv):
        if str(argv[0]) == "windows":
            return real(argv)
        entered.set()
        release.wait(60)
        return {"ok": True, "ran": list(argv)}

    monkeypatch.setattr(agent, "run_command", run)
    return entered, release


def test_a_hung_command_shows_in_health_and_later_calls_are_told_503(agent, rig, monkeypatch,
                                                                     tmp_path):
    """A command that never returns must be visible in `/health`, and later calls must not queue.

    Red on the parent: `/health` said only `ok: true`, so a client could not tell a daemon running a
    slow command from one wedged on a command that will never end. **And a later call waited on the
    lock with no deadline** (H1, M-2465): this test asserted a 504, but the call then ran when the
    wedge cleared. It now answers 503 `busy_not_run`, which means the command never started.

    **Load-independent.** The lock is held until this test releases it (the fake blocks on an event,
    bounded at 60 s), the running call's own budget is 60 s — far past this test's few seconds — so
    its timeout cannot be the explanation for the 503 the next call gets, and `busy_s` is polled to
    a deadline instead of sampled after a fixed sleep. A failed `/health` probe is retried rather
    than failing the test."""
    srv = agent.create_server(port=0, state_file=str(tmp_path / "agent.json"))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    entered, release = _blocking_command(agent, monkeypatch)
    url, token = _url(srv), srv.mu_token
    results: dict = {}

    def running_call():
        results["first"] = _post(url, "/call", {"args": ["look"], "timeout": 60}, token=token)

    first = threading.Thread(target=running_call, daemon=True)
    try:
        first.start()
        assert entered.wait(HANDSHAKE_S), "the fake command never started"
        assert _wait_busy(url)["busy_s"] > 0          # the lock's age is visible (red on the parent)
        for _attempt in range(2):                     # every later call is refused, never queued
            status, body = _post(url, "/call", {"args": ["windows"], "timeout": 0.2}, token=token)
            assert status == 503 and body["busy_not_run"] is True
        assert _wait_busy(url)["busy_s"] > 0          # still the held lock, never a command of its own
        release.set()
        first.join(JOIN_S)
        assert results["first"] == (200, {"ok": True, "ran": ["look"]})
        assert _wait_busy(url, busy=False)["busy_s"] == 0     # idle again once it returns
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_a_command_that_started_and_outlived_its_timeout_is_still_a_504(agent, monkeypatch):
    """504 keeps its meaning: **started** and still running (H1's other half).

    The call takes the lock and its command outlives the body's `timeout`, so the caller is told
    504, never 503 — it may already have pressed a key and must not be re-sent. This is a regression
    guard rather than a red-on-parent test: it pins the distinction the fix turned on."""
    entered, release = _blocking_command(agent, monkeypatch)
    box: dict = {}

    def call():
        box["result"] = agent._execute(["look"], 0.2)

    worker = threading.Thread(target=call, daemon=True)
    try:
        worker.start()
        assert entered.wait(HANDSHAKE_S)
        worker.join(JOIN_S)
        assert box["result"] is None                  # 504: it started and is still running
        release.set()
        worker.join(JOIN_S)
    finally:
        release.set()



# ---------------------------------------------------------------- shutdown waits (audit-c1 F3)

def test_shutdown_refuses_while_a_command_holds_the_lock_and_succeeds_after(agent, rig, monkeypatch,
                                                                           tmp_path):
    """`/shutdown` must not exit mid-`key --hold` and leave the key down (audit-c1 F3).

    Red on the parent: it answered 200 at once and stopped the loop while the press was in flight.
    Now it waits `DAEMON_SHUTDOWN_LOCK_S` for the command lock, answers 409 `busy` (and stays up)
    when it cannot get it, and stops once the command has finished."""
    monkeypatch.setattr(agent, "DAEMON_SHUTDOWN_LOCK_S", 0.2)
    srv = agent.create_server(port=0, state_file=str(tmp_path / "agent.json"))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    entered, release = _blocking_command(agent, monkeypatch)
    url, token = _url(srv), srv.mu_token
    results = {}

    def call():
        results["call"] = _post(url, "/call", {"args": ["key", "--name", "down"], "timeout": 5},
                                token=token)

    press = threading.Thread(target=call, daemon=True)
    try:
        press.start()
        assert entered.wait(HANDSHAKE_S), "the fake command never started"
        status, body = _post(url, "/shutdown", {}, token=token)
        assert status == 409 and body["ok"] is False and body["error"] == "busy"
        # The 409 is only answered after the bounded lock wait, so it carries the lock's age; no
        # fixed pause or threshold is involved (a held lock, not a timing guess, is what it proves).
        assert body["busy_s"] > 0
        assert thread.is_alive() and _get(url, "/health")[0] == 200   # it did not exit
        release.set()
        press.join(JOIN_S)
        assert results["call"][0] == 200               # the press completed first
        assert _post(url, "/shutdown", {}, token=token) == (200, {"ok": True})
        thread.join(JOIN_S)
        assert not thread.is_alive()                   # and now it stops
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- the health surface (L1, L2)

def test_a_bad_content_length_is_400_not_a_crash(agent, daemon):
    """A non-numeric or negative `Content-Length` is a 400 (audit-c1 L2).

    Red on the parent: `int("abc")` raised inside `do_POST`, so the handler died with a traceback
    and the caller saw a dropped connection."""
    _srv, url, token = daemon
    port = int(url.rsplit(":", 1)[-1])
    for bad in ("abc", "-5", "1.5"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest("POST", "/call")
            conn.putheader("X-Mu-Token", token)
            conn.putheader("Content-Length", bad)
            conn.endheaders()
            resp = conn.getresponse()
            body = json.loads(resp.read())
        finally:
            conn.close()
        assert resp.status == 400, bad
        assert body["ok"] is False and "Content-Length" in body["error"]
    assert _get(url, "/health")[0] == 200                 # the daemon is still answering


def test_health_is_refused_for_a_non_loopback_host(agent, daemon):
    """An unauthenticated `/health` must not be readable from a page on another origin (L1)."""
    _srv, url, _token = daemon
    port = int(url.rsplit(":", 1)[-1])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest("GET", "/health", skip_host=True)
        conn.putheader("Host", f"rebind.example:{port}")
        conn.endheaders()
        resp = conn.getresponse()
        body = json.loads(resp.read())
    finally:
        conn.close()
    assert resp.status == 403 and body == {"ok": False, "error": "bad host"}
    assert _get(url, "/health")[0] == 200                 # the loopback Host every client sends works


def test_a_positive_content_length_still_answers_normally(agent, daemon):
    _srv, url, token = daemon
    assert _post(url, "/call", {"args": ["windows"], "timeout": 5}, token=token)[0] == 200



# ---------------------------------------------------------------- wait_change

def test_wait_change_returns_on_the_first_differing_digest(agent, monkeypatch, rig):
    image = Image.new("RGB", (160, 90), (10, 20, 30))
    state = install_mss(monkeypatch, image)
    res = agent.run_command(["wait_change", "--title", "Madden", "--digest", "0" * 40,
                             "--timeout", "1"])
    assert res["ok"] is True and res["changed"] is True
    assert res["digest"] == agent.frame_digest(image)
    assert res["waited_ms"] >= 0
    assert state["grabs"] == 1


def test_wait_change_times_out_when_the_picture_holds(agent, monkeypatch, rig):
    image = Image.new("RGB", (160, 90), (10, 20, 30))
    state = install_mss(monkeypatch, image)
    digest = agent.frame_digest(image)
    started = time.monotonic()
    res = agent.run_command(["wait_change", "--title", "Madden", "--digest", digest,
                             "--timeout", "0.05", "--interval", "0.01"])
    elapsed = time.monotonic() - started
    assert res["ok"] is True and res["changed"] is False and res["digest"] == digest
    assert 0.04 <= elapsed < 1.0
    assert res["waited_ms"] >= 40
    assert state["grabs"] >= 2


def test_wait_change_timeout_is_capped(agent, monkeypatch, rig):
    monkeypatch.setattr(agent, "WAIT_CHANGE_MAX_S", 0.05)
    image = Image.new("RGB", (160, 90), (10, 20, 30))
    install_mss(monkeypatch, image)
    started = time.monotonic()
    res = agent.run_command(["wait_change", "--title", "Madden",
                             "--digest", agent.frame_digest(image),
                             "--timeout", "30", "--interval", "0.01"])
    assert res["ok"] is True and res["changed"] is False
    assert time.monotonic() - started < 0.5


def test_wait_change_respects_the_abort_gesture(agent, monkeypatch, rig):
    install_mss(monkeypatch)
    rig["corner"] = True
    res = agent.run_command(["wait_change", "--title", "Madden", "--digest", "0" * 40,
                             "--timeout", "5"])
    assert res["ok"] is False and res.get("aborted") is True


# ---------------------------------------------------------------- look flags

def test_look_digest_is_stable_and_sensitive_to_one_pixel(agent, monkeypatch, rig, tmp_path):
    image = Image.new("RGB", (160, 90), (10, 20, 30))
    state = install_mss(monkeypatch, image)
    first = agent.run_command(["look", "--title", "Madden", "--out", str(tmp_path / "a.png"),
                               "--digest"])
    second = agent.run_command(["look", "--title", "Madden", "--out", str(tmp_path / "b.png"),
                                "--digest"])
    assert first["digest"] == second["digest"]
    assert re.fullmatch(r"[0-9a-f]{40}", first["digest"])

    changed = image.copy()
    changed.putpixel((10, 10), (255, 255, 255))
    state["image"] = changed
    third = agent.run_command(["look", "--title", "Madden", "--out", str(tmp_path / "c.png"),
                               "--digest"])
    assert third["digest"] != first["digest"]


def test_look_no_save_writes_no_file_and_returns_a_null_png(agent, monkeypatch, rig, tmp_path):
    install_mss(monkeypatch)
    out = tmp_path / "frame.png"
    res = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--no-save"])
    assert res["ok"] is True and res["png"] is None
    assert not out.exists()
    assert set(res["timing_ms"]) == {"capture", "ocr", "save"}
    assert res["timing_ms"]["save"] == 0.0


def test_in_memory_ocr_and_png_ocr_read_identically_with_one_engine(agent, monkeypatch, rig,
                                                                    tmp_path):
    monkeypatch.setenv("MU_PILOT_OCR", "winrt")
    monkeypatch.setattr(agent, "_OCR_ENGINE", None)
    rec = install_winrt(monkeypatch)
    image = Image.new("RGB", (320, 180), (5, 6, 7))
    install_mss(monkeypatch, image)
    out = tmp_path / "frame.png"

    saved = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    memory = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--no-save",
                                "--ocr"])

    assert saved["png"] == str(out) and out.exists()
    assert memory["png"] is None
    assert saved["ocr_backend"] == memory["ocr_backend"] == "winrt"
    assert saved["lines"] == memory["lines"] == ["MAIN MENU", "FRANCHISE"]
    assert saved["words"] == memory["words"]
    assert saved["words"][0] == {"text": "MAIN", "box": [1, 2, 3, 4], "line": 0}
    assert saved["timing_ms"]["ocr"] >= 0 and memory["timing_ms"]["ocr"] >= 0

    assert len(rec["seen"]) == 2
    assert rec["seen"][0] == rec["seen"][1]          # same bytes reach the engine both ways
    assert Image.open(io.BytesIO(rec["seen"][0])).size == (320, 180)
    assert rec["engine_builds"] == 1                 # the OcrEngine is cached


def _install_fake_rapidocr(monkeypatch, lines=None):
    rec = {"builds": 0, "calls": 0}
    lines = lines or [("ADVANCE WEEK", [("ADVANCE", (10, 20, 90, 20)), ("WEEK", (105, 20, 60, 20))])]

    class FakeRapidOCR:
        def __init__(self, params):
            rec["builds"] += 1

        def __call__(self, resized, use_cls=False, return_word_box=True):
            rec["calls"] += 1
            txts = [t for t, _ in lines]
            boxes = [[[10, 20], [170, 20], [170, 40], [10, 40]] for _ in lines]
            wres = [[(wt, 0.99, [[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
                     for wt, (x, y, w, h) in wlist] for _, wlist in lines]
            return types.SimpleNamespace(txts=txts, boxes=boxes, word_results=wres)

    fake_mod = _module(
        "rapidocr",
        EngineType=types.SimpleNamespace(ONNXRUNTIME="ort"),
        LangRec=types.SimpleNamespace(EN="en"),
        ModelType=types.SimpleNamespace(MOBILE="mobile"),
        OCRVersion=types.SimpleNamespace(PPOCRV5="ppocrv5"),
        RapidOCR=FakeRapidOCR,
    )
    monkeypatch.setitem(sys.modules, "rapidocr", fake_mod)
    return rec


def test_default_ocr_uses_cpu_ocr_with_cached_engine_for_png_and_memory(agent, monkeypatch, rig, tmp_path):
    monkeypatch.delenv("MU_PILOT_OCR", raising=False)
    rec = _install_fake_rapidocr(monkeypatch)
    image = Image.new("RGB", (320, 180), (5, 6, 7))
    install_mss(monkeypatch, image)
    out = tmp_path / "frame.png"

    saved = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    memory = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--no-save", "--ocr"])

    assert saved["ok"] is True and memory["ok"] is True
    assert saved["ocr_backend"] == memory["ocr_backend"] == "cpu"
    assert saved["lines"] == memory["lines"] == ["ADVANCE WEEK"]
    assert saved["words"] == memory["words"]
    assert rec["builds"] == 1
    assert rec["calls"] == 2


def test_auto_ocr_falls_back_to_winrt_when_rapidocr_missing(agent, monkeypatch, rig, tmp_path):
    monkeypatch.setenv("MU_PILOT_OCR", "auto")
    monkeypatch.setitem(sys.modules, "rapidocr", None)
    rec = install_winrt(monkeypatch)
    install_mss(monkeypatch, Image.new("RGB", (320, 180), (5, 6, 7)))
    out = tmp_path / "frame.png"

    res = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert res["ok"] is True
    assert res["ocr_backend"] == "winrt"
    assert res["lines"] == ["MAIN MENU", "FRANCHISE"]
    assert rec["engine_builds"] == 1


def test_unset_ocr_defaults_to_cpu_and_refuses_silent_winrt_fallback(agent, monkeypatch, rig, tmp_path):
    """LOW-3: unset MU_PILOT_OCR resolves to DEFAULT_OCR_BACKEND ('cpu'), never silent auto->winrt."""
    monkeypatch.delenv("MU_PILOT_OCR", raising=False)
    monkeypatch.setitem(sys.modules, "rapidocr", None)
    install_winrt(monkeypatch)
    install_mss(monkeypatch, Image.new("RGB", (320, 180), (5, 6, 7)))
    out = tmp_path / "frame.png"

    assert agent.ocr_backend_mode() == agent.DEFAULT_OCR_BACKEND == "cpu"
    refused = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert refused["ok"] is False
    assert "rapidocr" in refused["error"]

    monkeypatch.setenv("MU_PILOT_OCR", "winrt")
    assert agent.ocr_backend_mode("") == "winrt"
    fallback = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr",
                                  "--ocr-backend", "auto"])
    assert fallback["ok"] is True and fallback["ocr_backend"] == "winrt"


def test_explicit_cpu_ocr_refuses_fallback_and_cli_flag_overrides_env(agent, monkeypatch, rig, tmp_path):
    monkeypatch.setenv("MU_PILOT_OCR", "cpu")
    monkeypatch.setitem(sys.modules, "rapidocr", None)
    install_winrt(monkeypatch)
    install_mss(monkeypatch, Image.new("RGB", (320, 180), (5, 6, 7)))
    out = tmp_path / "frame.png"

    refused = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert refused["ok"] is False
    assert "No module named 'rapidocr'" in refused["error"] or "rapidocr" in refused["error"]

    overridden = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr",
                                    "--ocr-backend", "winrt"])
    assert overridden["ok"] is True
    assert overridden["ocr_backend"] == "winrt"
    assert overridden["lines"] == ["MAIN MENU", "FRANCHISE"]

    monkeypatch.setenv("MU_PILOT_OCR", "bogus")
    bad = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    assert bad["ok"] is False and "MU_PILOT_OCR" in bad["error"]


def test_the_plan_constants_are_the_measured_ones(agent):
    """Plan §2.1's numbers, unchanged: the default port, the digest cell and the wait cap."""
    assert agent.DAEMON_PORT == 17421
    assert agent.DIGEST_SIZE == (160, 90)
    assert agent.WAIT_CHANGE_MAX_S == 10.0
    assert agent.ONE_SHOT_VERBS == {"run", "record"}
    # The audit-c1 fixes' own numbers (F1 exclusive bind, F3 bounded shutdown wait, F5 derivation).
    assert agent.DAEMON_PORT_SPAN == 8 and agent.DAEMON_DIGEST_CHARS == 8
    assert agent.DAEMON_SHUTDOWN_LOCK_S == 10.0
    assert agent._DaemonServer.allow_reuse_address is False


# ---------------------------------------------------------- a call that could not start (audit-c1 H1)

def _recording_command(agent, monkeypatch, hold_verb="look"):
    """`run_command` that appends every verb it runs and blocks `hold_verb` on `release`.

    A `windows` read answers at once, so a test can tell "the daemon is answering" from "the command
    started". Returns `(entered, release, ran)`; `ran` is the list of argv lists that actually ran."""
    entered, release, ran = threading.Event(), threading.Event(), []
    real = agent.run_command

    def run(argv):
        if str(argv[0]) == "windows":
            return real(argv)
        ran.append([str(x) for x in argv])
        if str(argv[0]) == hold_verb:
            entered.set()
            release.wait(60)
        return {"ok": True, "ran": list(argv)}

    monkeypatch.setattr(agent, "run_command", run)
    return entered, release, ran


def test_a_key_that_could_not_take_the_lock_answers_503_and_never_runs(agent, rig, monkeypatch,
                                                                      tmp_path):
    """H1 (M-2465): a call that 503s must never run later, on any screen.

    Red on the parent: the key waited on `COMMAND_LOCK` with no deadline, so it ran the moment the
    wedged `look` let go — after the caller had already been told 504/`ran: []`. Now the acquire is
    timed to the caller's own budget and the answer is 503 `busy_not_run`, with the command never
    started, so releasing the wedge leaves nothing queued."""
    srv = agent.create_server(port=0, state_file=str(tmp_path / "agent.json"))
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    entered, release, ran = _recording_command(agent, monkeypatch)
    url, token = _url(srv), srv.mu_token
    results: dict = {}

    def wedged_look():
        results["look"] = _post(url, "/call", {"args": ["look"], "timeout": 60}, token=token)

    hold = threading.Thread(target=wedged_look, daemon=True)
    try:
        hold.start()
        assert entered.wait(HANDSHAKE_S), "the wedged command never started"
        status, body = _post(url, "/call", {"args": ["key", "--name", "down"], "timeout": 0.3},
                             token=token)
        assert status == 503, (status, body)
        assert body["ok"] is False and body["busy_not_run"] is True
        assert not [argv for argv in ran if argv[0] == "key"]      # never started
        release.set()
        hold.join(JOIN_S)
        assert results["look"][0] == 200
        _wait_busy(url, busy=False)                  # the wedge is gone and nothing else holds it
        assert not [argv for argv in ran if argv[0] == "key"], ran   # and nothing ran late
        assert [argv[0] for argv in ran] == ["look"]
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_execute_never_runs_a_command_whose_lock_wait_timed_out(agent, monkeypatch):
    """H1, the unit: `_execute` answers `busy_not_run` and `run_command` is never called.

    Red on the parent: it answered 504 for the waiting command and the command ran after the lock
    was released. A direct call keeps the property independent of the HTTP path."""
    ran: list = []
    monkeypatch.setattr(agent, "run_command", lambda argv: ran.append(list(argv)) or {"ok": True})
    holder_ready, release = threading.Event(), threading.Event()

    def hold():
        assert agent.COMMAND_LOCK.acquire(timeout=HANDSHAKE_S)
        holder_ready.set()
        release.wait(60)
        agent.COMMAND_LOCK.release()

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    try:
        assert holder_ready.wait(HANDSHAKE_S)
        result = agent._execute(["key", "--name", "down"], 0.2)
        assert result is not None and result["busy_not_run"] is True
        assert ran == []                               # never started
        release.set()
        holder.join(JOIN_S)
        assert ran == []                               # and never ran when the lock came free
    finally:
        release.set()
        holder.join(JOIN_S)
        if agent.COMMAND_LOCK.locked():                # never leave the module's lock held
            agent.COMMAND_LOCK.release()


def test_agent_sha256_changes_when_cpu_ocr_changes(monkeypatch, tmp_path):
    """LOW-4: agent_sha256 covers both win_agent.py and sibling cpu_ocr.py."""
    import importlib.util
    import shutil

    for name in ("win32api", "win32con", "win32gui", "win32process"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    wa_copy = tmp_path / "win_agent.py"
    cpu_copy = tmp_path / "cpu_ocr.py"
    shutil.copy2(Path(__file__).resolve().parents[1] / "tools" / "madden_pilot" / "win_agent.py", wa_copy)
    shutil.copy2(Path(__file__).resolve().parents[1] / "tools" / "madden_pilot" / "cpu_ocr.py", cpu_copy)

    def _load(name):
        spec = importlib.util.spec_from_file_location(name, wa_copy)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    sha1 = _load("wa_sha_probe_1").agent_sha256()
    cpu_copy.write_text(cpu_copy.read_text() + "\n# cpu_ocr change\n")
    sha2 = _load("wa_sha_probe_2").agent_sha256()
    assert sha1 != hashlib.sha256(wa_copy.read_bytes()).hexdigest()
    assert sha1 != sha2

