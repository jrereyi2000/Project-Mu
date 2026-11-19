"""The packaging-probe harness verbs and the probe runner's TGA marker, offline.

Nothing here runs the real harness or touches the game: the exe is a fake script that echoes its
argv and prints a receipt-shaped JSON, and the TGA code is exercised on bytes built in the test.
The C# itself is checked by building it (tools/mmc_harness/build.sh).
"""
from __future__ import annotations

import importlib.util
import json
import stat
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


harness = _load("mu_harness_probe_wrapper", ROOT / "tools" / "mod_builder" / "harness.py")


def _load_probe():
    # packaging_probe imports the wrapper by package name; give it the module we already loaded.
    sys.modules.setdefault("tools.mod_builder.harness", harness)
    return _load("mu_packaging_probe", ROOT / "tools" / "mmc_harness" / "packaging_probe.py")


probe = _load_probe()

FAKE = textwrap.dedent("""\
    #!{python}
    import json, sys
    args = sys.argv[1:]
    cmd = args[0]
    out = {"ok": True, "command": cmd, "argv": args}
    if cmd == "texture-clone":
        out.update({"kind": "texture", "dest_res": args[3].lower(), "dest_res_rid": "D18FC1E65DA930EE",
                    "dest_chunk": "9704482e-27a5-4818-bae1-6e2c4a04276d", "source": args[2],
                    "res_bytes": 184, "chunk_bytes": 92224, "asset_name_hash_new": "0xCE59013C97F920F7",
                    "chunk_h32": -1745280777, "chunk_h64": -3577827069209796361,
                    "res_meta_hex": "0c000000010000000000000000000000",
                    "res_sha256": "66f2", "chunk_sha256": "aa11",
                    "bundle_names": ["win32/levels/maddengame/maddengame"], "bundle_ids": [57587]})
    elif cmd == "res-clone":
        out.update({"kind": "resource", "dest_res": args[3].lower(), "dest_res_rid": "C361D8549FC61D6A",
                    "dest_chunk": "", "source": args[2], "res_bytes": 69900, "chunk_bytes": "",
                    "asset_name_hash_new": "", "chunk_h32": "", "chunk_h64": "",
                    "res_meta_hex": "00000000000000000000000000000000",
                    "res_sha256": "2c84", "chunk_sha256": "",
                    "font_registered": "--register-font" in args,
                    "bundle_names": ["win32/global/rime/rimefontconfig_languageformat_english"],
                    "bundle_ids": [276626]})
    elif cmd == "ebx-rewire":
        out.update({"pointers_replaced": 1, "pointers_skipped_other_class": 0,
                    "from": args[3], "to": args[4]})
    elif cmd == "ebx-clone":
        out.update({"destination": args[3], "file_guid": "ebe393dd-f0c2-b129-ed32-08d0cbc4e589"})
    print(json.dumps(out))
""")


