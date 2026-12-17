"""tools/mod_builder/harness.py against a fake MmcHarness (a Python script printing JSON).

Offline: nothing here runs the real harness or touches the game. The last section pins the
duplicate-face and export-mesh JSON contract and its argument rules for the facescan build runner;
the C# itself is checked by building it (tools/mmc_harness/build.sh), never executed here.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_harness():
    try:
        from tools.mod_builder import harness  # type: ignore
        return harness
    except ImportError:
        # The package __init__ arrives with another unit; load the module by file path.
        spec = importlib.util.spec_from_file_location("mu_harness", ROOT / "tools" / "mod_builder" / "harness.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


harness = _load_harness()


FAKE = textwrap.dedent("""\
    #!{python}
    import json, os, sys, time
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_MODE", "ok")
    sys.stderr.write("fake harness log line\\n")
    if mode == "ok":
        print("[native noise without braces]")
        print(json.dumps({{"ok": True, "argv": args, "cwd": os.getcwd()}}))
    elif mode == "noisy_prefix":
        print("[Using DirectCompute]" + json.dumps({{"ok": True, "argv": args}}))
    elif mode == "error":
        print(json.dumps({{"ok": False, "error": "no ebx asset named x"}}))
        sys.exit(1)
    elif mode == "ok_but_exit":
        print(json.dumps({{"ok": True}}))
        sys.exit(3)
    elif mode == "garbage":
        print("not json at all")
    elif mode == "sleep":
        time.sleep(30)
        print(json.dumps({{"ok": True}}))
""")


@pytest.fixture
def fake_exe(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "MmcHarness.exe"
    exe.parent.mkdir()
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("MU_MMC_HARNESS", str(exe))
    monkeypatch.setenv("FAKE_MODE", "ok")
    return exe


@pytest.fixture
def fake_wslpath(monkeypatch):
    """Deterministic path conversion: /x/y -> W:\\x\\y (records what was converted)."""
    seen = []

    def conv(p):
        s = os.fspath(p)
        seen.append(s)
        if harness._looks_windows(s):
            return s
        return "W:" + str(Path(s).absolute()).replace("/", "\\")

    monkeypatch.setattr(harness, "to_windows_path", conv)
    return seen


# ---------------------------------------------------------------- path conversion

def test_convert_args_converts_only_path_positions(fake_wslpath):
    asset = "contentshared/football/playart/textures/linecolors/playartlinecolor_firstdownline"
    out = harness.convert_args(["import-texture", "/b/p.fbproject", asset, "/b/in.dds"])
    assert out == ["import-texture", "W:\\b\\p.fbproject", asset, "W:\\b\\in.dds"]

    out = harness.convert_args(["export-texture", asset, "/b/out.png", "--project", "/b/p.fbproject"])
    assert out == ["export-texture", asset, "W:\\b\\out.png", "--project", "W:\\b\\p.fbproject"]

    out = harness.convert_args(["export-res", "DA6752E4F657A705", "/b/resource.bin"])
    assert out == ["export-res", "DA6752E4F657A705", "W:\\b\\resource.bin"]

    legacy = "common/ui/node_fe/mainmenu/corenode.ast"
    out = harness.convert_args(["export-legacy", legacy, "/b/corenode.ast"])
    assert out == ["export-legacy", legacy, "W:\\b\\corenode.ast"]

    out = harness.convert_args(["import-legacy", "/b/p.fbproject", legacy, "/b/corenode.ast"])
    assert out == ["import-legacy", "W:\\b\\p.fbproject", legacy, "W:\\b\\corenode.ast"]

    out = harness.convert_args(["ebx-set", "/b/p.fbproject", "a/b", "Field.x", "#FF69B4"])
    assert out == ["ebx-set", "W:\\b\\p.fbproject", "a/b", "Field.x", "#FF69B4"]

    out = harness.convert_args(["ebx-set-batch", "/b/p.fbproject", "/b/work/ebx_ops_1.tsv"])
    assert out == ["ebx-set-batch", "W:\\b\\p.fbproject", "W:\\b\\work\\ebx_ops_1.tsv"]


@pytest.mark.parametrize("command,rest", [
    ("ebx-clone", ["UI/Screen/ScoreHud", "mu/research/presentation/ScoreHud"]),
    ("hud-away-probe", ["mu/research/presentation/ScoreHud", "2,3,4,5,8,9,10,12,17,18,22,23,25,29,30,32"]),
    ("hud-away-probe", ["mu/research/presentation/ScoreHud", "2,3,4,5,8,9,10,12,17,18,22,23,25,29,30,32", "--rebuild"]),
])
def test_research_commands_convert_only_project_path(fake_wslpath, command, rest):
    args = [command, "/b/probe.fbproject", *rest]
    assert harness.convert_args(args) == [command, "W:\\b\\probe.fbproject", *rest]
    assert fake_wslpath == ["/b/probe.fbproject"]


def test_convert_args_option_values_are_not_positional(fake_wslpath):
    out = harness.convert_args(["export-mod", "/b/p.fbproject", "--title", "/not/a/path", "/b/Mu_X.fbmod",
                                "--author", "JR (Project Mu)", "--version", "1.0"])
    assert out == ["export-mod", "W:\\b\\p.fbproject", "--title", "/not/a/path", "W:\\b\\Mu_X.fbmod",
                   "--author", "JR (Project Mu)", "--version", "1.0"]
    out = harness.convert_args(["find", "/footballcharacter/*jaguars*", "--kind", "ebx", "--limit", 5])
    assert out == ["find", "/footballcharacter/*jaguars*", "--kind", "ebx", "--limit", "5"]


def test_convert_args_pathlike_anywhere(fake_wslpath):
    out = harness.convert_args(["find", Path("/x/y")])
    assert out == ["find", "W:\\x\\y"]


def test_windows_paths_pass_through():
    assert harness.to_windows_path(r"C:\Madden27Modding\x.png") == r"C:\Madden27Modding\x.png"
    assert harness.to_windows_path(r"\\wsl.localhost\Ubuntu\home\x") == r"\\wsl.localhost\Ubuntu\home\x"


@pytest.mark.skipif(shutil.which("wslpath") is None, reason="needs WSL's wslpath")
def test_real_wslpath_handles_missing_files(tmp_path):
    target = tmp_path / "not_yet" / "out.png"
    win = harness.to_windows_path(target)
    parent = harness.to_windows_path(tmp_path)
    assert win == parent.rstrip("\\") + "\\not_yet\\out.png"


# ---------------------------------------------------------------- run

def test_run_ok_returns_json_and_converts_paths(fake_exe, fake_wslpath):
    r = harness.run(["export-texture", "some/asset", "/tmp/out.png"])
    assert r["ok"] is True
    assert r["argv"] == ["export-texture", "some/asset", "W:\\tmp\\out.png"]
    assert Path(r["cwd"]).resolve() == fake_exe.parent.resolve()


def test_run_tolerates_native_prefix(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "noisy_prefix")
    r = harness.run(["info"])
    assert r == {"ok": True, "argv": ["info"]}


def test_run_ok_false_raises_with_message(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "error")
    with pytest.raises(harness.HarnessError) as ei:
        harness.run(["ebx-dump", "x", "C:\\o.json"])
    assert "no ebx asset named x" in str(ei.value)
    assert ei.value.result == {"ok": False, "error": "no ebx asset named x"}
    assert "fake harness log line" in ei.value.stderr


def test_run_nonzero_exit_raises_even_if_ok(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "ok_but_exit")
    with pytest.raises(harness.HarnessError, match="exited 3"):
        harness.run(["info"])


def test_run_non_json_raises(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "garbage")
    with pytest.raises(harness.HarnessError, match="no JSON"):
        harness.run(["info"])


def test_run_timeout_raises(fake_exe, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    with pytest.raises(harness.HarnessError, match="timed out"):
        harness.run(["info"], timeout=1)


def test_run_missing_exe_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_MMC_HARNESS", str(tmp_path / "nope" / "MmcHarness.exe"))
    with pytest.raises(harness.HarnessError, match="not found"):
        harness.run(["info"])


def test_default_exe_path(monkeypatch):
    monkeypatch.delenv("MU_MMC_HARNESS", raising=False)
    assert harness.harness_path() == "/mnt/c/Madden27Modding/MuHarness/bin/MmcHarness.exe"


def test_harness_module_is_self_contained():
    src = (ROOT / "tools" / "mod_builder" / "harness.py").read_text()
    assert "from tools.mod_builder" not in src and "from ." not in src
    for banned in ("FrostyModCryptor", "FrostyModKeyProvider", "GetResourceData"):
        cs = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
        # Only the warning comment may name them; no code calls them.
        code = "\n".join(ln for ln in cs.splitlines() if not ln.lstrip().startswith("//"))
        assert banned not in code


# ---------------------------------------------------------------- windowless launch (M-5163)

def test_build_sh_compiles_a_gui_subsystem_exe_and_hides_csc():
    """M-5163: /target:winexe gives MmcHarness.exe no console window per call; csc.exe itself
    (a console exe) runs through the hidden wscript launcher rather than a bare WSL interop run."""
    src = (ROOT / "tools" / "mmc_harness" / "build.sh").read_text()
    assert "/target:winexe" in src
    assert "/target:exe" not in src
    assert "win_hidden.py" in src
    # M-5198 F6: the fallback comment no longer claims a missing Windows temp still works.
    assert "if python3/Windows temp is unavailable the direct csc fallback" not in src
    assert "direct csc fallback below runs only when python3 or" in src
    helper = ROOT / "tools" / "mmc_harness" / "win_hidden.py"
    assert helper.is_file()
    hsrc = helper.read_text()
    assert "wscript.exe" in hsrc and "WScript.Shell" in hsrc
    assert "window style 0" in hsrc or "Run(command, 0, True)" in hsrc
    # The compiler line keeps x64, C# 5 and the outside-repo output default.
    assert '/out:$out_win\\\\MmcHarness.exe' in src
    assert 'MU_MMC_HARNESS_OUT:-C:\\\\Madden27Modding\\\\MuHarness\\\\bin' in src
    assert 'MU_MMC_HARNESS_OUT:-C:\\\\Madden27Modding\\\\MuHarness}' not in src


_FAKE_WSCRIPT = """#!/usr/bin/env python3
import os, pathlib, sys, time
args = sys.argv[1:]
cmd_wsl = pathlib.Path(args[-1].replace("\\\\", "/"))
tmp = cmd_wsl.parent
capture = os.environ.get("FAKE_WSCRIPT_CAPTURE")
if capture:
    pathlib.Path(capture).write_bytes(cmd_wsl.read_bytes())
