"""Madden pilot failure index: group every stop/handback in `data/pilot_runs` by signature.

Every pilot run writes one of `result.json`, `stop.json` or `handback.json` into its run
dir. The same handful of failures recur (a driver that cannot see the window, an
unrecognised screen, a week header the OCR cannot read), and each time one lands a new
session re-diagnoses it from zero. This tool turns the corpus into an index:

  * every failed run normalises to a stable **signature** — the run's `kind` plus its
    reason with the volatile parts masked (window titles, seconds, counts, save names,
    WSL pids, paths, header dicts), so `after 600s` and `after 300s` are one signature;
  * the table groups by that signature and shows the count, first/last seen, the total
    minutes burnt, and the newest example run dir with its frame image;
  * the **curated row** for each signature is read from `docs/reference/MADDEN_FAILURES.md`
    (the guide's index table, keyed by the signature key this tool computes), so the table
    explains as well as counts;
  * a signature the guide does not know prints as `unclassified — investigate` and
    `--check` exits non-zero, so a new class is visible instead of being repeated blindly.

Usage:
    python3 -m tools.madden_failures                       # human table
    python3 -m tools.madden_failures --since 2026-11-16     # only runs from that day/run on
    python3 -m tools.madden_failures --since 2026-11-16_133244_boot-game
    python3 -m tools.madden_failures --json                 # machine-readable rows
    python3 -m tools.madden_failures --check                # exit 1 if a signature is unclassified

Before debugging a stop or a handback, run this with `--since <your wave's day>`. If your
signature is unclassified, add a row to the guide (or hand it to the docs builder) and cite
the index in your board NOTICE. The ritual is in `docs/reference/MADDEN_PILOT.md` §5.6.

Stdlib only; read-only over the run dirs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_ROOT = os.path.join("data", "pilot_runs")
DEFAULT_GUIDE = os.path.join("docs", "reference", "MADDEN_FAILURES.md")
RECORD_FILES = ("result.json", "handback.json", "stop.json")
# `stop.json` and `handback.json` carry no `status` field: the file is the status.
STATUS_BY_RECORD = {"stop.json": "stopped", "handback.json": "handback"}

# --------------------------------------------------------------------------------------
# Masking
# --------------------------------------------------------------------------------------
# Each rule rewrites one volatile part of a reason into a fixed token, so two runs of the
# same failure produce the same signature. Order matters: paths and quoted titles are
# masked before the window/save rules, and the WSL prefix before the bare pid rule.
MASK_RULES: Sequence[Tuple[str, str]] = (
    # WSL interop noise: "<3>WSL (3688517 - ) ERROR: UtilAcceptVsock:281: ..."
    (r"<3>WSL \(\d+ - \) ERROR: ", "WSL ERROR: "),
    (r"WSL \(\d+ - \)", "WSL (<pid> - )"),
    (r"\bUtilAcceptVsock:\d+: accept4 failed \d+", "UtilAcceptVsock: accept4 failed <errno>"),
    # Quoted Windows paths before the quoted window titles (a saves path holds the game name).
    (r"'/[^']*'", "'<path>'"),
    (r"/mnt/[^\s'\"),;]+(?: NFL \d+/saves)?", "<path>"),
    (r"C:\\\\[^\s'\"),;]+", "<path>"),
    # Window titles, quoted or as a regex pattern.
    (r"'[^']*'(?= is not the foreground window)", "<window>"),
    (r"'[^']*'(?=: elevated=)", "<window>"),
    (r"no window matches ['\"^][^'\"$]*['\"$]", "no window matches <window>"),
    (r"refusing window '[^']*'", "refusing window <window>"),
    (r"\bno ['\"]\^?[^'\"]*Madden[^'\"]*\$?['\"] window", "no <window> window"),
    # The Mod Manager's own dialog title in the launch-stall stop ("its window still reads '...'"),
    # so two manager dialogs are one signature rather than one each.
    (r"its window still reads '[^']*'", "its window still reads <window>"),
    # A week header dict.
    (r"\{'year'.*?\}", "<header>"),
    (r"\['[A-Z_]+'(?:, '[A-Z_]+')*\]", "[<screens>]"),
    # Durations and counts: "after 600s", "76.85998995400041s", "for 21 looks", "in 3 tries",
    # "still on HUB_GAMEDAY after 12 tries toward ...".
    (r"\b\d+(?:\.\d+)?\s*s\b", "<seconds>"),
    (r"for \d+ looks", "for <count> looks"),
    (r"in \d+ tries", "in <count> tries"),
    (r"after \d+ tries", "after <count> tries"),
    # Save and tile names: CAREER-MU2026, TUNE-NF1, MU2026, TUNE-*.
    (r"\b(?:CAREER|TUNE)-[A-Za-z0-9-]+\*?", "<save>"),
    (r"\bMU20\d\d\b", "<save>"),
    # A sha256 digest (the clone guard's two hashes, MADDEN_PILOT.md §5.9) is the whole message:
    # every changed clone is one signature, not one per pair of digests.
    (r"\b[0-9a-f]{64}\b", "<sha256>"),
    # Driver exit detail keeps its code (it is stable) but not the pid-like run id.
    (r"\bexit \d+\b", "exit <code>"),
    # Collapse the driver's op name so one class covers look/key/windows.
    (r"driver failed on \w+:", "driver failed:"),
    (r"win_agent \w+(?= (?:look|key|windows|printed|failed))", "win_agent"),
    (r"win_agent \w+ (printed|failed)", r"win_agent \1"),
    # Whitespace.
    (r"\s+", " "),
)


def mask(text: str) -> str:
    """Normalise a reason: volatile parts become fixed tokens."""
    out = text or ""
    for pattern, replacement in MASK_RULES:
        out = re.sub(pattern, replacement, out)
    return out.strip()


# --------------------------------------------------------------------------------------
# The signature catalogue
# --------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Class:
    """One known failure class: a stable key, a human signature, and how to spot it."""

    key: str
    signature: str
    patterns: Sequence[str]
    kinds: Sequence[str] = ()  # empty = any kind
    note: str = ""


# Ordered: the first class whose pattern matches the masked reason wins, so put the
# specific ones before the general ones.
CLASSES: Sequence[Class] = (
    # --- the driver cannot reach the game window / the Windows side at all ------------
    Class(
        "driver-vsock",
        "driver failed: win_agent printed no JSON (WSL vsock accept4 failed)",
        (r"printed no JSON .*UtilAcceptVsock", r"printed no JSON \(exit <code>\): WSL ERROR"),
    ),
    Class(
        "driver-no-json",
        "driver failed: win_agent printed no JSON",
        (r"printed no JSON",),
    ),
    Class(
        "driver-not-foreground",
        "driver failed: <window> is not the foreground window after refocusing",
        (r"is not the foreground window",),
    ),
    Class(
        "driver-no-window",
        "driver failed: no window matches <window>",
        (r"no window matches <window>",),
    ),
    Class(
        "driver-elevated-window",
        "driver failed: refusing window <window>: elevated=True",
        (r"elevated=True",),
    ),
    Class(
        "driver-mouse-corner",
        "driver failed: abort: mouse is in the top-left screen corner",
        (r"mouse is in the top-left",),
    ),
    Class(
        "driver-no-windows-python",
        "driver failed: Windows Python not found (MU_WIN_PYTHON)",
        (r"Windows Python not found",),
    ),
    # --- no game window ever appears -------------------------------------------------
    Class(
        "mmc-moddata-leftover",
        "MMC Mod Manager is alive but has made no progress for <seconds>",
        (r"^MMC Mod Manager is alive but has made no progress",),
    ),
    Class(
        "launch-no-window",
        "no <window> window after <seconds>",
        (r"^no <window> window after",),
    ),
    # --- the window is there but never reaches a menu ---------------------------------
    # `--load-stall`'s cap on one unchanged pre-menu frame (M-1903/M-1905). Its three
    # instances were EA's `EA Splash Screen` covering the game, not a Madden load, which
    # `covered-window` now names first (561e503e).
    Class(
        "load-stall",
        "the pre-menu frame has not changed for <seconds> (the load is not progressing)",
        (r"^the pre-menu frame has not changed for ",),
    ),
    Class(
        "covered-window",
        "a foreign window covers the game: <window> covers <share>% of Madden's client area",
        (r"^a foreign window covers the game",),
    ),
    # --- the screen is not recognised -------------------------------------------------
    Class(
        "unrecognised-screen",
        "unrecognised screen for <count> looks",
        (r"^unrecognised screen for <count> looks",),
    ),
    Class(
        "screen-wait-timeout",
        "screen still unrecognised after <seconds> waiting for [<screens>]",
        (r"^screen still unrecognised after <seconds>",),
    ),
    # --- the week header --------------------------------------------------------------
    Class(
        "week-header-unreadable",
        "can't read the week header (2026. WEEK N) on the hub",
        (r"^can't read the week header",),
    ),
    Class(
        "week-header-unreadable",
        "the hub has no week header and the week is unknown",
        (r"^the hub has no week header",),
    ),
    Class(
        "week-header-unreadable",
        "can't read the week from the hub or the save",
        (r"^can't read the week from the hub or the save",),
    ),
    Class(
        "week-did-not-move",
        "the header didn't move the week off <header>",
        (r"^the header didn't move the week off",),
    ),
    Class(
        "next-week-did-not-move",
        "NEXT WEEK didn't move the header off <header>",
        (r"^NEXT WEEK didn't move the header off",),
    ),
    Class(
        "franchise-phase-not-week",
        "boot-game: the franchise is not at a regular-season game week",
        (r"^boot-game: the franchise is at .*, not a regular-season game week",),
    ),
    # --- the hub's ADVANCE WEEK / FORCE ADVANCE highlight ------------------------------
    Class(
        "advance-week-highlight",
        "moving the highlight to ADVANCE WEEK left HUB_GAMEDAY",
        (r"^moving the highlight to ADVANCE WEEK",),
    ),
    Class(
        "advance-week-missing",
        "couldn't highlight ADVANCE WEEK on HUB_GAMEDAY",
        (r"^couldn't highlight ADVANCE WEEK",),
    ),
    Class(
        "advance-menu-selection",
        "couldn't highlight FORCE ADVANCE on ADVANCE_MENU",
        (r"^couldn't highlight FORCE ADVANCE",),
    ),
    Class(
        "advance-menu-selection",
        "highlight on ADVANCE_MENU is 'READY TO ADVANCE', not 'FORCE ADVANCE'",
        (r"^highlight on ADVANCE_MENU is",),
    ),
    Class(
        "confirm-on-wrong-screen",
        "confirm_on expected <screen>, on <screen>",
        (r"^confirm_on expected",),
    ),
    Class(
        "highlight-did-not-move",
        "moving the highlight to <label> left <screen> for <screen>",
        (r"^moving the highlight to ",),
    ),
    Class(
        "highlight-missing",
        "couldn't highlight <label> on <screen>",
        (r"^couldn't highlight ",),
    ),
    Class(
        "tile-not-found",
        "couldn't find the <save> tile in CURRENT FRANCHISES",
        (r"^couldn't find the .* tile in CURRENT FRANCHISES",),
    ),
    # --- navigation ------------------------------------------------------------------
    # The blind-press refusal: neither the selection nor the target label has a box on the
    # frame, so an arrow now would press onto whatever the cursor happens to sit on.
    Class(
        "highlight-unreadable",
        "highlight on <screen> is unreadable and <label> has no on-screen box; not pressing",
        (r"^highlight on .* is unreadable and .* has no on-screen box",),
    ),
    # `confirm_on`'s read-back: the arrow walk reached the screen but the border sat on a different
    # row, so nothing was pressed (measured 2026-11-17 on PLAYER_CARD, where the highlight read
    # 'GOALS' instead of 'EDIT PLAYER' — the frame's own row geometry, not the guard, was wrong).
    Class(
        "highlight-wrong-row",
        "highlight on <screen> is '<read>', not '<label>'; not confirming",
        (r"^highlight on .* is .*, not .*; not confirming",),
    ),
    # A load whose last game was left unfinished: catalogued, and no job presses either label.
    Class(
        "resume-game-prompt",
        "RESUME_GAME_PROMPT on a load (RESUME or DELETE, and no job presses either)",
        (r"RESUME_GAME_PROMPT",),
    ),
    Class(
        "no-route",
        "no route from <screen> to <screen>",
        (r"^no route from ",),
    ),
    Class(
        "goto-timeout",
        "goto <screen> timed out on <screen>",
        (r"^goto .* timed out on ",),
    ),
    # --- the no-progress counters: the same screen look after look ----------------------
    Class(
        "idle-timeout",
        "still on <screen> after <count> tries toward <target>",
        (r"^still on .* after <count> tries toward ",),
    ),
    Class(
        "idle-timeout",
        "stall: two identical looks on <screen> changed nothing",
        (r"^stall: two identical looks on ",),
    ),
    Class(
        "idle-timeout",
        "waited <seconds> for <what>, still on <screen>",
        (r"^waited <seconds> for .*, still on ",),
    ),
    # --- the safety refusals -----------------------------------------------------------
    Class(
        "forbidden-quit-franchise",
        "refusing to quit franchise (unknown)",
        (r"^refusing to quit franchise",),
    ),
    Class(
        "forbidden-space-title-screen",
        "Space on TITLE_SCREEN outside confirm_on",
        (r"^[Ss]pace on TITLE_SCREEN",),
    ),
    # The same refusal on any other screen whose exits are all `dismiss` (ACCOUNT_ERROR):
    # the guard is right, and `dismiss` is the action that passes it (561e503e).
    Class(
        "forbidden-space-other-screen",
        "Space on <screen> outside confirm_on",
        (r"^[Ss]pace on .* outside confirm_on",),
    ),
    # Any label a screen's own allow-list refuses (HUB_ROSTER's CONTRACTS, ADJUST LINEUP, …): the
    # guard is right and the route is what was wrong (builder-44, M-1892's guide row).
    Class(
        "forbidden-not-allowed-confirm",
        "'<label>' isn't an allowed confirm on <screen>",
        (r"isn't an allowed confirm on ",),
    ),
    Class(
        "refused-mmc-open",
        "MMCModManager.exe is already open",
        (r"^MMCModManager\.exe is already open",),
    ),
    # The launch preflight's EA check (builder-41's six checks): named in seconds instead of
    # the 10-minute `no window after 600s` it used to cost (§3 cause 1). **Historical as a
    # refusal** (D38, M-2282, `builder-91` 2026-11-20): the `ea-client` row now reports a
    # windowless `criticalOffline` client as `warn` and the launch proceeds, because the same
    # state launched in 1.37 min with `--no-preflight` eighty seconds after `230214_launch` was
    # refused (M-1917: 0.85 min). The class stays so the old receipts still classify — the
    # corpus holds `2026-11-17_222854_launch` — and its guide row says the state is a warning.
    Class(
        "refused-ea-critical-offline",
        "EA Desktop is running with no main window and its own log says criticalOffline",
        (r"^EA Desktop is running with no main window",),
    ),
    # The two states beside it that the same client can be in with a window and `offline: false`
    # (builder-71, M-2011): a dead refresh token, and the helper a failed hand-off leaves behind.
    Class(
        "refused-ea-session",
        "EA Desktop is not signed in (FSM awaitingAuthentication, then a 100105 token failure)",
        (r"^EA Desktop is not signed in",),
    ),
    # A missing client: the splash dismissal kills EADesktop, so this is the same run's queued-clear
    # or the next launch before D38 (2 refusals in the corpus, 2026-11-18 and 2026-11-19). It is an
    # allowance now — recorded, the hand-off restarts the app — and the row stays for old receipts.
    Class(
        "refused-ea-client",
        "EA Desktop (EADesktop.exe) is not running",
        (r"^EA Desktop \(EADesktop\.exe\) is not running",),
    ),
    # Offline mode: refused before D38 (2 refusals in the corpus), an allowance since (reported, not
    # refused) — the splash is dismissed once the game exists and offline mode is supported.
    Class(
        "refused-ea-offline-mode",
        "EA Desktop is in offline mode",
        (r"^EA Desktop is in offline mode",),
    ),
    Class(
        "refused-ea-helper",
        "a leftover EALaunchHelper.exe is still running while Madden is not",
        (r"^a leftover EALaunchHelper\.exe",),
    ),
    # The launched manager exited with no Madden window (M-1783): the hand-off to EA Desktop was
    # dropped. 15 in the corpus, so it is the most common launch failure, not an investigation.
    Class(
        "launch-manager-exited",
        "MMC Mod Manager exited and no window appeared (the hand-off to EA Desktop was dropped)",
        (r"^MMC Mod Manager exited <seconds> ago and no .* window appeared",),
    ),
    # The title screen cannot be pressed without its own prompt (audit-11 LV2 finding 1): a logo-only
    # frame is not evidence the title is ready, and pressing blind is how a load gets skipped.
    Class(
        "forbidden-title-prompt-missing",
        "TITLE_SCREEN does not carry its own prompt",
        (r"^TITLE_SCREEN does not carry its own prompt",),
    ),
    # The direct route's applied-pack proof (audit-codex P1, M-1995): `datapath.old` names another
    # pack than the one asked for, so starting the exe would run the wrong mod.
    Class(
        "refused-pack-not-applied",
        "the pack MMC has applied is not the pack asked for",
        (r"^the pack MMC has applied is ",),
    ),
    Class(
        "refused-mmc-missing",
        "couldn't start Madden with the MMC Mod Manager (path not found)",
        (r"^couldn't start Madden with the MMC Mod Manager",),
    ),
    Class(
        "refused-watch-save-running",
        "pipeline.watch_save is running",
        (r"^pipeline\.watch_save is running",),
    ),
    Class(
        "refused-save-missing",
        "no save <save> in the saves folder",
        (r"^no save .* in ",),
    ),
    Class(
        "refused-not-tune-save",
        "only CAREER-TUNE-* saves are booted into",
        (r"^only .* saves are booted into",),
    ),
    Class(
        "refused-bad-to",
        "--to must be kickoff or halftime or supersim",
        (r"^--to must be ",),
    ),
    Class(
        "refused-changed-save",
        "the CAREER-TUNE-* clone's sha256 changed since its last recorded run",
        (r"^<save> changed since its last recorded run",),
    ),
    Class(
        "refused-registry-unreadable",
        "the clone's sha256 registry cannot be read (it exists but is not a registry)",
        (r"^<save>: the clone-sha registry cannot be read",),
    ),
    # --- in-game steering --------------------------------------------------------------
    Class(
        "in-game-escape-no-pause",
        "watch-game: Escape didn't reach the pause menu (QUIT_GAME_CONFIRM)",
        (r"^watch-game: Escape didn't reach the pause menu",),
    ),
    # --- runs with no record at all ----------------------------------------------------
    Class(
        "incomplete-run",
        "no result/stop/handback record (the run was killed)",
        (),
    ),
)

CLASSES_BY_KEY: Dict[str, Class] = {c.key: c for c in CLASSES}

# Non-failures that still write a record.
NON_FAILURE_KINDS = frozenset({"StepHandback"})


# --------------------------------------------------------------------------------------
# Reading the corpus
# --------------------------------------------------------------------------------------
@dataclass
class Failure:
    run_dir: str
    run_name: str
    job: str
    status: str
    kind: str
    reason: str
    masked: str
    minutes: float
    frame: Optional[str]
    record: str
    started: str
    machine: str = ""   # the box the run happened on (builder-49)
    key: str = ""
    signature: str = ""


@dataclass
class RunScan:
    """What the run dirs held."""

    failures: List[Failure] = field(default_factory=list)
    ok: int = 0
    not_ok: int = 0
    result_runs: int = 0
    result_not_ok: int = 0
    result_failed_minutes: float = 0.0
    other_record_dirs: int = 0
    records: int = 0
    ok_minutes: float = 0.0
    failed_minutes: float = 0.0
    no_record: int = 0
    not_a_run: int = 0
    step_handback: int = 0
    scanned: int = 0


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _last_step_png(run_dir: str) -> Optional[str]:
    steps = os.path.join(run_dir, "steps")
    try:
        names = sorted(n for n in os.listdir(steps) if n.lower().endswith(".png"))
    except OSError:
        return None
    return os.path.join(steps, names[-1]) if names else None


def _frame(record: Dict[str, Any], run_dir: str) -> Optional[str]:
    for key in ("screenshot", "frame"):
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    return _last_step_png(run_dir)


def classify(kind: str, masked: str) -> Tuple[str, str]:
    """Return (class key, signature) for a masked reason, or ("", unclassified signature).

    The signature is always `<kind> · <phrase>`: the kind is part of the key the table groups
    by (a `Driver` stop and a `Stuck` stop are different rows of the same class), and an
    unclassified failure keeps its masked text so the next reader can see what it was.
    """
    for cls in CLASSES:
        if cls.kinds and kind not in cls.kinds:
            continue
        for pattern in cls.patterns:
            if re.search(pattern, masked):
                return cls.key, f"{kind} · {cls.signature}"
    snippet = masked if len(masked) <= 90 else masked[:87].rstrip() + "..."
    return "", f"{kind} · {snippet or '(no reason recorded)'}"


def scan_run(run_dir: str, started_from_name: str) -> Optional[Failure]:
    """Read one run dir into a Failure, or None when it is ok / not a failure."""
    record: Optional[Dict[str, Any]] = None
    record_name = ""
    for name in RECORD_FILES:
        data = _read_json(os.path.join(run_dir, name))
        if data is not None:
            record, record_name = data, name
            break
    if record is None:
        return None
    status = str(record.get("status") or STATUS_BY_RECORD.get(record_name, "failed"))
    kind = str(record.get("kind") or status or "unknown")
    if status == "ok":
        return None
    if kind in NON_FAILURE_KINDS:
        return None
    reason = record.get("reason") or record.get("why") or record.get("stopped_because") or ""
    masked = mask(str(reason))
    key, signature = classify(kind, masked)
    return Failure(
        run_dir=run_dir,
        run_name=os.path.basename(run_dir.rstrip(os.sep)),
        job=str(record.get("job") or ""),
        status=status,
        kind=kind,
        reason=str(reason),
        masked=masked,
        minutes=float(record.get("minutes") or 0.0),
        frame=_frame(record, run_dir),
        record=record_name,
        started=str(record.get("started") or started_from_name),
        machine=str(record.get("machine") or ""),
        key=key,
        signature=signature,
    )


RUN_DIR_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_")


def is_run_dir(run_dir: str) -> bool:
    """A pilot run dir writes `steps/`, and its name is `<YYYY-MM-DD_HHMMSS>_<job>`.

    `data/pilot_runs` also holds hand-made probe and capture folders (`*_halftime-v043`, a
    `*_pilot-menu_capture` of scripts). They are not runs, so a folder with no record and
    neither a `steps/` nor a job-style name is counted apart instead of as a killed run.
    """
    if os.path.isdir(os.path.join(run_dir, "steps")):
        return True
    return bool(RUN_DIR_NAME.match(os.path.basename(run_dir.rstrip(os.sep))))


def run_dirs(root: str) -> List[str]:
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    return [os.path.join(root, n) for n in names if os.path.isdir(os.path.join(root, n))]


def scan(root: str = DEFAULT_ROOT, since: Optional[str] = None) -> RunScan:
    """Scan the corpus (optionally from a date or a run dir) into a RunScan."""
    result = RunScan()
    for run_dir in run_dirs(root):
        name = os.path.basename(run_dir)
        if since and not _since_matches(name, since):
            continue
        result.scanned += 1
        record: Optional[Dict[str, Any]] = None
        record_name = ""
        for file_name in RECORD_FILES:
            record = _read_json(os.path.join(run_dir, file_name))
            if record is not None:
                record_name = file_name
                break
        if record is None:
            if not is_run_dir(run_dir):
                result.not_a_run += 1
                continue
            result.no_record += 1
            result.not_ok += 1
            result.failures.append(
                Failure(
                    run_dir=run_dir,
                    run_name=name,
                    job="",
                    status="no-record",
                    kind="incomplete",
                    reason="",
                    masked="",
                    minutes=0.0,
                    frame=_last_step_png(run_dir),
                    record="",
                    started=name,
                    key="incomplete-run",
                    signature=f"incomplete · {CLASSES_BY_KEY['incomplete-run'].signature}",
                )
            )
            continue
        result.records += 1
        if record_name == "result.json":
            result.result_runs += 1
        else:
            result.other_record_dirs += 1
        if str(record.get("status") or "") == "ok":
            result.ok += 1
            result.ok_minutes += float(record.get("minutes") or 0.0)
            continue
        if record_name == "result.json":
            result.result_not_ok += 1
            result.result_failed_minutes += float(record.get("minutes") or 0.0)
        if str(record.get("kind") or "") in NON_FAILURE_KINDS:
            result.step_handback += 1
            continue
        failure = scan_run(run_dir, name)
        if failure is None:
            result.ok += 1
            continue
        result.failures.append(failure)
        result.not_ok += 1
        result.failed_minutes += failure.minutes
    return result


def _since_matches(run_name: str, since: str) -> bool:
    """`--since` takes a date (2026-11-16) or a run dir (a name or a path)."""
    token = since.strip().rstrip("/")
    if "/" in token:
        token = os.path.basename(os.path.abspath(token.rstrip("/")))
    return run_name >= token


# --------------------------------------------------------------------------------------
# The guide (`docs/reference/MADDEN_FAILURES.md`)
# --------------------------------------------------------------------------------------
GUIDE_COLUMNS = ("key", "symptom", "cause", "fix", "evidence", "status")


def parse_guide(path: str = DEFAULT_GUIDE) -> Dict[str, Dict[str, str]]:
    """Read the guide's index table into key -> row. A missing guide is an empty map."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return {}
    rows: Dict[str, Dict[str, str]] = {}
    header: Optional[List[str]] = None
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            header = None if not stripped else header
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if header is None:
            lowered = [c.lower().strip("*` ") for c in cells]
            if (
                any(col.startswith("key") for col in lowered)
                and any(col.startswith("symptom") for col in lowered)
                and any(col.startswith("cause") for col in lowered)
                and any(col.startswith("status") for col in lowered)
            ):
                header = lowered
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = {col: _plain(cell) for col, cell in zip(header, cells)}
        key = row.get("key", "").strip()
        if key and key.lower() != "key":
            rows[key] = row
    return rows


