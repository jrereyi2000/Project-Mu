"""Windows side of the Madden pilot driver (MADDEN_PILOT_AND_TUNING_PLAN §2.1).

Runs under the Windows venv ``C:\\Madden27Modding\\MuPilot\\venv\\Scripts\\python.exe`` (packages in
``requirements-win.txt``); WSL code calls it through ``tools/madden_pilot/win.py``. Each command prints
one JSON line and exits 0 when ``"ok": true``, 1 otherwise:

    windows [--title RE]                                  list visible top-level windows
    focus   --title RE                                    bring a matching window to the front
    look    --title RE --out PNG [--ocr] [--ocr-backend auto|cpu|winrt] [--small PNG] [--hash] [--digest] [--no-save]
                                                          capture the client area (+ CPU OCR by default, MU_PILOT_OCR override, winrt fallback)
    key     --name NAME [--hold S] [--times N] [--gap S] [--title RE]   scan-code SendInput
    click   (--screen --phrase TEXT --anchor TEXT | --title RE --phrase TEXT |
             --x X --y Y --allow-point)                   one left click, by the words OCR reads on
                                                          the screen or on a window (the EA offline
                                                          splash's own button); every route that
                                                          presses a screen point refuses unless the
                                                          root window under it is EA's splash
    record  --title RE --dir D --seconds S --fps F [--width 960]        JPEG frames of the client area
    run     --exe PATH [--args ...]                       start a process (never elevated)
    kill    --name EXE                                    end Madden27.exe / MMCModManager.exe / the EA splash helpers
    processes --names A,B                                 is each image running (PIDs, oldest and youngest age; read-only)
    wait_change --title RE --digest HEX --timeout S [--interval 0.1]    block until the picture changes

**One long-lived agent, ``serve``** (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.1): ``python.exe win_agent.py
serve [--port N] [--state-file PATH]`` listens on ``127.0.0.1`` only (``DAEMON_PORT`` 17421 + the
checkout's offset, else ``MU_PILOT_DAEMON_PORT``) and answers ``GET /health`` and a token-guarded
``POST /call`` with the same dict the one-shot command prints. Every served command goes through
``run_command(argv)``, so a daemon answer and a one-shot answer are identical. ``run`` and ``record``
stay one-shot (409 ``one_shot``): a launched Madden must not be the daemon's child, and a 600 s burst
must not hold its lock. The state file (default
``%LOCALAPPDATA%\\MuPilot\\agent-<session_id>-<digest>.json``) carries the port, the 32-hex token, the
pid, the session id and this file's sha256, which a client checks before reusing a stale daemon; the
digest is of this file's *path*, so two checkouts get one daemon each rather than restarting each
other's (audit-c1 F5). ``/health`` also reports ``busy_s`` (how long one command has held the lock,
audit-c1 F2), and ``POST /shutdown`` waits for the lock so a ``key --hold`` is never cut short
(audit-c1 F3). The listening socket is exclusive on Windows (``SO_EXCLUSIVEADDRUSE``), so a second
``serve`` cannot bind the port a first one holds (audit-c1 F1). **A call is answered by what actually
happened to it** (H1, audit-c1 M-2465): ``200``/``422`` means the command ran and its own dict is the
answer; ``504`` means it **started** and is still running past the body's ``timeout``, so it holds the
lock and may already have pressed — never re-send it; ``503 busy_not_run`` means it **never started**
because another command held the lock for the caller's whole budget, so nothing was pressed and a read
may safely be retried. A command that could not take the lock inside its own deadline is never queued
to run later (the old code ran a 504'd ``key`` when the wedged command finally let go, on whatever
screen was up by then). ``seat2_bridge.py`` is a thin wrapper around ``serve(port=17420, ...)``.

Safety rules (spike P-a, plan R8):
- Madden minimizes when it loses focus, so ``look`` and ``key`` check the target is the foreground
  window first and refocus it if not (restore + Alt tap + SetForegroundWindow). ``key`` refuses when it
  still isn't foreground afterwards.
- No command acts on a window whose process reports elevated (or whose elevation can't be read).
- ``key`` refuses while the mouse is within 5 px of the top-left screen corner, or while the right
  mouse button is held (JR's abort gestures); the check runs before every press and every capture,
  including inside a focus wait, so a run that keeps taking the focus can still be stopped.
- A window that is missing for an instant is waited for, not failed on: Madden re-creates its
  top-level window through a load or a resolution switch, and P4-06 lost the press that opens a play
  call to exactly that ("not sending 'down': no window matches '^Madden NFL 27$'" while
  Madden27.exe was alive the next moment, 2026-11-13). ``wait_for_window`` re-enumerates for
  ``WINDOW_RETRY_S``, re-shows a hidden game window first, and ``key`` retries an unsent press up to
  ``KEY_WINDOW_ATTEMPTS`` times — both bounded, and the error is the old one when the budget runs out.
  **One command has one deadline** (``KEY_DEADLINE_S`` 40 s, audit-11 F2): every retry and every
  ``--times`` press shares it, so a key command cannot run past ``win.call``'s 60 s wrapper timeout,
  and ``--no-window-retry`` sends once (the pilot uses it for Space, because a re-created window
  means a screen nobody classified).

This module imports nothing from the repo; it is run as a script by file path.
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import errno
import getpass
import hashlib
import importlib.util
import io
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from ctypes import wintypes

import win32api
import win32con
import win32gui
import win32process

_windll = getattr(ctypes, "windll", None)
user32 = _windll.user32 if _windll else None
kernel32 = _windll.kernel32 if _windll else None
advapi32 = _windll.advapi32 if _windll else None

MADDEN_TITLE = r"^Madden NFL 27$"
# The exes a pilot may end. `EALaunchHelper.exe` is on the list because a failed EA hand-off leaves
# it running past its own 60 s watchdog with no Madden (M-2011), and the preflight's `ea-helper` row
# offers this kill as the fix — an offer the allow-list would otherwise refuse. `EALauncher.exe` and
# `EADesktop.exe` joined it for the splash dismissal (JR 2026-11-19): the launch path kills the two
# helpers before it starts and all three once `Madden27.exe` exists, so EA's shared-RTP splash
# cannot sit over the game. The splash is dismissed whichever mode the client is in — offline mode
# is supported, not the cause (D38; the measured cause was an unanswered permissions dialog, M-2230)
# — and the game keeps its entitlement with the app gone, so there is no sign-in session to protect.
KILL_ALLOW = ("Madden27.exe", "MMCModManager.exe", "EALaunchHelper.exe", "EALauncher.exe",
              "EADesktop.exe")
# What a screen-point click may land on (audit-cp M-2953 H1). The offline splash's visible dialog is
# a child of a layered full-screen window owned by one of EA's own programs, so the root window under
# the pressed point must belong to EA **and** still be titled `EA Splash Screen`. **Only the measured
# owner is on the list** (audit-cp M-3045 LOW-1): all 48 `EA Splash Screen` receipts name
# `EALaunchHelper.exe`, so that is the one program trusted to own a splash root. `EALauncher.exe` and
# `EADesktop.exe` stay on `KILL_ALLOW` above (the launch path ends them when it dismisses the splash),
# but they were never measured owning that window; a splash root from either is refused, fail-closed
# (no press, and the launch hands back naming it). A terminal, an editor or any other program on the
# desktop fails both reads, which is what stops the phrase-in-a-chat misclick (measured 2026-11-29).
EA_OWNED_EXES = ("EALaunchHelper.exe",)
# Two EA programs are deliberately **not** on that list: `EABackgroundService.exe` and
# `EAAntiCheat.GameServiceLauncher.exe` were never measured owning an `EA Splash Screen` in any
# capture, so they were dropped rather than trusted unmeasured.
SPLASH_ROOT_TITLE = "EA Splash Screen"
ABORT_CORNER_PX = 5
FOCUS_SETTLE_S = 1.5
# A window that has vanished for an instant is not a failed run (P4-06, 2026-11-13): Madden
# re-creates its top-level window through a load or a resolution switch, so the press that opens a
# play call can miss it by milliseconds. Re-enumerate for WINDOW_RETRY_S, and retry an *unsent*
# press KEY_WINDOW_ATTEMPTS times. Both are bounded; the old error is handed back when they run out.
WINDOW_RETRY_S = 1.5
WINDOW_RETRY_INTERVAL_S = 0.25
KEY_WINDOW_ATTEMPTS = 3
# One deadline for a whole key command, retries and every `--times` press included (audit-11 F2,
# audit-16 LOW-2). Each retry used to be a fresh `ensure_foreground` with its own 20 s focus budget,
# up to 4.5 s of focus overshoot and 1.5 s of window wait, so one `key` could take ~78 s — past
# `win.call`'s 60 s kill, which then reported a Stuck stop on the WSL side while the Windows side was
# still working; re-arming it per `--times` press still gave 66.7 s for `--times 2`. 40 s leaves the
# caller's wrapper 20 s of room.
KEY_DEADLINE_S = 40.0
MAX_TIMES = 100
MAX_HOLD_S = 10.0
SMALL_WIDTH = 960
OCR_BACKEND_ENV = "MU_PILOT_OCR"
DEFAULT_OCR_BACKEND = "cpu"
OCR_BACKENDS = ("auto", "cpu", "winrt")
# 600 s, raised from 30 (JR, 2026-11-13): Madden's halftime show alone runs over three minutes, so a
# segment worth inspecting does not fit in a 30 s burst. `win.call` derives its own timeout from
# `--seconds` for the same reason, and `tools/madden_pilot/capture.py` chains bursts when a caller
# wants a longer wall of frames than one process should hold. The abort gesture is still checked
# before every frame, so a long burst stops safely and keeps the frames it already wrote.
MAX_RECORD_S = 600
MAX_RECORD_FPS = 10
RECORD_QUALITY = 80

# ---------------------------------------------------------------- the loopback daemon
# The long-lived agent (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.1). Seat 1 keeps the default port; the Seat 2
# bridge wraps `serve` on 17420 so its start command and its callers do not change.
HOST = "127.0.0.1"
DAEMON_PORT = 17421
DAEMON_PORT_ENV = "MU_PILOT_DAEMON_PORT"
# A second checkout with a different `win_agent.py` must not restart the first one's daemon on every
# call (audit-c1 F5). Both the state file's name and the default port carry a digest of this file's
# *path*, so each checkout gets a daemon and a port of its own side by side; `MU_PILOT_DAEMON_PORT`
# still wins over the derived port. The path is normalised (`/` -> `\`, lower case) so the Windows
# side (``C:\…`` or ``\\wsl.localhost\…``) and `win.py` (via `wslpath -w`) agree on the same digest.
DAEMON_DIGEST_CHARS = 8
DAEMON_PORT_SPAN = 8
# `--state-file` wins; else this directory (the Windows local app data) holds
# `agent-<session_id>-<digest>.json`. Seat 2 overrides both, because the WSL user cannot read
# `C:\Users\MuAgent\AppData\Local` (plan R4, measured "Permission denied" in the S-B spike).
STATE_DIR_ENV = "MU_PILOT_STATE_DIR"
DAEMON_STATE_NAME = "agent-{session_id}-{digest}.json"
TOKEN_HEADER = "X-Mu-Token"
DEFAULT_CALL_TIMEOUT_S = 60.0
# `POST /shutdown` waits this long for `COMMAND_LOCK` before answering 409 `busy` instead of exiting
# (audit-c1 F3): with `daemon_threads` an exit mid-`key --hold` leaves the key down, so a shutdown
# that cannot take the lock refuses and the caller retries later.
DAEMON_SHUTDOWN_LOCK_S = 10.0
# How long past a call's own deadline `_execute` waits for its worker to notice that deadline passed
# and answer `busy_not_run` (H1, audit-c1 M-2465). The worker's `acquire(timeout=…)` returns at the
# deadline itself, so this covers only thread scheduling — never a command, which must not run late.
EXECUTE_LOCK_GRACE_S = 0.25
# The verbs a daemon serves in process. `run` and `record` stay one-shot: a launched Madden must not
# be the daemon's child, and a 600 s burst must not hold the command lock.
ONE_SHOT_VERBS = frozenset({"run", "record"})

# An exact fingerprint of a frame: a 160x90 greyscale downsample, which shows a changed clock digit
# or week number where the 8x8 aHash cannot (plan S5). `look --digest` and `wait_change` both use it.
DIGEST_SIZE = (160, 90)
# A wait_change longer than this is clamped: the caller's poll is seconds, never minutes.
WAIT_CHANGE_MAX_S = 10.0
WAIT_CHANGE_INTERVAL_S = 0.1

# One lock serialises commands, exactly as today's one-process-per-call already does.
COMMAND_LOCK = threading.Lock()
# When the command holding `COMMAND_LOCK` started (a `time.monotonic()` reading), or None while no
# command runs. It is written only by the lock's holder and read by `/health`, so a plain global is
# enough; `busy_seconds()` turns it into the `busy_s` a client uses to spot a wedged daemon (F2).
_BUSY_SINCE: float | None = None

# name -> (hardware scan code, extended). Games read raw input, so virtual-key-only events are ignored.
KEYS: dict[str, tuple[int, bool]] = {
    "up": (0x48, True), "down": (0x50, True), "left": (0x4B, True), "right": (0x4D, True),
    "pgup": (0x49, True), "pgdn": (0x51, True),
    "space": (0x39, False), "backspace": (0x0E, False), "enter": (0x1C, False),
    "esc": (0x01, False), "tab": (0x0F, False),
    "lshift": (0x2A, False), "lctrl": (0x1D, False),
}
KEYS.update({ch: (sc, False) for ch, sc in zip(
    "abcdefghijklmnopqrstuvwxyz",
    (0x1E, 0x30, 0x2E, 0x20, 0x12, 0x21, 0x22, 0x23, 0x17, 0x24, 0x25, 0x26, 0x32,
     0x31, 0x18, 0x19, 0x10, 0x13, 0x1F, 0x14, 0x16, 0x2F, 0x11, 0x2D, 0x15, 0x2C))})
KEYS.update({str(d): (0x02 + d - 1 if d else 0x0B, False) for d in range(10)})
KEYS.update({f"f{n}": (0x3B + n - 1, False) for n in range(1, 11)})
KEYS.update({"f11": (0x57, False), "f12": (0x58, False)})

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20


class AgentError(Exception):
    """A refusal or failure; becomes ``{"ok": false, "error": ...}``."""

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.extra = extra

    @property
    def window_missing(self) -> bool:
        """True when the failure is "the game's window is not there" (worth a bounded retry)."""
        return bool(self.extra.get("window_missing"))


# ---------------------------------------------------------------- processes and windows

def elevated(pid: int) -> bool | None:
    """True/False from the process token's TokenElevation; None when it can't be read."""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        tok = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return None
        try:
            val, ret = wintypes.DWORD(), wintypes.DWORD()
            if not advapi32.GetTokenInformation(tok, TOKEN_ELEVATION, ctypes.byref(val), 4, ctypes.byref(ret)):
                return None
            return bool(val.value)
        finally:
            kernel32.CloseHandle(tok)
    finally:
        kernel32.CloseHandle(h)


def exe_name(pid: int) -> str | None:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return None
        return os.path.basename(buf.value)
    finally:
        kernel32.CloseHandle(h)


def _window_info(hwnd: int) -> dict:
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    x, y = win32gui.ClientToScreen(hwnd, (0, 0))
    return {
        "hwnd": hwnd,
        "title": win32gui.GetWindowText(hwnd),
        "pid": pid,
        "exe": exe_name(pid),
        "rect": [x, y, right - left, bottom - top],
        "foreground": hwnd == win32gui.GetForegroundWindow(),
        "minimized": bool(win32gui.IsIconic(hwnd)),
        "elevated": elevated(pid),
        "style": hex(win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) & 0xFFFFFFFF),
        # The extended style is what tells a click-through overlay (NVIDIA's, M-1917) from a real
        # splash or dialog: `WS_EX_TRANSPARENT`/`WS_EX_LAYERED` windows are drawn above the game
        # but take no input and never replace Madden's picture (audit A2 F3).
        "exstyle": hex(win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & 0xFFFFFFFF),
    }


def list_windows(title_re: str | None = None) -> list[dict]:
    """Visible top-level windows with a title, optionally filtered by a case-insensitive regex."""
    pattern = re.compile(title_re, re.IGNORECASE) if title_re else None
    hwnds: list[int] = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title and (pattern is None or pattern.search(title)):
                hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(cb, None)
    return [_window_info(h) for h in hwnds]


def find_foreign(hwnd: int) -> dict | None:
    """A fresh `_window_info` for one hwnd, whatever process owns it.

    `find_window` answers "the window the pilot may act on"; this answers "what is this hwnd now", for
    the one verb that presses a window the pilot may not treat as a screen (`click --phrase`, the EA
    splash). None when the window has gone."""
    try:
        return _window_info(hwnd)
    except Exception:                     # noqa: BLE001 - a vanished window is "not there", not an error
        return None


def find_window(title_re: str) -> dict:
    """The one window to act on: Madden27.exe's own window when there is one.
    Refuses elevated (or unreadable) windows, and ignores a window that merely carries the game's
    name in its title without being the game — the Mod Manager's "... (Madden NFL 27™)", which is
    elevated when the saved launch task starts it. That window is not a window to act on, so it
    reads as "no window yet" and a caller waiting for the game keeps waiting (P4-06, 2026-11-13).

    The filter is the one `jobs._wait_window` uses (audit-h5 F3): a match whose exe is known and is
    not Madden27.exe is dropped even when another match's exe cannot be read (`exe=None`, e.g. a
    protected process). It used to keep the Mod Manager in that pair — `all(...)` was False — and
    refuse `MMCModManager.exe` as an elevated window instead of reporting no game window. With
    several game windows, a non-minimised one is preferred, as `_wait_window` does."""
    matches = list_windows(title_re)
    if not matches:
        raise AgentError(f"no window matches {title_re!r}", window_missing=True)
    game = [w for w in matches if _exe_base(w) == "madden27.exe"]
    if game:
        matches = game
    else:
        # Only windows whose owning program cannot be named stay eligible; every window that names
        # another program (the Mod Manager included) is not the game.
        matches = [w for w in matches if not _exe_base(w)]
        if not matches:
            raise AgentError(f"no window matches {title_re!r}", window_missing=True)
    matches = [w for w in matches if not w.get("minimized")] or matches
    w = matches[0]
    if w.get("elevated") is not False:
        raise AgentError(f"refusing window {w['title']!r}: elevated={w.get('elevated')}", window=w)
    return w


def _exe_base(w: dict) -> str:
    """A window's owning exe as a lower-case basename: "C:\\x\\Madden27.exe" -> "madden27.exe"."""
    return ((w.get("exe") or "").strip().replace("\\", "/").rsplit("/", 1)[-1]).lower()


