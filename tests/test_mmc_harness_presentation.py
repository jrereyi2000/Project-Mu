"""Wave-0 presentation harness verbs (`ebx-diag`, `hud-conference-route`, 3487906 writer unblock).

Offline unit tests for tools/mod_builder/harness.py path conversion, CLI error-handling contracts
against a validating fake harness (with to_windows_path mocked so every test runs cleanly without
wslpath), C# 5 / contract invariants on tools/mmc_harness/MmcHarness.cs, and a Windows build test
running `bash tools/mmc_harness/build.sh` (skipping cleanly when csc.exe or wslpath is absent).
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
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MMC_CS = ROOT / "tools" / "mmc_harness" / "MmcHarness.cs"
BUILD_SH = ROOT / "tools" / "mmc_harness" / "build.sh"
CSC_EXE = Path("/mnt/c/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")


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


# A validating fake MmcHarness script: parses options/flags/positionals like MmcHarness.cs,
# enforces real argument validation, writes --out receipts to disk (decoding W:\... back to
# POSIX inside tmp_path), and returns structured errors on invalid inputs or simulated failures.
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
        verdict = "WRITABLE"
        missing_guids = []
        stock_ok = True
        stock_err = None
        if mode == "writer_blocked":
            verdict = "WRITER_BLOCKED"
            missing_guids = ["11111111-2222-3333-4444-555555555555"]
            stock_ok = False
            stock_err = "InvalidOperationException: Nullable object must have a value."
        elif mode == "unblocked":
            verdict = "UNBLOCKED"
            missing_guids = ["11111111-2222-3333-4444-555555555555"]
            stock_ok = False
            stock_err = "InvalidOperationException: Nullable object must have a value."
        doc = {{
            "ok": True,
            "command": "ebx-diag",
            "verdict": verdict,
            "game_build": 3487906,
            "asset": asset,
            "stock_writer_ok": stock_ok,
            "stock_writer_error": stock_err,
            "missing_class_guids": missing_guids,
            "argv": argv,
        }}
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
            emit({{"ok": False, "error": "expected 3 argument(s): hud-conference-route <project> <mu/presentation/afc-hud> <afc-ids>"}}, 1)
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
        if mode == "bad_shape":
            emit({{"ok": False, "error": "unexpected native ScoreHudWrapper shape: expected 25 components, got 24"}}, 1)
        if mode == "writer_blocked":
            emit({{"ok": False, "error": "WRITER_BLOCKED: InvalidOperationException: Nullable object must have a value."}}, 1)
        shape_only = "--wrapper-shape-check" in flags
        if not shape_only:
            p = Path(unwin(project))
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("SAVED:" + variant, encoding="utf-8")
        emit({{
            "ok": True,
            "game_build": 3487906,
            "project": project,
            "wrapper": "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
            "afc_variant": norm,
            "afc_ids": ids,
            "shape_check_only": shape_only,
            "wrapper_rebuilt": "--rebuild" in flags,
            "node_client_flags": "ClientEvent|ClientProperty",
            "node_client_flags_hex": "0x0a000000",
            "components": 25 if shape_only else 28,
            "property_connections": 86 if shape_only else 90,
            "event_connections": 130 if shape_only else 164,
            "argv": argv,
        }}, 0)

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


# ------------------------------------------------------------------ Windows build test

def test_mmc_harness_build_sh():
    """Compile MmcHarness.cs with Windows csc.exe when WSL interop is available."""
    if shutil.which("wslpath") is None:
        pytest.skip("wslpath absent (not running under WSL interop)")
    if not CSC_EXE.is_file():
        pytest.skip(f"csc.exe absent at {CSC_EXE}")
    editor_dir = os.environ.get(
        "MU_MMC_EDITOR_DIR",
        r"C:\Madden27Modding\MMC_Modding_Tools_v1.1.0.7\MMC_Editor_v1.1.0.7",
    )
    editor_wsl = subprocess.run(["wslpath", "-u", editor_dir], capture_output=True, text=True)
    if editor_wsl.returncode != 0 or not (Path(editor_wsl.stdout.strip()) / "FrostySdk.dll").is_file():
        pytest.skip(f"MMC Editor DLLs not accessible at {editor_dir}")

    proc = subprocess.run(["bash", str(BUILD_SH)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, f"build.sh failed:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"


# ------------------------------------------------------------------ path conversion

def test_convert_args_ebx_diag_leaves_asset_untouched_and_converts_options(fake_wslpath):
    # Asset-only invocation converts zero paths.
    out = harness.convert_args(["ebx-diag", WRAPPER])
    assert out == ["ebx-diag", WRAPPER]
    assert fake_wslpath == []

    # --project and --out are path options; the EBX asset name must stay POSIX-slash asset form.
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


def test_convert_args_flags_before_positionals_do_not_shift_project_slot(fake_wslpath):
    cmd = ["hud-conference-route", "--wrapper-shape-check", "/b/mu_pres.fbproject", AFC_HUD, AFC_IDS]
    out = harness.convert_args(cmd)
    assert out == ["hud-conference-route", "--wrapper-shape-check", "W:\\b\\mu_pres.fbproject", AFC_HUD, AFC_IDS]
    assert fake_wslpath == ["/b/mu_pres.fbproject"]


# ------------------------------------------------------------------ CLI contract & error handling

def test_ebx_diag_writes_receipt_and_preserves_asset_name(fake_exe, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "writer_blocked")
    proj = tmp_path / "pres.fbproject"
    receipt = tmp_path / "receipts" / "wrapper_diag.json"
    res = harness.run(["ebx-diag", WRAPPER, "--project", str(proj), "--out", str(receipt)])
    assert res["verdict"] == "WRITER_BLOCKED"
    assert res["stock_writer_ok"] is False
    assert res["missing_class_guids"] == ["11111111-2222-3333-4444-555555555555"]
    assert res["asset"] == WRAPPER
    # Receipt file was actually written via the converted --out path and matches stdout verdict.
    assert receipt.is_file()
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["verdict"] == "WRITER_BLOCKED"
    assert saved["asset"] == WRAPPER
    assert saved["project"].startswith("W:")


def test_ebx_diag_raises_on_missing_asset_and_preserves_stderr(fake_exe):
    with pytest.raises(harness.HarnessError) as ei:
        harness.run(["ebx-diag", "UI/Screen/MissingAsset"])
    assert "no ebx asset named UI/Screen/MissingAsset" in str(ei.value)
    assert ei.value.result is not None and ei.value.result["ok"] is False
    assert "fake-mmc: cmd=ebx-diag" in ei.value.stderr


def test_ebx_diag_raises_on_missing_positional_argument(fake_exe):
    with pytest.raises(harness.HarnessError, match="expected 1 argument"):
        harness.run(["ebx-diag"])


def test_hud_conference_route_shape_check_does_not_write_project(fake_exe, tmp_path):
    proj = tmp_path / "check_only.fbproject"
    res = harness.run(["hud-conference-route", str(proj), AFC_HUD, AFC_IDS, "--wrapper-shape-check"])
    assert res["shape_check_only"] is True
    assert res["components"] == 25
    assert res["property_connections"] == 86
    assert res["event_connections"] == 130
    assert res["node_client_flags_hex"] == "0x0a000000"
    assert not proj.exists()


def test_hud_conference_route_writes_project_when_not_shape_check(fake_exe, tmp_path):
    proj = tmp_path / "routed.fbproject"
    res = harness.run(["hud-conference-route", str(proj), AFC_HUD, AFC_IDS, "--rebuild"])
    assert res["shape_check_only"] is False
    assert res["wrapper_rebuilt"] is True
    assert res["components"] == 28
    assert res["property_connections"] == 90
    assert res["event_connections"] == 164
    assert proj.read_text(encoding="utf-8") == "SAVED:" + AFC_HUD


@pytest.mark.parametrize("bad_variant", [
    "UI/Screen/InGame/ScoreHud/ScoreHud_MH",
    "content/ui/ScoreHud_AFC",
    "mu/other/afc-hud",
])
def test_hud_conference_route_refuses_disallowed_destination_prefix(fake_exe, tmp_path, bad_variant):
    proj = tmp_path / "p.fbproject"
    with pytest.raises(harness.HarnessError, match="mu/presentation/ or mu/research/"):
        harness.run(["hud-conference-route", str(proj), bad_variant, AFC_IDS])
    assert not proj.exists()


@pytest.mark.parametrize("bad_ids", [
    "1,2,3,4,5,6,7,8,9,10,11,12,13,14,15",          # only 15 IDs
    "1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,33",       # out of 1..32 range
    "1,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15",        # duplicate -> 15 unique
    "1,2,notanint,4,5,6,7,8,9,10,11,12,13,14,15,16",
])
def test_hud_conference_route_refuses_invalid_afc_ids(fake_exe, tmp_path, bad_ids):
    proj = tmp_path / "p.fbproject"
    with pytest.raises(harness.HarnessError):
        harness.run(["hud-conference-route", str(proj), AFC_HUD, bad_ids])
    assert not proj.exists()


def test_hud_conference_route_propagates_shape_and_writer_block_errors(fake_exe, tmp_path, monkeypatch):
    proj = tmp_path / "p.fbproject"
    monkeypatch.setenv("FAKE_MODE", "bad_shape")
    with pytest.raises(harness.HarnessError, match="expected 25 components"):
        harness.run(["hud-conference-route", str(proj), AFC_HUD, AFC_IDS])

    monkeypatch.setenv("FAKE_MODE", "writer_blocked")
    with pytest.raises(harness.HarnessError, match="WRITER_BLOCKED"):
        harness.run(["hud-conference-route", str(proj), AFC_HUD, AFC_IDS])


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

    # Guard against accidental C# 6+ syntax (csc.exe runs with /langversion:5).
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

    # Verify HudConferenceRoute removes the 3468304 build lock while preserving 3487906 shape checks.
    m = re.search(
        r"static JObj HudConferenceRoute\([^)]*\)\s*\{(?P<body>.*?)\n        \}",
        src,
        re.DOTALL,
    )
    assert m is not None, "HudConferenceRoute method not found in MmcHarness.cs"
    body = m.group("body")
    assert "3468304" not in body, "HudConferenceRoute must not retain the 3468304 build lock"
    assert "IsAllowedOwnedPrefix" in body
    assert "nativeComponents != 25" in body
    assert "nativeProperties != 86 || nativeEvents != 130" in body
    assert '"SelectObjectEntityData"' in body
    assert '"IntegerSwitchCaseEntityData"' in body
    assert "1337071999u" in body
    assert "0x0a000000u" in body
    assert "ClientEvent|ClientProperty" in body
    assert "shapeCheckOnly" in body


def test_harness_py_is_self_contained_and_registers_presentation_commands():
    py_src = (ROOT / "tools" / "mod_builder" / "harness.py").read_text(encoding="utf-8")
    assert "from tools.mod_builder" not in py_src and "from ." not in py_src
    assert harness.PATH_ARGS["ebx-diag"] == ()
    assert harness.PATH_ARGS["hud-conference-route"] == (1,)
    assert "--project" in harness.PATH_OPTIONS
    assert "--out" in harness.PATH_OPTIONS
