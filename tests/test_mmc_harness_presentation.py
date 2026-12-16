"""Wave-0 presentation harness evidence: the real C# build, and `harness.py`'s own contract.

M-2153 H1/H3: the old file asserted the prints of a Python **fake** harness, so the suite
stayed green while `MmcHarness.cs` did not compile (CS0136 at :3793). Evidence now comes from
the real thing:

- `test_mmc_harness_compiles_to_a_scratch_output` runs `bash tools/mmc_harness/build.sh` with
  `MU_MMC_HARNESS_OUT` at a Windows-local scratch folder, so the installed
  `C:\\Madden27Modding\\MuHarness\\MmcHarness.exe` is never written (M-2153 M2). It skips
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

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import warnings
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
    interop and the installed `MuHarness\\MmcHarness.exe` is never written (M2).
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
    installed = Path("/mnt/c/Madden27Modding/MuHarness/MmcHarness.exe")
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

    # hud-conference-route checks its variant before it boots the game, so these are cheap.
    # Without the allow-list the original EA path is refused by the prefix rule.
    refused = run("hud-conference-route", "p.fbproject", listed, "notanint")
    assert refused["ok"] is False
    assert "allow-listed original-identity path" in refused["error"]

    # With the explicit list the same path passes the prefix rule and fails later (bad IDs).
    accepted = run(
        "hud-conference-route", "--allow-original-file", str(allow), "p.fbproject", listed, "notanint"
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
