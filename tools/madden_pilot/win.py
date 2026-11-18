"""WSL wrapper for ``win_agent.py`` (MADDEN_PILOT_AND_TUNING_PLAN §2.1).

``call(["look", "--title", "Madden NFL 27", "--out", "/home/.../shot.png", "--ocr"])`` runs
``win_agent.py`` under the Windows venv interpreter (``MU_WIN_PYTHON``, default
``/mnt/c/Madden27Modding/MuPilot/venv/Scripts/python.exe``), converting the script path and the
path arguments (``--out``, ``--small``, ``--dir``, ``--exe`` values, and any ``os.PathLike``) with
``wslpath -w``. It parses the last JSON line on stdout and returns it. It raises ``WinError`` when
the interpreter is missing, the run times out, stdout holds no JSON, the JSON says ``"ok": false``,
or the exit code is nonzero.

Self-contained (same pattern as ``tools/mod_builder/harness.py``).
"""
from __future__ import annotations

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
DEFAULT_SEAT_URL = "http://127.0.0.1:17420"
SEAT_PROBE_TIMEOUT_S = 0.25
AGENT = Path(__file__).resolve().with_name("win_agent.py")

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
# PYTEST_CURRENT_TEST for every test phase; the two destructive verbs are refused whatever the environment
# says, and every other command needs an explicit opt-in (`tests/conftest.py` has the other half: any
# `win.call` from a test raises unless that opt-in is set and the test drives a fake interpreter).
UNDER_TEST_ENV = "PYTEST_CURRENT_TEST"
ALLOW_IN_TESTS_ENV = "MU_ALLOW_WIN_IN_TESTS"
TEST_FORBIDDEN_VERBS = frozenset({"kill", "run"})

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


class WinError(Exception):
    """win_agent failed: missing interpreter, timeout, nonzero exit, bad output or ``ok: false``."""

    def __init__(self, message: str, result: dict | None = None, stderr: str = "",
                 interop: bool = False):
        super().__init__(message)
        self.result = result
        self.stderr = stderr
        self.interop = interop          # the WSL interop relay failed, not the Windows command


def under_test() -> bool:
    """Whether this process is running inside a pytest test (pytest sets PYTEST_CURRENT_TEST)."""
    return bool(os.environ.get(UNDER_TEST_ENV))


def refuse_under_test(cmd: Sequence[Any]) -> None:
    """Stop a test before it reaches the PC; a no-op everywhere else."""
    if not under_test():
        return
    verb = str(cmd[0]) if cmd else ""
    if verb in TEST_FORBIDDEN_VERBS:
        raise WinError(
            f"refusing win_agent {verb!r} from inside a test: it would start or end the real Madden on the "
            f"shared PC. Inject the driver call instead (audit-11 M-1440/M-1442 F1).")
    if os.environ.get(ALLOW_IN_TESTS_ENV) != "1":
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


def _call_seat(url: str, cmd: Sequence[Any], wait: float) -> dict:
    """Send one converted ``win_agent`` command to the Seat 2 HTTP bridge."""
    name = str(cmd[0]) if cmd else "?"
    payload = json.dumps({"args": convert_args(cmd), "timeout": wait}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/call",
        data=payload,
        headers={"Content-Type": "application/json"},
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


def call(cmd: list[str], timeout: float | None = None) -> dict:
    """Run one win_agent command and return its JSON result (``ok`` is true).

    `timeout` defaults per command: a `record` burst gets its own `--seconds` plus slack (so a
    10-minute capture is possible), everything else keeps the historical 60 s. When
    ``MU_PILOT_SEAT_URL`` is set, commands are sent to that Seat 2 HTTP bridge instead of
    spawning a Session-1 Windows process.

    Inside a test this refuses before anything runs: never ``kill``/``run`` (it would end or start the
    real Madden), and no command at all without ``MU_ALLOW_WIN_IN_TESTS=1``.

    **The WSL interop flake is retried for reads only** (WSL_VSOCK_INTEROP.md §5.3): a command in
    `RETRYABLE_VERBS` whose run printed no JSON with `UtilAcceptVsock`/`accept4 failed 110` is sent
    again, up to `RETRY_ATTEMPTS` tries, after a `RETRY_BACKOFF_S` pause that lets the guest kernel
    compact. Every attempt stays inside the call's own `timeout` deadline, and a `key`/`run`/`record`
    (or any other verb) is **never** retried. The retry masks the symptom; the machine settings in
    that doc's §6 are the actual remedy, and one long-lived agent is the next step (§5.4)."""
    refuse_under_test(cmd)
    wait = timeout_for(cmd, timeout)
    bridge = seat_url()
    if bridge is not None:
        return _call_seat(bridge, cmd, wait)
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