@pytest.fixture
def fake_exe(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "MmcHarness.exe"
    exe.parent.mkdir()
    exe.write_text(FAKE.replace("#!{python}", "#!" + sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("MU_MMC_HARNESS", str(exe))
    return exe


@pytest.fixture
def fake_wslpath(monkeypatch):
    """Deterministic path conversion: /x/y -> W:\\x\\y (records what was converted)."""
    seen = []

    def conv(path):
        text = str(path)
        seen.append(text)
        if harness._looks_windows(text):
            return text
        return "W:" + str(Path(text).absolute()).replace("/", "\\")

    monkeypatch.setattr(harness, "to_windows_path", conv)
    return seen


PROJECT = "/b/probe.fbproject"


@pytest.mark.parametrize("command,rest", [
    ("texture-clone", ["content/ui/Icons/Logo", "mu/research/packaging_probe/Logo", "--bundle",
                       "win32/levels/maddengame/maddengame"]),
    ("res-clone", ["content/ui/Fonts/Tungsten-Bold", "mu/research/packaging_probe/Fonts/T",
                   "--zero-meta", "--register-font"]),
    ("ebx-rewire", ["UI/Screen/ScoreHud", "content/ui/Icons/Logo", "mu/research/packaging_probe/Logo"]),
])
def test_probe_commands_convert_only_the_project_path(fake_wslpath, command, rest):
    args = [command, PROJECT, *rest]
    out = harness.convert_args(args)
    assert out[0] == command
    assert out[1].endswith("probe.fbproject") and out[1].startswith("W:")
    # Asset names, bundle names and option values are never turned into Windows paths.
    assert out[2:] == rest
    assert fake_wslpath == [PROJECT]


def test_bundle_option_value_is_not_positional(fake_wslpath):
    out = harness.convert_args(["texture-clone", PROJECT, "a/B", "mu/research/x",
                                "--bundle", "win32/levels/maddengame/maddengame"])
    assert out[2:] == ["a/B", "mu/research/x", "--bundle", "win32/levels/maddengame/maddengame"]
    assert fake_wslpath == [PROJECT]


def test_texture_clone_contract(fake_exe):
    r = harness.run(["texture-clone", PROJECT, "content/ui/Icons/Logo",
                     "mu/research/packaging_probe/Logo", "--bundle", "win32/levels/maddengame/maddengame"])
    assert r["ok"] is True and r["kind"] == "texture"
    assert r["dest_res"].startswith("mu/research/packaging_probe/")
    assert r["dest_chunk"] and r["dest_res_rid"]
    assert r["bundle_names"] == ["win32/levels/maddengame/maddengame"]


def test_res_clone_contract(fake_exe):
    r = harness.run(["res-clone", PROJECT, "content/ui/Fonts/Tungsten-Bold",
                     "mu/research/packaging_probe/Fonts/T", "--zero-meta", "--register-font"])
    assert r["kind"] == "resource"
    assert r["res_meta_hex"] == "0" * 32
    assert r["font_registered"] is True
    assert r["dest_chunk"] == ""


def test_ebx_rewire_contract(fake_exe):
    r = harness.run(["ebx-rewire", PROJECT, "UI/Screen/HUD", "content/ui/Icons/Logo",
                     "mu/research/packaging_probe/Logo"])
    assert r["pointers_replaced"] == 1
    assert r["to"].endswith("/Logo")


# ------------------------------------------------------------------ TGA marker

def _tga(width: int, height: int, depth: int = 32, rle: bool = False) -> bytes:
    stride = depth // 8
    pixels = bytearray()
    for i in range(width * height):
        pixels += bytes([10 + i, 20 + i, 30 + i][:stride]) if stride == 3 else bytes([10, 20, 30, 255])
    header = bytearray(18)
    header[2] = 10 if rle else 2
    header[12:14] = width.to_bytes(2, "little")
    header[14:16] = height.to_bytes(2, "little")
    header[16] = depth
    header[17] = 8 if depth == 32 else 0
    body = bytes(pixels)
    if rle:
        # one raw packet holding every pixel
        body = bytes([len(pixels) - 1]) + body
    return bytes(header) + body


@pytest.mark.parametrize("depth", [24, 32])
@pytest.mark.parametrize("rle", [False, True])
def test_tga_read_write_round_trip(tmp_path, depth, rle):
    src = tmp_path / "in.tga"
    src.write_bytes(_tga(4, 3, depth, rle))
    image = probe._read_tga(src)
    assert image["width"] == 4 and image["height"] == 3 and image["depth"] == depth
    before = bytes(image["pixels"])
    dst = tmp_path / "out.tga"
    probe._write_tga(dst, image)
    after = probe._read_tga(dst)
    assert after["pixels"] != before           # the marker changed the pixels
    assert len(after["pixels"]) == len(before)  # same size, same layout
    lookup = probe._read_tga(src)
    b, g, r = lookup["pixels"][0], lookup["pixels"][1], lookup["pixels"][2]      # TGA stores BGR(A)
    assert after["pixels"][0] > b      # blue moved up toward 255
    assert after["pixels"][1] > g      # green moved up toward 255
    assert after["pixels"][2] < r      # red moved down toward 0
    if depth == 32:
        assert after["pixels"][3] == lookup["pixels"][3]  # alpha kept