record = os.environ.get("FAKE_WSCRIPT_DIR_RECORD")
if record:
    pathlib.Path(record).write_text(str(tmp))
if os.environ.get("FAKE_WSCRIPT_SLEEP"):
    time.sleep(float(os.environ["FAKE_WSCRIPT_SLEEP"]))
(tmp / "stdout.txt").write_bytes(os.environ.get("FAKE_WSCRIPT_STDOUT", "").encode())
(tmp / "stderr.txt").write_bytes(os.environ.get("FAKE_WSCRIPT_STDERR", "").encode())
sys.exit(int(os.environ.get("FAKE_WSCRIPT_RC", "0")))
"""


@pytest.fixture
def fake_wscript_env(tmp_path, monkeypatch):
    from tools.mmc_harness import win_hidden

    script = tmp_path / "fake_wscript.py"
    script.write_text(_FAKE_WSCRIPT, encoding="utf-8")
    script.chmod(0o755)
    public = tmp_path / "public"
    public.mkdir()
    monkeypatch.setenv("MU_WSCRIPT", str(script))
    monkeypatch.delenv("MU_WIN_TEMP", raising=False)
    monkeypatch.delenv("MU_WIN_HIDDEN_TEMP", raising=False)
    monkeypatch.setattr(win_hidden, "WIN_PUBLIC_TEMP", str(public))
    monkeypatch.setattr(win_hidden, "WIN_WINDOWS_TEMP", str(tmp_path / "wintemp"))
    monkeypatch.setattr(win_hidden, "_to_windows_path", lambda path: str(path))
    return win_hidden, public


def test_hidden_run_refuses_cmd_metacharacters_and_non_ascii(fake_wscript_env, monkeypatch):
    """M-5198 F2: cmd.exe metacharacters, %VAR% expansion and non-ASCII are refused, not injected."""
    win_hidden, public = fake_wscript_env
    monkeypatch.setenv("FAKE_WSCRIPT_CAPTURE", str(public / "captured.cmd"))
    for bad in ("a&calc.exe", "x|y", "a>b", "a<b", "a^b", "100%PATH%", 'say"hi', "Jérôme"):
        with pytest.raises(ValueError, match="refuses cmd-unsafe or non-ASCII"):
            win_hidden.hidden_run(["C:\\Tools\\echoargs.exe", bad])
    with pytest.raises(ValueError, match="refuses cmd-unsafe or non-ASCII"):
        win_hidden.hidden_run(["C:\\Tools\\echoargs.exe", "ok"], cwd="C:\\Tools&Co")
    assert not list(public.glob("mu-win-hidden-*"))


def test_hidden_run_quotes_args_returns_rc_and_cleans_up(fake_wscript_env, tmp_path, monkeypatch):
    """M-5198 F2/F3/F4: a safe argument with a space is quoted in the .cmd; rc/stdout/stderr pass."""
    win_hidden, public = fake_wscript_env
    capture = tmp_path / "captured.cmd"
    record = tmp_path / "tmpdir.txt"
    monkeypatch.setenv("FAKE_WSCRIPT_CAPTURE", str(capture))
    monkeypatch.setenv("FAKE_WSCRIPT_DIR_RECORD", str(record))
    monkeypatch.setenv("FAKE_WSCRIPT_STDOUT", "hello\r\n")
    monkeypatch.setenv("FAKE_WSCRIPT_STDERR", "oops\r\n")
    monkeypatch.setenv("FAKE_WSCRIPT_RC", "3")
    proc = win_hidden.hidden_run(["C:\\Tools\\echoargs.exe", "with space", "plain"], timeout=5)
    assert proc.returncode == 3
    assert proc.stdout == "hello\n" and proc.stderr == "oops\n"
    cmd = capture.read_text(encoding="ascii")
    assert '"with space"' in cmd and "plain" in cmd
    assert not Path(record.read_text()).exists()


def test_hidden_run_timeout_cleans_up_and_sweeps_stale_temp_dirs(fake_wscript_env, tmp_path, monkeypatch):
    """M-5198 F3: a timeout propagates and the temp dir is removed; stale dirs are swept."""
    win_hidden, public = fake_wscript_env
    record = tmp_path / "tmpdir.txt"
    monkeypatch.setenv("FAKE_WSCRIPT_DIR_RECORD", str(record))
    monkeypatch.setenv("FAKE_WSCRIPT_SLEEP", "5")
    with pytest.raises(win_hidden.subprocess.TimeoutExpired):
        win_hidden.hidden_run(["C:\\Tools\\sleep.exe"], timeout=0.2)
    assert not Path(record.read_text()).exists()

    stale = public / "mu-win-hidden-stale"
    stale.mkdir()
    old = time.time() - 7200
    os.utime(stale, (old, old))
    fresh = public / "mu-win-hidden-fresh"
    fresh.mkdir()
    monkeypatch.delenv("FAKE_WSCRIPT_SLEEP", raising=False)
    monkeypatch.setenv("FAKE_WSCRIPT_RC", "0")
    win_hidden.hidden_run(["C:\\Tools\\echoargs.exe"], timeout=5)
    assert not stale.exists() and fresh.exists()


def test_temp_override_windows_form_is_converted_and_unusable_override_raises(
        fake_wscript_env, tmp_path, monkeypatch):
    """M-5198 F5: MU_WIN_TEMP in Windows form converts via wslpath -u; a WSL-native path is refused."""
    win_hidden, _public = fake_wscript_env
    win_temp = tmp_path / "win_temp"
    win_temp.mkdir()
    monkeypatch.setenv("MU_WIN_TEMP", "C:\\MuTemp")
    monkeypatch.setattr(win_hidden.shutil, "which", lambda name: "/usr/bin/wslpath" if name == "wslpath" else None)

    def fake_run(argv, **kwargs):
        if len(argv) >= 2 and argv[-2:] == ["-u", "C:\\MuTemp"]:
            return win_hidden.subprocess.CompletedProcess(argv, 0, f"{win_temp}\n", "")
        if len(argv) >= 2 and argv[-2:] == ["-w", str(win_temp)]:
            return win_hidden.subprocess.CompletedProcess(argv, 0, "C:\\MuTemp\n", "")
        raise AssertionError(argv)

    def to_windows(path):
        s = str(path)
        if s == str(win_temp):
            return "C:\\MuTemp"
        if s.startswith("/tmp"):
            return "\\\\wsl.localhost\\Ubuntu" + s.replace("/", "\\")
        return s

    monkeypatch.setattr(win_hidden, "_to_windows_path", to_windows)
    monkeypatch.setattr(win_hidden.subprocess, "run", fake_run)
    assert win_hidden.windows_temp_base() == win_temp

    monkeypatch.setenv("MU_WIN_TEMP", "/tmp")

    def fake_run_wsl_native(argv, **kwargs):
        if len(argv) >= 2 and argv[-2] == "-w":
            return win_hidden.subprocess.CompletedProcess(argv, 0, "\\\\wsl.localhost\\Ubuntu\\tmp\n", "")
        raise AssertionError(argv)

    monkeypatch.setattr(win_hidden.subprocess, "run", fake_run_wsl_native)
    with pytest.raises(RuntimeError, match="not a Windows-local folder"):
        win_hidden.windows_temp_base()

    monkeypatch.setenv("MU_WIN_TEMP", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="is not a directory"):
        win_hidden.windows_temp_base()


def test_mmc_harness_keeps_the_hidden_wpf_application_without_showing_a_window():
    """M-5163: the GUI-subsystem target must keep the hidden WPF Application/MainWindow setup
    editor code relies on, and must never actually show a window."""
    cs = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
    for needle in (
        "new System.Windows.Application()",
        "ShutdownMode.OnExplicitShutdown",
        "ShowInTaskbar = false",
        "WindowStyle.None",
        "wpfApp.MainWindow = hidden;",
    ):
        assert needle in cs
    assert re.search(r"\bhidden\.Show(?:Dialog)?\s*\(", cs) is None
    # The one-JSON-object stdout / stderr-log split stays in place.
    assert "Console.OpenStandardOutput()" in cs
    assert "Console.SetOut(Console.Error)" in cs
    assert "SetStdHandle(-11, GetStdHandle(-12))" in cs


def test_run_uses_redirected_pipes_without_a_shell(fake_exe, fake_wslpath, monkeypatch):
    """The wrapper runs the GUI-subsystem exe directly with captured pipes, so no console is
    allocated and stdout JSON / stderr / exit status still pass through the subprocess contract."""
    seen = {}
    real_run = harness.subprocess.run

    def spy(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["kwargs"] = dict(kwargs)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(harness.subprocess, "run", spy)
    result = harness.run(["info"])
    assert result["ok"] is True
    assert seen["argv"][0] == str(fake_exe)
    assert seen["kwargs"]["capture_output"] is True
    assert seen["kwargs"]["text"] is True
    assert seen["kwargs"].get("shell", False) is False
    assert Path(seen["kwargs"]["cwd"]).resolve() == fake_exe.parent.resolve()


# ---------------------------------------------------------------- duplicate-face / export-mesh

MMC = ROOT / "tools" / "mmc_harness" / "MmcHarness.cs"
FACE = "content/characters/player/players/f/folesnick_11214"

# Mirrors the argument rules and payload shape documented in tools/mmc_harness/README.md: the
# command validates before it boots, the duplicate's folder is the new name lowercased, and a
# resource list carries the duplicate's MeshSet, its colour texture and the merged playerhead_brt.
FAKE_FACE = '''#!PYTHON
import json, os, re, sys

argv = sys.argv[1:]


def out(obj, code=0):
    print(json.dumps(obj))
    sys.exit(code)


if not argv:
    out({"ok": False, "error": "usage: MmcHarness <command> ..."}, 1)

cmd, rest = argv[0], argv[1:]
opts, flags, pos = {}, set(), []
i = 0
while i < len(rest):
    a = rest[i]
    if a in ("--single-lod", "--raw", "--legacy"):
        flags.add(a)
        i += 1
    elif a.startswith("--"):
        if i + 1 >= len(rest):
            out({"ok": False, "error": "missing value for " + a}, 1)
        opts[a[2:]] = rest[i + 1]
        i += 2
    else:
        pos.append(a)
        i += 1

if cmd == "duplicate-face":
    if len(pos) != 3:
        out({"ok": False, "error": "expected 3 argument(s): duplicate-face <project> <source-head-folder> <LastFirst_N>"}, 1)
    project, source, name = pos
    if not re.match(r"^[A-Za-z]+_[0-9]+$", name):
        out({"ok": False, "error": "new name must be letters, an underscore and digits (the LastFirst_<n> shape, e.g. ManningArch_12001), not '" + name + "'"}, 1)
    if "nosuchhead" in source:
        out({"ok": False, "error": "source face not found: " + source}, 1)
    base = name.lower()
    folder = "content/characters/player/players/" + base[0] + "/" + base
    out({"ok": True,
         "source": "content/characters/player/players/f/folesnick_11214",
         "new_asset": base, "folder": folder,
         "resources": [
             {"type": "MeshAsset", "name": folder + "/" + base + "_mesh"},
             {"type": "Texture", "name": folder + "/" + base + "_color"},
             {"type": "Texture", "name": folder + "/" + base + "_normal"},
             {"type": "MeshSet", "name": folder + "/" + base + "_mesh"},
             {"type": "BundleRefTable", "name": "content/common/logic/bundlereftables/playerhead_brt"}],
         "resource_count": 5, "brt_updated": True, "sbd_updated": False,
         "sbd_note": "no MeshSetAssetEntry for the duplicate",
         "references_rewritten": 7, "pointers_rewritten": 4, "strings_rewritten": 3,
         "resources_copied": 3,
         "project": project, "modified_assets": 21})

if cmd == "export-mesh":
    if len(pos) != 2:
        out({"ok": False, "error": "expected 2 argument(s): export-mesh <mesh-asset> <out.fbx>"}, 1)
    asset, dest = pos
    if not dest.lower().endswith(".fbx"):
        out({"ok": False, "error": "export-mesh writes .fbx, not " + os.path.splitext(dest)[1]}, 1)
    if not asset.endswith("_mesh"):
        out({"ok": False, "error": asset + " is a TextureAsset, not a mesh"}, 1)
    raw_version = opts.get("version", "2012").replace("FBX", "").strip("_ ")
    if not raw_version.isdigit() or not (2012 <= int(raw_version) <= 2017):
        out({"ok": False, "error": "--version must be 2012..2017 (the plugin's FBX_2012..FBX_2017), not '"
             + opts.get("version", "") + "'"}, 1)
    raw_units = opts.get("units", "centimeters")
    units = {"centimeters": "Centimeters", "cm": "Centimeters",
             "millimeters": "Millimeters", "meters": "Meters"}.get(raw_units.lower())
    if units is None:
        out({"ok": False, "error": "--units must be millimeters, centimeters, meters or kilometers, not '"
             + raw_units + "'"}, 1)
    version = "FBX_" + raw_version
    out({"ok": True, "asset": asset, "out": dest, "bytes": 20480,
         "single_lod": "--single-lod" in flags,
         "version": version, "units": units,
         "skeleton": opts.get("skeleton", ""), "file_type": "binary",
         "flatten_hierarchy": True})

out({"ok": False, "error": "unknown command '" + cmd + "'"}, 1)
'''


@pytest.fixture
def fake_face_exe(tmp_path, monkeypatch, fake_wslpath):
    exe = tmp_path / "bin" / "MmcHarness.exe"
    exe.parent.mkdir()
    exe.write_text(FAKE_FACE.replace("#!PYTHON", "#!" + sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("MU_MMC_HARNESS", str(exe))
    return exe


def test_duplicate_face_contract(fake_face_exe):
    r = harness.run(["duplicate-face", "/b/faces.fbproject", FACE, "ManningArch_12001"])
    assert r["ok"] is True
    assert r["source"].endswith("/folesnick_11214")
    assert r["new_asset"] == "manningarch_12001"
    assert r["folder"] == "content/characters/player/players/m/manningarch_12001"
    assert r["folder"].endswith("/" + r["new_asset"])
    found = {(x["type"], x["name"]) for x in r["resources"]}
    assert ("MeshSet", r["folder"] + "/manningarch_12001_mesh") in found
    assert ("Texture", r["folder"] + "/manningarch_12001_color") in found
    assert ("BundleRefTable", "content/common/logic/bundlereftables/playerhead_brt") in found
    assert r["brt_updated"] is True
    assert r["sbd_updated"] in (True, False)
    assert isinstance(r["references_rewritten"], int) and r["references_rewritten"] >= 0
    assert isinstance(r["resource_count"], int)


@pytest.mark.parametrize("name", ["ManningArch", "Manning_Arch", "ManningArch_", "ManningArch_12a",
                                  "Manning-Arch_12001", "Manning Arch_1", "12001", ""])
def test_duplicate_face_refuses_a_bad_name(fake_face_exe, name):
    with pytest.raises(harness.HarnessError) as ei:
        harness.run(["duplicate-face", "/b/faces.fbproject", FACE, name])
    assert "new name must be letters" in str(ei.value)


def test_duplicate_face_refuses_an_unknown_source(fake_face_exe):
    with pytest.raises(harness.HarnessError, match="source face not found"):
        harness.run(["duplicate-face", "/b/faces.fbproject", FACE + "_nosuchhead", "ManningArch_1"])


def test_duplicate_face_needs_three_arguments(fake_face_exe):
    with pytest.raises(harness.HarnessError, match="expected 3 argument"):
        harness.run(["duplicate-face", "/b/faces.fbproject", FACE])


def test_export_mesh_contract(fake_face_exe):
    r = harness.run(["export-mesh", FACE + "/folesnick_11214_mesh", "/b/head.fbx"])
    assert r["ok"] is True
    assert r["asset"].endswith("_mesh")
    assert r["out"].endswith(".fbx")
    assert r["bytes"] > 0
    assert r["single_lod"] is False
    # The plugin's own option spelling, not the CLI spelling: FBX_2012 / Centimeters.
    assert r["version"] == "FBX_2012" and r["units"] == "Centimeters"
    assert r["flatten_hierarchy"] is True


def test_export_mesh_flags_and_options(fake_face_exe):
    r = harness.run(["export-mesh", FACE + "/folesnick_11214_mesh", "/b/head.fbx", "--single-lod",
                     "--version", "2014", "--units", "centimeters", "--skeleton", "HeadSkeleton"])
    assert r["single_lod"] is True
    assert r["version"] == "FBX_2014"
    assert r["units"] == "Centimeters"
    assert r["skeleton"] == "HeadSkeleton"


def test_export_mesh_refuses_a_non_fbx_output(fake_face_exe):
    with pytest.raises(harness.HarnessError, match=r"writes \.fbx"):
        harness.run(["export-mesh", FACE + "/folesnick_11214_mesh", "/b/head.png"])


def test_export_mesh_refuses_a_non_mesh_asset(fake_face_exe):
    with pytest.raises(harness.HarnessError, match="not a mesh"):
        harness.run(["export-mesh", FACE + "/folesnick_11214_color", "/b/head.fbx"])


def test_export_mesh_needs_two_arguments(fake_face_exe):
    with pytest.raises(harness.HarnessError, match="expected 2 argument"):
        harness.run(["export-mesh", FACE + "/folesnick_11214_mesh"])


def test_export_mesh_refuses_a_bad_version_or_units(fake_face_exe):
    with pytest.raises(harness.HarnessError, match="2012..2017"):
        harness.run(["export-mesh", FACE + "/folesnick_11214_mesh", "/b/head.fbx", "--version", "2020"])
    with pytest.raises(harness.HarnessError, match="millimeters, centimeters"):
        harness.run(["export-mesh", FACE + "/folesnick_11214_mesh", "/b/head.fbx", "--units", "inches"])


def test_export_mesh_never_reports_ok_without_a_file():
    src = MMC.read_text()
    assert "FBXExporter wrote nothing" in src
    assert "wrote an empty file" in src
    assert "FileInfo(outPath).Length" in src


def test_the_face_commands_are_registered_with_the_documented_shape():
    src = MMC.read_text()
    assert "duplicate-face <project.fbproject> <source-head-folder> <LastFirst_N>" in src
    assert "export-mesh <mesh-asset> <out.fbx>" in src
    assert 'case "duplicate-face"' in src
    assert 'case "export-mesh"' in src
    assert '"--single-lod"' in src
    assert 'Regex("^[A-Za-z]+_[0-9]+$"' in src
    for member in ("DuplicateAsset", "DuplicateAssetExtension", "BundleRefTableResourceV2",
                   "DupeAsset", "LoadVariations", "UpdateSBDTextures",
                   "DuplicatePlayerFaceMenuExtension", "ExportFBX", "FBXExporter"):
        assert member in src


def test_the_live_call_uses_the_verified_plugin_objects():
    """The things the IL (2026-11-13 / 2026-11-28) says the calls need, so a refactor cannot quietly undo them."""
    src = MMC.read_text()
    # ExportFBX reads .Lods/.Type/.Lods[0].PartTransforms: it takes the MeshSet resource.
    assert "GetResAs" in src and "LoadMeshSet" in src
    # The exporter parses FBX_2012..FBX_2017 and Millimeters..Kilometers.
    assert '"FBX_"' in src and '"Centimeters"' in src and '"Millimeters"' in src
    # Direct per-type extension dispatch via TypeLibrary.IsSubClassOf (matching DuplicatePlayerFaceMenuExtension).
    assert "DuplicateAssetExtension" in src and "TypeLibrary.IsSubClassOf" in src
    # UpdateSBDTextures rewrites through the old-to-new asset Guid map on SkinnedMeshAsset entries only.
    assert "oldToNew" in src and "UpdateSBDTextures" in src and '"SkinnedMeshAsset"' in src
    # External pointers are repointed as well as name strings.
    assert "PointerRef" in src and "RootInstanceGuid" in src
    # ExportFBX receives a one-element MeshSet[] in loadedSets as its last argument.
    export_match = re.search(
        r'"ExportFBX",\s*9(?P<body>.*?)\n\s*catch\s*\([^)]*\)\s*\{\s*errors\.Add\(\(task',
        src,
        re.DOTALL,
    )
    assert export_match is not None
    export_block = export_match.group("body")
    assert re.search(r'\bArray\.CreateInstance\(\s*meshSetType\s*,\s*1\s*\)', export_block)
    assert re.search(r'\bloadedSets\.SetValue\(\s*meshSet\s*,\s*0\s*\)', export_block)
    assert re.search(r'\bPlugins\.Invoke\(\s*export\s*,[^;]*,\s*loadedSets\s*\)', export_block)


def test_duplicate_face_accepts_an_accessory_named_for_a_neighbouring_number():
    """M-1838: `abanikandaIsrael_22742_earrings_normal` sits in `abanikandaIsrael_22741/` and the
    exact-name prefix check refused the whole head. A resource belongs to the folder when it starts
    with the head's letters and then an optional `_<digits>`; a foreign name is still refused.

    The same rule in Python is `base_heads.head_leaf_parts`, covered on the real names in
    `tests/test_facescan_base_heads.py`; this pins the C# to the same shape, because the refusal the
    live build hit comes from here and cannot run offline.
    """
    src = MMC.read_text()
    suffix_match = re.search(
        r"static string Suffix\(string name, string folder, string baseName, string newBase, out string prefix\)\s*\{(?P<body>.*?)\n        \}",
        src,
        re.DOTALL,
    )
    assert suffix_match is not None, "FaceDuplicate.Suffix must take the leaf's real prefix"
    body = suffix_match.group("body")
    # It keys on the head's letters, not on the exact head name.
    assert "HeadLetters" in body and "HeadLeaf" in body
    assert "leaf.StartsWith(baseName" not in body
    # The prefix returned is what the leaf really starts with, so nested subpaths follow it.
    assert "prefix = parts.Groups[1].Value + parts.Groups[2].Value" in body
    assert "does not start with the head's name" in body and "not supported" in body
    # The leaf shape allows letters + an optional _<digits> + an optional _… suffix.
    assert re.search(
        r'Regex\(\"\^\(\[A-Za-z\]\+\)\(_\[0-9\]\+\)\?\(_\[A-Za-z_\]\[A-Za-z0-9_\]\*\)\?\$\"', src
    ), "the HeadLeaf pattern must accept an accessory's own number and still anchor the end"
    assert "Suffix(entry.Name, folder, baseName, newBase, out prefix)" in src
    assert "pairs.Add(new KeyValuePair<string, string>(baseName, newBase));" not in src


def _assert_source_root_read_before_duplicate(face_body: str) -> None:
    """Assert that FaceDuplicate snapshots the source asset's RootInstanceGuid BEFORE DuplicateEbx."""
    loop_match = re.search(
        r"foreach\s*\(\s*var\s+entry\s+in\s+srcEbx\s*\)\s*\{(?P<loop>.*?)\n            \}",
        face_body,
        re.DOTALL,
    )
    assert loop_match is not None, "could not find foreach (var entry in srcEbx) loop in FaceDuplicate"
    loop = loop_match.group("loop")

    old_asset_m = re.search(r"var\s+oldAsset\s*=\s*Boot\.Am\.GetEbx\(\s*entry\s*,\s*false\s*\)\s*;", loop)
    old_root_m = re.search(r"var\s+oldRootGuid\s*=\s*oldAsset\.RootInstanceGuid\s*;", loop)
    dup_m = re.search(r"DuplicateEbx\(\s*entry\s*,\s*target\s*\)", loop)
    assign_m = re.search(r"OldRootGuid\s*=\s*oldRootGuid\s*,", loop)

    assert old_asset_m is not None, "must load source asset before DuplicateEbx"
    assert old_root_m is not None, "must capture oldAsset.RootInstanceGuid into oldRootGuid"
    assert dup_m is not None, "must call DuplicateEbx(entry, target)"
    assert assign_m is not None, "must store oldRootGuid in DuplicateTarget.OldRootGuid"
    assert old_asset_m.start() < old_root_m.start() < dup_m.start() < assign_m.start(), (
        "oldAsset.RootInstanceGuid must be read from the source asset BEFORE DuplicateEbx(entry, target)"
    )
    assert re.search(r"OldRootGuid\s*=\s*newAsset\.", loop) is None, (
        "OldRootGuid must never be read from newAsset"
    )


