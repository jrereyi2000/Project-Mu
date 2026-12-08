"""WSL wrapper for ``win_agent.py`` (MADDEN_PILOT_AND_TUNING_PLAN §2.1).

``call(["look", "--title", "Madden NFL 27", "--out", "/home/.../shot.png", "--ocr"])`` sends one
command to the Windows side over the first transport that answers (PILOT_SPEED_AND_UNKNOWNS_PLAN
§2.2):

1. ``refuse_under_test`` (a test may never act on the live PC);
2. the Seat 2 bridge, when ``seat_url()`` names one (``MU_PILOT_SEAT_URL``, else the default probe);
3. the Seat 1 loopback daemon (``win_agent.py serve``), unless ``MU_PILOT_DAEMON=0``: read its state
   file for port and token, ``GET /health`` in 0.5 s (retried briefly, so one miss does not start a
   second daemon), restart it when its ``agent_sha256`` is not the local ``win_agent.py``'s, start it
   when nothing answers, and skip it for one call when it reports itself wedged (``busy_s`` past
   ``daemon_busy_stale_s``). The state file is per checkout and the daemon's port is derived from the
   same digest, so two checkouts run side by side instead of restarting each other's agent;
4. today's one-process-per-command path (``python.exe win_agent.py <verb>`` under the Windows venv
   interpreter, ``MU_WIN_PYTHON``), also used for a ``409 one_shot`` verb such as ``run``/``record``.

A one-shot call converts the script path and the path arguments (``--out``, ``--small``, ``--dir``,
``--exe`` values, and any ``os.PathLike``) with ``wslpath -w``, parses the last JSON line on stdout
and returns it. It raises ``WinError`` when the interpreter is missing, the run times out, stdout
holds no JSON, the JSON says ``"ok": false``, or the exit code is nonzero.

Self-contained (same pattern as ``tools/mod_builder/harness.py``).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePath
from typing import Any, Sequence

DEFAULT_PYTHON = "/mnt/c/Madden27Modding/MuPilot/venv/Scripts/python.exe"
SEAT_URL_ENV = "MU_PILOT_SEAT_URL"
SEAT_LOCAL_ENV = "MU_PILOT_LOCAL"
OCR_BACKEND_ENV = "MU_PILOT_OCR"
DEFAULT_SEAT_URL = "http://127.0.0.1:17420"
SEAT_PROBE_TIMEOUT_S = 0.25
AGENT = Path(__file__).resolve().with_name("win_agent.py")
CPU_OCR = Path(__file__).resolve().with_name("cpu_ocr.py")

# The shared loopback token (§2.1): the daemon and the Seat 2 bridge answer `POST /call` and
# `POST /shutdown` only with this header. It is a shared secret read from a state file both sides can
# read; loopback-only binding is the other half (§5.4(B)).
TOKEN_HEADER = "X-Mu-Token"

# Seat 2's state file (plan R4, measured by spike S-B on 2026-11-21): `/mnt/c/Users/MuAgent/
# AppData/Local` is **Permission denied** from the WSL user, so Seat 2's state file goes to
# `C:\Madden27Modding\MuPilot\state\` instead of `%LOCALAPPDATA%`. Its name carries the session id
# and, since audit-c1 F5, `win_agent.py`'s path digest (`agent-<session_id>-<digest>.json`), and
# Seat 2's Windows session id is not fixed, so the newest `agent-*.json` there is read unless
# `MU_SEAT2_STATE` names one file. A file that cannot be read is not fatal: the bridge is called
# without the header and its own 403 is the error.
SEAT2_STATE_ENV = "MU_SEAT2_STATE"
SEAT2_STATE_DIR = "/mnt/c/Madden27Modding/MuPilot/state"
SEAT2_STATE = f"{SEAT2_STATE_DIR}/agent-1.json"      # the pre-F5 name: the constant, never the read

# Which box a run happened on (JR, 2026-11-17: a second PC is coming for ~two months, and two
# boxes driving the pilot must never be confused). Every artefact a run writes carries this name,
# so a failure index can group by box and a board claim can name the box it holds.
MACHINE_ENV = "MU_PILOT_MACHINE"   # what a second box sets (`pc2`); never a per-run prompt
MACHINE_HOSTS = {"jean-rafael": "pc1"}   # this box's own host name -> its short pilot name
MACHINE_NAME_MAX = 32              # a short, stable name, not a host FQDN

# Options whose value is a file path (converted to Windows form).
PATH_OPTIONS = {"--out", "--small", "--dir", "--exe"}

# The driver's own `record` cap (win_agent.MAX_RECORD_S; that module is Windows-only, so the
# wrapper carries the number too and `tests/test_madden_pilot_capture.py` pins the two together).
# Raised from 30 to 600 s on 2026-11-13 (JR): one halftime show is over three minutes.
MAX_RECORD_S = 600
DEFAULT_TIMEOUT_S = 60
RECORD_TIMEOUT_SLACK_S = 30          # start-up, focus settle and the last frame's write

# A test may never end or start the live game, and it must say so before it talks to the driver at all
# (audit-11 M-1440/M-1442 F1: a unit test really killed Madden27.exe on 2026-11-13). `pytest` sets
# PYTEST_CURRENT_TEST for every test phase; `kill`, `run` and the daemon's `serve` are refused whatever
# the environment says, except that a test may opt into `serve` against a **fake** interpreter to
# exercise the client's auto-start (it starts a loopback agent, not Madden). Every other command needs
# that explicit opt-in (`tests/conftest.py` has the other half: any `win.call` from a test raises
# unless the opt-in is set and the test drives a fake interpreter).
UNDER_TEST_ENV = "PYTEST_CURRENT_TEST"
ALLOW_IN_TESTS_ENV = "MU_ALLOW_WIN_IN_TESTS"
TEST_FORBIDDEN_VERBS = frozenset({"kill", "run", "serve"})
TEST_OPT_IN_VERBS = frozenset({"serve"})

# WSL's interop relay fails intermittently when the guest heap is fragmented: each call opens four
# hvsocket channels and each needs a contiguous 512 KiB ring, so the allocation can fail and the
# relay gives up about 10 s later with `UtilAcceptVsock:281: accept4 failed 110`
# (docs/reference/WSL_VSOCK_INTEROP.md §1, §5.3). The Windows process may or may not have run, so
# only commands that change nothing by running twice are retried: a `key` retried could double-press
# and a `run` could launch a second process.
VSOCK_MARKERS = ("UtilAcceptVsock", "accept4 failed 110")
RETRYABLE_VERBS = frozenset({"windows", "focus", "look", "kill"})
RETRY_ATTEMPTS = 3                  # the first try plus at most two more
RETRY_BACKOFF_S = 4.0               # gives the guest kernel time to compact between attempts
RETRY_MIN_ATTEMPT_S = 1.0           # no attempt starts with less of the call's own budget left

# The Seat 1 daemon (plan §2.2). Its state file is
# `%LOCALAPPDATA%\MuPilot\agent-<session_id>-<digest>.json` on the Windows side — the primary desktop
# is session 1 — written by `win_agent.py serve` and read here as the `wslpath -u` form of
# `C:\Users\jrere\AppData\Local\MuPilot\agent-1-<digest>.json`. The digest is of `win_agent.py`'s
# *path*, so two checkouts run side by side instead of restarting each other's daemon (audit-c1 F5).
# A second box (PC2) points `MU_PILOT_DAEMON_STATE` at its own file. `MU_PILOT_DAEMON=0` forces one
# process per command (the manual escape, R5); inside a test the daemon is used only when the
# variable says "1".
DAEMON_ENV = "MU_PILOT_DAEMON"
DAEMON_STATE_ENV = "MU_PILOT_DAEMON_STATE"
DAEMON_SESSION = 1
DAEMON_STATE_DIR = "/mnt/c/Users/jrere/AppData/Local/MuPilot"
DAEMON_DIGEST_CHARS = 8
# The per-checkout name F5 writes, and the old name still read as a fallback for one release: a
# daemon started before the upgrade keeps answering at its own port (the file says which), so a run
# does not lose a press to the rename.
DAEMON_STATE_NAME = DAEMON_STATE_DIR + "/agent-{session_id}-{digest}.json"
DAEMON_STATE = DAEMON_STATE_DIR + f"/agent-{DAEMON_SESSION}.json"
DAEMON_HEALTH_TIMEOUT_S = 0.5              # §2.2: the health probe must not cost a look
DAEMON_REPROBE_ATTEMPTS = 3                # a single 0.5 s health miss is not a dead daemon (F1)
DAEMON_REPROBE_INTERVAL_S = 0.15
DAEMON_START_S = 8.0                       # how long a fresh `serve` gets to answer /health
DAEMON_POLL_S = 0.2                        # health poll interval while starting
DAEMON_STOP_TIMEOUT_S = 2.0                # POST /shutdown is fire-and-forget for the caller
DAEMON_STOP_WAIT_S = 2.0                   # how long a shut-down agent gets to release its port
# A daemon that reports `busy_s` past this many of the call's own timeouts is wedged on a command
# that never returns: 504s from a healthy-looking agent, forever (audit-c1 F2). The limit is
# `DAEMON_BUSY_STALE_S * (wait + DAEMON_BUSY_STALE_SLACK_S)` — see `daemon_busy_stale_s` — with the
# slack matching the `/call` read timeout, so a command that answered just inside its own budget is
# not mistaken for one that hung.
DAEMON_BUSY_STALE_S = 2.0
DAEMON_BUSY_STALE_SLACK_S = 5.0
# A daemon connection failure may send a *read* once to the fallback path; a `key` never, because the
# press may already have happened (the same idempotency rule as `retryable`).
DAEMON_FALLBACK_VERBS = RETRYABLE_VERBS | {"wait_change"}

# The transport `call` used last, reported by `transport_info()` and recorded on a run's stop by the
# Pilot (plan §2.2). `spawn` means one process per command; a call that has not happened yet says so
# with `None` rather than guessing.
_LAST_TRANSPORT: dict[str, Any] = {"transport": "spawn", "url": None, "agent_sha256": None}
# `agent_path_digest()`'s cache: F5's digest of this checkout's `win_agent.py` path.
_AGENT_PATH_DIGEST: str | None = None
# The bridges whose `agent_sha256` has already been compared this process (audit-c1 F4).
_SEAT_SHA_CHECKED: set[str] = set()


class WinError(Exception):
    """win_agent failed: missing interpreter, timeout, nonzero exit, bad output or ``ok: false``."""

    def __init__(self, message: str, result: dict | None = None, stderr: str = "",
                 interop: bool = False, connection: bool = False):
        super().__init__(message)
        self.result = result
        self.stderr = stderr
        self.interop = interop          # the WSL interop relay failed, not the Windows command
        self.connection = connection    # the daemon could not be reached or dropped the connection


def under_test() -> bool:
    """Whether this process is running inside a pytest test (pytest sets PYTEST_CURRENT_TEST)."""
    return bool(os.environ.get(UNDER_TEST_ENV))


def refuse_under_test(cmd: Sequence[Any]) -> None:
    """Stop a test before it reaches the PC; a no-op everywhere else."""
    if not under_test():
        return
    verb = str(cmd[0]) if cmd else ""
    allowed = os.environ.get(ALLOW_IN_TESTS_ENV) == "1"
    if verb in TEST_FORBIDDEN_VERBS and not (allowed and verb in TEST_OPT_IN_VERBS):
        raise WinError(
            f"refusing win_agent {verb!r} from inside a test: it would start or end the real Madden on the "
            f"shared PC. Inject the driver call instead (audit-11 M-1440/M-1442 F1).")
    if not allowed:
        raise WinError(
            f"refusing win_agent {verb!r} from inside a test: it would act on the live PC. Inject the driver "
            f"call, or set {ALLOW_IN_TESTS_ENV}=1 when the test drives a fake interpreter on purpose.")


def python_path() -> str:
    return os.environ.get("MU_WIN_PYTHON") or DEFAULT_PYTHON


def _probe_seat(url: str) -> bool:
    """Return True when a Seat 2 HTTP bridge responds ``{"ok": true}`` on ``/health``."""
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=SEAT_PROBE_TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return bool(isinstance(data, dict) and data.get("ok"))
    except Exception:
        return False


def _read_json_file(path: str | os.PathLike) -> dict | None:
    """A JSON object read from `path`, or None when it is missing, unreadable or not an object."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def seat2_state_path() -> str:
    """Seat 2's state file: `MU_SEAT2_STATE`, else the newest `agent-*.json` in its state directory.

    The name carries Seat 2's Windows session id, which is not fixed, so the newest file is the
    bridge that is actually running. The constant is the documented fallback and the name an error
    mentions when nothing can be read (plan R4, spike S-B)."""
    raw = (os.environ.get(SEAT2_STATE_ENV) or "").strip()
    if raw:
        return raw
    try:
        files = sorted(Path(SEAT2_STATE_DIR).glob("agent-*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        files = []
    return str(files[0]) if files else SEAT2_STATE


def seat2_token() -> str:
    """The Seat 2 bridge's `X-Mu-Token`, or "" when no state file can be read.

    A missing token is not an error on this side: the requirement belongs to the bridge, so the call
    goes without the header and the bridge's own 403 is the error the caller sees (§2.2)."""
    data = _read_json_file(seat2_state_path())
    token = data.get("token") if data else None
    return str(token) if token else ""


def local_agent_sha256() -> str:
    """`win_agent.py` + `cpu_ocr.py` sha256 as this checkout holds them, compared with a daemon's `/health`."""
    h = hashlib.sha256()
    h.update(AGENT.read_bytes())
    if CPU_OCR.is_file():
        h.update(b"\0")
        h.update(CPU_OCR.read_bytes())
    return h.hexdigest()


def daemon_enabled() -> bool:
    """Whether `call` may use the Seat 1 daemon (§2.2).

    `MU_PILOT_DAEMON=0` turns it off (the manual escape, R5). Inside a test it is used only when
    `MU_PILOT_DAEMON=1` names it, so no test can start an agent on the box merely because the
    variable is unset."""
    raw = (os.environ.get(DAEMON_ENV) or "").strip()
    if under_test():
        return raw == "1"
    return raw != "0"


def agent_path_digest() -> str:
    """8 hex of `win_agent.py`'s path, the same value the daemon's `path_digest()` computes (F5).

    The Windows side hashes the path it was started with (``C:\\…`` or ``\\\\wsl.localhost\\…``);
    this side hashes the `wslpath -w` form of the same file, and both normalise the string the same
    way (separators to ``\\``, lower case) before hashing, so one daemon matches one state file.
    Resolved once: a checkout does not move during a run."""
    global _AGENT_PATH_DIGEST
    if _AGENT_PATH_DIGEST is None:
        try:
            raw = to_windows_path(AGENT)
        except Exception:  # noqa: BLE001 - no wslpath is a best-effort name, never a failed call
            raw = str(AGENT)
        norm = raw.replace("/", "\\").strip().lower()
        _AGENT_PATH_DIGEST = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:DAEMON_DIGEST_CHARS]
    return _AGENT_PATH_DIGEST


def daemon_state_path() -> str:
    """The Seat 1 state file `win_agent.py serve` writes, read from WSL (`MU_PILOT_DAEMON_STATE`).

    Default `agent-<session_id>-<digest>.json`: the digest is this checkout's (audit-c1 F5), so two
    checkouts do not restart each other's daemon."""
    raw = (os.environ.get(DAEMON_STATE_ENV) or "").strip()
    if raw:
        return raw
    return DAEMON_STATE_NAME.format(session_id=DAEMON_SESSION, digest=agent_path_digest())


def legacy_daemon_state_path() -> str:
    """The pre-F5 `agent-<session_id>.json`, still read while a daemon started before the upgrade runs.

    An explicit `MU_PILOT_DAEMON_STATE` names one file only, never a legacy twin."""
    raw = (os.environ.get(DAEMON_STATE_ENV) or "").strip()
    if raw:
        return raw
    return DAEMON_STATE


def pythonw_path() -> str:
    """The console-less interpreter beside `MU_WIN_PYTHON`; the plain one when it is absent."""
    exe = python_path()
    sibling = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return sibling if os.path.isfile(sibling) else exe


def _log_daemon(message: str) -> None:
    print(f"[pilot] daemon: {message}", flush=True)


def _daemon_endpoint(state: dict | None) -> tuple[str, str] | None:
    """`(base_url, token)` from a state-file object, or None when it names no usable port."""
    if not state:
        return None
    try:
        port = int(state.get("port"))
    except (TypeError, ValueError):
        return None
    if not 0 < port < 65536:
        return None
    return f"http://127.0.0.1:{port}", str(state.get("token") or "")


def _probe_health(url: str, timeout: float) -> dict | None:
    """A daemon's `/health` object, or None when nothing answers there."""
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get("ok") else None


def _reprobe_health(url: str) -> dict | None:
    """`/health` retried a couple of times: one 0.5 s miss must not start a second daemon (F1)."""
    for attempt in range(DAEMON_REPROBE_ATTEMPTS):
        if attempt:
            time.sleep(DAEMON_REPROBE_INTERVAL_S)
        health = _probe_health(url, DAEMON_HEALTH_TIMEOUT_S)
        if health is not None:
            return health
    return None


def _health_now(url: str) -> dict | None:
    """One probe, then the bounded retry (`_reprobe_health`)."""
    return _probe_health(url, DAEMON_HEALTH_TIMEOUT_S) or _reprobe_health(url)


def _busy_for(health: dict) -> float:
    """A daemon's `busy_s` as seconds, 0.0 when it does not report one (an older agent)."""
    try:
        return max(0.0, float(health.get("busy_s") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def daemon_busy_stale_s(wait: float) -> float:
    """How long a daemon may report `busy_s` before `call` treats it as wedged (audit-c1 F2)."""
    return DAEMON_BUSY_STALE_S * (max(0.0, float(wait)) + DAEMON_BUSY_STALE_SLACK_S)


def _token_headers(token: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers[TOKEN_HEADER] = token
    return headers


def _shutdown_daemon(url: str, token: str, stale_sha: str | None = None,
                     wait: bool = True) -> None:
    """Ask a stale daemon to exit and, when `wait`, wait briefly for it to let go of the port.

    The wait ends as soon as `/health` fails or names a different agent, so a restart on the same
    port is not raced by its own shutdown; it is bounded, and a daemon that ignores `/shutdown` is
    simply replaced by the next call. `wait=False` is for a daemon that is *busy*: its `/shutdown`
    answers 409 and keeps running (audit-c1 F3), so there is nothing to wait for."""
    req = urllib.request.Request(f"{url}/shutdown", data=b"{}", headers=_token_headers(token),
                                 method="POST")
    try:
        urllib.request.urlopen(req, timeout=DAEMON_STOP_TIMEOUT_S).close()
    except Exception:
        pass
    if not wait:
        return
    deadline = time.monotonic() + DAEMON_STOP_WAIT_S
    while time.monotonic() < deadline:
        health = _probe_health(url, DAEMON_HEALTH_TIMEOUT_S)
        if health is None or health.get("agent_sha256") != stale_sha:
            return
        time.sleep(0.05)


def _read_state_endpoint() -> tuple[str, str] | None:
    """`(base_url, token)` from this checkout's state file, else the pre-F5 one (audit-c1 F5)."""
    endpoint = _daemon_endpoint(_read_json_file(daemon_state_path()))
    if endpoint is None:
        legacy = legacy_daemon_state_path()
        if legacy != daemon_state_path():
            endpoint = _daemon_endpoint(_read_json_file(legacy))
    return endpoint


def _spawn_exited(proc) -> bool:
    """True when a `serve` process this call started has already exited (audit-c1 L3).

    A lost bind (two checkouts whose port digests collide) prints `port_in_use` and exits 1, so
    waiting out `DAEMON_START_S` for a process that is already gone only costs every call 8 s. A
    fake Popen without `poll` (the tests' recorder) is never "exited": the start budget decides."""
    poll = getattr(proc, "poll", None)
    if not callable(poll):
        return False
    try:
        return poll() is not None
    except Exception:                     # noqa: BLE001 - an unreadable status is not a refusal
        return False


def _start_daemon(sha: str) -> tuple[str, str, str] | None:
    """Start `win_agent.py serve` and wait up to `DAEMON_START_S` for its health.

    **A port already held is a daemon, not a reason to start a second one** (audit-c1 F1): before the
    spawn, a state file whose `/health` names a *different* `agent_sha256` means this port belongs to
    an agent this checkout cannot use, so the call falls back rather than racing it for the bind; one
    that answers with *this* code is simply used. After the start budget, the state file is re-read
    and probed once more — a spawn that lost a race is adopted when it answers with this code, and
    reported as a held port when it does not.

    The spawn is guarded by `refuse_under_test(["serve"])`, and a guard refusal is not a failure of
    the call: `call` falls through to the one-shot path, which refuses under test in its own words.
    Spike S-B (plan §3 R2, 2026-11-21) measured that a `pythonw.exe` started this way outlives the
    WSL shell that started it, so no Scheduled Task is needed."""
    endpoint = _read_state_endpoint()
    if endpoint is not None:
        url, token = endpoint
        health = _probe_health(url, DAEMON_HEALTH_TIMEOUT_S)
        if health is not None:
            if health.get("agent_sha256") == sha:
                _log_daemon(f"a daemon already answers at {url} (agent {sha[:12]}); using it")
                return url, token, sha
            _log_daemon(f"port {url.rsplit(':', 1)[-1]} is already held by an agent running "
                        f"{str(health.get('agent_sha256'))[:12]} (want {sha[:12]}); "
                        f"not starting a second one")
            return None
    try:
        refuse_under_test(["serve"])
    except WinError:
        return None
    interp = pythonw_path()
    if not os.path.isfile(interp):
        _log_daemon(f"no Windows interpreter for `serve` at {interp}; falling back")
        return None
    try:
        argv = [interp, to_windows_path(AGENT), "serve"]
        proc = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, WinError) as exc:
        _log_daemon(f"could not start `serve` ({exc}); falling back")
        return None
    deadline = time.monotonic() + DAEMON_START_S
    while True:
        endpoint = _read_state_endpoint()
        if endpoint is not None:
            url, token = endpoint
            health = _probe_health(url, DAEMON_HEALTH_TIMEOUT_S)
            if health is not None and health.get("agent_sha256") == sha:
                _log_daemon(f"started `serve` at {url} (agent {sha[:12]})")
                return url, token, sha
        if _spawn_exited(proc):
            # The process we started is already gone, so nothing of ours is coming up — a lost bind
            # prints `port_in_use` and exits 1 (audit-c1 L3, the 1-in-8 checkout collision). Fall
            # back now instead of spending the whole start budget on every call; an agent that did
            # answer in the meantime is still adopted first, above.
            _log_daemon(f"`serve` exited (rc {getattr(proc, 'returncode', '?')}) without answering; "
                        f"falling back")
            return None
        if time.monotonic() >= deadline:
            # A spawn that could not bind (another daemon holds the port) leaves the state file
            # naming that daemon; adopt it when it runs this code, and say so when it does not.
            endpoint = _read_state_endpoint()
            if endpoint is not None:
                health = _health_now(endpoint[0])
                if health is not None and health.get("agent_sha256") == sha:
                    _log_daemon(f"a daemon already answers at {endpoint[0]} (agent {sha[:12]}); "
                                f"using it")
                    return endpoint[0], endpoint[1], sha
                if health is not None:
                    _log_daemon(f"port {endpoint[0].rsplit(':', 1)[-1]} is held by another agent "
                                f"({str(health.get('agent_sha256'))[:12]}); falling back")
                    return None
            _log_daemon(f"`serve` did not answer /health within {DAEMON_START_S:g}s; falling back")
            return None
        time.sleep(DAEMON_POLL_S)


def _daemon_client(wait: float = DEFAULT_TIMEOUT_S) -> tuple[str, str, str] | None:
    """The daemon to use now, starting or restarting one as §2.2 says; None when there is none.

    The state file is the handshake: it carries the port and the token, so it is re-read on every
    call (a restarted daemon writes a new one). A daemon whose `agent_sha256` is not this checkout's
    `win_agent.py` is stale (`R5`) and is shut down before a fresh one starts. A daemon that reports
    itself busy past `daemon_busy_stale_s(wait)` is wedged on a command that never returns (audit-c1
    F2): it is asked to stop — a 409 because it cannot take the lock is a fine answer (F3) — and
    this call goes to the one-shot path instead of taking yet another 504. The call is never sent in
    that case, so no `key` is re-sent."""
    sha = local_agent_sha256()
    endpoint = _read_state_endpoint()
    if endpoint is not None:
        url, token = endpoint
        health = _health_now(url)
        if health is not None:
            if health.get("agent_sha256") == sha:
                busy = _busy_for(health)
                limit = daemon_busy_stale_s(wait)
                if busy > limit:
                    _log_daemon(f"wedged {busy:.0f}s on one command at {url} (limit {limit:.0f}s); "
                                f"asking it to stop and running this call in its own process")
                    _shutdown_daemon(url, token, health.get("agent_sha256"), wait=False)
                    return None
                return url, token, sha
            _log_daemon(f"stale agent at {url} "
                        f"({str(health.get('agent_sha256'))[:12]} != {sha[:12]}); restarting")
            _shutdown_daemon(url, token, health.get("agent_sha256"))
    return _start_daemon(sha)


def transport_info() -> dict:
    """Which transport the last `call` used: `daemon`, `bridge` or `spawn`, its URL and the agent sha.

    `Pilot` records it on a run's stop (plan U4), so a slow or odd run says whether the daemon was in
    fact in use. Before any call it reports `transport: "spawn"` with no URL, which is the path a
    process with nothing running would take."""
    return dict(_LAST_TRANSPORT)


def _machine_slug(text: str) -> str:
    """A short, stable form of a name: lower case, punctuation collapsed to one `-` each."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return slug[:MACHINE_NAME_MAX].strip("-")


def machine_name(env=None, host=None) -> str:
    """This box's short, stable pilot name, resolved once: `MU_PILOT_MACHINE`, else the host's.

    A second box sets ``MU_PILOT_MACHINE=pc2`` (once, in the environment, never per run) and every
    artefact it writes says so; on a box that names nothing, the host name decides, so two boxes
    are still told apart with no configuration at all. ``MACHINE_HOSTS`` maps the host names that
    have a short pilot name — this box's `Jean-Rafael` is `pc1` — and any other host is its own
    lower-cased, punctuation-collapsed name. The override goes through the same normalisation, so
    `PC2` and `pc2` cannot become two boxes. Never empty: an unreadable host reads `unknown`.
    """
    env = os.environ if env is None else env
    raw = (env.get(MACHINE_ENV) or "").strip()
    if raw:
        slug = _machine_slug(raw)
        if slug:                              # punctuation alone proves nothing: the host decides
            return slug
    if host is None:
        try:
            host = socket.gethostname()
        except OSError:                       # a host that cannot name itself is not a name
            host = ""
    slug = _machine_slug(host)
    return MACHINE_HOSTS.get(slug) or slug or "unknown"


def seat_url() -> str | None:
    """Base URL of the virtual-desktop Seat bridge, else None for Seat 1 (primary desktop).

    Defaults to ``http://127.0.0.1:17420`` whenever the Seat 2 bridge is reachable (so pilot
    runs launch on the virtual display without blocking the primary desktop). Set
    ``MU_PILOT_LOCAL=1`` (or ``MU_PILOT_SEAT_URL=local``) to force Seat 1, or set
    ``MU_PILOT_SEAT_URL=http://127.0.0.1:<port>`` to target a specific seat.
    """
    if (os.environ.get(SEAT_LOCAL_ENV) or "").strip() == "1":
        return None
    raw = (os.environ.get(SEAT_URL_ENV) or "").strip().rstrip("/")
    if raw:
        if raw.lower() in {"local", "none", "0", "false"}:
            return None
        return raw
    if under_test():
        return None
    return DEFAULT_SEAT_URL if _probe_seat(DEFAULT_SEAT_URL) else None


def _looks_windows(s: str) -> bool:
    return len(s) >= 2 and (s[1] == ":" or s.startswith("\\\\"))


def to_windows_path(path: str | os.PathLike) -> str:
    """WSL path -> Windows path via ``wslpath -w``. Works for files that don't exist yet (the
    nearest existing parent is converted). Windows paths pass through unchanged."""
    s = os.fspath(path)
    if _looks_windows(s):
        return s
    p = Path(s).expanduser().absolute()
    if shutil.which("wslpath") is None:
        raise WinError("wslpath not found: path conversion needs WSL")
    target, tail = p, []
    while not target.exists() and target != target.parent:
        tail.append(target.name)
        target = target.parent
    out = subprocess.run(["wslpath", "-w", str(target)], capture_output=True, text=True)
    if out.returncode != 0:
        raise WinError(f"wslpath -w {target} failed: {out.stderr.strip()}")
    win = out.stdout.strip()
    for part in reversed(tail):
        win = win.rstrip("\\") + "\\" + part
    return win


def convert_args(cmd: Sequence[Any]) -> list[str]:
    """Stringify a win_agent command line, converting path option values and PathLike args."""
    args = list(cmd)
    if not args:
        raise WinError("empty win_agent command")
    out: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if isinstance(a, PurePath) or (hasattr(a, "__fspath__") and not isinstance(a, str)):
            out.append(to_windows_path(a))
        elif a in PATH_OPTIONS and i + 1 < len(args):
            out += [a, to_windows_path(args[i + 1])]
            i += 1
        elif a == "--args":  # everything after --args goes to the started process untouched
            out += [str(x) for x in args[i:]]
            break
        else:
            out.append(str(a))
        i += 1
    ocr_backend = (os.environ.get(OCR_BACKEND_ENV) or "").strip()
    if (
        ocr_backend
        and out
        and out[0] in ("look", "click")
        and "--ocr-backend" not in out
        and not any(x.startswith("--ocr-backend=") for x in out)
    ):
        out += ["--ocr-backend", ocr_backend]
    return out


def _parse_result(stdout: str) -> dict | None:
    """The last stdout line holding a JSON object."""
    for line in reversed([ln for ln in stdout.splitlines() if ln.strip()]):
        start = line.find("{")
        if start < 0:
            continue
        try:
            value = json.loads(line[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def record_seconds(cmd: Sequence[Any]) -> float | None:
    """The `--seconds` a `record` command asks for, else None (a non-record command).

    Used only to size the subprocess timeout: a 600 s burst must not be killed at the wrapper's
    60 s default (the bug that made a long capture impossible before 2026-11-13). A non-finite or
    non-positive value is not a length (`inf` would disable the timeout), so it falls back to the
    default.
    """
    if not cmd or str(cmd[0]) != "record":
        return None
    args = [str(a) for a in cmd]
    for i, a in enumerate(args):
        if a == "--seconds" and i + 1 < len(args):
            return _positive_finite(args[i + 1])
        if a.startswith("--seconds="):
            return _positive_finite(a.split("=", 1)[1])
    return None


def _positive_finite(text: str) -> float | None:
    """`text` as a finite positive number of seconds, else None."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def timeout_for(cmd: Sequence[Any], timeout: float | None = None) -> float:
    """Seconds to wait: the caller's, else the burst's own length plus slack, else 60."""
    if timeout is not None:
        return float(timeout)
    seconds = record_seconds(cmd)
    if seconds is None:
        return DEFAULT_TIMEOUT_S
    return max(DEFAULT_TIMEOUT_S, seconds + RECORD_TIMEOUT_SLACK_S)


def _check_seat_agent_sha(url: str) -> None:
    """Compare the bridge's `agent_sha256` with this checkout's once per bridge, and log a mismatch.

    Seat 2 owns its own bridge and its own `win_agent.py` (audit-c1 F4): a stale bridge is worth one
    line in a run's log so a wrong-code run is visible, but it is never shut down or restarted from
    this side — that would kill a bridge the other seat is driving. An older bridge that reports no
    sha is left alone silently; the check costs one 0.5 s `/health` per URL per process."""
    if url in _SEAT_SHA_CHECKED:
        return
    _SEAT_SHA_CHECKED.add(url)
    health = _probe_health(url, DAEMON_HEALTH_TIMEOUT_S)
    theirs = health.get("agent_sha256") if health else None
    if not theirs:
        return
    ours = local_agent_sha256()
    if theirs != ours:
        print(f"[pilot] seat2: bridge at {url} runs a different win_agent.py "
              f"({str(theirs)[:12]} != {ours[:12]}); leaving it, Seat 2 owns it", flush=True)


def _call_seat(url: str, cmd: Sequence[Any], wait: float) -> dict:
    """Send one converted ``win_agent`` command to the Seat 2 HTTP bridge.

    The bridge now requires the shared token (§2.1). It is read from Seat 2's state file; when none
    can be read the call goes without the header, and the bridge's own 403 is what the caller sees.
    Its `agent_sha256` is compared once per bridge before the first call (audit-c1 F4)."""
    name = str(cmd[0]) if cmd else "?"
    _check_seat_agent_sha(url)
    payload = json.dumps({"args": convert_args(cmd), "timeout": wait}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/call",
        data=payload,
        headers=_token_headers(seat2_token()),
        method="POST",
    )
    body = ""
    try:
        with urllib.request.urlopen(req, timeout=wait + 5.0) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(body)
        except json.JSONDecodeError:
            raise WinError(f"seat bridge {name} HTTP {exc.code}: {body.strip()[-500:]}") from exc
        if isinstance(err_json, dict):
            raise WinError(
                f"win_agent {name} failed: {err_json.get('error', f'HTTP {exc.code}')}",
                result=err_json,
            ) from exc
        raise WinError(f"seat bridge {name} HTTP {exc.code}: {body.strip()[-500:]}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WinError(f"seat bridge {name} unreachable at {url}: {exc}") from exc

    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        raise WinError(f"seat bridge {name} returned non-JSON: {body.strip()[-500:]}") from exc
    if not isinstance(result, dict):
        raise WinError(f"seat bridge {name} returned non-object JSON")
    if not result.get("ok"):
        raise WinError(f"win_agent {name} failed: {result.get('error', 'unknown error')}", result=result)
    return result


def retryable(cmd: Sequence[Any]) -> bool:
    """Whether a failed `cmd` may be sent a second time (WSL_VSOCK_INTEROP.md §5.3).

    Only commands that change nothing by running twice: `windows`, `focus`, `look` and `kill` by
    name (killing a name with no process is a no-op). **Never** `key` — the Windows press may have
    happened before the relay timed out, so a retry would double-press — and never `run` (it would
    start a second process) or `record` (it would overwrite the frames it already wrote). An unknown
    verb is not retried either: a new command has to opt in here, deliberately."""
    return bool(cmd) and str(cmd[0]) in RETRYABLE_VERBS


def _interop_failure(text: str, parsed: dict | None) -> bool:
    """True when this run has no JSON and carries WSL's own interop failure signature."""
    if parsed is not None:
        return False
    return any(marker in (text or "") for marker in VSOCK_MARKERS)


def _run_local(argv: list[str], name: str, wait: float) -> dict:
    """One `python.exe win_agent.py …` run; returns its JSON result (``ok`` true).

    A missing JSON with the interop signature is flagged ``interop`` so `call` can retry a read;
    every other failure is raised as it always was."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=wait,
                              cwd=os.path.dirname(os.path.abspath(argv[0])))
    except subprocess.TimeoutExpired as e:
        stderr = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        stdout = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        raise WinError(f"win_agent {name} timed out after {wait}s", stderr=stderr,
                       interop=_interop_failure(f"{stdout}\n{stderr}", None)) from e
    except OSError as e:
        raise WinError(f"could not run {argv[0]}: {e}") from e

    result = _parse_result(proc.stdout or "")
    if result is None:
        stdout, stderr = proc.stdout or "", proc.stderr or ""
        raise WinError(f"win_agent {name} printed no JSON (exit {proc.returncode}): "
                       f"{stdout.strip()[-500:]} {stderr.strip()[-500:]}",
                       stderr=stderr, interop=_interop_failure(f"{stdout}\n{stderr}", None))
    if not result.get("ok"):
        raise WinError(f"win_agent {name} failed: {result.get('error', 'unknown error')}",
                       result=result, stderr=proc.stderr)
    if proc.returncode != 0:
        raise WinError(f"win_agent {name} exited {proc.returncode}", result=result, stderr=proc.stderr)
    return result


def _call_daemon(url: str, token: str, cmd: Sequence[Any], wait: float) -> dict:
    """Send one converted ``win_agent`` command to a Seat-1-style daemon's ``POST /call``.

    A connection failure raises a `WinError` with ``connection=True``, so `call` can apply the retry
    rule; an ``ok: false`` answer is a command failure and never falls back. A ``409 one_shot``
    answer is raised with ``result["one_shot"]`` set, and `call` runs the verb the old way."""
    name = str(cmd[0]) if cmd else "?"
    payload = json.dumps({"args": convert_args(cmd), "timeout": wait}).encode("utf-8")
    req = urllib.request.Request(f"{url}/call", data=payload, headers=_token_headers(token),
                                 method="POST")
    body = ""
    try:
        with urllib.request.urlopen(req, timeout=wait + 5.0) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(body)
        except json.JSONDecodeError:
            raise WinError(f"daemon {name} HTTP {exc.code}: {body.strip()[-500:]}") from exc
        if not isinstance(err_json, dict):
            raise WinError(f"daemon {name} HTTP {exc.code}: {body.strip()[-500:]}") from exc
        if exc.code == 409 and err_json.get("one_shot"):
            raise WinError(f"win_agent {name} is a one-shot verb", result=err_json) from exc
        if exc.code == 503 and err_json.get("busy_not_run"):
            # The daemon never started this command (H1): nothing was pressed, so the error is a
            # "busy, not run" — never confused with the 504 "started and may have pressed".
            raise WinError(f"win_agent {name} was not run: the daemon stayed busy for the call's "
                           f"whole budget", result=err_json) from exc
        raise WinError(f"win_agent {name} failed: {err_json.get('error', f'HTTP {exc.code}')}",
                       result=err_json) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WinError(f"daemon {name} unreachable at {url}: {exc}", connection=True) from exc

    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        raise WinError(f"daemon {name} returned non-JSON: {body.strip()[-500:]}", connection=True) from exc
    if not isinstance(result, dict):
        raise WinError(f"daemon {name} returned non-object JSON", connection=True)
    if not result.get("ok"):
        raise WinError(f"win_agent {name} failed: {result.get('error', 'unknown error')}", result=result)
    return result


def _call_local(cmd: Sequence[Any], wait: float) -> dict:
    """Today's path: one ``python.exe win_agent.py …`` run per command, interop reads retried."""
    _LAST_TRANSPORT.update({"transport": "spawn", "url": None,
                            "agent_sha256": local_agent_sha256()})
    py = python_path()
    if not os.path.isfile(py):
        raise WinError(f"Windows Python not found at {py} (set MU_WIN_PYTHON)")
    argv = [py, to_windows_path(AGENT), *convert_args(cmd)]
    name = str(cmd[0]) if cmd else "?"
    attempts = RETRY_ATTEMPTS if retryable(cmd) else 1
    deadline = time.monotonic() + wait
    last: WinError | None = None
    for attempt in range(1, attempts + 1):
        limit = wait
        if attempt > 1:
            remaining = deadline - time.monotonic()
            if remaining <= RETRY_MIN_ATTEMPT_S:
                raise last                  # no budget left for another try: hand back the last error
            time.sleep(min(RETRY_BACKOFF_S, max(0.0, remaining - RETRY_MIN_ATTEMPT_S)))
            limit = max(RETRY_MIN_ATTEMPT_S, deadline - time.monotonic())
        try:
            return _run_local(argv, name, limit)
        except WinError as error:
            if not error.interop or attempt >= attempts:
                raise
            last = error
            print(f"[pilot] win_agent {name}: WSL interop relay failed ({error.stderr.strip()[-160:]}); "
                  f"retrying ({attempt}/{attempts - 1})", flush=True)


def call(cmd: list[str], timeout: float | None = None) -> dict:
    """Run one win_agent command and return its JSON result (``ok`` is true).

    `timeout` defaults per command: a `record` burst gets its own `--seconds` plus slack (so a
    10-minute capture is possible), everything else keeps the historical 60 s.

    Transport order (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.2): the Seat 2 bridge when `seat_url()` names
    one; else the Seat 1 daemon, which is read from its state file, restarted when `win_agent.py` has
    changed, and started when nothing answers (`MU_PILOT_DAEMON=0` turns all of that off); else one
    process per command. A daemon that answers ``409 one_shot`` for `run`/`record` is the same
    fallback. A daemon that reports `busy_s` past `daemon_busy_stale_s(wait)` is wedged on a command
    that never returns (audit-c1 F2): it is asked to stop and this call runs in its own process, so
    no request — and no `key` — reaches it. After a daemon **connection** failure a read verb
    (`RETRYABLE_VERBS` plus `wait_change`) is sent once to the fallback path; a `key` is never
    re-sent, because the press may already have happened.

    Inside a test this refuses before anything runs: never ``kill``/``run`` (it would end or start the
    real Madden), and no command at all without ``MU_ALLOW_WIN_IN_TESTS=1``.

    **The WSL interop flake is retried for reads only** (WSL_VSOCK_INTEROP.md §5.3): a command in
    `RETRYABLE_VERBS` whose run printed no JSON with `UtilAcceptVsock`/`accept4 failed 110` is sent
    again, up to `RETRY_ATTEMPTS` tries, after a `RETRY_BACKOFF_S` pause that lets the guest kernel
    compact. Every attempt stays inside the call's own `timeout` deadline, and a `key`/`run`/`record`
    (or any other verb) is **never** retried."""
    refuse_under_test(cmd)
    wait = timeout_for(cmd, timeout)
    name = str(cmd[0]) if cmd else "?"

    bridge = seat_url()
    if bridge is not None:
        result = _call_seat(bridge, cmd, wait)
        _LAST_TRANSPORT.update({"transport": "bridge", "url": bridge, "agent_sha256": None})
        return result

    if daemon_enabled():
        client = _daemon_client(wait)
        if client is not None:
            url, token, agent_sha = client
            try:
                result = _call_daemon(url, token, cmd, wait)
            except WinError as error:
                if error.result is not None and error.result.get("one_shot"):
                    _log_daemon(f"{name} is a one-shot verb; running it in its own process")
                    return _call_local(cmd, wait)
                if not error.connection:
                    raise
                if not (bool(cmd) and str(cmd[0]) in DAEMON_FALLBACK_VERBS):
                    raise                   # a key may already have been pressed: never re-send
                _log_daemon(f"{name} lost {url} ({error}); sending it once to a one-shot process")
                return _call_local(cmd, wait)
            _LAST_TRANSPORT.update({"transport": "daemon", "url": url, "agent_sha256": agent_sha})
            return result

    return _call_local(cmd, wait)
