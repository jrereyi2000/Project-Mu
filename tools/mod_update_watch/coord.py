"""Coordination-plane lease/PC-busy check (read-only) and defer logic.

The watcher never overlaps a PC session: while an active lease holds ``Madden PC`` / ``pc:pc1``
or a ``madden_launch`` / ``harness`` lease, or a Madden/MMC/pilot/save-watcher process is
running, a refresh or recovery tick is deferred with the reasons recorded. Reads the SQLite
coordination store in read-only URI mode; never claims, renews or writes anything here.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import sqlite3
import subprocess
from pathlib import Path

from pipeline.gpu_queue import process_check
from tools.mmc_harness import win_hidden
from tools.mod_update_watch import utc_now

BUSY_PROCESS_PATTERNS = (
    ("madden27.exe", "Madden27.exe is running"),
    ("mmcmodmanager.exe", "MMCModManager.exe is running"),
    ("mmcharness.exe", "MmcHarness.exe is running"),
    ("pipeline.watch_save", "pipeline.watch_save is running"),
    ("madden_pilot", "a madden_pilot job is running"),
    ("tools/madden_pilot", "a madden_pilot job is running"),
)
BUSY_JOB_MODULES = (
    ("pipeline.watch_save", "pipeline/watch_save", "pipeline.watch_save is running"),
    ("tools.madden_pilot", "tools/madden_pilot", "a madden_pilot job is running"),
)
BUSY_LEASE_KINDS = {"madden_launch", "harness"}


def _parse_iso(value):
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def read_coord_leases(db_path=None, *, now=None):
    """Read unexpired leases from the coordination SQLite store (read-only). Never creates a DB."""
    out = {"available": False, "source": str(db_path) if db_path else None, "leases": [],
           "error": None, "read_at": now or utc_now()}
    if not db_path:
        out["error"] = "no coord db configured"
        return out
    p = Path(db_path)
    if not p.is_file():
        out["error"] = f"coord db not found: {db_path}"
        return out
    now_dt = _parse_iso(now or utc_now()) or dt.datetime.now(dt.timezone.utc)
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT resource_key, holder_label, lease_kind, purpose, expires_at "
                "FROM leases ORDER BY resource_key"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        out["error"] = f"cannot read leases: {exc}"
        return out
    leases = []
    for row in rows:
        exp = _parse_iso(row["expires_at"])
        if exp is not None and exp <= now_dt:
            continue
        leases.append({
            "resource_key": row["resource_key"],
            "holder_label": row["holder_label"],
            "lease_kind": row["lease_kind"],
            "purpose": row["purpose"],
            "expires_at": row["expires_at"],
        })
    out["available"] = True
    out["leases"] = leases
    return out


def _is_pc_resource(key):
    k = str(key or "").strip().lower()
    if not k:
        return False
    if k in ("madden pc", "madden_pc", "pc:pc1", "pc1", "pc:pc1:game", "game:madden27"):
        return True
    if k.startswith("pc:"):
        return True
    if "madden pc" in k or "madden_pc" in k:
        return True
    return False


def lease_busy_reasons(coord_snapshot, *, self_label="mod-update-watcher", now=None):
    reasons = []
    if not coord_snapshot:
        return reasons
    now_dt = _parse_iso(now or utc_now()) or dt.datetime.now(dt.timezone.utc)
    for lease in coord_snapshot.get("leases") or []:
        holder = lease.get("holder_label")
        if holder and holder == self_label:
            continue
        exp = _parse_iso(lease.get("expires_at"))
        if exp is not None and exp <= now_dt:
            continue
        key = lease.get("resource_key")
        kind = str(lease.get("lease_kind") or "").lower()
        if _is_pc_resource(key) or kind in BUSY_LEASE_KINDS:
            reasons.append(f"lease {key} ({kind or 'general'}) held by {holder or 'unknown'}")
    return reasons


def _exe_name_hit(low, exe):
    """Match an executable name on a token boundary (CSV, path+args, quoted ps args).

    Rejects embedded or suffixed names such as ``NotMadden27.exe`` and ``Madden27.exe.txt``.
    """
    pattern = r"""(?:^|[/"\s'])%s(?=$|["\s,'])""" % re.escape(exe)
    return re.search(pattern, low) is not None


def _command_targets_job(text, module, script_marker):
    """Whether a command line actually runs ``module`` (or its script path), not merely mentions it.

    Matches ``python -m <module>`` or an interpreter/direct invocation whose script path is the
    command's own argument, so an agent prompt quoting ``tools/madden_pilot`` is not a running job.
    """
    tokens = text.lower().replace("\\", "/").split()
    if not tokens:
        return False
    first = tokens[0].strip("'\"")
    if script_marker in first:
        return True
    base = first.rsplit("/", 1)[-1]
    if not (base == "py" or base.startswith("python") or base.startswith("pypy")):
        return False
    index = 1
    while index < len(tokens):
        token = tokens[index].strip("'\"")
        if token == "-m":
            if index + 1 < len(tokens) and tokens[index + 1].strip("'\"") == module:
                return True
            index += 2
            continue
        if token.startswith("-m") and len(token) > 2:
            if token[2:].strip("'\"") == module:
                return True
            index += 1
            continue
        if token in ("-c", "-"):
            return False
        if token.startswith("-"):
            index += 1
            continue
        return script_marker in token
    return False


def process_busy_reasons(processes):
    reasons = []
    for proc in processes or []:
        if isinstance(proc, dict):
            text = " ".join(str(proc.get(k) or "") for k in ("args", "cmdline", "command", "name"))
        else:
            text = str(proc)
        low = text.lower().replace("\\", "/")
        for pattern, reason in BUSY_PROCESS_PATTERNS:
            if pattern.endswith(".exe"):
                hit = _exe_name_hit(low, pattern)
            else:
                continue
            if hit and reason not in reasons:
                reasons.append(reason)
        for module, script_marker, reason in BUSY_JOB_MODULES:
            if _command_targets_job(text, module, script_marker) and reason not in reasons:
                reasons.append(reason)
    return reasons


def _find_tasklist_exe():
    """Locate tasklist.exe on Windows or WSL2 (shared with pipeline.gpu_queue.process_check)."""
    return process_check._find_tasklist_exe()


def _looks_like_error_text(text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return False
    first = lines[0].lower()
    return first.startswith(("error:", "error ", "ps:", "tasklist:", "usage:"))


def _parse_tasklist_csv(output):
    """Parse tasklist ``/FO CSV /NH`` output into image names; None if it is not a real list."""
    if not isinstance(output, str) or not output.strip() or _looks_like_error_text(output):
        return None
    try:
        rows = list(csv.reader(io.StringIO(output)))
    except csv.Error:
        return None
    names = []
    for row in rows:
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(row) < 2:
            return None
        name = row[0].strip()
        if not name or name.lower().startswith(("error:", "error ")):
            return None
        names.append(name)
    return names or None


def _collect_windows_processes():
    """Read the Windows process list via tasklist.exe, launched hidden (no console focus steal)."""
    exe = _find_tasklist_exe()
    if not exe:
        return None
    try:
        proc = win_hidden.hidden_run([exe, "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                      timeout=10)
    except Exception:  # noqa: BLE001 - an unreadable process list means unavailable
        return None
    if proc is None or getattr(proc, "returncode", 1) != 0:
        return None
    stdout = getattr(proc, "stdout", None)
    if not isinstance(stdout, str):
        return None
    return _parse_tasklist_csv(stdout)


def _collect_posix_processes():
    """Read Linux-side command lines (watch_save / madden_pilot), which tasklist cannot show."""
    try:
        proc = subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True, timeout=10,
                              check=False)
    except Exception:  # noqa: BLE001 - an unreadable process list means unavailable
        return None
    if proc is None or getattr(proc, "returncode", 1) != 0:
        return None
    stdout = getattr(proc, "stdout", None)
    if not isinstance(stdout, str) or _looks_like_error_text(stdout):
        return None
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    return lines or None


def collect_processes():
    """Collect Windows (tasklist.exe CSV) and Linux (ps) process lists for the PC-busy check.

    Returns a combined list of process names/command lines, or ``None`` when either source is
    missing, empty, unreadable or failed (the caller must treat ``None`` as unavailable, never as
    "nothing is running"). On WSL a Linux-only ps cannot see a game JR opened by hand, so the
    Windows list is required on every platform.
    """
    windows = _collect_windows_processes()
    if windows is None:
        return None
    posix = _collect_posix_processes()
    if posix is None:
        return None
    return windows + posix


def check_pc_busy(
    *,
    coord_snapshot=None,
    coord_db=None,
    processes=None,
    self_label="mod-update-watcher",
    now=None,
    extra_reasons=None,
    require_processes=False,
):
    """Return ``{busy, reasons, leases_checked, processes_available, ...}``.

    Any busy reason defers PC work. ``processes=None`` means the process list was never
    collected (``processes_available: false``); when ``require_processes`` is true it is
    fail-closed busy, otherwise only the probe/check-pc callers demand it.
    """
    snap = coord_snapshot
    if snap is None and coord_db is not None:
        snap = read_coord_leases(coord_db, now=now)
    if snap is None:
        snap = {"available": False, "leases": [], "error": "no coord source supplied"}
    if not isinstance(snap, dict):
        snap = {"available": False, "leases": [],
                "error": f"invalid coordination snapshot: {type(snap).__name__}"}
    reasons = list(extra_reasons or [])
    # An unavailable snapshot (missing source, unreadable DB, or an explicitly unavailable
    # snapshot) is never free clearance: fail closed for every PC-touching path.
    if not snap.get("available"):
        reasons.append(f"coordination leases unavailable (fail closed): {snap.get('error')}")
    leases_raw = snap.get("leases")
    try:
        lease_reasons = lease_busy_reasons(snap, self_label=self_label, now=now)
        leases = list(leases_raw or [])
    except Exception as exc:  # noqa: BLE001 - a reader/iterator that raises is fail-closed
        lease_reasons = [f"coordination leases unreadable (fail closed): {exc}"]
        leases = []
        if not any("fail closed" in r for r in reasons):
            reasons.append(f"coordination leases unavailable (fail closed): {exc}")
    reasons += lease_reasons
    processes_available = False
    process_error = None
    proc_list = []
    if processes is None:
        if require_processes:
            process_error = "process list unavailable (fail closed)"
    else:
        try:
            proc_list = list(processes)
            processes_available = True
        except Exception as exc:  # noqa: BLE001 - an iterable that raises means unavailable
            process_error = f"process list unavailable (fail closed): {exc}"
    if process_error:
        reasons.append(process_error)
    if processes_available:
        reasons += process_busy_reasons(proc_list)
    # de-duplicate
    seen, ordered = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            ordered.append(r)
    return {
        "busy": bool(ordered),
        "reasons": ordered,
        "leases_checked": len(leases),
        "coord_available": bool(snap.get("available")),
        "coord_error": snap.get("error"),
        "processes_available": processes_available,
        "process_error": process_error,
        "processes_checked": len(proc_list),
        "leases": leases,
    }
