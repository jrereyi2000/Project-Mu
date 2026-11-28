"""tools/mod_builder/harness.py against a fake MmcHarness (a Python script printing JSON).

Offline: nothing here runs the real harness or touches the game. The last section pins the
duplicate-face and export-mesh JSON contract and its argument rules for the facescan build runner;
the C# itself is checked by building it (tools/mmc_harness/build.sh), never executed here.
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import stat
import sys
import textwrap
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
    assert harness.harness_path() == "/mnt/c/Madden27Modding/MuHarness/MmcHarness.exe"


def test_harness_module_is_self_contained():
    src = (ROOT / "tools" / "mod_builder" / "harness.py").read_text()
    assert "from tools.mod_builder" not in src and "from ." not in src
    for banned in ("FrostyModCryptor", "FrostyModKeyProvider", "GetResourceData"):
        cs = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
        # Only the warning comment may name them; no code calls them.
        code = "\n".join(ln for ln in cs.splitlines() if not ln.lstrip().startswith("//"))
        assert banned not in code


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
def fake_face_exe(tmp_path, monkeypatch):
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
    for member in ("DuplicateAsset", "DuplicateRes", "AddToBRT", "UpdateSBDTextures",
                   "DuplicatePlayerFaceMenuExtension", "ExportFBX", "FBXExporter"):
        assert member in src


def test_the_live_call_uses_the_verified_plugin_objects():
    """The things the IL (2026-11-13) says the calls need, so a refactor cannot quietly undo them."""
    src = MMC.read_text()
    # ExportFBX reads .Lods/.Type/.Lods[0].PartTransforms: it takes the MeshSet resource.
    assert "GetResAs" in src and "LoadMeshSet" in src
    # The exporter parses FBX_2012..FBX_2017 and Millimeters..Kilometers.
    assert '"FBX_"' in src and '"Centimeters"' in src and '"Millimeters"' in src
    # DuplicateRes's third parameter is the uint-backed ResourceType enum.
    assert "Enum.ToObject(resType, entry.ResType)" in src
    # UpdateSBDTextures rewrites through the old-to-new asset Guid map.
    assert "oldToNew" in src and "UpdateSBDTextures" in src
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
        r"static string Suffix\(string name, string folder, string baseName, out string prefix\)\s*\{(?P<body>.*?)\n        \}",
        src,
        re.DOTALL,
    )
    assert suffix_match is not None, "FaceDuplicate.Suffix must take the leaf's real prefix"
    body = suffix_match.group("body")
    # It keys on the head's letters, not on the exact head name.
    assert "HeadLetters" in body and "HeadLeaf" in body
    assert "leaf.StartsWith(baseName" not in body
    # The prefix returned is what the leaf really starts with, so the rewrite can follow it.
    assert "prefix = parts.Groups[1].Value + parts.Groups[2].Value" in body
    assert "does not start with the head's name" in body and "not supported" in body
    # The leaf shape allows letters + an optional _<digits> + an optional _… suffix.
    assert re.search(
        r'Regex\(\"\^\(\[A-Za-z\]\+\)\(_\[0-9\]\+\)\?\(_\[A-Za-z_\]\[A-Za-z0-9_\]\*\)\?\$\"', src
    ), "the HeadLeaf pattern must accept an accessory's own number and still anchor the end"
    # Every prefix the folder's resources start with is rewritten, not just the head name.
    assert "headPrefixes" in src
    assert "foreach (var headName in headPrefixes.OrderByDescending(p => p.Length))" in src
    assert "Suffix(entry.Name, folder, baseName, out prefix)" in src
    assert "pairs.Add(new KeyValuePair<string, string>(baseName, newBase));" not in src


def test_duplicate_face_compares_external_pointers_against_source_root_and_tracks_pointers_rewritten():
    """M-2766 / M-2772: StringReferences.Changed must compare pr.External.ClassGuid against the
    source asset's RootInstanceGuid (OldRootGuid), never the newly duplicated asset's freshly
    generated RootInstanceGuid, emit separate pointers_rewritten/strings_rewritten counters, and
    wire raw-RIFF GUID patching fallback if EbxWriterRiff.GetClass blocks re-serialization.
    """
    src = MMC.read_text()
    assert "OldRootGuid" in src
    assert "pr.External.ClassGuid == target.OldRootGuid" in src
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
    assert "RawRiffEbx.PatchExternalPointer" in face_body
    assert "RawRiffEbx.ReadBackRiff" in face_body
    assert "RawRiffEbx.StoreRawModifiedEbx" in face_body