def WindowFromPoint(x: int, y: int) -> int:
    """The window under a screen point, as the Win32 call answers it (tests monkeypatch this)."""
    return win32gui.WindowFromPoint((int(x), int(y)))


def root_window(hwnd: int):
    """The root (top-level) window a child hwnd belongs to, with its owning process, or None.

    `WindowFromPoint` answers the **child** under the pointer, and the splash's dialog is a child of
    its layered full-screen window, so the process and title are read from the root: GetAncestor
    (GA_ROOT=2) then GetWindowThreadProcessId then the image name, the same reads `_window_info`
    makes."""
    try:
        root = win32gui.GetAncestor(int(hwnd), 2) or int(hwnd)      # GA_ROOT
        info = _window_info(root)
    except Exception:                     # noqa: BLE001 - a vanished window is "nothing there"
        return None
    return {"hwnd": info["hwnd"], "title": info["title"], "pid": info["pid"],
            "exe": info.get("exe"), "exe_base": _exe_base(info)}


def root_under_point(x: int, y: int):
    """`root_window` for the window under screen (x, y), or None when nothing resolves there."""
    hwnd = WindowFromPoint(int(x), int(y))
    if not hwnd:
        return None
    return root_window(hwnd)


def root_refusal(root) -> str | None:
    """Why a root window may not take a screen-point press, or None when it may.

    Both reads are required (audit-cp M-2953 H1): the process must be one of `EA_OWNED_EXES`, and
    the root's title must be `EA Splash Screen`. Either alone is not proof — a terminal quoting the
    runbook has the words but not the process, and EA's app has windows of its own that are not this
    dialog."""
    if not root:
        return "no window resolves under the point"
    exe = (root.get("exe_base") or "").lower()
    if exe not in tuple(name.lower() for name in EA_OWNED_EXES):
        return (f"the root window under the point belongs to {root.get('exe') or 'an unnamed process'!r}, "
                f"not one of EA's own programs ({', '.join(EA_OWNED_EXES)})")
    if not re.match(r"^" + re.escape(SPLASH_ROOT_TITLE) + r"$", str(root.get("title") or ""),
                    re.IGNORECASE):
        return (f"the root window under the point is {root.get('title') or 'untitled'!r}, "
                f"not {SPLASH_ROOT_TITLE!r}")
    return None


def _root_receipt(root) -> dict:
    """The fields a click receipt records about the root that took (or refused) the press."""
    root = root or {}
    return {"hwnd": root.get("hwnd"), "root_title": root.get("title"),
            "exe": root.get("exe"), "pid": root.get("pid")}


def hidden_windows(title_re: str) -> list[dict]:
    """Madden27.exe's top-level windows that exist but are not visible.

    ``list_windows`` counts only visible windows, so a game window hidden with SW_HIDE reads as
    "no window at all" and is never brought back. Only the game's own process is listed: another
    program's hidden window that merely mentions the game (the Mod Manager's title) is not ours."""
    pattern = re.compile(title_re, re.IGNORECASE)
    hwnds: list[int] = []

    def cb(hwnd, _):
        title = win32gui.GetWindowText(hwnd)
        if title and not win32gui.IsWindowVisible(hwnd) and pattern.search(title):
            hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(cb, None)
    out = []
    for hwnd in hwnds:
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if (exe_name(pid) or "").lower() != "madden27.exe":
            continue
        out.append({"hwnd": hwnd, "title": win32gui.GetWindowText(hwnd), "pid": pid,
                    "minimized": bool(win32gui.IsIconic(hwnd)), "elevated": elevated(pid)})
    return out