def _plain(cell: str) -> str:
    """The guide's table cells carry markdown; the table prints plain text."""
    return " ".join(cell.replace("**", "").replace("`", "").split())


# --------------------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------------------
@dataclass
class Group:
    key: str
    kind: str
    signature: str
    failures: List[Failure] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.failures)

    @property
    def minutes(self) -> float:
        return sum(f.minutes for f in self.failures)

    @property
    def first(self) -> str:
        return min(f.run_name for f in self.failures)

    @property
    def last(self) -> str:
        return max(f.run_name for f in self.failures)

    @property
    def latest(self) -> Failure:
        return max(self.failures, key=lambda f: f.run_name)

    @property
    def classified(self) -> bool:
        return bool(self.key)

    @property
    def machines(self) -> List[str]:
        """The boxes this signature was seen on, without repeats, in name order."""
        return sorted({f.machine for f in self.failures if f.machine})

    @property
    def machine_column(self) -> str:
        """The table's `machine` cell: the boxes, or `-` when no record names one."""
        return ",".join(self.machines) or "-"


def group(failures: Iterable[Failure]) -> List[Group]:
    """Group failures by (kind, signature), biggest class first."""
    groups: Dict[Tuple[str, str], Group] = {}
    for failure in failures:
        signature = failure.signature
        slot = (failure.kind, signature)
        if slot not in groups:
            groups[slot] = Group(key=failure.key, kind=failure.kind, signature=signature)
        groups[slot].failures.append(failure)
    ordered = sorted(groups.values(), key=lambda g: (-g.count, g.signature))
    return ordered