def test_duplicate_face_compares_external_pointers_against_source_root_and_tracks_pointers_rewritten():
    """M-2766 / M-2772 / M-2793 L5: StringReferences.Changed must compare pr.External.ClassGuid
    against the source asset's RootInstanceGuid (OldRootGuid) captured BEFORE DuplicateEbx(entry, target),
    never the newly duplicated asset's freshly generated RootInstanceGuid, emit separate
    pointers_rewritten/strings_rewritten counters, and wire raw-RIFF GUID patching fallback if
    EbxWriterRiff.GetClass blocks re-serialization.
    """
    src = MMC.read_text()
    assert "OldRootGuid" in src
    assert "oldClass == target.OldRootGuid" in src
    assert "if (pr.External.ClassGuid != asset.RootInstanceGuid) return null;" not in src
    assert '.Set("pointers_rewritten", rewriter.PointersRewritten)' in src
    assert '.Set("strings_rewritten", rewriter.StringsRewritten)' in src
    face_dup_match = re.search(
        r"static class FaceDuplicate\s*\{(?P<body>.*?)\n    \}\n\n    sealed class DuplicateTarget",
        src,
        re.DOTALL,
    )
    assert face_dup_match is not None
    face_body = face_dup_match.group("body")
    _assert_source_root_read_before_duplicate(face_body)
    assert "RawRiffEbx.PatchExternalPointer" in face_body
    assert "RawRiffEbx.ReadBackRiff" in face_body
    assert "RawRiffEbx.StoreRawModifiedEbx" in face_body

    # Negative check (L5): a buggy order that reads RootInstanceGuid after DuplicateEbx or from
    # newAsset must be rejected by _assert_source_root_read_before_duplicate.
    buggy_after = """
            foreach (var entry in srcEbx)
            {
                var added = DuplicateEbx(entry, target);
                var oldAsset = Boot.Am.GetEbx(entry, false);
                var oldRootGuid = oldAsset.RootInstanceGuid;
                fileMap[oldFileGuid] = new DuplicateTarget { OldRootGuid = oldRootGuid, };
            }
    """
    buggy_new_asset = """
            foreach (var entry in srcEbx)
            {
                var added = DuplicateEbx(entry, target);
                var newAsset = Boot.Am.GetEbx(added, false);
                fileMap[oldFileGuid] = new DuplicateTarget { OldRootGuid = newAsset.RootInstanceGuid, };
            }
    """
    for bad in (buggy_after, buggy_new_asset):
        with pytest.raises(AssertionError):
            _assert_source_root_read_before_duplicate(bad)