def raise_window(title_re: str) -> dict | None:
    """Re-show Madden's hidden window (SW_SHOW, or SW_RESTORE when it is also iconic).

    A game window is hidden by SW_HIDE — a resolution switch or a launcher's hand-off does it — and
    then it is not in ``list_windows`` at all. Returns what it raised, or None when nothing hidden
    belongs to the game or the only hidden game window reports elevated (never re-shown by us)."""
    for w in hidden_windows(title_re):
        if w["elevated"] is not False:
            continue
        try:
            win32gui.ShowWindow(w["hwnd"], win32con.SW_RESTORE if w["minimized"] else win32con.SW_SHOW)
        except Exception:  # noqa: BLE001 - a window that dies mid-call is not a re-raise
            continue
        return w
    return None


def wait_for_window(title_re: str, wait_s: float = WINDOW_RETRY_S, deadline: float | None = None) -> dict:
    """``find_window``, re-enumerating while the window is missing — bounded by ``wait_s``.

    A hidden game window is re-shown once before re-enumerating; a minimised one still matches
    (``IsWindowVisible`` is true) and ``ensure_foreground`` restores it on the normal focus path.
    Every other error — elevated, or any later refusal — propagates untouched, and when the budget
    runs out the AgentError is exactly the one ``find_window`` raises, so a caller hands back as it
    did before this retry existed. ``deadline`` shrinks the budget to what a whole press has left
    (audit-11 F2), never lengthens it."""
    end = time.monotonic() + wait_s
    if deadline is not None:
        end = min(end, deadline)
    raised = False
    while True:
        try:
            return find_window(title_re)
        except AgentError as e:
            if not e.window_missing:
                raise
            if not raised:
                raised = True
                try:
                    raise_window(title_re)
                except Exception:  # noqa: BLE001 - a hidden-window sweep never ends a run
                    pass
            if time.monotonic() >= end:
                raise
        time.sleep(WINDOW_RETRY_INTERVAL_S)


def focus_window(hwnd: int) -> bool:
    """Restore + Alt tap + SetForegroundWindow, with the foreground thread's input attached.

    Windows only hands over the foreground right after input, and refuses outright when another
    process owns it; attaching this thread to the current foreground thread's input queue lets the
    call through. Three tries, because a starting sim or a notification can steal it back once
    (P2-01 2026-11-10). Returns whether it is the foreground window afterwards.
    """
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    for _ in range(3):
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        win32api.keybd_event(0x12, 0, 0, 0)
        win32api.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
        fg = win32gui.GetForegroundWindow()
        ours = win32api.GetCurrentThreadId()
        theirs = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        attached = False
        try:
            if theirs and theirs != ours:
                win32process.AttachThreadInput(theirs, ours, True)
                attached = True
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001 - pywin32 raises pywintypes.error; the check below decides
            pass
        finally:
            if attached:
                try:
                    win32process.AttachThreadInput(theirs, ours, False)
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(FOCUS_SETTLE_S)
    return win32gui.GetForegroundWindow() == hwnd


def ensure_foreground(title_re: str, wait_s: float = 20.0, deadline: float | None = None) -> dict:
    """Find the window and make sure it's in front, refocusing until it is or `wait_s` passes.

    A person switching to another window for a moment is normal (JR talks to the agent while a
    run is going) and must not end the job; only a window that stays away for `wait_s` raises.
    A window that is missing entirely is waited for briefly first (`wait_for_window`): it can be
    re-created or re-shown for an instant mid-run. Returns the fresh window info (its rect changes
    after a restore).

    `deadline` is the whole press's own end (audit-11 F2): the focus wait is clamped to it, and a
    window that vanishes while refocusing is waited for within it too, so one call cannot run past
    the budget the caller set.
    """
    end = time.monotonic() + wait_s
    if deadline is not None:
        end = min(end, deadline)
    w = wait_for_window(title_re, deadline=deadline)
    while True:
        if abort_requested():
            raise AgentError("abort: top-left corner or right mouse button held", window=w, aborted=True)
        if w["foreground"] and not w["minimized"]:
            return w
        focus_window(w["hwnd"])
        # A window that vanishes while it is being refocused is waited for inside the same budget
        # (F5): `find_window` alone failed at once where the window was back half a second later.
        w = wait_for_window(title_re, wait_s=min(WINDOW_RETRY_S, max(0.0, end - time.monotonic())),
                            deadline=deadline)
        if w["foreground"] and not w["minimized"]:
            return w
        if time.monotonic() >= end:
            raise AgentError(f"{w['title']!r} is not the foreground window after refocusing", window=w)
        time.sleep(0.5)


# ---------------------------------------------------------------- input

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def send_scan(name: str, hold: float) -> None:
    """One press of KEYS[name]: scan-code key down, hold, key up."""
    sc, ext = KEYS[name]
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if ext else 0)
    for f in (flags, flags | KEYEVENTF_KEYUP):
        inp = INPUT(type=1)
        inp.u.ki = KEYBDINPUT(0, sc, f, 0, None)
        if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise AgentError(f"SendInput failed for {name!r}")
        if not f & KEYEVENTF_KEYUP:
            time.sleep(hold)


MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
CLICK_SETTLE_S = 0.08


def send_click(x: int, y: int, settle: float = CLICK_SETTLE_S) -> None:
    """One left click at absolute screen (x, y): place the pointer, settle, press, release.

    A button on a window the pilot may not press by key still answers a mouse event, and the EA
    offline splash is exactly that (`PC2_RUNBOOK.md` §3: *the offline splash is a click, not a key*).
    The pointer is placed first because Windows refuses `SetForegroundWindow` from a background
    process, so the click cannot rely on focus — it carries its own coordinates.

    JR's abort gestures are honoured here as they are for a press: the top-left corner, or the right
    mouse button held, refuses before anything moves."""
    if abort_requested():
        raise AgentError("abort: top-left corner or right mouse button held", aborted=True)
    # `user32.SetCursorPos` returns the Win32 BOOL; `win32api`'s wrapper returns None on success,
    # which reads as a refusal (measured 2026-11-29: the pointer moved and the click was refused).
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    if not user32.SetCursorPos(int(x), int(y)):
        raise AgentError(f"SetCursorPos refused ({x}, {y})")
    time.sleep(settle)
    for flags in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        inp = INPUT(type=0)                       # INPUT_MOUSE
        inp.u.mi = MOUSEINPUT(0, 0, 0, flags, 0, None)
        if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise AgentError(f"SendInput failed for the click at ({x}, {y})")


def in_abort_corner() -> bool:
    """Mouse within ABORT_CORNER_PX of the primary screen's or the virtual desktop's top-left."""
    x, y = win32api.GetCursorPos()
    origins = {(0, 0), (win32api.GetSystemMetrics(76), win32api.GetSystemMetrics(77))}  # SM_X/YVIRTUALSCREEN
    return any(abs(x - ox) <= ABORT_CORNER_PX and abs(y - oy) <= ABORT_CORNER_PX for ox, oy in origins)


ABORT_BUTTONS = (0x02,)          # VK_RBUTTON: held, stops a run even while it holds the focus


def abort_requested() -> bool:
    """JR's abort gestures: the pointer in the top-left corner, or the right mouse button held.

    The button exists because a running job keeps taking the focus back; holding it is a way to
    stop the job long enough to talk to the agent (JR, 2026-11-10)."""
    if in_abort_corner():
        return True
    get = getattr(win32api, "GetAsyncKeyState", None)     # absent from the tests' fake win32api
    if get is None:
        return False
    return any(get(vk) & 0x8000 for vk in ABORT_BUTTONS)


# ---------------------------------------------------------------- capture and OCR

def _grab_rgb(session, rect: list[int]):
    """Grab ``rect`` with an mss session and rebind its BGRA buffer as RGB (raw BGRX)."""
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        raise AgentError(f"window client area is empty ({rect}); is it minimized?")
    from PIL import Image

    shot = session.grab({"left": x, "top": y, "width": w, "height": h})
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def capture(rect: list[int], path: str | None = None) -> dict:
    """Grab the client area, optionally saving a PNG, and return the image plus its luma range.

    `path=None` keeps the image in memory (``look --no-save`` and ``wait_change``): the daemon must
    not pay for a PNG write it does not need.
    """
    if abort_requested():
        raise AgentError("abort: top-left corner or right mouse button held", aborted=True)
    import mss

    with mss.mss() as s:
        im = _grab_rgb(s, rect)
    if path:
        im.save(path)
    lo, hi = im.convert("L").getextrema()
    return {"image": im, "size": list(im.size), "luma_range": [lo, hi]}


def frame_digest(image, size: tuple[int, int] = DIGEST_SIZE) -> str:
    """The exact frame fingerprint: sha1 hex of a greyscale downsample's bytes (plan §2.1).

    Unlike ``frame_hash``'s 8x8 aHash this survives a one-pixel change in a cell, so a caller may
    skip OCR (hash-first looks) or wait on it (``wait_change``) only when it is identical.
    """
    from PIL import Image

    small = image.convert("L").resize(size, Image.Resampling.BILINEAR)
    return hashlib.sha1(small.tobytes()).hexdigest()


# One OcrEngine per process (plan S4): building one per look is a measured cost of the one-shot path.
_OCR_ENGINE = None
_CPU_OCR_MOD = None
_LAST_OCR_BACKEND: str | None = None


