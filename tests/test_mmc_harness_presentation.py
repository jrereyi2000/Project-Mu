"""Wave-0 presentation harness evidence: the real C# build, and `harness.py`'s own contract.

M-2153 H1/H3: the old file asserted the prints of a Python **fake** harness, so the suite
stayed green while `MmcHarness.cs` did not compile (CS0136 at :3793). Evidence now comes from
the real thing:

- `test_mmc_harness_compiles_to_a_scratch_output` runs `bash tools/mmc_harness/build.sh` with
  `MU_MMC_HARNESS_OUT` at a Windows-local scratch folder, so the installed
  `C:\\Madden27Modding\\MuHarness\\bin\\MmcHarness.exe` is never written (M-2153 M2). It skips
  **loudly** only where `wslpath`, `csc.exe` or the editor DLLs really are absent — and while
  `Madden27.exe` is running, or when the Windows process list cannot be read (the M-4901 guard
  kept after the console-window cause was fixed: audit-cp's 2026-12-14 fatigue run's console
  over the main menu came from the old console-subsystem MmcHarness build, which
  `build.sh` now compiles `/target:winexe`, a GUI-subsystem exe with no console window, M-5163).
  The guard is re-checked just before every launch, not only in the cached fixture reason.
- `test_build_sh_fails_on_a_compile_error` proves a compile failure is a failure: it compiles
  a deliberately broken copy (the CS0136 shadowing shape) and requires a nonzero exit.
- `test_real_harness_refuses_unlisted_paths_and_honours_the_allow_list` exercises D35's
  allow-list through the **compiled binary** itself, and
  `test_real_winexe_keeps_the_harness_json_stderr_exit_contract` proves the same GUI-subsystem
  binary still returns one JSON object on stdout, logs on stderr and exits 1 through
  `tools/mod_builder/harness.py`.
- `TestRunBuildD35` (in `tests/test_presentation_build.py`) exercises the same policy through
  the real `run_build` path.

The fake-harness tests below are **`tools/mod_builder/harness.py` contract tests** only
(path conversion, JSON parsing, error propagation). They are not evidence for any C# verb.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import textwrap
import warnings
import zlib
from pathlib import Path

import pytest

from tools.mmc_harness import win_hidden

ROOT = Path(__file__).resolve().parents[1]
MMC_CS = ROOT / "tools" / "mmc_harness" / "MmcHarness.cs"
BUILD_SH = ROOT / "tools" / "mmc_harness" / "build.sh"
CSC_EXE = Path("/mnt/c/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
DEFAULT_EDITOR_WIN = r"C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_Editor_v1.1.0.7"


def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "mu_harness_presentation_test",
        ROOT / "tools" / "mod_builder" / "harness.py",
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


harness = _load_harness()

AFC_IDS = "2,3,4,5,8,9,10,12,17,18,22,23,25,29,30,32"
WRAPPER = "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
AFC_HUD = "mu/presentation/cbs/ScoreHud_MH_CBS"

_REAL_BUILD_REASON = None
GAME_PROCESS = "Madden27.exe"
TASKLIST_FALLBACK = Path("/mnt/c/Windows/System32/tasklist.exe")


def _madden_running() -> bool | None:
    """True while `Madden27.exe` runs on the Windows box, False when it is not, None when unreadable.

    The old console-subsystem harness exe opened a console of its own. On a PC where Madden is up
    that window could sit over the game and take pixels out of a pilot frame (audit-cp M-4901,
    `rail_clip_0007`); M-5163 fixes the harness to `/target:winexe` (no console), and this
    process-list check runs `tasklist.exe` through the hidden Windows launcher so the guard
    itself does not flash a console either. One read-only `tasklist` call; a box that cannot read
    the process list is None, never a guess.
    """
    tasklist = shutil.which("tasklist.exe") or (
        str(TASKLIST_FALLBACK) if TASKLIST_FALLBACK.is_file() else None)
    if not tasklist:
        return None
    try:
        out = win_hidden.hidden_run(
            [tasklist, "/FI", f"IMAGENAME eq {GAME_PROCESS}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None
    if out.returncode != 0:
        return None
    return any(line.split(",", 1)[0].strip().strip('"').casefold() == GAME_PROCESS.casefold()
               for line in (out.stdout or "").splitlines())


def _game_running_skip_reason() -> str | None:
    """A loud skip reason while Madden is running, else None; re-checked before every exe launch.

    A reason is cached for the process, but a Madden that starts mid-suite would otherwise still be
    driven: the run helper calls this again just before each launch (audit-cp M-4901 item 1).
    """
    running = _madden_running()
    if running is None:
        return ("H1/H3 real-harness evidence SKIPPED: the Windows process list could not be read, so "
                "nothing here can prove Madden27.exe is closed (audit-cp M-4901 guard)")
    if running:
        return ("H1/H3 real-harness evidence SKIPPED: Madden27.exe is running — the M-4901 guard "
                "keeps the harness suite closed while the game is up (audit-cp M-4901). Close "
                "Madden, or run the unit suite with the game closed")
    return None


def _windows_path(path: Path) -> str:
    out = subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"wslpath -w failed: {out.stderr.strip()}")
    return out.stdout.strip()


def _windows_temp_dir() -> Path | None:
    """A Windows-filesystem temp folder: WSL interop can only *run* a Windows exe from C:.

    Uses the same `C:\\Users\\Public` (or `MU_WIN_TEMP`) location as `win_hidden` instead of
    launching `cmd.exe /c echo %TEMP%`, which was itself a console-window launch.
    """
    try:
        return win_hidden.windows_temp_base()
    except RuntimeError:
        return None


def _pe_subsystem(path: Path) -> int | None:
    """The Windows PE optional-header subsystem (2 = GUI/windows, 3 = console), or None if not PE."""
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    pe = int.from_bytes(data[0x3C:0x40], "little")
    if pe + 24 + 70 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        return None
    return int.from_bytes(data[pe + 24 + 68:pe + 24 + 70], "little")


def _real_build_skip_reason() -> str | None:
    """None when a real Windows compile can run here, else a loud, specific reason."""
    global _REAL_BUILD_REASON
    if _REAL_BUILD_REASON is not None:
        return _REAL_BUILD_REASON
    if shutil.which("wslpath") is None:
        _REAL_BUILD_REASON = (
            "H1/H3 real-harness evidence SKIPPED: wslpath is absent (not running under WSL "
            "interop), so a Windows csc.exe compile cannot be run from this host"
        )
        return _REAL_BUILD_REASON
    if not CSC_EXE.is_file():
        _REAL_BUILD_REASON = (
            f"H1/H3 real-harness evidence SKIPPED: Windows csc.exe is absent at {CSC_EXE}"
        )
        return _REAL_BUILD_REASON
    editor_dir = os.environ.get("MU_MMC_EDITOR_DIR", DEFAULT_EDITOR_WIN)
    converted = subprocess.run(["wslpath", "-u", editor_dir], capture_output=True, text=True)
    if converted.returncode != 0 or not (
        Path(converted.stdout.strip()) / "FrostySdk.dll"
    ).is_file():
        _REAL_BUILD_REASON = (
            f"H1/H3 real-harness evidence SKIPPED: MMC Editor DLLs are not readable at "
            f"{editor_dir} (set MU_MMC_EDITOR_DIR)"
        )
        return _REAL_BUILD_REASON
    reason = _game_running_skip_reason()
    if reason:
        _REAL_BUILD_REASON = reason
        return reason
    return None


def _loud_skip(reason: str) -> None:
    warnings.warn(reason, stacklevel=2)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def real_harness_exe() -> Path:
    """Compile the real `MmcHarness.cs` once, to a scratch Windows-filesystem folder.

    The folder is a fresh temp directory on C:, so the compiled exe can be run through WSL
    interop and the installed `MuHarness\\bin\\MmcHarness.exe` is never written (M2).
    """
    reason = _real_build_skip_reason()
    if reason:
        _loud_skip(reason)
    win_tmp = _windows_temp_dir()
    if win_tmp is None:
        _loud_skip(
            "H1/H3 real-harness evidence SKIPPED: no Windows temp folder is reachable through "
            "WSL interop, so the compiled exe could not be run"
        )
    out_dir = Path(tempfile.mkdtemp(prefix="mu-harness-b83-", dir=win_tmp))
    try:
        env = dict(os.environ)
        env["MU_MMC_HARNESS_OUT"] = _windows_path(out_dir)
        proc = subprocess.run(
            ["bash", str(BUILD_SH)], cwd=ROOT, capture_output=True, text=True, timeout=300, env=env
        )
        assert proc.returncode == 0, (
            "build.sh failed (a compile error is a failure, not a skip):\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
        exe = out_dir / "MmcHarness.exe"
        assert exe.is_file() and exe.stat().st_size > 20000, (
            f"build.sh reported success but wrote no usable exe at {exe}"
        )
        yield exe
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


# ------------------------------------------- the game must be closed (audit-cp M-4901)

class _Proc:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, "", returncode


def _module():
    return sys.modules[__name__]


@pytest.fixture
def fresh_build_reason(monkeypatch):
    """`_REAL_BUILD_REASON` is a module-level cache; each test here starts from an empty one."""
    monkeypatch.setattr(_module(), "_REAL_BUILD_REASON", None)


def test_a_running_madden_skips_the_real_build_before_anything_is_compiled(
    monkeypatch, fresh_build_reason
):
    """M-4901 item 2: with Madden reported running, no compile and no exe launch happens.

    The reason is the fixture's first read, so `real_harness_exe` skips loudly before `build.sh`
    runs — and a suite that keeps running while the game is up cannot put a console over it."""
    monkeypatch.setattr(_module(), "_madden_running", lambda: True)
    calls = []
    real_run = subprocess.run

    def spy(*args, **kwargs):
        calls.append([str(part) for part in (args[0] if args else [])])
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    reason = _real_build_skip_reason()
    assert reason and "Madden27.exe is running" in reason
    assert "M-4901" in reason
    assert not any("build.sh" in " ".join(call) for call in calls), calls


def test_the_launch_guard_is_re_checked_not_just_the_cached_reason(monkeypatch):
    """The cached build reason cannot cover a Madden that starts mid-suite: the helper that runs
    the compiled exe asks again, and answers a skip while the game is up."""
    monkeypatch.setattr(_module(), "_madden_running", lambda: True)
    reason = _game_running_skip_reason()
    assert reason and "Madden27.exe is running" in reason
    with pytest.raises(pytest.skip.Exception):
        _loud_skip(reason)


def test_with_no_madden_running_nothing_changes(monkeypatch):
    """M-4901 item 2's second half: the guard is silent when the game is not up."""
    monkeypatch.setattr(_module(), "_madden_running", lambda: False)
    assert _game_running_skip_reason() is None