def test_duplicate_face_raw_riff_fallback_rejects_string_rewrites_and_unmatched_pairs():
    """audit-cp M-2793 L2: raw-RIFF EFIX fallback patches external GUID pairs only. It must throw
    if strDelta > 0 (never silently drop string rewrites or mark string-only assets raw_riff_patch),
    and must require every distinct pointer pair in assetPointerRewrites to patch at least one
    import before counting or storing.
    """
    src = MMC.read_text()
    face_dup_match = re.search(
        r"static class FaceDuplicate\s*\{(?P<body>.*?)\n    \}\n\n    sealed class DuplicateTarget",
        src,
        re.DOTALL,
    )
    assert face_dup_match is not None
    face_body = face_dup_match.group("body")

    fallback_match = re.search(
        r'else if\s*\(\s*serialized\s*!=\s*null\s*\)\s*\{.*?\}\s*else\s*\{(?P<branch>.*?)writerMode\s*=\s*"raw_riff_patch"\s*;',
        face_body,
        re.DOTALL,
    )
    assert fallback_match is not None, "could not locate raw-RIFF fallback else branch in FaceDuplicate"
    branch = fallback_match.group("branch")

    # 1. String rewrites must throw BEFORE reading/storing raw bytes.
    str_guard = re.search(
        r"if\s*\(\s*strDelta\s*>\s*0\s*\)\s*throw\s+new\s+HarnessException\(",
        branch,
        re.DOTALL,
    )
    read_raw = re.search(r"RawRiffEbx\.ReadRawEbxBytes\(", branch)
    assert str_guard is not None, "raw-RIFF fallback must throw HarnessException when strDelta > 0"
    assert read_raw is not None and str_guard.start() < read_raw.start(), (
        "strDelta > 0 guard must fire before reading/storing raw RIFF bytes"
    )

    # 2. Every distinct pointer pair must patch >= 1 import, throwing if any pair fails to patch.
    patch_call = re.search(r"RawRiffEbx\.PatchExternalPointer\([^;]*out\s+riffReplaced\s*\)\s*;", branch)
    pair_guard = re.search(
        r"if\s*\(\s*next\s*==\s*null\s*\|\|\s*riffReplaced\s*<=\s*0\s*\)\s*throw\s+new\s+HarnessException\(",
        branch,
        re.DOTALL,
    )
    count_inc = re.search(r"\bpatchedPairs\+\+\s*;", branch)
    count_check = re.search(
        r"if\s*\(\s*patchedPairs\s*!=\s*appliedPairs\.Count\b[^)]*\)\s*throw\s+new\s+HarnessException\(",
        branch,
        re.DOTALL,
    )
    store_call = re.search(r"RawRiffEbx\.StoreRawModifiedEbx\(", branch)
    assert patch_call is not None
    assert pair_guard is not None, "raw-RIFF fallback must throw when any distinct pointer pair fails to patch"
    assert count_inc is not None and count_check is not None, (
        "raw-RIFF fallback must count patched pairs and verify patchedPairs == appliedPairs.Count"
    )
    assert store_call is not None
    assert patch_call.start() < pair_guard.start() < count_inc.start() < count_check.start() < store_call.start()