def _load_cpu_ocr():
    """Load the sibling ``cpu_ocr.py`` by file path without importing the repo package."""
    global _CPU_OCR_MOD
    if _CPU_OCR_MOD is None:
        cpu_path = Path(__file__).resolve().with_name("cpu_ocr.py")
        spec = importlib.util.spec_from_file_location("mu_pilot_cpu_ocr", cpu_path)
        if spec is None or spec.loader is None:
            raise AgentError(f"could not load cpu_ocr module from {cpu_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CPU_OCR_MOD = mod
    return _CPU_OCR_MOD


def ocr_backend_mode(override: str | None = None) -> str:
    """Resolve OCR backend mode from CLI ``override`` or ``MU_PILOT_OCR``:

    * ``'cpu'`` (default when unset/empty, matching ``DEFAULT_OCR_BACKEND``; also accepts
      ``'rapidocr'``): require CPU RapidOCR (no silent fallback);
    * ``'auto'``: CPU RapidOCR first, clean fallback to ``winrt`` if ``rapidocr``/``cv2``/
      ``onnxruntime`` is not installed;
    * ``'winrt'`` (also accepts ``'windows'``): force Windows ``winrt`` OCR.
    """
    raw_override = (override or "").strip() if override is not None else ""
    raw = (raw_override or os.environ.get(OCR_BACKEND_ENV) or "").strip().lower()
    if not raw:
        return DEFAULT_OCR_BACKEND
    if raw == "auto":
        return "auto"
    if raw in ("cpu", "rapidocr"):
        return "cpu"
    if raw in ("winrt", "windows"):
        return "winrt"
    raise AgentError(f"unknown {OCR_BACKEND_ENV}={raw!r}; expected auto, cpu, or winrt")


def ocr_engine():
    """The cached ``OcrEngine``; built from the user profile's languages on first use."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from winrt.windows.media.ocr import OcrEngine

        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise AgentError("no Windows OCR language available")
        _OCR_ENGINE = engine
    return _OCR_ENGINE


async def _lines_from_stream(stream) -> list[dict]:
    from winrt.windows.graphics.imaging import BitmapDecoder

    dec = await BitmapDecoder.create_async(stream)
    bmp = await dec.get_software_bitmap_async()
    res = await ocr_engine().recognize_async(bmp)
    lines = []
    for ln in res.lines:
        words = []
        for wd in ln.words:
            r = wd.bounding_rect
            words.append({"text": wd.text, "box": [round(r.x), round(r.y), round(r.width), round(r.height)]})
        lines.append({"text": ln.text, "words": words})
    return lines


def _words(lines: list[dict]) -> tuple[list[str], list[dict]]:
    words = [{**wd, "line": i} for i, ln in enumerate(lines) for wd in ln["words"]]
    return [ln["text"] for ln in lines], words


async def _ocr(path: str) -> list[dict]:
    from winrt.windows.storage import FileAccessMode, StorageFile

    f = await StorageFile.get_file_from_path_async(os.path.abspath(path))
    stream = await f.open_async(FileAccessMode.READ)
    return await _lines_from_stream(stream)


async def _ocr_image(image) -> list[dict]:
    """OCR an in-memory PIL image: encode it to a PNG in an ``InMemoryRandomAccessStream``.

    This is the daemon's path (plan S4/R6): no file, no saved-PNG round trip, the same decoder and
    the cached engine. The saved-PNG path (``_ocr``) reads identically from the same pixels.
    """
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(buf.getvalue())
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)
    return await _lines_from_stream(stream)


def _winrt_ocr(path: str) -> tuple[list[str], list[dict]]:
    return _words(asyncio.run(_ocr(path)))


def _winrt_ocr_image(image) -> tuple[list[str], list[dict]]:
    return _words(asyncio.run(_ocr_image(image)))


def _run_with_backend(cpu_call, winrt_call, arg, backend: str | None = None) -> tuple[list[str], list[dict]]:
    global _LAST_OCR_BACKEND
    mode = ocr_backend_mode(backend)
    if mode == "winrt":
        _LAST_OCR_BACKEND = "winrt"
        return winrt_call(arg)
    try:
        mod = _load_cpu_ocr()
        result = cpu_call(mod, arg)
        _LAST_OCR_BACKEND = "cpu"
        return result
    except (ModuleNotFoundError, ImportError):
        if mode == "cpu":
            raise
        _LAST_OCR_BACKEND = "winrt"
        return winrt_call(arg)


def ocr(path: str, backend: str | None = None) -> tuple[list[str], list[dict]]:
    """(line texts, words) where each word is {"text", "box": [x, y, w, h], "line": index}."""
    return _run_with_backend(lambda mod, p: mod.ocr_path(p), _winrt_ocr, path, backend=backend)


def ocr_image(image, backend: str | None = None) -> tuple[list[str], list[dict]]:
    """``ocr`` for an in-memory image; the words carry the same shape."""
    return _run_with_backend(lambda mod, im: mod.ocr_image(im), _winrt_ocr_image, image, backend=backend)


# ---------------------------------------------------------------- commands

def cmd_windows(a) -> dict:
    return {"ok": True, "windows": list_windows(a.title)}


def cmd_focus(a) -> dict:
    w = ensure_foreground(a.title)
    return {"ok": True, "hwnd": w["hwnd"], "window": w}


def frame_hash(image, size: int = 8) -> str:
    """The 64-bit average hash of a captured frame, as hex (an aHash, 8x8 greyscale vs the mean).

    Identical to `tools/madden_pilot/framediff.average_hash` on the WSL side; this copy exists
    because the driver runs under Windows Python and cannot import the package. It answers "is this
    the same picture?" in a resize instead of an OCR pass — the play-ended / menu-opened test a
    steering loop spends most of its looks on (2026-11-13).
    """
    small = image.convert("L").resize((size, size))
    pixels = list(small.getdata())
    mean = sum(pixels) / len(pixels)
    bits = "".join("1" if p > mean else "0" for p in pixels)
    return f"{int(bits, 2):0{(len(bits) + 3) // 4}x}"


def cmd_look(a) -> dict:
    """Capture the client area; `--digest` fingerprints it, `--no-save` keeps it in memory.

    `timing_ms` splits capture, OCR and save, so a run can show where a look's time goes (plan §2.1).
    With `--no-save` nothing is written (`"png": null`) and OCR reads the in-memory image.
    """
    w = ensure_foreground(a.title)
    started = time.monotonic()
    shot = capture(w["rect"])
    image = shot["image"]
    capture_ms = (time.monotonic() - started) * 1000.0
    out = {"ok": True, "png": None if a.no_save else a.out,
           "size": shot["size"], "luma_range": shot["luma_range"], "window": w}
    if a.hash:
        out["hash"] = frame_hash(image)
    if a.digest:
        out["digest"] = frame_digest(image)
    save_ms = 0.0
    if not a.no_save:
        t0 = time.monotonic()
        image.save(a.out)
        save_ms += (time.monotonic() - t0) * 1000.0
    if a.small:
        t0 = time.monotonic()
        sw = min(SMALL_WIDTH, image.width)
        image.resize((sw, max(1, round(image.height * sw / image.width)))).save(a.small)
        save_ms += (time.monotonic() - t0) * 1000.0
        out["small"] = a.small
    ocr_ms = 0.0
    if a.ocr:
        global _LAST_OCR_BACKEND
        _LAST_OCR_BACKEND = None
        backend = getattr(a, "ocr_backend", None)
        t0 = time.monotonic()
        if a.no_save:
            out["lines"], out["words"] = ocr_image(image) if backend is None else ocr_image(image, backend=backend)
        else:
            out["lines"], out["words"] = ocr(a.out) if backend is None else ocr(a.out, backend=backend)
        ocr_ms = (time.monotonic() - t0) * 1000.0
        if _LAST_OCR_BACKEND is not None:
            out["ocr_backend"] = _LAST_OCR_BACKEND
    out["timing_ms"] = {"capture": round(capture_ms, 1), "ocr": round(ocr_ms, 1),
                        "save": round(save_ms, 1)}
    return out


def cmd_wait_change(a) -> dict:
    """Block until the picture differs from `--digest`, or `--timeout` passes (plan §2.1).

    No OCR and no save: each poll is one grab and one digest. The timeout is clamped to
    ``WAIT_CHANGE_MAX_S``, and the abort gestures stop it exactly as they stop a capture.
    """
    timeout = float(a.timeout)
    if timeout < 0:
        raise AgentError("--timeout must be >= 0")
    timeout = min(timeout, WAIT_CHANGE_MAX_S)
    interval = float(a.interval)
    if interval <= 0:
        raise AgentError("--interval must be > 0")
    w = ensure_foreground(a.title)
    import mss

    started = time.monotonic()
    deadline = started + timeout
    last = a.digest
    changed = False
    with mss.mss() as s:
        while True:
            if abort_requested():
                raise AgentError("abort: top-left corner or right mouse button held",
                                 aborted=True, digest=last)
            image = _grab_rgb(s, w["rect"])
            last = frame_digest(image)
            if last != a.digest:
                changed = True
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(interval, remaining))
    return {"ok": True, "changed": changed, "digest": last,
            "waited_ms": round((time.monotonic() - started) * 1000.0, 1)}


def cmd_key(a) -> dict:
    name = a.name.lower()
    if name not in KEYS:
        raise AgentError(f"unknown key {a.name!r}", known=sorted(KEYS))
    if not 1 <= a.times <= MAX_TIMES:
        raise AgentError(f"--times must be 1..{MAX_TIMES}")
    if not 0 <= a.hold <= MAX_HOLD_S or a.gap < 0:
        raise AgentError(f"--hold must be 0..{MAX_HOLD_S} s and --gap >= 0")
    attempts = 1 if getattr(a, "no_window_retry", False) else KEY_WINDOW_ATTEMPTS
    sent = 0
    retries = 0
    # One deadline for the whole command (audit-11 F2, audit-16 LOW-2): every `--times` press and
    # every retry shares it, so a `--times N` command cannot run past it either — the deadline used
    # to be re-armed for each press, and a measured `--times 2` took 66.7 s against `win.call`'s
    # 60 s wrapper timeout, which then reported a Stuck stop while the Windows side was still
    # pressing. 40 s leaves the wrapper 20 s of room.
    deadline = time.monotonic() + KEY_DEADLINE_S
    for i in range(a.times):
        if abort_requested():
            raise AgentError("abort: top-left corner or right mouse button held", sent=sent, aborted=True)
        error: AgentError | None = None
        for attempt in range(attempts):
            try:
                ensure_foreground(a.title, deadline=deadline)
                error = None
                break
            except AgentError as e:
                error = e
                # Only a window that has vanished earns another attempt: no key was sent, so a retry
                # cannot double-press, and the window is back a moment later in the P4-06 case.
                # Every other refusal (abort, elevated, never foreground) is the caller's answer.
                if not e.window_missing or attempt + 1 >= attempts:
                    break
                if time.monotonic() >= deadline:
                    break                       # out of time: hand back rather than press late
                retries += 1
        if error is not None:
            raise AgentError(f"not sending {name!r}: {error}", sent=sent, window_retries=retries,
                             **error.extra) from error
        send_scan(name, a.hold)
        sent += 1
        if i + 1 < a.times:
            time.sleep(a.gap)
    out = {"ok": True, "name": name, "sent": sent}
    if retries:
        out["window_retries"] = retries
    return out


def _phrase_boxes(words: list[dict], phrase: str) -> list[list[int]]:
    """Every box where `phrase` reads as consecutive words on one OCR line.

    Words are grouped by their line index (Windows OCR gives one box per word and we keep the line it
    came from), and the phrase is matched case-insensitively over the line's words joined by single
    spaces. Each returned box is `[x, y, w, h]` in the capture's own pixels, spanning the matched
    words — a button's label, so its centre is the point to click."""
    target = " ".join(phrase.split()).casefold()
    if not target:
        return []
    lines: dict[int, list[dict]] = {}
    for wd in words:
        lines.setdefault(wd.get("line", 0), []).append(wd)
    boxes = []
    for line in lines.values():
        texts = [str(wd.get("text") or "").strip() for wd in line]
        for start in range(len(line)):
            for end in range(start + 1, len(line) + 1):
                if " ".join(t for t in texts[start:end] if t).casefold() == target:
                    span = [line[i]["box"] for i in range(start, end)]
                    x0 = min(b[0] for b in span)
                    y0 = min(b[1] for b in span)
                    x1 = max(b[0] + b[2] for b in span)
                    y1 = max(b[1] + b[3] for b in span)
                    boxes.append([int(x0), int(y0), int(x1 - x0), int(y1 - y0)])
    return boxes


def _phrase_boxes_tail(words: list[dict], phrase: str, tails=(3, 2, 1)) -> list[list[int]]:
    """`_phrase_boxes` that also accepts a clipped label: the phrase's own last words.

    Windows OCR drops the leading glyphs of a button whose text is edge-aligned — measured
    2026-11-29 on the EA splash, where `Continue with local data` read as `ntinue with local data`.
    The tail is tried longest-first so the answer is the most specific match available, and only
    when the whole phrase is not on the frame (`cmd_click` asks for the exact box first)."""
    words_of = " ".join(phrase.split()).split()
    for k in tails:
        if k > len(words_of):
            continue
        boxes = _phrase_boxes(words, " ".join(words_of[-k:]))
        if boxes:
            return boxes
    return []


def _phrase_box(words: list[dict], phrase: str):
    """The first `_phrase_boxes` box, or None."""
    boxes = _phrase_boxes(words, phrase)
    return boxes[0] if boxes else None


def _centre(box: list[int]) -> tuple[int, int]:
    return box[0] + box[2] // 2, box[1] + box[3] // 2


def _nearest_to_anchor(boxes: list[list[int]], anchors: list[list[int]]):
    """The `boxes` entry closest to any anchor box, that anchor box, and the distance.

    `(box, anchor_box, distance)`, or None when there is no box or no anchor. The anchor box comes
    back with the pair because `_click_on_screen` must prove the anchor resolves to the **same** root
    window as the pressed point (audit-cp M-2953 H1)."""
    if not boxes or not anchors:
        return None
    best = None
    for box in boxes:
        bx, by = _centre(box)
        for anchor in anchors:
            ax, ay = _centre(anchor)
            d = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
            if best is None or d < best[2]:
                best = (box, anchor, d)
    return best


def _box_root(box: list[int], rect: list[int]):
    """The root window at an OCR box's centre, in screen coordinates (audit-cp LOW-3).

    `rect` is the captured screen rect (`grab_screen`), so a box read on the whole desktop becomes a
    point the Win32 reads answer for."""
    cx, cy = _centre(box)
    return root_under_point(rect[0] + cx, rect[1] + cy)


def grab_screen():
    """Capture the whole virtual desktop: (screen rect `[x, y, w, h]`, image).

    The EA splash's visible dialog is a **child** of its layered full-screen window — it has no
    top-level window of its own (`EnumWindows` never lists it), so a capture of the parent's rect is
    not the dialog's pixels. This is why the click is aimed at what OCR reads on the *screen*, with a
    phrase that only that dialog carries."""
    if abort_requested():
        raise AgentError("abort: top-left corner or right mouse button held", aborted=True)
    import mss

    with mss.mss() as s:
        mon = s.monitors[0]
        rect = [mon["left"], mon["top"], mon["width"], mon["height"]]
        return rect, _grab_rgb(s, rect)


def cmd_click(a) -> dict:
    """Click at screen coordinates, on the words OCR reads on a window, or on the words OCR reads on
    the screen.

    Three routes, because the pilot has three kinds of button it may not press by key:

    * `--x X --y Y --allow-point` is a screen point, for a caller that has measured where the button
      is. It is refused without `--allow-point` (audit-cp M-2953 M3: this used to be an unguarded
      click at any point on the desktop), and even with the flag the point must resolve to EA's own
      `EA Splash Screen` root — the same gate the `--screen` route applies;
    * `--screen --phrase TEXT [--anchor TEXT ...]` captures the **whole virtual desktop**, OCRs it and
      clicks the centre of the words. This is the EA offline splash's `Continue with local data`:
      its visible dialog is a **child** of a layered full-screen window, so no top-level window rect
      holds its pixels. It is also the one route that needs corroboration — `--anchor` is required,
      and at least one anchor must read on the same frame, with the pressed phrase chosen as the one
      nearest an anchor. That is what stops a phrase matching in some other window's own text
      (measured 2026-11-29: the covering terminal's chat contained the phrase verbatim). Before the
      press it proves the root window under the point and under the anchor is the same EA-owned
      `EA Splash Screen`, re-checks the point immediately before `send_click`, and records a
      post-click recapture of the point in its receipt (H1/M1);
    * `--title RE --phrase TEXT` captures one window's client area and clicks the phrase there, for a
      window that is not the game but does have its own top-level surface. The matched window's own
      exe and title are checked against the EA gate **before it is raised or read** (audit-cp M-3045
      LOW-A), so a title regex that matches a terminal refuses without bringing it to the front; then
      the window is raised, the raise verified, an elevated or layered window is refused rather than
      pressed, and the press passes the **same** EA gate as the other two routes (audit-cp
      LOW-MED-2): the root under the point must be EA's `EA Splash Screen`, so this route cannot be
      aimed at a terminal.

    Nothing here treats the answer as a screen to press keys on, and nothing presses without having
    read the words first: a phrase that is not on the frame is an error naming the lines that were
    read, so a caller can report why it did not press instead of pressing blind."""
    if a.x is not None or a.y is not None:
        if a.x is None or a.y is None:
            raise AgentError("--x and --y go together")
        if not a.allow_point:
            raise AgentError("--x/--y is a measured screen point and is refused without --allow-point: "
                             "prefer --screen --phrase with --anchor, which reads the words first")
        x, y = int(a.x), int(a.y)
        root = root_under_point(x, y)
        why = root_refusal(root)
        if why:
            raise AgentError(f"refusing to press ({x}, {y}): {why}", root=root)
        again = root_under_point(x, y)                  # the same immediate re-check as --screen
        again_why = root_refusal(again)
        if again_why or not again or again.get("hwnd") != root.get("hwnd"):
            raise AgentError(f"the window under ({x}, {y}) changed before the press: "
                             f"{again_why or 'refusing'}",
                             root=root, now=again)
        send_click(x, y)
        return {"ok": True, "clicked": [x, y], "route": "point", **_root_receipt(root)}
    if not a.phrase:
        raise AgentError("pass --x and --y, or --screen/--title with --phrase")
    if a.screen:
        return _click_on_screen(a)
    if not a.title:
        raise AgentError("--phrase needs --title (the window to read)")
    matches = [w for w in list_windows(a.title) if not w.get("minimized")]
    if not matches:
        raise AgentError(f"no visible window matches {a.title!r}")
    w = max(matches, key=lambda c: c["rect"][2] * c["rect"][3])
    # LOW-A (audit-cp M-3045): the EA gate below used to run only after the window was raised and
    # OCR'd, so `click --title ".*Terminal.*" --phrase X` brought a terminal to the front and read
    # its pixels before refusing. The matched window is judged by its own exe and title first, and a
    # non-EA window — or an EA program's window that is not the splash — is refused before
    # `focus_window` or a capture.
    early = root_refusal({"hwnd": w.get("hwnd"), "pid": w.get("pid"), "exe": w.get("exe"),
                          "exe_base": _exe_base(w), "title": w.get("title")})
    if early:
        raise AgentError(f"refusing to click {w['title']!r}: {early}", window=w)
    if w.get("elevated"):
        raise AgentError(f"{w['title']!r} is elevated: a click from this process would be dropped by UIPI",
                         window=w)
    # **Raise it first, or the pixels are somebody else's.** A window can be "visible" by
    # `IsWindowVisible` and still sit under another one — measured 2026-11-29 on PC-2: the splash's
    # rect was covered by the terminal, the capture read the terminal's own text, and the OCR "found"
    # the phrase in a chat window. The rect is the window's, the pixels were not. Focus is asked for
    # and then **verified**: no foreground, no click.
    if not focus_window(w["hwnd"]):
        raise AgentError(f"{w['title']!r} will not come to the front: refusing to click blind — "
                         f"the frame a capture would read belongs to whatever covers it", window=w)
    w = find_foreign(w["hwnd"]) or w
    if user32.GetForegroundWindow() != w["hwnd"]:
        raise AgentError(f"{w['title']!r} is not the foreground window: refusing to click — a capture "
                         f"of its rect would read whatever covers it", window=w)
    if int(str(w.get("exstyle") or "0"), 16) & 0x80000:      # WS_EX_LAYERED
        raise AgentError(f"{w['title']!r} is a layered window (exstyle {w['exstyle']}): its pixels are "
                         f"not its own to capture — use --screen for a surface like this", window=w)
    shot = capture(w["rect"])
    backend = getattr(a, "ocr_backend", None)
    lines, words = ocr_image(shot["image"]) if backend is None else ocr_image(shot["image"], backend=backend)
    box = _phrase_box(words, a.phrase)
    matched = "exact"
    if box is None:
        tail = _phrase_boxes_tail(words, a.phrase)
        if tail:
            box, matched = tail[0], "tail"
    if box is None:
        raise AgentError(f"{a.phrase!r} is not on {w['title']!r}", window=w, lines=lines[:20])
    x = w["rect"][0] + box[0] + box[2] // 2
    y = w["rect"][1] + box[1] + box[3] // 2
    # LOW-MED-2 (audit-cp on `64c08699`): this route used to press any title-matched window once it was
    # raised, so `click --title ".*Terminal.*" --phrase X` would click into another program. It now
    # passes the **same** EA gate as `--screen` and `--x/--y`: the root under the point must be EA's
    # `EA Splash Screen`, re-checked immediately before the press. That narrows the route to the splash
    # it was written for — the one window whose dialog has a top-level surface of its own.
    root = root_under_point(x, y)
    why = root_refusal(root)
    if why:
        raise AgentError(f"refusing to press ({x}, {y}): {why}", window=w, lines=lines[:20], root=root)
    again = root_under_point(x, y)                  # the same immediate re-check as --screen
    if not again or again.get("hwnd") != root.get("hwnd") or root_refusal(again):
        raise AgentError(f"the window under ({x}, {y}) changed between the read and the press: refusing",
                         window=w, lines=lines[:20], root=root, now=again)
    send_click(x, y)
    return {"ok": True, "clicked": [x, y], "route": "phrase", "phrase": a.phrase,
            "matched": matched, "window": w, "box": box, "lines": lines[:20],
            **_root_receipt(root)}


def _click_on_screen(a) -> dict:
    """`click --screen`: the whole desktop, with the phrase corroborated by an anchor before the press.

    An anchor is required because the phrase alone proves nothing: any window's text can carry it.
    The pressed phrase is the match nearest an anchor box, so a phrase that also reads somewhere else
    on screen (a chat, a log viewer, the game's own help) cannot pull the click away from the dialog
    that names the condition. `--max-anchor-px` bounds that distance; a dialog's button sits next to
    its own message, and a match further away than that is refused. Phrase and anchor boxes are
    filtered to those with EA's own splash root under them **before** the nearest pair is chosen
    (audit-cp LOW-3), so a terminal quoting the runbook beside the real dialog cannot shadow the
    real button with its own nearer pair.

    **The press is tied to EA's own window** (audit-cp M-2953 H1/M1): the point and the anchor's centre
    must resolve — `WindowFromPoint` → `GetAncestor(GA_ROOT)` → `GetWindowThreadProcessId` — to the
    same root window, whose exe must be on `EA_OWNED_EXES` and whose title must be
    `EA Splash Screen`; the point is re-resolved immediately before `send_click`; and the screen is
    recaptured after the press, so the receipt says whether the phrase still read (the press did not
    take) and what window sat under the point then."""
    anchors = [x for x in (a.anchor or []) if str(x).strip()]
    if not anchors:
        raise AgentError("--screen needs at least one --anchor: the phrase alone is not proof of where "
                         "to press")
    rect, image = grab_screen()
    backend = getattr(a, "ocr_backend", None)
    lines, words = ocr_image(image) if backend is None else ocr_image(image, backend=backend)
    joined = " ".join(lines).casefold()
    hit = [x for x in anchors if x.casefold() in joined]
    if not hit:
        raise AgentError(f"none of the anchors {anchors} read on the screen: nothing here is the "
                         f"dialog this click is for", lines=lines[:20])
    # Every phrase candidate on the frame, exact first and clipped labels too: the one that matters is
    # the one *next to* an anchor, not the first the OCR happened to list (a chat window can carry the
    # whole phrase while the dialog's own button reads `ntinue with local data`).
    cands = [("exact", b) for b in _phrase_boxes(words, a.phrase)]
    cands += [("tail", b) for b in _phrase_boxes_tail(words, a.phrase)]
    if not cands:
        raise AgentError(f"{a.phrase!r} is not on the screen", lines=lines[:20])
    anchor_boxes = [b for x in hit for b in _phrase_boxes(words, x)]
    # LOW-3 (audit-cp on `64c08699`): a box counts only when EA's own splash root sits under it. A
    # terminal quoting the runbook carries both the phrase and the anchors, and when its pair is nearer
    # than the real dialog's the nearest match was the terminal's — the press was refused (safe) but
    # the real button was never tried. Filtering the pairs by `root_refusal` first leaves the dialog's
    # own button; a frame with nothing on EA's root refuses, naming why.
    live: list[tuple[str, list[int], dict]] = []
    refused: list[str] = []
    for matched_kind, box_candidate in cands:
        candidate_root = _box_root(box_candidate, rect)
        why = root_refusal(candidate_root)
        if why:
            refused.append(why)
        else:
            live.append((matched_kind, box_candidate, candidate_root))
    if not live:
        raise AgentError(f"refusing to press {a.phrase!r}: "
                         f"{refused[0] if refused else 'no window resolves under the phrase'}",
                         lines=lines[:20])
    anchor_live = [b for b in anchor_boxes if root_refusal(_box_root(b, rect)) is None]
    if not anchor_live:
        raise AgentError(f"none of the anchors {hit} sits on an EA {SPLASH_ROOT_TITLE!r} window: "
                         f"refusing to press", lines=lines[:20])
    near = _nearest_to_anchor([b for _, b, _ in live], anchor_live)
    if near is None:
        raise AgentError(f"{a.phrase!r} and the anchors {hit} do not read together", lines=lines[:20])
    box, anchor_box, distance = near
    matched = next(m for m, b, _ in live if b is box)
    if distance > a.max_anchor_px:
        raise AgentError(f"{a.phrase!r} is {int(distance)} px from the nearest anchor ({hit[0]!r}), "
                         f"further than --max-anchor-px {a.max_anchor_px}: refusing a blind press",
                         lines=lines[:20])
    x = rect[0] + box[0] + box[2] // 2
    y = rect[1] + box[1] + box[3] // 2
    ax, ay = _centre(anchor_box)
    anchor_x, anchor_y = rect[0] + ax, rect[1] + ay
    # H1: the point and the anchor must resolve to the same EA-owned splash root. The anchor is read
    # where its own box sits, so a dialog whose button is next to a phrase quoted in a terminal on the
    # other side of the desktop is refused rather than pressed.
    root = root_under_point(x, y)
    why = root_refusal(root)
    if why:
        raise AgentError(f"refusing to press ({x}, {y}): {why}", lines=lines[:20], root=root)
    anchor_root = root_under_point(anchor_x, anchor_y)
    if not anchor_root or anchor_root.get("hwnd") != root.get("hwnd"):
        raise AgentError(f"the anchor {hit[0]!r} is in a different window from the button ({x}, {y}): "
                         f"refusing a press across two windows", lines=lines[:20],
                         root=root, anchor_root=anchor_root)
    # M1: no window between the OCR (seconds long) and the press. Re-resolve the point immediately.
    again = root_under_point(x, y)
    if not again or again.get("hwnd") != root.get("hwnd") or root_refusal(again):
        raise AgentError(f"the window under ({x}, {y}) changed between the read and the press: "
                         f"refusing", lines=lines[:20], root=root, now=again)
    send_click(x, y)
    post = _post_click(x, y, a.phrase, backend=backend)
    return {"ok": True, "clicked": [x, y], "route": "screen", "phrase": a.phrase, "anchors": hit,
            "matched": matched, "box": box, "anchor_px": int(distance), "screen": rect,
            "post_click": post, "lines": lines[:20], **_root_receipt(root)}


def _post_click(x: int, y: int, phrase: str, backend: str | None = None) -> dict:
    """What the screen reads and holds right after a press: the outcome, not the coordinates.

    A press that landed is not the same as a press that worked (audit-cp M-2953 M2): the dialog may
    still read its phrase a moment later, so the caller can retry instead of recording a click that
    changed nothing. One recapture, and a failed one is `None`, never an exception out of the click."""
    window = root_under_point(x, y)
    still = None
    try:
        _rect, image = grab_screen()
        _lines, words = ocr_image(image) if backend is None else ocr_image(image, backend=backend)
        still = bool(_phrase_boxes(words, phrase) or _phrase_boxes_tail(words, phrase))
    except Exception:                     # noqa: BLE001 - an unreadable recapture proves nothing
        still = None
    return {"phrase_still_reads": still, "window": _root_receipt(window)}


def cmd_record(a) -> dict:
    """Grab a short burst of JPEG frames from the client area, refocusing once first."""
    if not 1 <= a.seconds <= MAX_RECORD_S:
        raise AgentError(f"--seconds must be 1..{MAX_RECORD_S}")
    if not 1 <= a.fps <= MAX_RECORD_FPS:
        raise AgentError(f"--fps must be 1..{MAX_RECORD_FPS}")
    if a.width < 1:
        raise AgentError("--width must be >= 1")
    os.makedirs(a.dir, exist_ok=True)

    w = ensure_foreground(a.title)
    rect = w["rect"]
    want = max(1, round(a.seconds * a.fps))
    interval = 1.0 / a.fps
    import mss

    start = time.monotonic()
    frames = 0
    size: list[int] | None = None
    with mss.mss() as s:
        for i in range(want):
            if abort_requested():
                raise AgentError("abort: top-left corner or right mouse button held",
                                 dir=a.dir, frames=frames, aborted=True)
            im = _grab_rgb(s, rect)
            if im.width != a.width:
                im = im.resize((a.width, max(1, round(im.height * a.width / im.width))))
            im.save(os.path.join(a.dir, f"frame_{i:04d}.jpg"), quality=RECORD_QUALITY)
            frames += 1
            size = list(im.size)
            delay = start + (i + 1) * interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
    elapsed = time.monotonic() - start
    return {"ok": True, "dir": a.dir, "frames": frames,
            "fps_actual": round(frames / elapsed, 1) if elapsed > 0 else float(frames),
            "size": size}


def cmd_run(a) -> dict:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen([a.exe, *a.args], cwd=os.path.dirname(a.exe) or None, creationflags=flags,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:  # e.g. WinError 740: the exe demands elevation, which we never grant
        raise AgentError(f"could not start {a.exe}: {e}") from e
    return {"ok": True, "pid": proc.pid}


def check_kill_allowed(name: str) -> str:
    """The allow-listed spelling of ``name`` (case-insensitive), or AgentError."""
    for allowed in KILL_ALLOW:
        if name.lower() == allowed.lower():
            return allowed
    raise AgentError(f"refusing to kill {name!r}: only {', '.join(KILL_ALLOW)}")


def _pids_of(name: str) -> list[int]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True)
    pids = []
    for line in out.stdout.splitlines():
        cells = [c.strip('"') for c in line.split('","')]
        if len(cells) > 1 and cells[0].lower() == name.lower() and cells[1].strip('"').isdigit():
            pids.append(int(cells[1].strip('"')))
    return pids


def process_started(pid: int) -> float | None:
    """The process's start time as Unix seconds, or None when it cannot be read.

    `GetProcessTimes` is the one reading the splash clear needs to tell a **queued** launch (a
    helper past its own 60 s watchdog) from one **already in flight** (the helper is up and
    `Madden27.exe` has not spawned yet, about 26 s on M-2230's receipts). The earliest start is the
    oldest PID's, which is the age of the set; the same query `tasklist` cannot answer."""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(h, ctypes.byref(creation), ctypes.byref(exit_time),
                                        ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return None
    finally:
        kernel32.CloseHandle(h)
    ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    return ticks / 1e7 - 11644473600.0          # 1601-01-01 -> 1970-01-01, in seconds


def cmd_processes(a) -> dict:
    """Is each image name running, with its PIDs and the oldest one's age.

    One read for the splash clear (`jobs.splash_read`): `tasklist` answers the PIDs, and each PID's
    own start time answers how long the image has been up. The set's age is its **oldest** member
    (the earliest start), which is `age_s`; `youngest_age_s` is its newest, because a read that
    only reported one of them cannot tell a launch in flight from a stale sibling beside it
    (audit-10 N2: the two used to be confused, and `max()` over start times reported the youngest
    under an "oldest" name). Read-only; a name that is not running is
    `{"alive": false, "pids": [], "age_s": null, "youngest_age_s": null}`."""
    names = [n.strip() for n in str(a.names or "").split(",") if n.strip()]
    table = {}
    now = time.time()
    for name in names:
        pids = _pids_of(name)
        starts = [start for start in (process_started(pid) for pid in pids) if start is not None]
        oldest = min(starts) if starts else None          # the earliest start is the oldest PID's
        youngest = max(starts) if starts else None
        table[name] = {"alive": bool(pids), "pids": pids,
                       "age_s": round(now - oldest, 1) if oldest is not None else None,
                       "youngest_age_s": round(now - youngest, 1) if youngest is not None else None}
    return {"ok": True, "processes": table}


def _already_gone(text: str) -> bool:
    """Whether a `taskkill` failure says the PID had already exited (not a failed kill).

    EA's short-lived `compatibility32\\EADesktop.exe` child shares the image name, so a PID read a
    moment earlier can be gone by the time `taskkill` runs; that is the kill doing what was asked,
    not an error (audit-10 F7, measured live 2026-11-19)."""
    lowered = (text or "").casefold()
    return any(marker in lowered for marker in (
        "not found", "no running instance", "no such process", "could not be found"))


def cmd_kill(a) -> dict:
    """End Madden27.exe, MMCModManager.exe, EALaunchHelper.exe, EALauncher.exe or EADesktop.exe.

    `EALaunchHelper.exe` is on the list because it is the other half of a failed hand-off: when
    EA Desktop cannot answer a launch the helper waits its own 60 s watchdog for a
    launch-complete event that never comes and stays running with nothing to launch, and two of
    them piled up over three launches on 2026-11-18 (M-2011, `KILL_ALLOW`). Its sibling
    `EALauncher.exe` and the app itself (`EADesktop.exe`) joined it for the splash dismissal (JR
    2026-11-19): the splash is dismissed once `Madden27.exe` exists, whichever mode the client is
    in (D38 — offline mode is supported and is not the cause; an unanswered permissions dialog was,
    M-2230), and the game keeps its entitlement with the app gone.

    **A PID that had already exited is not a failure** (audit-10 F7): `taskkill`'s "not found" means
    the process is gone, which is what the kill asked for, so it is recorded on `stale` and the rest
    of the set still runs. The PIDs that died ride back on `killed` — and on an error too, so a
    partly successful pass never loses them. **The elevation pre-check follows the same rule**
    (audit-10 N3): a PID that exits between the process read and its `OpenProcess` probe reads as
    unreadable (`None`), so the read is repeated once and a PID no longer listed is `stale`, not an
    "approve the elevation" refusal. Only a PID that is still there and elevated (or still
    unreadable) refuses.

    `--graceful` sends the window close (taskkill without /F) instead of the hard terminate: the
    game's EA AntiCheat seems to leave the *next* launch to die within a minute or two when the
    previous game was force-killed, and a pilot-driven sim then loses its window
    (P4-06, 2026-11-13). A graceful close lets the game and its anti-cheat shut down in order."""
    name = check_kill_allowed(a.name)
    pids = _pids_of(name)
    killed, stale, live = [], [], []
    still = None
    for pid in pids:
        state = elevated(pid)
        if state is not False:
            if state is None:                 # exited since the read, or a protected process
                if still is None:
                    still = _pids_of(name)
                if pid not in still:
                    stale.append(pid)         # gone before the probe: ended as asked (N3)
                    continue
            raise AgentError(f"refusing to kill elevated (or unreadable) process {name} pid {pid}")
        live.append(pid)
    for pid in live:
        argv = ["taskkill", "/PID", str(pid)] + ([] if a.graceful else ["/F"])
        r = subprocess.run(argv, capture_output=True, text=True)
        if r.returncode != 0:
            detail = (r.stderr or r.stdout).strip()
            if _already_gone(detail):
                stale.append(pid)
                continue
            raise AgentError(f"taskkill {pid} failed: {detail}", killed=killed, stale=stale)
        killed.append(pid)
    return {"ok": True, "name": name, "killed": killed, "stale": stale}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="win_agent")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("windows")
    s.add_argument("--title")
    s.set_defaults(fn=cmd_windows)
    s = sub.add_parser("focus")
    s.add_argument("--title", required=True)
    s.set_defaults(fn=cmd_focus)
    s = sub.add_parser("look")
    s.add_argument("--title", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--ocr", action="store_true")
    s.add_argument("--ocr-backend", dest="ocr_backend", default=None,
                   help=f"OCR backend override (auto, cpu, winrt; default {OCR_BACKEND_ENV} else {DEFAULT_OCR_BACKEND})")
    s.add_argument("--hash", action="store_true",
                   help="also return the frame's 64-bit average hash (hex); pair it with no --ocr for a "
                        "cheap 'has the screen changed?' look")
    s.add_argument("--digest", action="store_true",
                   help="also return the exact 160x90 greyscale sha1 the hash-first look and "
                        "wait_change compare (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.1)")
    s.add_argument("--no-save", action="store_true", dest="no_save",
                   help="write no PNG (answer \"png\": null) and OCR the in-memory image")
    s.add_argument("--small")
    s.set_defaults(fn=cmd_look)
    s = sub.add_parser("key")
    s.add_argument("--name", required=True)
    s.add_argument("--hold", type=float, default=0.08)
    s.add_argument("--times", type=int, default=1)
    s.add_argument("--gap", type=float, default=0.4)
    s.add_argument("--title", default=MADDEN_TITLE)
    s.add_argument("--no-window-retry", action="store_true", dest="no_window_retry",
                   help="send once: a press that moves the game on (Space) is never re-sent onto a "
                        "window that was re-created under it, because the screen it lands on was "
                        "never classified")
    s.set_defaults(fn=cmd_key)
    s = sub.add_parser("click")
    s.add_argument("--x", type=int)
    s.add_argument("--y", type=int)
    s.add_argument("--title")
    s.add_argument("--phrase")
    s.add_argument("--screen", action="store_true",
                   help="read the whole virtual desktop instead of one window (the EA offline "
                        "splash's dialog has no top-level window of its own)")
    s.add_argument("--anchor", action="append", default=[],
                   help="a phrase that must also read on the frame (required with --screen): it is "
                        "what proves the phrase belongs to this dialog and not to some other window")
    s.add_argument("--max-anchor-px", type=int, default=300, dest="max_anchor_px",
                   help="how far the pressed phrase may sit from its anchor (default 300)")
    s.add_argument("--allow-point", action="store_true", dest="allow_point",
                   help="click a measured screen point with --x/--y (refused without it; the point "
                        "must still resolve to EA's own EA Splash Screen root)")
    s.add_argument("--ocr-backend", dest="ocr_backend", default=None,
                   help=f"OCR backend override (auto, cpu, winrt; default {OCR_BACKEND_ENV} else {DEFAULT_OCR_BACKEND})")
    s.set_defaults(fn=cmd_click)
    s = sub.add_parser("record")
    s.add_argument("--title", default=MADDEN_TITLE)
    s.add_argument("--dir", required=True)
    s.add_argument("--seconds", type=float, required=True)
    s.add_argument("--fps", type=int, required=True)
    s.add_argument("--width", type=int, default=SMALL_WIDTH)
    s.set_defaults(fn=cmd_record)
    s = sub.add_parser("run")
    s.add_argument("--exe", required=True)
    s.add_argument("--args", nargs=argparse.REMAINDER, default=[])
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("kill")
    s.add_argument("--name", required=True)
    s.add_argument("--graceful", action="store_true",
                   help="close the window (taskkill without /F) instead of terminating the process")
    s.set_defaults(fn=cmd_kill)
    s = sub.add_parser("processes")
    s.add_argument("--names", required=True,
                   help="comma-separated image names, e.g. EALaunchHelper.exe,EADesktop.exe")
    s.set_defaults(fn=cmd_processes)
    s = sub.add_parser("wait_change")
    s.add_argument("--title", required=True)
    s.add_argument("--digest", required=True,
                   help="the last frame's digest; the verb returns as soon as the picture differs")
    s.add_argument("--timeout", type=float, required=True,
                   help=f"seconds to wait (clamped to {WAIT_CHANGE_MAX_S:g})")
    s.add_argument("--interval", type=float, default=WAIT_CHANGE_INTERVAL_S,
                   help="seconds between grabs")
    s.set_defaults(fn=cmd_wait_change)
    return p


def _dpi_aware() -> None:
    """Report real pixels. Without this, a display scaled above 100% makes GetClientRect return
    logical size (1280x720 for a 2560x1440 window), so mss captured only the top-left quarter and
    the bottom of every screen was lost to OCR (found 2026-11-10 in P2-01)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------- the loopback daemon (plan §2.1)

def session_id() -> int:
    """This process's Windows session, so a driver and its daemon are known to share a seat.

    Seat 1 and Seat 2 each have their own agent and state file; 0 on a box that cannot read it
    (and under the tests, which run off Windows)."""
    try:
        sid = ctypes.c_uint(0)
        ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
        return int(sid.value)
    except Exception:  # noqa: BLE001 - an unreadable session is not a failed start
        return 0


def agent_sha256() -> str:
    """The sha256 of this file and sibling `cpu_ocr.py`, so a client can tell a stale daemon (R5)."""
    try:
        h = hashlib.sha256()
        h.update(Path(__file__).read_bytes())
        cpu_path = Path(__file__).resolve().with_name("cpu_ocr.py")
        if cpu_path.is_file():
            h.update(b"\0")
            h.update(cpu_path.read_bytes())
        return h.hexdigest()
    except OSError:
        return ""


def _join_path(base: str, name: str) -> str:
    """`base` + `name`, keeping a Windows base in Windows form even when built off Windows."""
    if "\\" in base or (len(base) > 1 and base[1] == ":"):
        return base.rstrip("\\/") + "\\" + name
    return os.path.join(base, name)


def path_digest(path: str | None = None) -> str:
    """8 hex of a path, so two checkouts get a daemon (and a port) each (audit-c1 F5).

    The path is normalised before hashing — separators to ``\\``, lower case — because the Windows
    side sees ``C:\\…`` or a ``\\\\wsl.localhost\\…`` path and `win.py` builds the same string with
    `wslpath -w`; without this the two sides would name different state files for one daemon."""
    text = str(path if path is not None else __file__)
    norm = text.replace("/", "\\").strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:DAEMON_DIGEST_CHARS]


def default_daemon_port() -> int:
    """The port to listen on: `MU_PILOT_DAEMON_PORT`, else `DAEMON_PORT` + this checkout's offset.

    The offset (`digest % DAEMON_PORT_SPAN`) is what lets two checkouts run a daemon side by side
    (audit-c1 F5); with no environment override two checkouts whose digests differ in those bits get
    different ports, and the same checkout always gets the same one."""
    raw = (os.environ.get(DAEMON_PORT_ENV) or "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError as exc:
            raise AgentError(f"{DAEMON_PORT_ENV}={raw!r} is not a port") from exc
    return DAEMON_PORT + (int(path_digest(), 16) % DAEMON_PORT_SPAN)


def default_state_file(sid: int | None = None, base: str | None = None,
                       digest: str | None = None) -> str:
    """`<base>\\agent-<session_id>-<digest>.json`, default ``%LOCALAPPDATA%\\MuPilot``.

    `MU_PILOT_STATE_DIR` overrides the base for a test or a box that keeps it elsewhere; an explicit
    `base` (Seat 2's ``C:\\Madden27Modding\\MuPilot\\state``, plan R4) wins over both. The digest is
    of this file's path (`path_digest`), so a second checkout writes its own state file instead of
    overwriting this one's (audit-c1 F5); it can be passed for a test that names its own."""
    sid = session_id() if sid is None else sid
    digest = path_digest() if digest is None else digest
    if base is None:
        base = (os.environ.get(STATE_DIR_ENV) or "").strip()
    if not base:
        local = (os.environ.get("LOCALAPPDATA") or "").strip()
        base = _join_path(local, "MuPilot") if local else str(Path.home() / "AppData" / "Local" / "MuPilot")
    return _join_path(base, DAEMON_STATE_NAME.format(session_id=sid, digest=digest))


def write_state_file(path: str, info: dict) -> None:
    """Write the state file atomically, so a reader never sees half an agent's record."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)          # a courtesy on Windows, real permission on the share
    except OSError:
        pass


def remove_state_file(path: str, token: str | None = None) -> bool:
    """Remove this daemon's state file; never another daemon's (the token must match)."""
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return False
    if token is not None and info.get("token") != token:
        return False
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def busy_seconds() -> float:
    """How long the command holding `COMMAND_LOCK` has run, or 0.0 while none does (audit-c1 F2).

    `/health` reports it so a client can tell "a command is running" from "the daemon is wedged on a
    command that never returns": the second must not keep taking 504s from a healthy-looking agent."""
    since = _BUSY_SINCE
    if since is None:
        return 0.0
    try:
        return max(0.0, time.monotonic() - since)
    except Exception:  # noqa: BLE001 - a clock that cannot be read is not a busy daemon
        return 0.0


# The errnos a failed bind reports for "something already listens here". Python maps WSAEADDRINUSE
# to `errno.EADDRINUSE` (100) on Windows, but 10048 is kept for a raw OSError; 48 is macOS's.
ADDRESS_IN_USE_ERRNOS = frozenset({getattr(errno, "EADDRINUSE", 98), 98, 48, 100, 10048})


def address_in_use(exc: OSError) -> bool:
    """True when a bind failure means the port is already listening (audit-c1 F1)."""
    return exc.errno in ADDRESS_IN_USE_ERRNOS or "in use" in str(exc).lower()


class _DaemonServer(ThreadingHTTPServer):
    """A loopback-only threading server whose handler reads its token and state from here."""

    daemon_threads = True
    # `HTTPServer` sets this to True; on Windows `SO_REUSEADDR` lets a *second* socket bind a port
    # that is already listening, which leaves two daemons, two command locks and two tokens (audit-c1
    # F1). Off, a second `serve` fails its bind instead, and `server_bind` adds Windows' own
    # `SO_EXCLUSIVEADDRUSE` so nothing can steal the port with a reuse flag of its own.
    allow_reuse_address = False

    mu_token: str = ""
    mu_session_id: int = 0
    mu_agent_sha: str = ""
    mu_state_file: str = ""
    mu_state: dict

    def server_bind(self):
        option = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if os.name == "nt" and option is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, option, 1)
        super().server_bind()


class _DaemonHandler(BaseHTTPRequestHandler):
    server: _DaemonServer

    def log_message(self, fmt, *args):        # a daemon's log line is not the caller's problem
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        given = self.headers.get(TOKEN_HEADER) or ""
        try:
            return secrets.compare_digest(given, self.server.mu_token)
        except TypeError:                     # a non-ASCII header is not a token either
            return False

    def _host_allowed(self) -> bool:
        """False for a request a browser page made to a name other than loopback (audit-c1 L1).

        `/health` is unauthenticated and names the pid, the user and the interpreter, so it must not
        be readable cross-origin. `/call` and `/shutdown` already need the token and a custom header
        (which forces a preflight), and this is the same check for both: a DNS-rebinding page
        reaches 127.0.0.1 but must send its own host name in `Host`, and that is refused. A missing
        `Host` (an HTTP/1.0 client, never a browser) is allowed."""
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return True
        if host.startswith("["):              # [::1]:port
            name = host[1:host.find("]")] if "]" in host else host[1:]
        else:
            name = host.split(":", 1)[0]
        return name in {"127.0.0.1", "localhost", "::1"} or name.startswith("127.")

    def _bad_host(self) -> bool:
        if self._host_allowed():
            return False
        self._send(403, {"ok": False, "error": "bad host"})
        return True

    def do_GET(self):
        if self._bad_host():
            return
        if self.path.rstrip("/") == "/health":
            self._send(200, {
                "ok": True,
                "pid": os.getpid(),
                "session_id": self.server.mu_session_id,
                "agent_sha256": self.server.mu_agent_sha,
                "user": getpass.getuser(),
                "python": sys.executable,
                "busy_s": busy_seconds(),
            })
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self._bad_host():
            return
        path = self.path.rstrip("/")
        if path not in ("/call", "/shutdown"):
            self._send(404, {"ok": False, "error": "not found"})
            return
        if not self._authorised():
            self._send(403, {"ok": False, "error": "bad token"})
            return
        if path == "/shutdown":
            # Take the command lock first (audit-c1 F3): exiting under a running `key --hold` leaves
            # the key down. Holding the lock is never released — a command that starts afterwards
            # would press a key in a dying process.
            if not COMMAND_LOCK.acquire(timeout=DAEMON_SHUTDOWN_LOCK_S):
                self._send(409, {"ok": False, "error": "busy", "busy_s": busy_seconds()})
                return
            # Answer first, then stop the loop from another thread: `shutdown()` waits for the loop
            # this very handler is running inside.
            self._send(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self._send(400, {"ok": False, "error": "bad Content-Length"})
            return
        if length < 0:                        # a negative body is malformed, never a read of -n bytes
            self._send(400, {"ok": False, "error": "bad Content-Length"})
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - a malformed body is a 400, never a crash
            self._send(400, {"ok": False, "error": f"bad json: {exc}"})
            return
        if not isinstance(req, dict):
            self._send(400, {"ok": False, "error": "bad json: not an object"})
            return
        args = req.get("args", [])
        if not isinstance(args, list):
            self._send(400, {"ok": False, "error": "bad args: not a list"})
            return
        args = [str(x) for x in args]
        try:
            timeout = float(req.get("timeout") or DEFAULT_CALL_TIMEOUT_S)
        except (TypeError, ValueError):
            self._send(400, {"ok": False, "error": "bad timeout"})
            return
        if timeout <= 0:
            timeout = DEFAULT_CALL_TIMEOUT_S
        if args and args[0] in ONE_SHOT_VERBS:
            self._send(409, {"ok": False, "error": "one-shot verb", "one_shot": True})
            return
        result = _execute(args, timeout)
        if result is None:
            # 504 means the command **started** and is still running: it holds the lock, and it may
            # already have pressed a key. A caller must not re-send it, and must not believe it was
            # skipped. 503 below is the opposite answer.
            self._send(504, {"ok": False, "error": f"command timed out after {timeout:g}s",
                             "one_shot": False})
            return
        if result.get("busy_not_run"):
            # 503 means the command was **never started**, so a read is safe to retry (H1).
            self._send(503, result)
            return
        self._send(200 if result.get("ok") else 422, result)


def _execute(args: list[str], timeout: float) -> dict | None:
    """Run one command under the shared lock, but never after the caller has given up.

    Returns the command's own result; ``None`` when the command **started** and outlived `timeout`
    (the handler answers 504, "started and may have pressed"); or a dict carrying ``busy_not_run``
    when `COMMAND_LOCK` could not be taken inside the caller's own `timeout`, in which case the
    command is **never run** and the handler answers 503, "never ran" (H1, audit-c1 M-2465).

    The work keeps its lock after a timeout (a command cannot be killed mid-press), so the next
    call waits for it rather than overlapping a press — but only inside its own budget. A lock that
    is still held at the deadline is *not* queued behind: an earlier 504'd `key` used to run whenever
    the wedged command let go, on whatever screen was up by then, which is why the wait is timed and
    the deadline is re-checked after the acquire. `/health` reports the time the lock has been held
    as `busy_s`, so a command that never returns is visible to the client (audit-c1 F2)."""
    box: dict = {}
    deadline = time.monotonic() + max(0.0, float(timeout))

    def work():
        global _BUSY_SINCE
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not COMMAND_LOCK.acquire(timeout=remaining):
            box["busy_not_run"] = True
            return
        try:
            if time.monotonic() > deadline:   # gave up while queued: the deadline owns the answer
                box["busy_not_run"] = True
                return
            _BUSY_SINCE = time.monotonic()
            try:
                box["result"] = run_command(args)
            except SystemExit:
                box["result"] = {"ok": False, "error": "bad arguments"}
            except BaseException as exc:  # noqa: BLE001 - one request must never kill the daemon
                box["result"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                _BUSY_SINCE = None
        finally:
            COMMAND_LOCK.release()

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(max(0.0, float(timeout)) + EXECUTE_LOCK_GRACE_S)
    if box.get("busy_not_run"):
        return {"ok": False, "busy_not_run": True,
                "error": f"command not run: the agent stayed busy for {timeout:g}s"}
    if worker.is_alive():
        return None
    return box.get("result") or {"ok": False, "error": "no result"}


def create_server(port: int | None = None, state_file: str | None = None,
                  host: str = HOST, token: str | None = None) -> _DaemonServer:
    """Bind the loopback server and write its state file; `serve` then runs its loop.

    An `OSError` from the bind is left as it is — `serve` turns it into one JSON line and a non-zero
    exit, and `address_in_use(exc)` says whether another daemon already holds the port (F1)."""
    if host != HOST:
        raise AgentError(f"refusing to bind {host!r}: the agent listens on {HOST} only")
    port = default_daemon_port() if port is None else int(port)
    sid = session_id()
    token = token or secrets.token_hex(16)
    path = str(state_file) if state_file else default_state_file(sid)
    server = _DaemonServer((HOST, int(port)), _DaemonHandler)
    server.mu_token = token
    server.mu_session_id = sid
    server.mu_agent_sha = agent_sha256()
    server.mu_state_file = path
    info = {
        "port": server.server_port,
        "token": token,
        "pid": os.getpid(),
        "session_id": sid,
        "agent_sha256": server.mu_agent_sha,
        "started": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    write_state_file(path, info)
    server.mu_state = info
    return server


def serve(port: int | None = None, state_file: str | None = None, host: str = HOST) -> int:
    """Run the long-lived agent until ``POST /shutdown`` (or Ctrl-C); the bridge wraps this.

    A port another daemon already holds is a clean refusal, not a traceback (audit-c1 F1): `serve`
    prints one JSON line naming the port and returns non-zero, so a client that started it by
    mistake sees a clear failure and can fall back to the one-shot path."""
    _dpi_aware()
    try:
        bound_port = default_daemon_port() if port is None else int(port)
        server = create_server(port=bound_port, state_file=state_file, host=host)
    except OSError as exc:
        busy = address_in_use(exc)
        print(json.dumps({"ok": False,
                          "error": f"cannot listen on {host}:{bound_port}: {exc}",
                          "port_in_use": busy}), flush=True)
        return 1
    except AgentError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
        return 1
    path, token = server.mu_state_file, server.mu_token
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        remove_state_file(path, token)
    return 0


def build_serve_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="win_agent serve")
    p.add_argument("--port", type=int, default=None,
                   help=f"loopback port (default {DAEMON_PORT} + this checkout's offset, "
                        f"else {DAEMON_PORT_ENV})")
    p.add_argument("--state-file", default=None,
                   help=f"where to write the token/pid/sha record (default {DAEMON_STATE_NAME})")
    return p


def run_command(argv: list[str]) -> dict:
    """Parse one command line and return the dict the one-shot ``main`` would print.

    Both `main` and the daemon call this, so a `POST /call` and `python.exe win_agent.py …` answer
    identically. A parse failure raises `SystemExit` exactly as argparse does (a bad command is not
    an agent result); every command failure becomes ``{"ok": false, "error": ...}``."""
    a = build_parser().parse_args([str(x) for x in argv])
    try:
        return a.fn(a)
    except AgentError as e:
        return {"ok": False, "error": str(e), **e.extra}
    except Exception as e:  # noqa: BLE001 - every failure must still be one JSON result
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def main(argv: list[str] | None = None) -> int:
    _dpi_aware()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["serve"]:
        a = build_serve_parser().parse_args(args[1:])
        return serve(port=a.port, state_file=a.state_file)
    try:
        result = run_command(args)
    except SystemExit as e:
        if e.code:
            print(json.dumps({"ok": False, "error": "bad arguments"}))
        return int(e.code or 0)
    print(json.dumps(result))
    sys.stdout.flush()
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
