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
(``C:\\Users\\Public`` by default; override with ``MU_WIN_TEMP`` or ``MU_WIN_HIDDEN_TEMP``) and
are deleted immediately.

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
from pathlib import Path
from typing import Iterable, Sequence

WSCRIPT_FALLBACK = "/mnt/c/Windows/System32/wscript.exe"
WIN_PUBLIC_TEMP = "/mnt/c/Users/Public"
WIN_WINDOWS_TEMP = "/mnt/c/Windows/Temp"
CREATE_NO_WINDOW = 0x08000000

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


def windows_temp_base() -> Path:
    """The Windows-local folder the hidden launcher and real-build tests can put temp files in.

    A WSL filesystem path (``\\\\wsl.localhost\\...``) is not usable as a script location for
    ``wscript.exe``; a folder on C: is. ``MU_WIN_TEMP`` / ``MU_WIN_HIDDEN_TEMP`` override the
    default. Raises ``RuntimeError`` when no such folder is available (not a WSL machine)."""
    env = os.environ.get("MU_WIN_TEMP") or os.environ.get("MU_WIN_HIDDEN_TEMP")
    candidates = ([Path(env)] if env else []) + [Path(WIN_PUBLIC_TEMP), Path(WIN_WINDOWS_TEMP)]
    for candidate in candidates:
        try:
            if candidate.is_dir() and os.access(candidate, os.W_OK):
                return candidate
        except OSError:
            pass
    raise RuntimeError(
        "no writable Windows-local temp folder for the hidden launcher (set MU_WIN_TEMP)"
    )


def _make_temp_dir(prefix: str = "mu-win-hidden-") -> Path:
    env = os.environ.get("MU_WIN_TEMP") or os.environ.get("MU_WIN_HIDDEN_TEMP")
    candidates = ([Path(env)] if env else []) + [Path(WIN_PUBLIC_TEMP), Path(WIN_WINDOWS_TEMP)]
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
    command = subprocess.list2cmdline([exe, *args[1:]])

    tmp = _make_temp_dir()
    try:
        tmp_win = _to_windows_path(tmp)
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
        lines = ["@echo off"]
        if cwd_win:
            lines.append(f'pushd "{cwd_win}" >nul 2>&1')
        lines.append(f'{command} > "{out_win}" 2> "{err_win}"')
        lines.append('set "mu_rc=%ERRORLEVEL%"')
        if cwd_win:
            lines.append('popd >nul 2>&1')
        lines.append("exit /b %mu_rc%")
        cmd_wsl.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")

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
    except (OSError, RuntimeError) as exc:
        sys.stderr.write(f"win_hidden.py: {exc}\n")
        return 1
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    sys.stdout.flush()
    sys.stderr.flush()
    return proc.returncode if proc.returncode >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