def _face_duplicate_body() -> str:
    src = MMC.read_text()
    m = re.search(
        r"static class FaceDuplicate\s*\{(?P<body>.*?)\n    \}\n\n    sealed class DuplicateTarget",
        src,
        re.DOTALL,
    )
    assert m is not None, "could not locate static class FaceDuplicate in MmcHarness.cs"
    return m.group("body")


def _strip_cs_line_comments(code: str) -> str:
    return "\n".join(ln for ln in code.splitlines() if not ln.lstrip().startswith("//"))


def test_duplicate_face_skips_unwanted_types_and_rootcolor_tipcolor():
    """Divergence 1 (2026-11-28 IL alignment): FaceDuplicate must skip all 9 unwantedTypes
    from DuplicatePlayerFaceMenuExtension and any asset whose DisplayName/leaf contains
    rootcolor or tipcolor (case-insensitive), reporting skipped_unwanted_count.
    """
    code = _strip_cs_line_comments(_face_duplicate_body())
    expected_unwanted = (
        "BundleRefTableBlueprint",
        "BundleRefTableBlueprintBundle",
        "StrandHairBindAsset",
        "StrandHairAsset",
        "AppearanceShaderPreset",
        "AppearanceShaderExpressionPreset",
        "ShaderExpressionPreset",
        "StrandHairColliderSetAsset",
        "GpuDeformBaseMeshAsset",
    )
    unwanted_m = re.search(
        r"UnwantedTypes\s*=\s*new\s+HashSet<string>\([^)]*\)\s*\{(?P<items>.*?)\};",
        code,
        re.DOTALL,
    )
    assert unwanted_m is not None, "FaceDuplicate must define UnwantedTypes HashSet"
    items_block = unwanted_m.group("items")
    found = set(re.findall(r'"([^"]+)"', items_block))
    assert found == set(expected_unwanted), f"UnwantedTypes mismatch: {found ^ set(expected_unwanted)}"
    assert '"rootcolor"' in code and '"tipcolor"' in code
    assert "IsUnwanted(entry)" in code
    assert '.Set("skipped_unwanted_count", skippedUnwanted)' in code