def test_an_unreadable_process_list_fails_safe(monkeypatch):
    """A box that cannot read the process list proves nothing, so it skips as loudly as a running
    game rather than compiling and launching blind."""
    monkeypatch.setattr(_module(), "_madden_running", lambda: None)
    reason = _game_running_skip_reason()
    assert reason and "could not be read" in reason and "M-4901" in reason


@pytest.mark.parametrize("stdout,expected", [
    ('"Madden27.exe","1234","Console","1","1,024 K"\r\n', True),
    ('"tasklist.exe","1","Console","1","1 K"\r\n', False),
    ("INFO: No tasks are running which match the specified criteria.\r\n", False),
])
def test_the_tasklist_read_names_the_game_by_its_exe(monkeypatch, stdout, expected):
    """The read is one hidden `tasklist /FI` CSV line, matched on the image name alone."""
    monkeypatch.setattr(shutil, "which", lambda name: "tasklist.exe" if name == "tasklist.exe" else None)
    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        return _Proc(stdout)

    monkeypatch.setattr(win_hidden, "hidden_run", fake_run)
    assert _madden_running() is expected
    assert GAME_PROCESS in " ".join(seen["argv"])


def test_an_unreadable_tasklist_is_none_not_a_guess(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "tasklist.exe" if name == "tasklist.exe" else None)
    monkeypatch.setattr(win_hidden, "hidden_run", lambda *a, **k: _Proc("", returncode=1))
    assert _madden_running() is None


# ------------------------------------------------------------------ real C# build (H1, H3, M2)

def test_mmc_harness_compiles_to_a_scratch_output(real_harness_exe: Path):
    """H1: the real source compiles, and M2: nothing writes the installed exe.

    M-5163: the binary must be a Windows GUI-subsystem exe (/target:winexe, PE subsystem 2),
    not a console-subsystem one (3), so WSL never opens a console window for each command.
    """
    assert real_harness_exe.stat().st_size > 20000
    installed = Path("/mnt/c/Madden27Modding/MuHarness/bin/MmcHarness.exe")
    assert real_harness_exe.resolve() != installed.resolve()
    # The scratch build must be newer than the source it came from.
    assert real_harness_exe.stat().st_mtime >= MMC_CS.stat().st_mtime - 5
    assert _pe_subsystem(real_harness_exe) == 2, (
        "MmcHarness.exe must be a GUI-subsystem exe (/target:winexe) so no console window opens"
    )


