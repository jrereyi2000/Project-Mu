"""
pipeline/gpu_queue/process_check.py
Process checking for Madden NFL 27 and GPU resource contention.

Checks if Madden 27 is running via tasklist.exe (WSL2 / Windows) or pgrep (Mac / Linux).
Provides mockable hooks for unit tests and local simulation.

Reference:
- docs/done/PC_MIGRATION_PLAN.md §7.5
- docs/done/PRE_PC_WORK_2.md Item A7
"""
from contextlib import contextmanager
import base64
import os
import re
import shutil
import subprocess
from typing import Callable, Generator, List, Mapping, Optional, Sequence, Union

DEFAULT_MADDEN_PROCESS_NAMES = ["Madden27.exe", "Madden27", "madden27.exe"]

# The three answers a probe can give. `UNKNOWN` is not `NOT_RUNNING`: on the PC the game is a
# Windows process, so a WSL `pgrep` that sees nothing proves nothing, and a tasklist that timed out
# proves nothing either. Callers that act on the answer (closing the game, launching it) must treat
# UNKNOWN as "I do not know" (audit-16 N3, audit-11 M-3).
RUNNING = "running"
NOT_RUNNING = "not_running"
UNKNOWN = "unknown"


class ProcessCheckUnknown(RuntimeError):
    """The probe could not tell whether the process is running (tasklist failed or timed out).

    Raised by `is_madden_running_checked`; the older `is_madden_running` keeps its bool contract and
    reads UNKNOWN as False for callers that only display it.
    """


# Global mock hook for testing
_process_check_mock: Optional[Callable[[], bool]] = None


def set_process_check_mock(mock_fn: Optional[Callable[[], bool]]) -> None:
    """Set or clear a global process checking mock."""
    global _process_check_mock
    _process_check_mock = mock_fn


@contextmanager
def mock_process_running(
    is_running: Union[bool, Callable[[], bool]]
) -> Generator[None, None, None]:
    """Context manager for mocking process detection."""
    global _process_check_mock
    old_mock = _process_check_mock
    try:
        if callable(is_running):
            _process_check_mock = is_running
        else:
            _process_check_mock = lambda: bool(is_running)
        yield
    finally:
        _process_check_mock = old_mock


def _windows_side_unreachable() -> bool:
    """True on WSL when no tasklist.exe could be found: the Linux process table cannot answer for a
    Windows game, so the probe's answer is UNKNOWN (audit-16 N3)."""
    return os.path.isdir("/mnt/c/Windows")


def _find_tasklist_exe() -> Optional[str]:
    """Locate tasklist.exe on Windows or WSL2."""
    which_path = shutil.which("tasklist.exe")
    if which_path:
        return which_path
    wsl_path = "/mnt/c/Windows/System32/tasklist.exe"
    if os.path.exists(wsl_path):
        return wsl_path
    return None


POWERSHELL_WSL_FALLBACK = (
    "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")


def _find_powershell_exe() -> Optional[str]:
    """Locate powershell.exe on Windows or WSL2, the same way `_find_tasklist_exe` does.

    A WSL shell often has no Windows `PATH` entry, so `shutil.which` misses a PowerShell that is
    right there on the mounted system drive; the measured Windows path is the fallback. None means
    this machine cannot answer a process question, which every caller reads as unknown."""
    which_path = shutil.which("powershell.exe")
    if which_path:
        return which_path
    if os.path.exists(POWERSHELL_WSL_FALLBACK):
        return POWERSHELL_WSL_FALLBACK
    return None