def test_duplicate_face_has_no_fallback_duplicate_res_or_duplication_tool():
    """Divergences 2 & 3 (2026-11-28 IL alignment): FaceDuplicate must NOT run a fallback
    DuplicateRes loop or call DuplicationTool.DuplicateAsset / DuplicationTool.AddToBRT
    (which blindly pollute playerhead_brt and copy ShaderStateAssetId).
    """
    code = _strip_cs_line_comments(_face_duplicate_body())
    assert "DuplicateRes" not in code, "FaceDuplicate must not call DuplicateRes"
    assert "AddToBRT" not in code, "FaceDuplicate must not call DuplicationTool.AddToBRT"
    assert '"DuplicationTool"' not in code, "FaceDuplicate must dispatch DuplicateAssetExtension directly, not DuplicationTool"


def test_duplicate_face_loads_mesh_variation_db_dispatches_extensions_and_updates_brt_once():
    """Divergence 3 (2026-11-28 IL alignment): FaceDuplicate must load MeshVariationDb before
    duplicating, discover DuplicateAssetExtension subclasses keyed by AssetType (plus "null")
    with TypeLibrary.IsSubClassOf dispatch calling DuplicateAsset(entry, target, false, null),
    and call head_brt.DupeAsset(newLower, oldLower) ONLY for ObjectBlueprint and TextureAsset
    followed by a single Boot.Am.ModifyRes(brtEntry.ResRid, ...).
    """
    code = _strip_cs_line_comments(_face_duplicate_body())

    # 1. MeshVariationDb.LoadVariations before duplication loop.
    assert "MeshVariationDb.IsLoaded" in code
    assert "MeshVariationDb.LoadVariations(" in code
    ensure_pos = code.find("EnsureMeshVariationDbLoaded()")
    loop_pos = code.find("foreach (var entry in srcEbx)")
    assert 0 <= ensure_pos < loop_pos, "EnsureMeshVariationDbLoaded() must run before foreach (var entry in srcEbx)"

    # 2. Direct DuplicateAssetExtension discovery & dispatch.
    assert '"DuplicateAssetExtension"' in code
    assert '"AssetType"' in code
    assert "IsSubclassOf(baseType)" in code
    assert 'map["null"]' in code
    assert "TypeLibrary.IsSubClassOf(entry.Type, extKey)" in code
    assert "Plugins.Invoke(extensionDuplicateMethod, ext, entry, target, false, null)" in code

    # 3. Scoped BRT update: ObjectBlueprint + TextureAsset only, DupeAsset + single ModifyRes after loop.
    brt_m = re.search(
        r"BrtTypes\s*=\s*new\s+HashSet<string>\([^)]*\)\s*\{(?P<items>.*?)\};",
        code,
        re.DOTALL,
    )
    assert brt_m is not None, "FaceDuplicate must define BrtTypes HashSet"
    assert set(re.findall(r'"([^"]+)"', brt_m.group("items"))) == {"ObjectBlueprint", "TextureAsset"}
    assert '"BundleRefTablePlugin"' in code
    assert '"BundleRefTableResourceV2"' in code
    assert '"BundleRefTableResource"' in code
    assert '"DupeAsset"' in code
    assert "added.Name.ToLowerInvariant(), entry.Name.ToLowerInvariant()" in code
    modify_res_calls = re.findall(r"Boot\.Am\.ModifyRes\(\s*brtEntry\.ResRid\s*,", code)
    assert len(modify_res_calls) == 1, f"expected single Boot.Am.ModifyRes(brtEntry.ResRid, ...), found {len(modify_res_calls)}"
    assert '.Set("brt_added_count", brtAddedCount)' in code