def test_build_sh_fails_on_a_compile_error(tmp_path: Path):
    """H3: a compile failure fails the test — this is the CS0136 shape from M-2153 H1."""
    reason = _real_build_skip_reason()
    if reason:
        _loud_skip(reason)
    broken = tmp_path / "MmcHarnessBroken.cs"
    source = MMC_CS.read_text(encoding="utf-8")
    # A second namespace block after the file's own: valid C#, but CS0136 — a local `m`
    # shadowed by the lambdas `m =>`, the exact defect that shipped at :3789-3793.
    broken.write_text(
        source
        + "\nnamespace MuHarness\n{\n    static class CompileRegressionProbe\n    {\n"
        + "        static void Probe(System.Collections.Generic.List<string> xs)\n        {\n"
        + "            var m = xs.Where(m => m.Length > 0).FirstOrDefault();\n"
        + "        }\n    }\n}\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["MU_MMC_HARNESS_SRC"] = str(broken)
    env["MU_MMC_HARNESS_OUT"] = _windows_path(tmp_path / "out")
    proc = subprocess.run(
        ["bash", str(BUILD_SH)], cwd=ROOT, capture_output=True, text=True, timeout=300, env=env
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"a broken source must fail the build, got 0:\n{output}"
    assert "CS0136" in output, f"expected CS0136 in the compiler output:\n{output}"


def test_real_harness_refuses_unlisted_paths_and_honours_the_allow_list(
    real_harness_exe: Path, tmp_path: Path
):
    """D35 through the compiled binary: exactly the named path is writable, nothing else."""
    listed = "content/ui/fonts/cbsbold_cbs"
    other = "content/ui/fonts/cbsboldcaps_cbs"
    allow = tmp_path / "allow.txt"
    allow.write_text(f"# D35\n{listed}\n", encoding="utf-8")

    def run(*argv: str) -> dict:
        # Re-checked here, not only in the cached fixture reason: Madden can start mid-suite
        # (the M-4901 guard is kept even after M-5163 made the harness windowless).
        reason = _game_running_skip_reason()
        if reason:
            _loud_skip(reason)
        proc = subprocess.run(
            [str(real_harness_exe), *argv], capture_output=True, text=True, timeout=120
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
        assert lines, f"no JSON from {argv}: {proc.stdout!r} {proc.stderr[-400:]!r}"
        return json.loads(lines[-1])

    wrapper = "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
    # hud-conference-route checks its variant and wrapper before it boots the game, cheap.
    # Without the allow-list the original EA path is refused by the prefix rule.
    refused = run("hud-conference-route", "p.fbproject", listed, "notanint")
    assert refused["ok"] is False
    assert "allow-listed original-identity path" in refused["error"]

    # M-6187 N1: with the variant listed but UI/Screen/InGame/ScoreHud/ScoreHudWrapper off
    # the allow-list, hud-conference-route refuses the wrapper path too.
    wrapper_off = run(
        "hud-conference-route", "--allow-original-file", str(allow), "p.fbproject", listed, "notanint"
    )
    assert wrapper_off["ok"] is False
    assert wrapper in wrapper_off["error"] and "allow-list" in wrapper_off["error"]

    # With both exact paths on the list the variant passes and it fails later (bad IDs).
    allow_both = tmp_path / "allow_both.txt"
    allow_both.write_text(f"# D35 + M-6194\n{listed}\n{wrapper}\n", encoding="utf-8")
    accepted = run(
        "hud-conference-route", "--allow-original-file", str(allow_both), "p.fbproject", listed, "notanint"
    )
    assert accepted["ok"] is False
    assert "invalid AFC presentation ID" in accepted["error"], accepted

    # A *different* original EA path is still refused: the list is names, never a prefix.
    sibling = run(
        "hud-conference-route", "--allow-original-file", str(allow), "p.fbproject", other, "notanint"
    )
    assert sibling["ok"] is False
    assert "allow-listed original-identity path" in sibling["error"]

    # A wildcard entry is refused outright (D35 enumerates exact paths).
    wildcard = tmp_path / "wild.txt"
    wildcard.write_text("content/ui/fonts/*\n", encoding="utf-8")
    wild = run(
        "hud-conference-route", "--allow-original-file", str(wildcard), "p.fbproject", listed, "notanint"
    )
    assert wild["ok"] is False
    assert "wildcards are not allowed" in wild["error"]

    # M-6187 N1: res-clone --register-font refuses when global/rime/rimefontconfig is off
    # the allow-list and passes the gate when it is on it (it then fails on the missing --in
    # file before booting, so the acceptance path is cheap too).
    missing_in = tmp_path / "missing_font.bin"
    clone_argv = [
        "res-clone", "--allow-original-file", str(allow), "p.fbproject",
        "content/ui/fonts/nordtmedium", "mu/presentation/cbs/fonts/mu_test_font",
        "--zero-meta", "--register-font", "--in", str(missing_in),
    ]
    font_refused = run(*clone_argv)
    assert font_refused["ok"] is False
    assert "global/rime/rimefontconfig" in font_refused["error"] and "allow-list" in font_refused["error"]
    rime_allow = tmp_path / "allow_rime.txt"
    rime_allow.write_text("# M-6194\nglobal/rime/rimefontconfig\n", encoding="utf-8")
    clone_accepted_gate = run(
        *[
            rime_allow.as_posix() if tok == str(allow) else tok
            for tok in clone_argv
        ]
    )
    assert clone_accepted_gate["ok"] is False
    assert "not on the enumerated exact-path allow-list" not in clone_accepted_gate["error"]
    assert "input not found" in clone_accepted_gate["error"], clone_accepted_gate


def test_real_winexe_keeps_the_harness_json_stderr_exit_contract(
    real_harness_exe: Path, monkeypatch
):
    """M-5163: the GUI-subsystem exe still prints one JSON object on stdout, logs on stderr and
    exits 1 on failure, through redirected WSL pipes and through `tools/mod_builder/harness.py`."""
    reason = _game_running_skip_reason()
    if reason:
        _loud_skip(reason)
    assert _pe_subsystem(real_harness_exe) == 2
    argv = ["hud-conference-route", "p.fbproject", "content/ui/fonts/cbsbold_cbs", "notanint"]
    proc = subprocess.run(
        [str(real_harness_exe), *argv], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 1, proc

    # stdout holds the one JSON object (native noise, if any, stays off it); stderr has the log.
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["ok"] is False
    assert "allow-listed original-identity path" in payload["error"]
    assert proc.stderr.strip()

    # The Python wrapper sees the same result/error/stderr over its own redirected pipes.
    monkeypatch.setenv("MU_MMC_HARNESS", str(real_harness_exe))
    monkeypatch.setattr(harness, "to_windows_path", lambda p: os.fspath(p))
    with pytest.raises(harness.HarnessError) as ei:
        harness.run(argv)
    assert ei.value.result and ei.value.result["ok"] is False
    assert "allow-listed original-identity path" in str(ei.value)
    assert ei.value.stderr.strip()


# ------------------------------------------------------------------ harness.py contract (fake exe)

# A fake MmcHarness script: parses options/flags like MmcHarness.cs and returns structured
# errors, so `harness.py`'s path conversion, JSON parsing and error mapping can be tested
# without WSL or a game install. This is NOT evidence for any C# verb.
FAKE_PRESENTATION = textwrap.dedent("""\
    #!{python}
    import json, os, sys
    from pathlib import Path

    argv = sys.argv[1:]
    mode = os.environ.get("FAKE_MODE", "normal")


    def emit(obj, code=0):
        sys.stderr.write("fake-mmc: cmd=" + (argv[0] if argv else "") + " mode=" + mode + "\\n")
        if mode == "noisy_prefix":
            print("[Using DirectCompute] " + json.dumps(obj))
        else:
            print(json.dumps(obj))
        sys.exit(code)


    def unwin(p):
        if p.startswith("W:\\\\"):
            return "/" + p[3:].replace("\\\\", "/")
        return p


    if mode == "garbage":
        print("not valid json at all")
        sys.exit(0)
    if mode == "ok_nonzero":
        print(json.dumps({{"ok": True, "command": argv[0] if argv else ""}}))
        sys.exit(2)

    if not argv:
        emit({{"ok": False, "error": "usage: MmcHarness <command> ..."}}, 1)

    cmd = argv[0]
    opts, flags, pos = {{}}, set(), []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("--rebuild", "--wrapper-shape-check", "--allow-none"):
            flags.add(a)
            i += 1
        elif a.startswith("--"):
            if i + 1 >= len(argv):
                emit({{"ok": False, "error": "missing value for " + a}}, 1)
            opts[a[2:]] = argv[i + 1]
            i += 2
        else:
            pos.append(a)
            i += 1

    if cmd == "ebx-diag":
        if len(pos) != 1:
            emit({{"ok": False, "error": "expected 1 argument(s): ebx-diag <asset> [--project P] [--out diag.json]"}}, 1)
        asset = pos[0]
        if "missing" in asset.lower():
            emit({{"ok": False, "error": "no ebx asset named " + asset}}, 1)
        doc = {{"ok": True, "command": "ebx-diag", "verdict": "WRITABLE", "asset": asset, "argv": argv}}
        if "project" in opts:
            doc["project"] = opts["project"]
        if "out" in opts:
            out_posix = Path(unwin(opts["out"]))
            out_posix.parent.mkdir(parents=True, exist_ok=True)
            out_posix.write_text(json.dumps(doc, indent=2), encoding="utf-8")
            doc["out"] = opts["out"]
        emit(doc, 0)

    if cmd == "hud-conference-route":
        if len(pos) != 3:
            emit({{"ok": False, "error": "expected 3 argument(s): hud-conference-route <project> <hud> <ids>"}}, 1)
        project, variant, afc_csv = pos
        norm = variant.replace("\\\\", "/").lstrip("/")
        if not (norm.lower().startswith("mu/presentation/") or norm.lower().startswith("mu/research/")):
            emit({{"ok": False, "error": "AFC HUD must be an added blueprint under mu/presentation/ or mu/research/"}}, 1)
        try:
            ids = sorted(set(int(x.strip()) for x in afc_csv.split(",")))
        except ValueError:
            emit({{"ok": False, "error": "invalid AFC presentation ID"}}, 1)
        if len(ids) != 16 or any(x < 1 or x > 32 for x in ids):
            emit({{"ok": False, "error": "AFC conference routing requires 16 unique presentation IDs in 1..32"}}, 1)
        shape_only = "--wrapper-shape-check" in flags
        if not shape_only:
            p = Path(unwin(project))
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("SAVED:" + variant, encoding="utf-8")
        emit({{"ok": True, "project": project, "afc_variant": norm, "afc_ids": ids,
              "shape_check_only": shape_only, "argv": argv}}, 0)

    emit({{"ok": False, "error": "unknown command '" + cmd + "'"}}, 1)
""")


@pytest.fixture
def fake_wslpath(monkeypatch):
    """Mock harness.to_windows_path deterministically so tests run without wslpath."""
    converted: list[str] = []

    def conv(path):
        s = os.fspath(path)
        converted.append(s)
        if harness._looks_windows(s):
            return s
        return "W:" + str(Path(s).absolute()).replace("/", "\\")

    monkeypatch.setattr(harness, "to_windows_path", conv)
    return converted


@pytest.fixture
def fake_exe(tmp_path, monkeypatch, fake_wslpath):
    exe = tmp_path / "bin" / "MmcHarness.exe"
    exe.parent.mkdir()
    exe.write_text(FAKE_PRESENTATION.format(python=sys.executable), encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("MU_MMC_HARNESS", str(exe))
    monkeypatch.setenv("FAKE_MODE", "normal")
    return exe


# ------------------------------------------------------------------ path conversion

def test_convert_args_ebx_diag_leaves_asset_untouched_and_converts_options(fake_wslpath):
    out = harness.convert_args(["ebx-diag", WRAPPER])
    assert out == ["ebx-diag", WRAPPER]
    assert fake_wslpath == []

    out = harness.convert_args([
        "ebx-diag", WRAPPER,
        "--project", "/b/pres.fbproject",
        "--out", "/b/diag/wrapper.json",
    ])
    assert out == [
        "ebx-diag", WRAPPER,
        "--project", "W:\\b\\pres.fbproject",
        "--out", "W:\\b\\diag\\wrapper.json",
    ]
    assert fake_wslpath == ["/b/pres.fbproject", "/b/diag/wrapper.json"]


@pytest.mark.parametrize("dest,extra", [
    (AFC_HUD, []),
    (AFC_HUD, ["--wrapper-shape-check"]),
    ("mu/research/afc/ScoreHud_MH_AFC", ["--rebuild"]),
    (AFC_HUD, ["--rebuild", "--wrapper-shape-check"]),
])
def test_convert_args_hud_conference_route_converts_only_project(fake_wslpath, dest, extra):
    cmd = ["hud-conference-route", "/b/mu_pres.fbproject", dest, AFC_IDS, *extra]
    out = harness.convert_args(cmd)
    assert out == ["hud-conference-route", "W:\\b\\mu_pres.fbproject", dest, AFC_IDS, *extra]
    assert fake_wslpath == ["/b/mu_pres.fbproject"]


def test_convert_args_converts_the_d35_allow_list_option(fake_wslpath, tmp_path):
    allow = tmp_path / "allow.txt"
    cmd = ["res-clone", "/b/p.fbproject", "src", "content/ui/fonts/x", "--allow-original-file", str(allow)]
    out = harness.convert_args(cmd)
    assert out[-2] == "--allow-original-file"
    assert out[-1] == "W:" + str(allow.absolute()).replace("/", "\\")
    assert fake_wslpath == ["/b/p.fbproject", str(allow)]


# ------------------------------------------------------------------ harness.py error/JSON contract

def test_ebx_diag_writes_receipt_and_preserves_asset_name(fake_exe, tmp_path):
    proj = tmp_path / "pres.fbproject"
    receipt = tmp_path / "receipts" / "wrapper_diag.json"
    res = harness.run(["ebx-diag", WRAPPER, "--project", str(proj), "--out", str(receipt)])
    assert res["verdict"] == "WRITABLE"
    assert res["asset"] == WRAPPER
    assert receipt.is_file()
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["asset"] == WRAPPER
    assert saved["project"].startswith("W:")


def test_harness_run_raises_on_ok_false_and_preserves_stderr(fake_exe):
    with pytest.raises(harness.HarnessError) as ei:
        harness.run(["ebx-diag", "UI/Screen/MissingAsset"])
    assert "no ebx asset named UI/Screen/MissingAsset" in str(ei.value)
    assert ei.value.result is not None and ei.value.result["ok"] is False
    assert "fake-mmc: cmd=ebx-diag" in ei.value.stderr


def test_harness_run_handles_noisy_prefix_garbage_and_nonzero_exit(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "noisy_prefix")
    res = harness.run(["ebx-diag", WRAPPER])
    assert res["verdict"] == "WRITABLE"

    monkeypatch.setenv("FAKE_MODE", "garbage")
    with pytest.raises(harness.HarnessError, match="no JSON"):
        harness.run(["ebx-diag", WRAPPER])

    monkeypatch.setenv("FAKE_MODE", "ok_nonzero")
    with pytest.raises(harness.HarnessError, match="exited 2"):
        harness.run(["ebx-diag", WRAPPER])


# ------------------------------------------------------------------ C# source & safety invariants

def _strip_cs_comments_and_strings(src: str) -> str:
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        if c == "@" and nxt == '"':
            out.append('""')
            i += 2
            while i < n:
                if src[i] == '"' and i + 1 < n and src[i + 1] == '"':
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        if c == '"':
            out.append('""')
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if c == "'":
            out.append("''")
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == "'":
                    i += 1
                    break
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def test_mmc_harness_cs_is_balanced_csharp5_and_has_no_banned_decryption_calls():
    src = MMC_CS.read_text(encoding="utf-8")
    code_no_line_comments = "\n".join(
        ln for ln in src.splitlines() if not ln.lstrip().startswith("//")
    )
    for banned in ("FrostyModCryptor", "FrostyModKeyProvider", "GetResourceData"):
        assert banned not in code_no_line_comments

    stripped = _strip_cs_comments_and_strings(src)
    stack: list[tuple[str, int]] = []
    pairs = {"{": "}", "(": ")", "[": "]"}
    close_to_open = {v: k for k, v in pairs.items()}
    line = 1
    for ch in stripped:
        if ch == "\n":
            line += 1
        elif ch in pairs:
            stack.append((ch, line))
        elif ch in close_to_open:
            assert stack and stack[-1][0] == close_to_open[ch], f"unmatched {ch} at line {line}"
            stack.pop()
    assert not stack, f"unclosed delimiters: {stack[:5]}"

    assert "?." not in stripped
    assert "?[" not in stripped
    assert not re.search(r"\bnameof\s*\(", stripped)
    assert not re.search(r"\bout\s+var\b", stripped)
    assert not re.search(r"\busing\s+var\b", stripped)


def test_mmc_harness_registers_ebx_diag_writer_unblock_and_hud_conference_route():
    src = MMC_CS.read_text(encoding="utf-8")
    assert 'case "ebx-diag":' in src
    assert 'case "hud-conference-route":' in src
    assert '"--wrapper-shape-check"' in src
    assert "static class EbxWriterUnblock" in src
    assert "static class RawRiffEbx" in src
    assert "DiagnoseAsset(" in src
    assert "TryRepairTypeTables(" in src
    assert "PatchExternalPointer(" in src
    assert "PatchCloneIdentity(" in src
    assert "ReadBackRiff(" in src

    m = re.search(
        r"static JObj HudConferenceRoute\([^)]*\)\s*\{(?P<body>.*?)\n        \}",
        src,
        re.DOTALL,
    )
    assert m is not None, "HudConferenceRoute method not found in MmcHarness.cs"
    body = m.group("body")
    assert "3468304" not in body, "HudConferenceRoute must not retain the 3468304 build lock"
    assert "IsAllowedWriteTarget" in body
    assert "nativeComponents != 25" in body
    assert "nativeProperties != 86 || nativeEvents != 130" in body
    assert '"SelectObjectEntityData"' in body
    assert '"IntegerSwitchCaseEntityData"' in body
    assert "1337071999u" in body
    assert "0x0a000000u" in body
    assert "ClientEvent|ClientProperty" in body
    assert "shapeCheckOnly" in body


def test_mmc_harness_enforces_the_enumerated_d35_allow_list():
    """D35 lives in the C# as an exact-name set, never a prefix or a wildcard."""
    src = MMC_CS.read_text(encoding="utf-8")
    assert "--allow-original-file" in src
    assert "AllowedOriginalIdentity" in src
    assert "IsAllowedOriginalIdentity" in src
    assert "IsAllowedWriteTarget" in src
    assert "wildcards are not allowed" in src
    # Every write-target check goes through IsAllowedWriteTarget, not the bare prefix rule.
    assert src.count("IsAllowedWriteTarget(") >= 6  # definition + 5 call sites
    assert "IsAllowedOwnedPrefix(destination)" not in src
    assert "IsAllowedOwnedPrefix(variantName)" not in src
    assert "IsAllowedOwnedPrefix(resName)" not in src
    assert "IsAllowedOwnedPrefix(targetName)" not in src


def test_harness_py_is_self_contained_and_registers_presentation_commands():
    py_src = (ROOT / "tools" / "mod_builder" / "harness.py").read_text(encoding="utf-8")
    assert "from tools.mod_builder" not in py_src and "from ." not in py_src
    assert harness.PATH_ARGS["ebx-diag"] == ()
    assert harness.PATH_ARGS["hud-conference-route"] == (1,)
    assert "--project" in harness.PATH_OPTIONS
    assert "--out" in harness.PATH_OPTIONS
    assert "--allow-original-file" in harness.PATH_OPTIONS


# ------------------------------------------------------------------ import-res / import-cas (U2)

CAS_CODECS = {0x00: "stored", 0x02: "zlib", 0x09: "lz4", 0x0F: "zstd",
              0x11: "oodle", 0x15: "oodle", 0x19: "oodle"}
RETAINED_R5 = ROOT / "verify_output" / "dynamic_presentation" / "2026-11-01" / "r5"


def _cas_block(payload: bytes, *, codec: int = 0, decoded_size: int | None = None,
               compressed_size: int | None = None, declared_size: int | None = None) -> bytes:
    """One synthetic .casrecord block: 8-byte BE header (u32 size, u16 code, u16 csize) + body."""
    dsize = len(payload) if decoded_size is None else decoded_size
    csize = len(payload) if compressed_size is None else compressed_size
    code = ((codec & 0x7F) << 8) | ((csize >> 16) & 0x0F)
    raw_size = (dsize if declared_size is None else declared_size) & 0xFFFFFFFF
    return struct.pack(">IHH", raw_size, code, csize & 0xFFFF) + payload


def parse_cas_record(data: bytes, *, allow_oodle: bool = False) -> tuple[bytes, list[dict[str, int]]]:
    """Reference parser pinning MmcHarness.CasRecord.Decode's block layout and rejection rules."""
    if not data:
        raise ValueError("empty CAS record")
    offset, blocks, output = 0, [], bytearray()
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError(f"truncated CAS block header at offset {offset}")
        raw_size = int.from_bytes(data[offset:offset + 4], "big")
        size = raw_size & 0x00FFFFFF
        code = int.from_bytes(data[offset + 4:offset + 6], "big")
        codec = (code >> 8) & 0x7F
        compressed_size = int.from_bytes(data[offset + 6:offset + 8], "big") + ((code & 0x0F) << 16)
        offset += 8
        if size <= 0 or size > 32 * 1024 * 1024:
            raise ValueError(f"invalid CAS block size {size}")
        if compressed_size <= 0 or compressed_size > len(data) - offset:
            raise ValueError("invalid or truncated CAS block data")
        body = data[offset:offset + compressed_size]
        offset += compressed_size
        if codec == 0x00:
            if compressed_size != size:
                raise ValueError("stored CAS block size mismatch")
            block = body
        elif codec == 0x02:
            block = zlib.decompress(body)
        elif codec == 0x0F:
            raise ValueError("unsupported CAS block codec 0x0F (zstd)")
        elif codec in (0x11, 0x15, 0x19):
            if not allow_oodle:
                raise ValueError("Oodle CAS block requires oo2core to decode")
            block = None
        else:
            raise ValueError(f"unsupported CAS block codec 0x{codec:02X}")
        if block is not None:
            if len(block) != size:
                raise ValueError("decoded block size mismatch")
            output += block
        blocks.append({"codec": codec, "compressed_bytes": compressed_size, "decoded_bytes": size})
    return bytes(output), blocks


def test_cas_record_parser_accepts_stored_ebx_and_multiblock_chunk_records():
    ebx_payload = b"RIFF" + struct.pack("<I", 16) + b"EBX\x00" + b"\x00" * 12
    record = _cas_block(ebx_payload, codec=0x00)
    payload, blocks = parse_cas_record(record)
    assert payload == ebx_payload
    assert blocks == [{"codec": 0, "compressed_bytes": len(ebx_payload), "decoded_bytes": len(ebx_payload)}]

    chunk = b"\x1a\x45\xdf\xa3" + b"A" * 10 + b"B" * 7
    chunk_record = _cas_block(chunk[:14], codec=0x00) + _cas_block(chunk[14:], codec=0x00)
    chunk_payload, chunk_blocks = parse_cas_record(chunk_record)
    assert chunk_payload == chunk
    assert [b["decoded_bytes"] for b in chunk_blocks] == [14, 7]
    assert all(b["codec"] == 0 for b in chunk_blocks)


def test_cas_record_parser_decodes_zlib_and_reports_oodle_block_metadata():
    ibx1 = b"IBX1" + b"\x55" * 64
    compressed = zlib.compress(ibx1)
    zlib_record = _cas_block(compressed, codec=0x02, decoded_size=len(ibx1))
    payload, blocks = parse_cas_record(zlib_record)
    assert payload == ibx1
    assert blocks == [{"codec": 0x02, "compressed_bytes": len(compressed), "decoded_bytes": len(ibx1)}]

    oodle_record = _cas_block(b"\x00" * 16, codec=0x11, decoded_size=534)
    with pytest.raises(ValueError, match="Oodle"):
        parse_cas_record(oodle_record)
    payload, blocks = parse_cas_record(oodle_record, allow_oodle=True)
    assert payload == b""
    assert blocks == [{"codec": 0x11, "compressed_bytes": 16, "decoded_bytes": 534}]


@pytest.mark.parametrize("record,match", [
    (b"", "empty CAS record"),
    (b"\x00\x00\x02\x16\x11\x70\x01", "truncated CAS block header"),
    (_cas_block(b"x", codec=0x00)[:-1], "truncated CAS block data"),
    (_cas_block(b"", codec=0x00, declared_size=0), "invalid CAS block size"),
    (_cas_block(b"abcd", codec=0x00, decoded_size=5, declared_size=5), "stored CAS block size mismatch"),
    (_cas_block(b"x", codec=0x09, decoded_size=1), "unsupported CAS block codec 0x09"),
    (_cas_block(b"x", codec=0x0F, decoded_size=1), "unsupported CAS block codec 0x0F"),
    (_cas_block(b"ok", codec=0x00) + b"\x00\x00", "truncated CAS block header"),
])
def test_cas_record_parser_rejects_malformed_records(record, match):
    with pytest.raises(ValueError, match=match):
        parse_cas_record(record)


def test_committed_presentation_fixtures_are_ibx1_payloads_for_flow_res():
    fixtures = ROOT / "tests" / "fixtures" / "dynamic_presentation"
    merged = fixtures / "merged_primetime_candidate.bin"
    data = merged.read_bytes()
    assert data[:4] == b"IBX1"
    assert len(data) == 17948
    assert hashlib.sha256(data).hexdigest() == "161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d"
    for name in ("mnf.bin", "snf.bin", "tnf.bin"):
        branch = (fixtures / name).read_bytes()
        assert branch[:4] == b"IBX1"
        assert len(branch) == 10194


def test_retained_casrecord_fixture_survey_matches_format_findings():
    media = RETAINED_R5 / "primetime_pregame"
    files = sorted(media.glob("*_media_cas/*.casrecord")) if media.is_dir() else []
    if not files:
        _loud_skip(
            "retained .casrecord fixtures not present in this checkout "
            f"({media}); synthetic parser tests above still pin the format"
        )
    ebx_count = chunk_count = 0
    for path in files:
        data = path.read_bytes()
        assert hashlib.sha1(data).hexdigest() == path.stem
        if path.stat().st_size < 1000:
            _, blocks = parse_cas_record(data, allow_oodle=True)
            assert len(blocks) == 1 and blocks[0]["codec"] == 0x11
            assert 500 <= blocks[0]["decoded_bytes"] <= 700
            ebx_count += 1
        else:
            payload, blocks = parse_cas_record(data)
            assert all(b["codec"] == 0 for b in blocks)
            assert all(1 <= b["decoded_bytes"] <= 65536 for b in blocks)
            assert payload[:4] == b"\x01\x00\x00\x00" or payload[:4] == b"\x1a\x45\xdf\xa3" or len(payload) > 65536
            chunk_count += 1
    assert ebx_count == 25 and chunk_count == 23
    # The manifest's 24 movie_chunk specs share some records; verify the sample
    # and all 48 media records are structurally valid CAS records.
    assert len(files) == 48


def test_mmc_harness_registers_import_res_and_import_cas_verbs_with_d35_guards():
    src = MMC_CS.read_text(encoding="utf-8")
    assert (
        "import-res <project.fbproject> <dest-asset-or-res-name> --in FILE --res-type 0x<code>"
        in src
    )
    assert (
        "import-cas <project.fbproject> <asset> --in FILE [--kind ebx|chunk|res] "
        "[--bundle B[,B]] [--chunk-guid GUID]" in src
    )
    assert 'case "import-res":' in src
    assert 'case "import-cas":' in src
    assert "static class CasRecord" in src
    assert "static class OodleDecoder" in src
    assert "truncated CAS block header" in src
    assert "invalid CAS block size" in src
    assert "codec == 0x11 || codec == 0x15 || codec == 0x19" in src
    assert "unsupported CAS block codec" in src
    assert "OodleLZ_Decompress" in src
    assert "oo2core_9_win64.dll" in src

    m_res = re.search(r"static JObj ImportRes\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_res is not None, "ImportRes method not found in MmcHarness.cs"
    body = m_res.group("body")
    assert "RequireWriteTarget" in body
    assert "Boot.Am.ModifyRes" in body
    assert "VerifyResReadback" in body
    assert "Projects.Save" in body
    assert "--meta-hex" in body
    assert "new byte[16]" in body

    m_cas = re.search(r"static JObj ImportCas\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_cas is not None, "ImportCas method not found in MmcHarness.cs"
    body = m_cas.group("body")
    assert "RequireWriteTarget" in body
    assert "CasRecord.Decode" in body
    assert "AssetManager.ModifyEbx" not in body  # via Boot.Am.ModifyEbx
    assert "Boot.Am.ModifyEbx" in body
    assert "Boot.Am.ModifyChunk" in body
    assert "Boot.Am.ModifyRes" in body
    assert "EnsureWritableBeforeSave" in body
    assert "GetChunkEntry" in body
    assert "Projects.Save" in body
    assert "chunk_guid" in body
    assert "#chunk:" in body

    m_guard = re.search(
        r"internal static string RequireWriteTarget\([^)]*\)\s*\{(?P<body>.*?)\n        \}",
        src,
        re.DOTALL,
    )
    assert m_guard is not None, "RequireWriteTarget method not found in MmcHarness.cs"
    guard = m_guard.group("body")
    assert "IsAllowedWriteTarget(path)" in guard
    assert "wildcards are not allowed" in guard
    assert "StartsWith(\"/\"" in guard
    assert "parts[i] == \"..\"" in guard


def test_harness_py_registers_and_converts_import_res_and_import_cas_arguments(fake_wslpath):
    assert harness.PATH_ARGS["import-res"] == (1,)
    assert harness.PATH_ARGS["import-cas"] == (1,)
    assert "--in" in harness.PATH_OPTIONS
    for opt in ("--res-type", "--meta-hex", "--kind", "--chunk-guid", "--bundle", "--in-sha256"):
        assert opt in harness.VALUE_OPTIONS

    flow = "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p"
    meta = "00" * 16
    out = harness.convert_args([
        "import-res", "/b/pres.fbproject", flow,
        "--in", "/b/staged/flow.bin",
        "--res-type", "0xE113D4B1",
        "--bundle", "win32/levels/maddengame/maddengame",
        "--meta-hex", meta,
    ])
    assert out == [
        "import-res", "W:\\b\\pres.fbproject", flow,
        "--in", "W:\\b\\staged\\flow.bin",
        "--res-type", "0xE113D4B1",
        "--bundle", "win32/levels/maddengame/maddengame",
        "--meta-hex", meta,
    ]
    assert fake_wslpath == ["/b/pres.fbproject", "/b/staged/flow.bin"]

    fake_wslpath.clear()
    asset = "content/fmv/ig/high/bumper_halftimereport_mn_night01_intro_high#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec"
    guid = "1eab2fd6-c7d4-71eb-3903-54276e5973ec"
    out = harness.convert_args([
        "import-cas", "/b/pres.fbproject", asset,
        "--in", "/b/staged/movie.casrecord",
        "--kind", "chunk",
        "--chunk-guid", guid,
        "--bundle", "win32/levels/maddengame/maddengame",
        "--allow-original-file", "/b/allow.txt",
    ])
    assert out == [
        "import-cas", "W:\\b\\pres.fbproject", asset,
        "--in", "W:\\b\\staged\\movie.casrecord",
        "--kind", "chunk",
        "--chunk-guid", guid,
        "--bundle", "win32/levels/maddengame/maddengame",
        "--allow-original-file", "W:\\b\\allow.txt",
    ]
    assert fake_wslpath == ["/b/pres.fbproject", "/b/staged/movie.casrecord", "/b/allow.txt"]


def test_real_harness_import_verbs_enforce_the_d35_allow_list(
    real_harness_exe: Path, tmp_path: Path
):
    """Both new write verbs refuse unlisted destinations and pass the allow-list gate before boot."""
    listed = "content/ui/fonts/cbsbold_cbs"
    other = "content/ui/fonts/cbsboldcaps_cbs"
    allow = tmp_path / "allow.txt"
    allow.write_text(f"# D35\n{listed}\n", encoding="utf-8")
    missing = tmp_path / "missing.bin"

    def run(*argv: str) -> dict:
        reason = _game_running_skip_reason()
        if reason:
            _loud_skip(reason)
        proc = subprocess.run(
            [str(real_harness_exe), *argv], capture_output=True, text=True, timeout=120
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
        assert lines, f"no JSON from {argv}: {proc.stdout!r} {proc.stderr[-400:]!r}"
        return json.loads(lines[-1])

    refused_res = run("import-res", "p.fbproject", listed, "--in", str(missing), "--res-type", "0x063994C5")
    assert refused_res["ok"] is False
    assert "allow-listed original-identity path" in refused_res["error"]

    accepted_res = run(
        "import-res", "--allow-original-file", str(allow), "p.fbproject", listed,
        "--in", str(missing), "--res-type", "0x063994C5",
    )
    assert accepted_res["ok"] is False
    assert "input not found" in accepted_res["error"], accepted_res

    for bad in ("content/ui/fonts/*", "content/ui/fonts/../evil", "content/ui/fonts//x", "/content/ui/fonts/x"):
        refused = run("import-res", "p.fbproject", bad, "--in", str(missing), "--res-type", "0x063994C5")
        assert refused["ok"] is False
        assert any(word in refused["error"] for word in ("wildcards", "unsafe", "relative", "allow-listed")), refused

    refused_cas = run("import-cas", "p.fbproject", listed, "--in", str(missing))
    assert refused_cas["ok"] is False
    assert "allow-listed original-identity path" in refused_cas["error"]
    accepted_cas = run(
        "import-cas", "--allow-original-file", str(allow), "p.fbproject", listed, "--in", str(missing)
    )
    assert accepted_cas["ok"] is False
    assert "input not found" in accepted_cas["error"], accepted_cas

    sibling = run(
        "import-cas", "--allow-original-file", str(allow), "p.fbproject", other, "--in", str(missing)
    )
    assert sibling["ok"] is False
    assert "allow-listed original-identity path" in sibling["error"]

    guid = "1eab2fd6-c7d4-71eb-3903-54276e5973ec"
    chunk = run(
        "import-cas", "--allow-original-file", str(allow), "p.fbproject",
        f"{listed}#chunk:{guid}", "--in", str(missing), "--kind", "chunk",
    )
    assert chunk["ok"] is False
    assert "input not found" in chunk["error"], chunk

    bad_cas = tmp_path / "bad.casrecord"
    bad_cas.write_bytes(b"\x00\x00\x02\x16\x11\x70\x01\x3f")
    malformed = run(
        "import-cas", "--allow-original-file", str(allow), "p.fbproject", listed,
        "--in", str(bad_cas), "--kind", "ebx",
    )
    assert malformed["ok"] is False
    assert "truncated CAS block data" in malformed["error"], malformed


def test_harness_py_converts_res_clone_staged_in_and_in_sha256(fake_wslpath):
    """Audit-cp F1: res-clone --in is a path option and --in-sha256 a value option."""
    assert "--in" in harness.PATH_OPTIONS
    assert "--in-sha256" in harness.VALUE_OPTIONS
    assert "--in-sha256" not in harness.PATH_OPTIONS
    sha = "ab" * 32
    out = harness.convert_args([
        "res-clone", "/b/pres.fbproject", "content/ui/fonts/nordtmedium",
        "content/ui/fonts/cbsbold_cbs", "--zero-meta", "--register-font",
        "--in", "/b/work/staged/cbs/font_ttf/cbsbold.bin",
        "--in-sha256", sha, "--allow-original-file", "/b/allow.txt",
    ])
    assert out == [
        "res-clone", "W:\\b\\pres.fbproject", "content/ui/fonts/nordtmedium",
        "content/ui/fonts/cbsbold_cbs", "--zero-meta", "--register-font",
        "--in", "W:\\b\\work\\staged\\cbs\\font_ttf\\cbsbold.bin",
        "--in-sha256", sha, "--allow-original-file", "W:\\b\\allow.txt",
    ]
    assert fake_wslpath == ["/b/pres.fbproject", "/b/work/staged/cbs/font_ttf/cbsbold.bin",
                            "/b/allow.txt"]


def test_mmc_harness_res_clone_keeps_font_chain_and_carries_staged_bytes():
    """Audit-cp F1/F7: res-clone --in/--in-sha256 keeps the EBX/RES chain; import-res keeps meta."""
    src = MMC_CS.read_text(encoding="utf-8")
    assert "res-clone <project.fbproject> <source-ebx> <mu/presentation/dest|mu/research/dest>" in src
    assert "[--zero-meta] [--register-font] [--in FILE] [--in-sha256 HEX]" in src
    m_clone = re.search(
        r"static JObj CloneWithResource\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL
    )
    assert m_clone is not None
    clone_body = m_clone.group("body")
    assert "string inPath, string inSha256" in m_clone.group(0)
    assert "Payload_from_in_fake" not in clone_body
    assert "ValidateResPayload(srcRes.ResType, payload, destination)" in clone_body
    assert "--in-sha256 mismatch for" in clone_body
    assert "payloadFromIn = true" in clone_body
    assert "VerifyResReadback(newRid, resName, srcRes.ResType, payload, res.ResMeta, Sha256(payload))" in clone_body

    m_res = re.search(r"static JObj ImportRes\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_res is not None
    res_body = m_res.group("body")
    assert "metaOverride" in res_body
    assert "metaOverride ?? (existing.ResMeta != null && existing.ResMeta.Length > 0 ? existing.ResMeta : new byte[16])" in res_body
    assert res_body.index("metaOverride ?? (existing.ResMeta") < res_body.index("Boot.Am.ModifyRes(rid, payload, meta)")


def test_mmc_harness_import_cas_chunk_requires_owner_graph_reference():
    """Audit-cp F5: chunk GUID must be referenced by the owner EBX graph before ModifyChunk."""
    src = MMC_CS.read_text(encoding="utf-8")
    assert "static bool EbxGraphContainsGuid(object root, Guid target)" in src
    assert "if (value is Guid)" in src
    assert "new Guid(bytes) == target" in src
    m_cas = re.search(r"static JObj ImportCas\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_cas is not None
    body = m_cas.group("body")
    check = body.index("EbxGraphContainsGuid(ownerAsset.RootObject, chunkGuid)")
    modify = body.index("Boot.Am.ModifyChunk(chunkGuid")
    assert check < modify
    assert "is not referenced by owner" in body


def test_mmc_harness_unblocks_3495249_sdk_descriptors_and_patches_ebxd_guids():
    """M-5959: RegisterMissingSdkDescriptors unblocks ThemeType/ScoreHud EbxWriterRiff.GetClass(Guid),
    Projects.Open/Save repair EbxReaderV2.std, and RawRiffEbx.PatchCloneIdentity falls back to EBXD."""
    src = MMC_CS.read_text(encoding="utf-8")
    assert "EnsureSharedTypeDescriptorsLoaded()" in src
    assert "RegisterMissingSdkDescriptors()" in src
    assert "TypeInfoGuidAttribute" in src
    assert "newCls.Index = idx;" in src
    assert "newCls.Alignment = sdkType.IsEnum ? (byte)0 : meta.Alignment;" in src
    assert "newCls.Size = sdkType.IsEnum ? (ushort)0 : meta.Size;" in src

    m_open = re.search(r"internal static Frosty\.Core\.FrostyProject Open\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_open is not None and "EbxWriterUnblock.EnsureTypeTablesRepaired();" in m_open.group("body")
    m_save = re.search(r"internal static void Save\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_save is not None and "EbxWriterUnblock.EnsureTypeTablesRepaired();" in m_save.group("body")

    m_patch = re.search(r"internal static byte\[\] PatchCloneIdentity\([^)]*\)\s*\{(?P<body>.*?)\n        \}", src, re.DOTALL)
    assert m_patch is not None
    patch_body = m_patch.group("body")
    assert "ebxd.DataOffset, ebxd.Size" in patch_body
    assert "expected 1 exported ClassGuid" in patch_body


def test_real_harness_ebx_clone_unblocks_3495249_presentation_templates(
    real_harness_exe: Path, tmp_path: Path
):
    """M-5959 real-binary regression: ScoreHud_MH/TN/SN/FOX, ScoreHud_Flag_MH, watermark, and BottomlineTickerController."""
    def run(*argv: str) -> dict:
        reason = _game_running_skip_reason()
        if reason:
            _loud_skip(reason)
        proc = subprocess.run(
            [str(real_harness_exe), *argv], capture_output=True, text=True, timeout=180
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
        assert lines, f"no JSON from {argv}: {proc.stdout!r} {proc.stderr[-400:]!r}"
        payload = json.loads(lines[-1])
        assert proc.returncode == 0 and payload.get("ok") is True, payload
        return payload

    diag = run("ebx-diag", "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_Flag_MH")
    assert diag["verdict"] == "UNBLOCKED"
    assert diag["unblock_probe"]["unblocked"] is True

    proj = _windows_path(tmp_path / "ebx_clone_regression.fbproject")
    targets = [
        ("UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_Flag_MH",
         "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_flag_mh_cbs"),
        ("ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
         "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh"),
        ("ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
         "mu/presentation/fox/scorehud/scorehud_mh_fox"),
        ("ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_tn",
         "mu/presentation/tnf/scorebug/scorehud_tn"),
        ("ui/screen/ingame/scorehud/eatheme/customhud/sundaynight/scorehud_sn",
         "mu/presentation/snf/scorebug/scorehud_sn"),
        ("presentation/banners/screens/maddenhero/networkbugwatermarkbannerwidget_mh",
         "mu/presentation/cbs/watermark/networkbugwatermarkbannerwidget_cbs"),
        ("content/ui/BottomlineTicker/BottomlineTickerController",
         "mu/presentation/cbs/ticker/bottomlineticker_supersimobserver_shared"),
        ("UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/ScoreHud_Flag_MN",
         "mu/research/regression/scorehud_flag_mn"),
    ]
    for src_asset, dst_asset in targets:
        res = run("ebx-clone", proj, src_asset, dst_asset)
        assert res["file_guid"] != res["source_file_guid"]
        assert res["object_count"] > 0

    out_mod = _windows_path(tmp_path / "ebx_clone_regression.fbmod")
    exp = run(
        "export-mod", proj, out_mod,
        "--title", "MuHarnessEbxRegression", "--author", "Mu", "--version", "1.0",
        "--category", "UI", "--description", "Regression",
    )
    assert exp["bytes"] > 0 and exp["modified_assets"] == len(targets)
