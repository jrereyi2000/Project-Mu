"""Tests for tools/franchise_mod_inventory.py and docs/reference/FRANCHISE_MOD_2_2_INVENTORY.md."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from tools import fbmod_inspect, franchise_mod_inventory

ROOT = Path(__file__).resolve().parents[1]
FRANCHISE_22 = ROOT / "PC_MODS" / "MMC SABOS M27 Franchise Mod" / "FranchiseMod2.2.fbmod"
INVENTORY_DOC = ROOT / "docs" / "reference" / "FRANCHISE_MOD_2_2_INVENTORY.md"


def _pack_cstr(s: str) -> bytes:
    return s.encode("latin-1") + b"\x00"


def _build_synthetic_fbmod(path: Path) -> Path:
    """Build a minimal synthetic format-9 .fbmod with EBX, legacy XML/FTC/Lua/collector, RES, embedded."""
    payloads = [
        b"FMENC001" + b"\x11" * 16,  # 0: icon
        b"FMENC001" + b"\x22" * 16,  # 1: ebx
        b"FMENC001" + b"\x33" * 16,  # 2: xml
        b"FMENC001" + b"\x44" * 16,  # 3: ftc
        b"FMENC001" + b"\x55" * 16,  # 4: lua
        b"FMENC001" + b"\x66" * 16,  # 5: collector
        b"FMENC001" + b"\x77" * 16,  # 6: res
    ]
    sha1 = b"\xaa" * 20
    recs = bytearray()

    def add_common(rtype: int, idx: int, name: str, size: int, flags: int, handler: int, user_data: str):
        recs.append(rtype)
        recs.extend(struct.pack("<i", idx))
        recs.extend(_pack_cstr(name))
        if idx != -1:
            recs.extend(sha1)
            recs.extend(struct.pack("<qBI", size, flags, handler))
            recs.extend(_pack_cstr(user_data))
        recs.extend(struct.pack("<i", 0))  # 0 bundles

    # 0: embedded Icon + 1 empty screenshot
    add_common(0, 0, "Icon", 16, 0, 0, "")
    add_common(0, -1, "Screenshot0", 0, 0, 0, "")
    # 1: ebx
    add_common(1, 1, "football/attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue", 100, 0, 0, "")
    # 2..5: chunks (xml, ftc, lua, collector)
    for idx, ud, lsize, handler in [
        (2, "legacy;common/franchise/playbooks/playbook_off-000.xml", 1234, 0),
        (3, "legacy;common/franchise/frantkdata/0/franchise-tuning-binary.ftc", 5678, 0),
        (4, "legacy;common/luascripts/offense.lua", 910, 0),
        (5, "legacy;Collector (ContentShared/global/RtamStorages/Gameplay_Common)", 0, 0xBD9BFB65),
    ]:
        add_common(3, idx, f"00000000-0000-0000-0000-00000000000{idx}", 0, 0x08 if handler == 0 else 0, handler, ud)
        recs += struct.pack("<7I", 0, 0, 0, lsize, fbmod_inspect.fnv1(ud[7:]), fbmod_inspect.fnv1(ud[7:]), 0)
        if handler == 0:
            recs += struct.pack("<ii", -1, 0)
    # 6: res
    add_common(2, 6, "content/ui/test_res", 184, 0, 0, "")
    recs += struct.pack("<IQi", 0x6BDE20BA, 0x123456789ABCDEF0, 0)

    head = bytearray()
    head += b"FROSTY\x00\x01"
    head += struct.pack("<I", 9)
    data_offset_pos = len(head)
    head += struct.pack("<qi", 0, len(payloads))
    head.append(len("Madden27"))
    head += b"Madden27"
    head += struct.pack("<I", 3487916)
    head += b"\xbb" * 20
    for s in ("Synthetic Test", "JR (Project Mu)", "1.0", "Gameplay", "Test", ""):
        head += _pack_cstr(s)
    head += struct.pack("<i", 8)
    head += recs

    data_offset = len(head)
    struct.pack_into("<q", head, data_offset_pos, data_offset)

    table = bytearray()
    off = 0
    for p in payloads:
        table += struct.pack("<qq", off, len(p))
        off += len(p)

    path.write_bytes(bytes(head) + bytes(table) + b"".join(payloads))
    return path


def test_help_writes_nothing_and_missing_input_fails(tmp_path):
    out_file = tmp_path / "should_not_exist.json"
    res_help = subprocess.run(
        [sys.executable, "-m", "tools.franchise_mod_inventory", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_help.returncode == 0
    assert "usage:" in res_help.stdout.lower()
    assert not out_file.exists()

    missing = tmp_path / "missing.fbmod"
    res_missing = subprocess.run(
        [sys.executable, "-m", "tools.franchise_mod_inventory", str(missing), "--out", str(out_file)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_missing.returncode != 0
    assert "not found" in res_missing.stderr.lower()
    assert not out_file.exists()


def test_synthetic_inventory_groups_all_kinds(tmp_path):
    fbmod = _build_synthetic_fbmod(tmp_path / "synth.fbmod")
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps({
        "slug": "test_slug",
        "ops": [{"op": "ebx-set", "asset": "football/attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue",
                 "path": "MultiplierRb", "value": 2.1}],
    }), encoding="utf-8")

    inv = franchise_mod_inventory.build_inventory(fbmod, recipe_path=recipe)
    assert inv["mod"]["resource_count"] == 8
    assert inv["mod"]["encrypted_count"] == 7
    assert inv["mod"]["empty_count"] == 1
    assert inv["mod"]["unencrypted_count"] == 0
    assert inv["groups"]["ebx"]["records"] == 1
    assert inv["groups"]["ebx"]["covered_by_supersim_build"] == 1
    assert inv["groups"]["legacy_xml"]["records"] == 1
    assert inv["groups"]["legacy_ftc"]["records"] == 1
    assert inv["groups"]["legacy_lua"]["records"] == 1
    assert inv["groups"]["legacy_collector"]["records"] == 1
    assert inv["groups"]["res"]["records"] == 1
    assert inv["groups"]["embedded"]["records"] == 2
    assert inv["groups"]["legacy_xml"]["harness_writable_today"] is True
    assert inv["groups"]["res"]["harness_writable_today"] is False

    out_json = tmp_path / "out.json"
    res = subprocess.run(
        [sys.executable, "-m", "tools.franchise_mod_inventory", str(fbmod), "--recipe", str(recipe), "--json", "--out", str(out_json)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res.returncode == 0, res.stderr
    assert out_json.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["mod"]["title"] == "Synthetic Test"


@pytest.mark.skipif(not FRANCHISE_22.is_file(), reason="FranchiseMod2.2.fbmod not present locally")
def test_real_franchise_mod_2_2_inventory_matches_doc():
    read22 = ROOT / "data" / "p4" / "read22" / "sb22_supersim_read.json"
    recipe = ROOT / "data" / "mod_builds" / "franchise_supersim_b3487916" / "recipe.json"
    index = ROOT / "data" / "mod_builds" / "_index" / "madden27_assets.sqlite"
    inv = franchise_mod_inventory.build_inventory(
        FRANCHISE_22,
        read22_path=read22 if read22.is_file() else None,
        recipe_path=recipe if recipe.is_file() else None,
        index_path=index if index.is_file() else None,
    )
    assert inv["mod"]["file_size"] == 8446667
    assert inv["mod"]["resource_count"] == 442
    assert inv["mod"]["data_count"] == 403
    assert inv["mod"]["encrypted_count"] == 438
    assert inv["mod"]["empty_count"] == 4
    assert inv["mod"]["unencrypted_count"] == 0
    assert inv["groups"]["ebx"]["records"] == 159
    assert inv["groups"]["legacy_xml"]["records"] == 264
    assert inv["groups"]["legacy_xml"]["distinct_payloads"] == 229
    assert inv["groups"]["legacy_ftc"]["records"] == 4
    assert inv["groups"]["legacy_lua"]["records"] == 7
    assert inv["groups"]["legacy_collector"]["records"] == 3
    assert inv["groups"]["res"]["records"] == 0
    assert inv["groups"]["bundle"]["records"] == 0
    assert inv["groups"]["fsfile"]["records"] == 0
    assert inv["groups"]["chunk_other"]["records"] == 0
    assert inv["groups"]["embedded"]["records"] == 5

    if recipe.is_file():
        assert inv["groups"]["ebx"]["covered_by_supersim_build"] == 157
    if read22.is_file():
        assert inv["groups"]["ebx"]["zero_diff_at_vanilla"] == 2
    if index.is_file():
        assert inv["groups"]["ebx"]["in_asset_index"] == 159
        assert inv["groups"]["legacy_xml"]["in_asset_index"] == 264
        assert inv["groups"]["legacy_ftc"]["in_asset_index"] == 4
        assert inv["groups"]["legacy_lua"]["in_asset_index"] == 7

    assert INVENTORY_DOC.is_file()
    doc_text = INVENTORY_DOC.read_text(encoding="utf-8")
    assert "442" in doc_text
    assert "156" in doc_text and "108" in doc_text
    assert "EbxWriterRiff.GetClass" in doc_text
    assert "FMENC001" in doc_text