def test_duplicate_face_scopes_reference_rewrites_and_sbd_to_plugin_types():
    """Divergences 4 & 5 (2026-11-28 IL alignment): pointer rewrites run ONLY on
    ObjectBlueprint and MeshVariationDatabase, and UpdateSBDTextures receives ONLY
    SkinnedMeshAsset entries.
    """
    code = _strip_cs_line_comments(_face_duplicate_body())

    rw_m = re.search(
        r"RewriteTypes\s*=\s*new\s+HashSet<string>\([^)]*\)\s*\{(?P<items>.*?)\};",
        code,
        re.DOTALL,
    )
    assert rw_m is not None, "FaceDuplicate must define RewriteTypes HashSet"
    assert set(re.findall(r'"([^"]+)"', rw_m.group("items"))) == {"ObjectBlueprint", "MeshVariationDatabase"}
    assert "RewriteTypes.Contains(added.Type)" in code

    # UpdateSBDTextures must filter to SkinnedMeshAsset entries only.
    sbd_call = re.search(r"UpdateSbd\(\s*skinnedMeshes\s*,\s*oldToNew\s*,\s*out\s+sbdNote\s*\)", code)
    assert sbd_call is not None, "FaceDuplicate must pass skinnedMeshes (SkinnedMeshAsset-only) to UpdateSbd"
    assert '"SkinnedMeshAsset"' in code
    sbd_m = re.search(
        r"static bool UpdateSbd\(.*?\)\s*\{(?P<body>.*?)\n        \}",
        code,
        re.DOTALL,
    )
    assert sbd_m is not None
    assert '"SkinnedMeshAsset"' in sbd_m.group("body"), "UpdateSbd must guard on SkinnedMeshAsset"


def test_duplicate_face_uses_subtree_matching_and_normalizes_nested_subpaths():
    """r4 root cause & L2.1: FaceDuplicate must collect the full folder subtree via IsUnder
    (StartsWith(folder + "/")) rather than direct-children-only IndexOf('/', folder.Length + 1) < 0,
    so subfolder assets like <head>_playerhead_brt/MeshVariationDb_Win32 are duplicated and
    included in resources, and Suffix must normalize nested relative paths cleanly.
    """
    code = _strip_cs_line_comments(_face_duplicate_body())

    assert "IndexOf('/', folder.Length + 1) < 0" not in code
    assert "IsChild(" not in code
    is_under_m = re.search(
        r"static bool IsUnder\(\s*string\s+name\s*,\s*string\s+folder\s*\)\s*\{(?P<body>.*?)\n        \}",
        code,
        re.DOTALL,
    )
    assert is_under_m is not None, "FaceDuplicate must define IsUnder(string name, string folder)"
    assert 'name.StartsWith(folder + "/", StringComparison.OrdinalIgnoreCase)' in is_under_m.group("body")
    for helper in ("EbxChildren", "ResChildren", "Scan"):
        hm = re.search(
            rf"static\s+\w+(?:<[^>]+>)?\s+{helper}\(.*?\)\s*\{{(?P<body>.*?)\n        \}}",
            code,
            re.DOTALL,
        )
        assert hm is not None, f"missing helper {helper} in FaceDuplicate"
        assert "IsUnder(" in hm.group("body"), f"{helper} must use IsUnder(...) for subtree matching"

    suffix_m = re.search(
        r"static string Suffix\(.*?\)\s*\{(?P<body>.*?)\n        \}",
        code,
        re.DOTALL,
    )
    assert suffix_m is not None, "missing Suffix in FaceDuplicate"
    suffix_body = suffix_m.group("body")
    assert "name.Substring(folder.Length + 1)" in suffix_body
    assert "IndexOf('/')" in suffix_body
    assert "ToLowerInvariant()" in suffix_body


def test_duplicate_face_uses_field_scoped_pointer_rewrites_with_zero_string_rewrites():
    """B2 (L1): FaceDuplicate must rewrite external PointerRefs strictly on the plugin's
    ObjectBlueprint (Object.Internal.Mesh) and MeshVariationDatabase
    (Entries[0].Mesh, Entries[0].Materials[].Material,
    Entries[0].Materials[].MaterialVariation.Internal.Shader.TextureParameters[].Value)
    fields, with zero substring string rewrites (no RewriteText pass).
    """
    src = MMC.read_text()
    code = _strip_cs_line_comments(_face_duplicate_body())

    assert "StringReferences" not in code, "FaceDuplicate must not use StringReferences"
    assert "RewriteText" not in code, "FaceDuplicate must not run substring RewriteText"
    assert "headPrefixes" not in code, "FaceDuplicate must not build headPrefixes for string rewrites"

    # Extract the field-scoped rewriter class referenced by FaceDuplicate.
    rw_cls_m = re.search(
        r"class FacePointerRewriter\s*\{(?P<body>.*?)\n    \}\n",
        src,
        re.DOTALL,
    )
    assert rw_cls_m is not None, "MmcHarness.cs must define FacePointerRewriter"
    rw_body = _strip_cs_line_comments(rw_cls_m.group("body"))
    assert "RewriteText" not in rw_body, "FacePointerRewriter must perform zero substring string rewrites"
    for field_name in (
        '"Object"',
        '"Mesh"',
        '"Entries"',
        '"Materials"',
        '"Material"',
        '"MaterialVariation"',
        '"Shader"',
        '"TextureParameters"',
        '"Value"',
    ):
        assert field_name in rw_body, f"FacePointerRewriter must scope rewrites to field {field_name}"
    assert "IsValueType" in rw_body, "FacePointerRewriter must write modified value-type elements back"
    assert "ExportedSubobjects" in rw_body
    assert "NonRootPointersRewritten" in rw_body