def rows(groups: Sequence[Group], guide: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    """The machine-readable rows `--json` prints."""
    out: List[Dict[str, Any]] = []
    for grp in groups:
        latest = grp.latest
        curated = guide.get(grp.key, {}) if grp.key else {}
        out.append(
            {
                "key": grp.key or "unclassified",
                "kind": grp.kind,
                "signature": grp.signature,
                "count": grp.count,
                "minutes": round(grp.minutes, 2),
                "first_seen": grp.first,
                "last_seen": grp.last,
                "latest_run": latest.run_name,
                "latest_frame": latest.frame,
                "latest_reason": latest.masked,
                "machine": grp.machine_column,
                "machines": grp.machines,
                "runs": [f.run_name for f in sorted(grp.failures, key=lambda f: f.run_name)],
                # A row is the classification: a key the guide has no row for is still an
                # investigation, and so is a row whose status nobody filled in.
                "classified": grp.classified and bool(curated.get("status")),
                "status": curated.get("status", ""),
                "cause": curated.get("cause", ""),
                "fix": curated.get("fix", ""),
                "evidence": curated.get("evidence", ""),
            }
        )
    return out


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------
def _cell(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    if len(text) > width:
        text = text[: width - 1].rstrip() + "…"
    return text.ljust(width)


def render(scan_result: RunScan, groups: Sequence[Group], guide: Dict[str, Dict[str, str]]) -> str:
    lines: List[str] = []
    lines.append(
        f"pilot runs: {scan_result.scanned} dirs scanned · {scan_result.result_runs} result.json "
        f"({scan_result.ok} ok in {scan_result.ok_minutes:.1f} min, {scan_result.result_not_ok} not-ok "
        f"in {scan_result.result_failed_minutes:.1f} min) · "
        f"{scan_result.other_record_dirs} stop/handback only · "
        f"{scan_result.step_handback} step handback · {scan_result.no_record} with no record"
        + (f" · {scan_result.not_a_run} not a run dir" if scan_result.not_a_run else "")
    )
    lines.append(
        f"failures: {scan_result.not_ok} in {len(groups)} signature(s), {scan_result.failed_minutes:.1f} min"
    )
    lines.append("")
    if not groups:
        lines.append("no failures in range")
        return "\n".join(lines)
    header = (
        _cell("count", 5)
        + "  "
        + _cell("machine", 10)
        + "  "
        + _cell("signature", 62)
        + "  "
        + _cell("first", 24)
        + "  "
        + _cell("last", 24)
        + "  "
        + _cell("min", 6)
        + "  "
        + _cell("latest example", 40)
    )
    lines.append(header)
    lines.append("-" * len(header))
    unclassified = 0
    for grp in groups:
        latest = grp.latest
        curated = guide.get(grp.key, {}) if grp.key else {}
        status = (curated.get("status") or "").strip()
        if not status:
            status = "unclassified — investigate"
            unclassified += 1
        lines.append(
            _cell(str(grp.count), 5)
            + "  "
            + _cell(grp.machine_column, 10)
            + "  "
            + _cell(grp.signature, 62)
            + "  "
            + _cell(grp.first, 24)
            + "  "
            + _cell(grp.last, 24)
            + "  "
            + _cell(f"{grp.minutes:.1f}", 6)
            + "  "
            + _cell(latest.run_name, 40)
        )
        detail = [f"status: {status}"]
        if curated.get("cause"):
            detail.append(f"cause: {curated['cause']}")
        if curated.get("fix"):
            detail.append(f"fix: {curated['fix']}")
        if latest.frame:
            detail.append(f"frame: {latest.frame}")
        for index, part in enumerate(detail):
            prefix = "       └ " if index == 0 else "         "
            lines.append(prefix + part)
    lines.append("")
    if unclassified:
        lines.append(
            f"{unclassified} unclassified signature(s): add a row to {DEFAULT_GUIDE} keyed by the "
            "class, or hand it to the docs builder."
        )
    else:
        lines.append(f"every signature has a row in {DEFAULT_GUIDE}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.madden_failures",
        description="Group the Madden pilot's failed runs by failure signature.",
    )
    parser.add_argument(
        "--root",
        default=DEFAULT_ROOT,
        help=(
            f"run dirs to scan (default {DEFAULT_ROOT}); from a worktree the corpus lives in the main "
            "checkout, so pass --root /home/jrereyi/Project-Mu/data/pilot_runs"
        ),
    )
    parser.add_argument(
        "--guide",
        default=DEFAULT_GUIDE,
        help=f"the curated guide table (default {DEFAULT_GUIDE})",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="only runs at or after this date (YYYY-MM-DD) or run dir (a name or a path)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable rows")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when any signature is unclassified (no row in the guide)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not os.path.isdir(args.root):
        print(f"no run dir at {args.root}", file=sys.stderr)
        return 2
    scan_result = scan(args.root, args.since)
    guide = parse_guide(args.guide)
    groups = group(scan_result.failures)
    table = rows(groups, guide)
    unclassified = [row for row in table if not row["classified"]]

    if args.json:
        payload = {
            "root": args.root,
            "since": args.since,
            "guide": args.guide,
            "runs": {
                "scanned": scan_result.scanned,
                "ok": scan_result.ok,
                "not_ok": scan_result.not_ok,
                "result_json_runs": scan_result.result_runs,
                "result_json_not_ok": scan_result.result_not_ok,
                "ok_minutes": round(scan_result.ok_minutes, 2),
                "failed_minutes": round(scan_result.failed_minutes, 2),
                "result_json_failed_minutes": round(scan_result.result_failed_minutes, 2),
                "stop_or_handback_only": scan_result.other_record_dirs,
                "no_record": scan_result.no_record,
                "not_a_run": scan_result.not_a_run,
                "step_handbacks": scan_result.step_handback,
            },
            "unclassified": len(unclassified),
            "rows": table,
        }
        print(json.dumps(payload, indent=1))
    else:
        print(render(scan_result, groups, guide))

    if args.check and unclassified:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
