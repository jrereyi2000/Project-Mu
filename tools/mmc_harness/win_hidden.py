"""Run Windows console-subsystem executables from WSL without a visible console window.

WSL interop starts a Windows console-subsystem program (``csc.exe``, ``tasklist.exe``,
``cmd.exe``, ``powershell.exe``) in a new conhost/Windows Terminal console. The window appears
and can take foreground focus away from whatever is on the desktop — when ``mmc_harness`` runs
several commands in a row that is one focus-stealing window per command.

This module runs such a command through Windows' own GUI-subsystem ``wscript.exe`` instead:
a tiny temporary VBScript calls ``WScript.Shell.Run(command, 0, True)``, which starts the
console host hidden (window style 0) and waits for the real exit code. A temporary batch file
redirects stdout and stderr to temp files, which are replayed to the caller, so the
``subprocess.run(capture_output=True, text=True)`` contract — stdout text, stderr text and
return code — is unchanged. The temporary files live in a Windows-local folder
(``C:\\Users\\Public`` by default; override with ``MU_WIN_TEMP`` or ``MU_WIN_HIDDEN_TEMP``,
which must name a Windows-local folder such as ``C:\\MuTemp`` or ``/mnt/c/MuTemp``) and are
deleted immediately. Arguments containing cmd.exe metacharacters or non-ASCII text are refused
rather than passed through the batch file.

MmcHarness.exe itself is not run through this helper: ``tools/mmc_harness/build.sh`` compiles it
with ``/target:winexe`` (Windows GUI subsystem), so WSL starts it with no console at all and the
Python wrapper keeps running it directly with redirected pipes. This helper covers the other
Windows console tools on the harness path (the compiler during ``build.sh``, and process-list
checks such as ``tasklist.exe``).

CLI (used by ``build.sh``)::

    python3 tools/mmc_harness/win_hidden.py [--cwd PATH] -- EXE [ARG ...]

prints the command's stdout and stderr unchanged and exits with its return code.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterable, Sequence

WSCRIPT_FALLBACK = "/mnt/c/Windows/System32/wscript.exe"
WIN_PUBLIC_TEMP = "/mnt/c/Users/Public"
WIN_WINDOWS_TEMP = "/mnt/c/Windows/Temp"
CREATE_NO_WINDOW = 0x08000000
_STALE_TEMP_SECONDS = 3600
_CMD_UNSAFE_CHARS = frozenset('%&|<>^"')

# A GUI-subsystem script host: no console is created for wscript.exe itself. Run(..., 0, True)
# asks Windows to create the hidden console host for the command and waits for its exit code.
_VBS = (
    'Option Explicit\r\n'
    'On Error Resume Next\r\n'
    'Dim sh, rc\r\n'
    'Set sh = CreateObject("WScript.Shell")\r\n'
    'rc = sh.Run("""" & WScript.Arguments(0) & """", 0, True)\r\n'
    'If Err.Number <> 0 Then WScript.Quit 1\r\n'
    'WScript.Quit rc\r\n'
)


def _looks_windows(path: str) -> bool:
    return len(path) >= 2 and (path[1] == ":" or path.startswith("\\\\"))


def _to_windows_path(path: str | os.PathLike) -> str:
    s = os.fspath(path)
    if _looks_windows(s):
        return s
    wslpath = shutil.which("wslpath")
    if wslpath:
        proc = subprocess.run([wslpath, "-w", s], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    return s


def _wscript() -> str | None:
    for candidate in (os.environ.get("MU_WSCRIPT"), WSCRIPT_FALLBACK):
        if candidate and Path(candidate).is_file():
            return candidate
    return shutil.which("wscript.exe")


def _resolve_temp_override() -> Path | None:
    """The MU_WIN_TEMP/MU_WIN_HIDDEN_TEMP folder as a WSL path, or None when unset.

    Windows form (``C:\\...``) is converted with ``wslpath -u``; a WSL-native path (for example
    ``/tmp``) maps to ``\\\\wsl.localhost\\...`` and is refused because wscript.exe cannot run a
    script there. An override that is set but missing/unusable raises instead of being ignored.
    """
    env = os.environ.get("MU_WIN_TEMP") or os.environ.get("MU_WIN_HIDDEN_TEMP")
    if not env:
        return None
    if _looks_windows(env):
        wslpath = shutil.which("wslpath")
        if not wslpath:
            raise RuntimeError(f"MU_WIN_TEMP {env!r} is a Windows path but wslpath is unavailable")
        proc = subprocess.run([wslpath, "-u", env], capture_output=True, text=True)
        resolved = proc.stdout.strip()
        if proc.returncode != 0 or not resolved:
            raise RuntimeError(f"MU_WIN_TEMP {env!r} could not be converted with wslpath -u")
        path = Path(resolved)
    else:
        path = Path(env)
    if not path.is_dir():
        raise RuntimeError(f"MU_WIN_TEMP/MU_WIN_HIDDEN_TEMP {str(path)!r} is not a directory")
    win = _to_windows_path(path)
    if not _looks_windows(win) or win.startswith("\\\\wsl") or win.startswith("//wsl"):
        raise RuntimeError(
            f"MU_WIN_TEMP/MU_WIN_HIDDEN_TEMP {str(path)!r} is not a Windows-local folder "
            f"(maps to {win!r}); use a C:/D: folder"
        )
    return path


def _temp_candidates() -> list[Path]:
    override = _resolve_temp_override()
    if override is not None:
        return [override]
    return [Path(WIN_PUBLIC_TEMP), Path(WIN_WINDOWS_TEMP)]


def windows_temp_base() -> Path:
    """The Windows-local folder the hidden launcher and real-build tests can put temp files in.

    A WSL filesystem path (``\\\\wsl.localhost\\...``) is not usable as a script location for
    ``wscript.exe``; a folder on C: is. ``MU_WIN_TEMP`` / ``MU_WIN_HIDDEN_TEMP`` override the
    default as a Windows-local path (Windows or /mnt/c form). Raises ``RuntimeError`` when no
    such folder is available (not a WSL machine) or an override is unusable."""
    candidates = _temp_candidates()
    for candidate in candidates:
        try:
            if candidate.is_dir() and os.access(candidate, os.W_OK):
                return candidate
        except OSError:
            pass
    raise RuntimeError(
        "no writable Windows-local temp folder for the hidden launcher (set MU_WIN_TEMP)"
    )


def _sweep_stale_temp_dirs(candidates: Iterable[Path], max_age: float = _STALE_TEMP_SECONDS) -> None:
    """Remove leftover mu-win-hidden-* folders older than an hour (a timed-out child can hold one)."""
    now = time.time()
    for base in candidates:
        try:
            if not base.is_dir():
                continue
            for child in base.glob("mu-win-hidden-*"):
                try:
                    if child.is_dir() and now - child.stat().st_mtime > max_age:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    pass
        except OSError:
            pass


def _make_temp_dir(prefix: str = "mu-win-hidden-") -> Path:
    candidates = _temp_candidates()
    _sweep_stale_temp_dirs(candidates)
    errors = []
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return Path(tempfile.mkdtemp(prefix=prefix, dir=str(candidate)))
        except OSError as exc:
            errors.append(f"{candidate}: {exc}")
    raise RuntimeError(
        "no writable Windows-local temp folder for the hidden launcher "
        f"(set MU_WIN_TEMP): {', '.join(errors) or 'none exist'}"
    )


def _refuse_cmd_unsafe(value: str, what: str) -> str:
    """Refuse a value cmd.exe would expand/split when written verbatim into the batch file."""
    if not value:
        raise ValueError(f"hidden_run needs a non-empty {what}")
    bad = sorted({ch for ch in value if ch in _CMD_UNSAFE_CHARS or ord(ch) < 32 or ord(ch) > 126})
    if bad:
        shown = ", ".join(repr(ch) for ch in bad)
        raise ValueError(
            f"hidden_run refuses cmd-unsafe or non-ASCII characters in {what}: {value!r} ({shown})"
        )
    return value


def _direct_run(argv: Sequence[str], *, cwd=None, timeout=None, capture_output=True, text=True,
                creationflags: int = 0) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(argv),
        cwd=cwd,
        timeout=timeout,
        capture_output=capture_output,
        text=text,
        creationflags=creationflags,
    )


def hidden_run(
    argv: Sequence[str],
    *,
    cwd: str | os.PathLike | None = None,
    timeout: float | None = None,
    capture_output: bool = True,
    text: bool = True,
) -> subprocess.CompletedProcess:
    """Run a Windows console-subsystem command without a visible console window.

    Drop-in for ``subprocess.run(argv, capture_output=True, text=True, timeout=...)`` on WSL:
    returns a ``CompletedProcess`` with decoded stdout/stderr (text=True) or bytes (text=False)
    and the command's own return code. On native Windows it runs with ``CREATE_NO_WINDOW``.
    Where WSL interop is unavailable (a plain Linux host) it falls back to a direct
    ``subprocess.run`` so callers keep their ordinary ``OSError`` behaviour. Raises
    ``subprocess.TimeoutExpired`` on timeout, like ``subprocess.run``.
    """
    args = [str(a) for a in argv]
    if not args:
        raise ValueError("hidden_run needs a command")
    cwd_path = os.fspath(cwd) if cwd is not None else None

    if os.name == "nt":
        return _direct_run(args, cwd=cwd_path, timeout=timeout, capture_output=capture_output,
                           text=text, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW))

    wscript = _wscript()
    if not wscript:
        return _direct_run(args, cwd=cwd_path, timeout=timeout, capture_output=capture_output, text=text)

    exe = args[0]
    if exe.startswith("/"):
        exe = _to_windows_path(exe)
    _refuse_cmd_unsafe(exe, "command path")
    for index, arg in enumerate(args[1:], 1):
        _refuse_cmd_unsafe(arg, f"argument {index}")
    command = subprocess.list2cmdline([exe, *args[1:]])

    tmp = _make_temp_dir()
    try:
        tmp_win = _to_windows_path(tmp)
        _refuse_cmd_unsafe(tmp_win.rstrip("\\"), "temp folder path")
        vbs_wsl = tmp / "run_hidden.vbs"
        cmd_wsl = tmp / "run_hidden.cmd"
        out_wsl = tmp / "stdout.txt"
        err_wsl = tmp / "stderr.txt"
        tmp_win = tmp_win.rstrip("\\")
        vbs_win = tmp_win + "\\run_hidden.vbs"
        cmd_win = tmp_win + "\\run_hidden.cmd"
        out_win = tmp_win + "\\stdout.txt"
        err_win = tmp_win + "\\stderr.txt"

        vbs_wsl.write_text(_VBS, encoding="ascii", newline="")
        cwd_win = _to_windows_path(cwd_path) if cwd_path else None
        if cwd_win:
            _refuse_cmd_unsafe(cwd_win, "working directory")
        lines = ["@echo off"]
        if cwd_win:
            lines.append(f'pushd "{cwd_win}" >nul 2>&1')
        lines.append(f'{command} > "{out_win}" 2> "{err_win}"')
        lines.append('set "mu_rc=%ERRORLEVEL%"')
        if cwd_win:
            lines.append('popd >nul 2>&1')
        lines.append("exit /b %mu_rc%")
        cmd_wsl.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")

        proc = subprocess.run(
            [wscript, "//B", "//Nologo", vbs_win, cmd_win],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        raw_out = out_wsl.read_bytes() if out_wsl.exists() else b""
        raw_err = err_wsl.read_bytes() if err_wsl.exists() else b""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if tmp.exists():
            print(f"win_hidden: could not remove temp folder {tmp}", file=sys.stderr)

    if text:
        enc = "utf-8"
        # match subprocess.run(text=True) universal newlines: CRLF from cmd/tasklist -> LF
        stdout = raw_out.decode(enc, errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        stderr = raw_err.decode(enc, errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    else:
        stdout, stderr = raw_out, raw_err
    return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def _main(argv: Sequence[str]) -> int:
    args = list(argv)
    cwd = None
    if args[:1] == ["--cwd"]:
        if len(args) < 2:
            sys.stderr.write("win_hidden.py: --cwd needs a path\n")
            return 2
        cwd = args[1]
        args = args[2:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        sys.stderr.write("usage: win_hidden.py [--cwd PATH] -- EXE [ARG ...]\n")
        return 2
    try:
        proc = hidden_run(args, cwd=cwd, text=True)
    except subprocess.TimeoutExpired:
        sys.stderr.write("win_hidden.py: command timed out\n")
        return 124
    except (OSError, RuntimeError, ValueError) as exc:
        sys.stderr.write(f"win_hidden.py: {exc}\n")
        return 1
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    sys.stdout.flush()
    sys.stderr.flush()
    return proc.returncode if proc.returncode >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