def test_duplicate_face_tracks_brt_head_added_and_documents_b1_parity():
    """B1 (M1) & B3 (L2.5); B1 parity per audit-c1 M-2881 N1: FaceDuplicate keeps one unconditional
    UpdateSbd when SkinnedMeshAssets were duplicated (documented as behaviourally identical to the
    plugin, not a deviation), and emits brt_head_added set to true ONLY when DupeAsset succeeded for
    dest + '/' + newBase ObjectBlueprint.
    """
    raw_body = _face_duplicate_body()
    code = _strip_cs_line_comments(raw_body)

    assert "bool brtHeadAdded = false;" in code
    assert "dest + \"/\" + newBase" in code
    assert '.Set("brt_head_added", brtHeadAdded)' in code
    assert "UpdateSbd(skinnedMeshes, oldToNew, out sbdNote)" in code
    assert "DuplicatePlayerFaceMenuExtension" in raw_body
    assert "behaviourally identical" in raw_body.lower()


def test_saved_r4_bass_duplicate_raw_artefact_is_a_historical_prefix_record():
    """HISTORICAL, not a proof of the fix (audit-c1 M-2881 L3): the r4 Bass artefact predates the
    subtree `MeshVariationDb_Win32` fix, so its `pointers_rewritten: 2` freezes the pre-fix value.
    Kept only as the r4 record; `test_saved_r5_bass_duplicate_raw_artefact` is the one that proves
    the fix.
    """
    raw_path = ROOT / "data" / "mod_builds" / "buf_12_v2_b3487916_r4_bass" / "duplicate_bass_raw.json"
    if not raw_path.is_file():
        pytest.skip("saved git-ignored r4 duplicate_bass_raw.json not present")
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    assert payload["skipped_unwanted_count"] == 17
    brt_or_preset_types = {
        "BundleRefTableBlueprint",
        "BundleRefTableBlueprintBundle",
        "AppearanceShaderPreset",
        "AppearanceShaderExpressionPreset",
        "ShaderExpressionPreset",
    }
    resource_types = {entry.get("type") for entry in payload["resources"]}
    assert not (resource_types & brt_or_preset_types), (
        f"unexpected BRT/preset types in r4 resources: {resource_types & brt_or_preset_types}"
    )
    assert payload["brt_added_count"] == 4
    assert payload["pointers_rewritten"] == 2  # pre-fix: both nested MVDBs were skipped
    assert payload["strings_rewritten"] == 0
    assert payload["sbd_updated"] is True


def test_saved_r5_bass_duplicate_raw_artefact():
    """L3 (audit-c1 M-2881): the r5 Bass standalone receipt proves the subtree MVDB fix and B1-B3.

    Every value is the L3 table in `data/audit_reports/audit-c1/facescan-isunder-f61870d/report.md`,
    reproduced by the r5 build (`data/mod_builds/buf_12_v2_b3487916_r5_bass/duplicate_bass_raw.json`).
    """
    raw_path = ROOT / "data" / "mod_builds" / "buf_12_v2_b3487916_r5_bass" / "duplicate_bass_raw.json"
    if not raw_path.is_file():
        pytest.skip("saved git-ignored r5 duplicate_bass_raw.json not present")
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    head = "content/characters/player/players/b/basstyler_21170"

    assert payload["ok"] is True
    assert payload["resource_count"] == 14
    type_counts = {}
    for entry in payload["resources"]:
        type_counts[entry["type"]] = type_counts.get(entry["type"], 0) + 1
    assert type_counts == {
        "TextureAsset": 2,
        "SkinnedMeshAsset": 2,
        "ObjectBlueprint": 2,
        "MeshVariationDatabase": 2,
        "Texture": 2,
        "MeshSet": 2,
        "ShaderBlockDepotResource": 2,
    }, type_counts
    names = {entry["name"] for entry in payload["resources"]}
    assert head + "/basstyler_21170_playerhead_brt/meshvariationdb_win32" in names
    assert head + "/basstyler_21170_haircap_playerhead_brt/meshvariationdb_win32" in names

    assert payload["brt_updated"] is True
    assert payload["brt_head_added"] is True
    assert payload["brt_added_count"] == 4
    assert payload["sbd_updated"] is True
    assert payload["pointers_rewritten"] == 8
    assert payload["pointers_rewritten_non_root"] == 4
    assert payload["strings_rewritten"] == 0
    assert payload["modify_ebx_count"] == 4
    assert payload["raw_riff_count"] == 0
    assert payload["resources_copied"] == 0
    assert payload["skipped_unwanted_count"] == 17
    assert payload["modified_assets"] == 22

    rewritten = {entry["asset"]: entry["pointers_rewritten"] for entry in payload["rewritten_assets"]}
    assert rewritten == {
        head + "/basstyler_21170_playerhead_brt/meshvariationdb_win32": 4,
        head + "/basstyler_21170": 1,
        head + "/basstyler_21170_haircap": 1,
        head + "/basstyler_21170_haircap_playerhead_brt/meshvariationdb_win32": 2,
    }


def _face_pointer_rewriter_body() -> str:
    src = MMC.read_text()
    m = re.search(r"class FacePointerRewriter\s*\{(?P<body>.*?)\n    \}\n", src, re.DOTALL)
    assert m is not None, "MmcHarness.cs must define FacePointerRewriter"
    return m.group("body")


def test_face_pointer_rewriter_walks_only_the_first_mvdb_entry():
    """L2 (audit-c1 M-2881, JR's M-2882 ruling: match the plugin literally).

    `DuplicatePlayerFaceMenuExtension` (IL_075a-112d) reads and rewrites
    `MeshVariationDatabase.Entries[0]` only; it never walks the rest of the list. Red first:
    `f61870dd` looped every item in `Entries`.
    """
    body = _strip_cs_line_comments(_face_pointer_rewriter_body())
    m = re.search(r"void RewriteMeshVariationDatabase\(object root\)\s*\{(?P<body>.*?)\n        \}", body, re.DOTALL)
    assert m is not None, "FacePointerRewriter must define RewriteMeshVariationDatabase(object root)"
    mvdb = m.group("body")

    assert "entriesList[0]" in mvdb, "the MVDB rewrite must read Entries[0]"
    assert not re.search(r"\bfor\s*\(", mvdb), "the MVDB rewrite must not loop over Entries"
    assert "foreach" not in mvdb, "the MVDB rewrite must not enumerate Entries"


def test_face_pointer_rewriter_throws_when_the_mvdb_mesh_is_unmapped():
    """L2 (audit-c1 M-2881, JR's M-2882 ruling): the plugin indexes its old-to-new map with
    `Entries[0].Mesh.External.FileGuid`, so an unmapped mesh throws there; the harness must throw
    too rather than silently skipping the entry. Red first: `f61870dd` skipped it.
    """
    body = _strip_cs_line_comments(_face_pointer_rewriter_body())
    m = re.search(r"bool RewriteMvEntry\(object mvEntry\)\s*\{(?P<body>.*?)\n        \}", body, re.DOTALL)
    assert m is not None, "FacePointerRewriter must define RewriteMvEntry(object mvEntry)"
    entry_body = m.group("body")

    assert re.search(
        r'if \(!RewritePointerProperty\(mvEntry, "Mesh", false\)\)\s*\n\s*throw new HarnessException\(',
        entry_body,
    ), "RewriteMvEntry must throw when Entries[0].Mesh is unmapped (the plugin throws; it does not skip)"
    # Materials keep the plugin's own unmapped-ClassGuid preservation, so they are not strict.
    assert 'RewritePointerProperty(mat, "Material", true)' in body
