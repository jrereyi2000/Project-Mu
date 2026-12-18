"""Coordination-plane lease/PC-busy check (read-only) and defer logic.

The watcher never overlaps a PC session: while an active lease holds ``Madden PC`` / ``pc:pc1``
or a ``madden_launch`` / ``harness`` lease, or a Madden/MMC/pilot/save-watcher process is
running, a refresh or recovery tick is deferred with the reasons recorded. Reads the SQLite
coordination store in read-only URI mode; never claims, renews or writes anything here.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import subprocess
from pathlib import Path

from tools.mod_update_watch import utc_now

BUSY_PROCESS_PATTERNS = (
    ("madden27.exe", "Madden27.exe is running"),
    ("mmcmodmanager.exe", "MMCModManager.exe is running"),
    ("mmcharness.exe", "MmcHarness.exe is running"),
    ("pipeline.watch_save", "pipeline.watch_save is running"),
    ("madden_pilot", "a madden_pilot job is running"),
    ("tools/madden_pilot", "a madden_pilot job is running"),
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


def process_busy_reasons(processes):
    reasons = []
    for proc in processes or []:
        if isinstance(proc, dict):
            text = " ".join(str(proc.get(k) or "") for k in ("args", "cmdline", "command", "name"))
        else:
            text = str(proc)
        low = text.lower().replace("\\", "/")
        base = low.rsplit("/", 1)[-1]
        for pattern, reason in BUSY_PROCESS_PATTERNS:
            if pattern in ("madden27.exe", "mmcmodmanager.exe", "mmcharness.exe"):
                hit = base == pattern or low.endswith("/" + pattern) or pattern in low.split()
            else:
                hit = pattern in low
            if hit and reason not in reasons:
                reasons.append(reason)
    return reasons


def collect_processes():
    """Best-effort local process command lines for the PC-busy check.

    Returns a list of process strings, or ``None`` when the list could not be collected
    (the caller must treat ``None`` as unavailable, never as "nothing is running").
    """
    try:
        cmd = (["tasklist", "/FO", "CSV", "/NH"] if os.name == "nt"
               else ["ps", "-eo", "args="])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    except Exception:  # noqa: BLE001 - an unreadable process list means unavailable
        return None
    if proc.returncode != 0:
        return None
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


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