def process_running_state(process_names: Union[str, Sequence[str]]) -> str:
    """RUNNING / NOT_RUNNING / UNKNOWN for any of `process_names`.

    The answer is UNKNOWN, never NOT_RUNNING, when it could not be read (audit-16 N3 / audit-11
    M-3): a `tasklist.exe` that is present but fails or times out is not evidence that the game is
    gone, and on WSL a `pgrep` that finds nothing cannot see a Windows process at all. Falling
    back to `False` there made a close skip and a launch proceed on an unknown state.
    """
    global _process_check_mock
    if _process_check_mock is not None:
        return RUNNING if _process_check_mock() else NOT_RUNNING

    if isinstance(process_names, str):
        target_names = [process_names]
    else:
        target_names = list(process_names)

    target_lowers = [name.strip().lower() for name in target_names if name.strip()]
    if not target_lowers:
        return NOT_RUNNING

    tasklist_bin = _find_tasklist_exe()
    if tasklist_bin:
        try:
            # /FO CSV formats output as comma-separated values, /NH omits column headers
            res = subprocess.run(
                [tasklist_bin, "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
        except Exception:
            return UNKNOWN            # a Windows probe that could not run knows nothing
        if getattr(res, "returncode", 1) != 0:
            return UNKNOWN
        output_lower = (res.stdout or "").lower()
        return RUNNING if any(target in output_lower for target in target_lowers) else NOT_RUNNING

    if _windows_side_unreachable():
        # WSL with no reachable tasklist.exe: a Linux process table cannot answer for the game.
        return UNKNOWN

    # Linux / macOS pgrep check
    pgrep_bin = shutil.which("pgrep")
    if pgrep_bin:
        for target in target_lowers:
            try:
                # -x matches the exact process name (not the full command line,
                # which would also match any shell whose arguments mention Madden);
                # -i is case insensitive
                res = subprocess.run(
                    [pgrep_bin, "-i", "-x", target],
                    capture_output=True,
                    timeout=5.0,
                    check=False,
                )
            except Exception:
                return UNKNOWN
            code = getattr(res, "returncode", None)
            if code == 0:
                return RUNNING
            if code != 1:             # pgrep: 2/3 are errors, not "no match"
                return UNKNOWN
        return NOT_RUNNING

    # Generic ps fallback
    ps_bin = shutil.which("ps")
    if ps_bin:
        try:
            res = subprocess.run(
                [ps_bin, "-eo", "comm="],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
        except Exception:
            return UNKNOWN
        if getattr(res, "returncode", 1) != 0:
            return UNKNOWN
        # Compare process names exactly, not full command lines
        running_names = {line.strip().lower() for line in (res.stdout or "").splitlines()}
        return RUNNING if any(target in running_names for target in target_lowers) else NOT_RUNNING

    return UNKNOWN


def is_process_running(process_names: Union[str, Sequence[str]]) -> bool:
    """
    Check if any process matching the given names is running on the host system.
    Returns True if any match is found, False otherwise (UNKNOWN reads as False here; use
    `process_running_state` or `is_madden_running_checked` when the answer decides an action).
    """
    return process_running_state(process_names) == RUNNING


def _madden_names(process_names: Optional[Sequence[str]] = None) -> List[str]:
    if process_names is not None:
        return list(process_names)
    env_names = os.environ.get("MADDEN_PROCESS_NAME")
    if env_names:
        return [n.strip() for n in env_names.split(",") if n.strip()]
    return list(DEFAULT_MADDEN_PROCESS_NAMES)


def madden_running_state(process_names: Optional[Sequence[str]] = None) -> str:
    """RUNNING / NOT_RUNNING / UNKNOWN for Madden NFL 27 (see `process_running_state`)."""
    return process_running_state(_madden_names(process_names))


def is_madden_running(process_names: Optional[Sequence[str]] = None) -> bool:
    """
    Check whether Madden NFL 27 is currently active on the system. UNKNOWN reads as False; use
    `is_madden_running_checked` where the answer decides whether to close or launch the game.
    """
    return madden_running_state(process_names) == RUNNING


def is_madden_running_checked(process_names: Optional[Sequence[str]] = None) -> bool:
    """`is_madden_running`, but UNKNOWN raises `ProcessCheckUnknown` instead of reading False."""
    state = madden_running_state(process_names)
    if state == UNKNOWN:
        raise ProcessCheckUnknown(
            "cannot tell whether Madden27.exe is running: the tasklist probe failed or timed out, "
            "and a WSL process table cannot see the Windows game")
    return state == RUNNING


# A process's start time is what makes its PID an *identity*: Windows reuses PIDs, so a saved
# PID alone cannot prove the same game instance is still the one a launch verified (F6).
#
# The same read carries the launch's provenance: `Win32_Process.CommandLine` holds the arguments
# MMC (or EA Desktop, or a person) started the game with — above all `-dataPath "ModData\<pack>"`,
# which is the pack the game reads. A vanilla `Madden27.exe` has no such argument, so a launch
# receipt can tell a pack launch from a vanilla one; that is what `jobs.launch`'s
# `data_path_verified` records. `Get-CimInstance` is the only route to a command line (Get-Process
# cannot read one), so CIM is tried first and `Get-Process` is the fallback for a machine where the
# WMI service refuses — that fallback still gives the pid/start identity, just not the arguments.
# `CreationDate` is converted to UTC epoch seconds exactly as `StartTime` is, so the identity a
# receipt saved before this probe existed still compares with `same_process_identity`.
_IDENTITY_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "$wanted = @(__NAMES__); "
    "$row = $null; "
    "try { "
    "$row = Get-CimInstance Win32_Process -Filter (__FILTER__) -ErrorAction Stop | "
    "Where-Object { $wanted -contains (($_.Name -replace '(?i)\\.exe$', '').ToLower()) } | "
    "Sort-Object CreationDate | Select-Object -First 1 "
    "} catch { $row = $null }; "
    "if ($row) { "
    "$u = $row.CreationDate.ToUniversalTime(); "
    "$e = [int64]($u.Subtract([datetime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc)).TotalSeconds); "
    "$c = $row.CommandLine; if ($null -eq $c) { $c = '' }; "
    "Write-Output ('{0}|{1}|{2}|{3}' -f $row.ProcessId, $e, $row.Name, $c) "
    "} else { "
    "$p = Get-Process -Name $wanted -ErrorAction SilentlyContinue | "
    "Sort-Object StartTime | Select-Object -First 1; "
    "if ($p) { "
    "$u = $p.StartTime.ToUniversalTime(); "
    "$e = [int64]($u.Subtract([datetime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc)).TotalSeconds); "
    "Write-Output ('{0}|{1}|{2}|' -f $p.Id, $e, $p.ProcessName) } }"
)

# `-dataPath` is case-insensitive and may be quoted or bare (`-dataPath "ModData\Mu Tune"`,
# `-DATAPATH=ModData\MuTune`). Three rules, all measured on the command line MMC writes:
#
#  * **a separator must follow the flag** (whitespace, `=` or `:`, or the end of the line), so a
#    different switch whose name starts the same way — `-dataPathOverride x` — never matches;
#  * a **quoted** value is taken whole, which is how a pack name with a space arrives;
#  * a **bare** value runs to the end of the line or to the next ` -flag` token, not to the first
#    space (audit-cp M-2986 L1): MMC's own `-dataPath ModData\Mu Tune -other 1` is one path,
#    `ModData\Mu Tune`, and the old `\S+` cut it to `ModData\Mu` and read False for a correct pack.
_DATAPATH_FLAG = re.compile(
    r"(?<![\w-])-dataPath(?=$|[\s:=])\s*(?:[:=]\s*)?"
    r"(?:\"([^\"]*)\"|'([^']*)'|(.*?)(?=\s+-{1,2}[A-Za-z]|\s*$))",
    re.IGNORECASE)


def data_path_from_command_line(command_line: Optional[str]) -> Optional[str]:
    """The `-dataPath` argument of a command line, as the launcher wrote it, or None.

    None means the argument is absent or the command line is unreadable — the two cases a launch
    receipt must tell apart, which is why `madden_process_identity` also returns the raw line."""
    if not command_line:
        return None
    match = _DATAPATH_FLAG.search(str(command_line))
    if not match:
        return None
    value = next((group for group in match.groups() if group is not None), "")
    return value.strip() or None


def _parse_identity_line(line: str) -> Optional[dict]:
    """One `pid|started|name|command line` row from `_IDENTITY_SCRIPT`, or None.

    Three fields (a saved `Get-Process`-only answer, or an older receipt's probe) still parse:
    an unreadable command line is None, never an empty string."""
    parts = [part.strip() for part in line.strip().split("|", 3)]
    if len(parts) < 3:
        return None
    try:
        pid, started = int(parts[0]), float(parts[1])
    except ValueError:
        return None
    if pid <= 0:
        return None
    command_line = parts[3].strip() if len(parts) > 3 and parts[3].strip() else None
    return {"pid": pid, "started": started, "name": parts[2],
            "command_line": command_line,
            "data_path": data_path_from_command_line(command_line)}


def madden_process_identity(process_names: Optional[Sequence[str]] = None,
                            run: Optional[Callable] = None) -> Optional[dict]:
    """The running Madden's identity and launch provenance, or None when unknown.

    Returns `{pid, started (UTC epoch seconds), name, command_line, data_path}`:

    * `pid`/`started`/`name` are the identity the mod check's trusted attach (F6) binds a launch
      receipt to — a PID alone is reused by Windows, so the start time travels with it;
    * `command_line` is `Madden27.exe`'s own command line from `Win32_Process`, or None when the
      machine could not give it (the `Get-Process` fallback, a protected process, a blank value);
    * `data_path` is the `-dataPath` argument of that line (`ModData\\<pack>` when MMC launched the
      pack), or None. `jobs.launch` compares it with the pack it asked for.

    Uses PowerShell — `Get-CimInstance Win32_Process` first, `Get-Process` as the fallback — and the
    `powershell.exe` located by `_find_powershell_exe`, so WSL finds the Windows one without a
    `PATH` entry. The script travels as `-EncodedCommand` (UTF-16LE base64), so its nested CIM
    filter quotes are one opaque argument and cannot be stripped by WSL interop (M-2986 L5). Any
    failure — no PowerShell, no process, an unreadable start time — returns None, which callers
    must treat as "provenance unknown" and refuse to attach. `run` is injectable for tests and
    never touches Windows there."""
    if process_names is None:
        env_names = os.environ.get("MADDEN_PROCESS_NAME")
        names = ([n.strip() for n in env_names.split(",") if n.strip()] if env_names
                 else list(DEFAULT_MADDEN_PROCESS_NAMES))
    elif isinstance(process_names, str):
        names = [process_names]
    else:
        names = list(process_names)
    stems = []
    for name in names:
        stem = name.strip()
        if stem.lower().endswith(".exe"):
            stem = stem[:-4]
        if stem:
            stems.append(stem)
    if not stems:
        return None
    # The bare name is the last resort, as it was before the WSL fallback existed: a machine with
    # no reachable PowerShell raises inside the runner and reads as unknown, never as "not running".
    powershell = _find_powershell_exe() or "powershell.exe"
    wanted = ",".join(
        "'" + stem.lower().replace("'", "''") + "'" for stem in dict.fromkeys(stems))
    filters = " OR ".join("Name='" + stem.replace("'", "''") + ".exe'"
                          for stem in dict.fromkeys(stems))
    script = (_IDENTITY_SCRIPT.replace("__NAMES__", wanted)
              .replace("__FILTER__", '"' + filters.replace('"', '""') + '"'))
    # `-EncodedCommand` takes a base64 UTF-16LE script, so the CIM filter's own double quotes
    # (`-Filter ("Name='Madden27.exe'")`) never cross WSL interop as command-line quoting: the
    # interop layer parses argv for a `-Command` string and can strip or re-split nested quotes,
    # which made CIM fail silently, fall back to `Get-Process` and report `None` every time
    # (audit-cp M-2986 L5). One opaque argument cannot be re-quoted, whichever layer launches it.
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    runner = run or subprocess.run
    try:
        result = runner([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                        capture_output=True, text=True, timeout=15.0, check=False)
    except Exception:                     # no PowerShell, timeout, anything: unknown
        return None
    if getattr(result, "returncode", 1) != 0:
        return None
    for line in (getattr(result, "stdout", "") or "").splitlines():
        identity = _parse_identity_line(line)
        if identity:
            return identity
    return None


def same_process_identity(saved: Optional[Mapping], current: Optional[Mapping],
                          tolerance: float = 2.0) -> bool:
    """True when two identities name the same process instance (PID and start time agree)."""
    if not saved or not current:
        return False
    try:
        same_pid = int(saved["pid"]) == int(current["pid"])
        drift = abs(float(saved["started"]) - float(current["started"]))
    except (KeyError, TypeError, ValueError):
        return False
    return same_pid and drift <= float(tolerance)
