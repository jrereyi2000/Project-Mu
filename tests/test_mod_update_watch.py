"""Offline tests for tools/mod_update_watch (HANDOFF M-5392).

Everything uses synthetic local metadata, synthetic format-9 .fbmod bytes, temp manager_config
files and temp coordination SQLite databases. No live Madden/MMC/pilot process is launched, no
network or paid API is touched, and no real manager_config or ModData directory is written.
"""
from __future__ import annotations

import json
import os
import sqlite3
import struct
import subprocess
import time
from unittest.mock import patch

from pathlib import Path

import pytest

from tests.test_fbmod_inspect import build_fbmod, chunk_fields, record
from tools.fbmod_inspect import ENCRYPTED_MAGIC, parse_fbmod
from tools.mod_update_watch import __main__ as cli
from tools.mod_update_watch import (
    compat, coord, live, notify, planner, scheduler, signals as sig, state as st, swap, tick,
)
from tools.mod_update_watch import web_updates as web

FP_OLD = "aa" * 20
FP_NEW = "bb" * 20
BUILD_OLD = 3491796
BUILD_NEW = 3500000
EA_OLD = "v-1.0.141.28472"
EA_NEW = "v-1.0.142.30100"
COLLECTOR_OLD = "955b4f17-2cdb-6e10-b0d3-56ff65ebdf41"
COLLECTOR_NEW = "11111111-2222-3333-4444-555555555555"


def write_cache_header(path, build, fingerprint, version=2):
    fp = bytes.fromhex(fingerprint)
    assert len(fp) == 20
    head = sig.CACHE_MAGIC + struct.pack("<I", version) + b"\x00" * 12
    head += struct.pack("<I", build) + fp + sig.ZSTD_MAGIC
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + b"\x00" * 32)


def write_ea_log(path, version=EA_OLD, event="game.sess.exit"):
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"event": event, "game_installed_version": version, "ts": time.time()})
    path.write_text(line + "\n", encoding="utf-8")


def make_metadata(root: Path, *, build=BUILD_OLD, fp=FP_OLD, exe_size=1024, ea=EA_OLD):
    game = root / "game"
    game.mkdir(parents=True, exist_ok=True)
    exe = game / "Madden27.exe"
    exe.write_bytes(b"MZ" + b"\x00" * max(0, exe_size - 2))
    ea_dir = root / "ea_logs"
    write_ea_log(ea_dir / "EADesktop.log", ea)
    manager = root / "MMC" / "MMC_ModManager_v1.1.0.7"
    editor = root / "MMC" / "MMC_Editor_v1.1.0.7"
    for folder, sdk_size in ((manager, 25131520), (editor, 25126912)):
        (folder / "Profiles").mkdir(parents=True, exist_ok=True)
        (folder / "Profiles" / "MADDEN27SDK.dll").write_bytes(b"\x00" * min(sdk_size, 1024))
        (folder / "Caches").mkdir(parents=True, exist_ok=True)
        write_cache_header(folder / "Caches" / "madden27.cache", build, fp)
    (manager / "crashlog.txt").write_text("ok\n", encoding="utf-8")
    cfg = root / "manager_config.json"
    write_config(cfg)
    return {
        "game_dir": str(game),
        "ea_log_dir": str(ea_dir),
        "manager_dir": str(manager),
        "editor_dir": str(editor),
        "config_path": str(cfg),
    }


def make_mod_bytes(*, game_version=BUILD_OLD, header_hash=FP_OLD, title="Mu Test Mod",
                   ebx_targets=(), legacy_collector=None, legacy_file=None, add_extra=False):
    records = []
    payloads = [ENCRYPTED_MAGIC + b"\x00" * 32]
    for name in ebx_targets:
        records.append(record(1, 0, name, size=100))
    if add_extra:
        records.append(record(1, 0, "added/only/asset", size=100, flags=8))
    if legacy_file:
        records.append(record(3, 0, "aaaaaaaa-1111-2222-3333-444444444444",
                              user_data="legacy;" + legacy_file) + chunk_fields(0, 0, 0, first_mip=-1))
    if legacy_collector:
        guid, label = legacy_collector
        records.append(record(3, 0, guid, size=32, handler=0xBD9BFB65,
                              user_data=f"legacy;Collector ({label})")
                       + chunk_fields(0, 0, 0, handler=0xBD9BFB65))
    raw = bytearray(build_fbmod(payloads=payloads, records=records, title=title,
                                game_version=game_version, version="1.0-b%d" % game_version))
    raw[37:57] = bytes.fromhex(header_hash)
    return bytes(raw)


def write_mod(path: Path, **kwargs):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(make_mod_bytes(**kwargs))
    return path


PACK_BASE = "Mu_FranchiseOnlyB3491796.fbmod:True|ThirdParty.fbmod:True|Mu_Other.fbmod:True|Mu_Off.fbmod:False"
PACK_TEST = ("Mu_FranchiseOnlyB3491796.fbmod:True|ThirdParty.fbmod:True|Mu_Other.fbmod:True|"
             "Mu_Off.fbmod:False|Mu_Extra.fbmod:True")
PACK_TUNE = "Mu_FranchiseOnlyB3491796.fbmod:True|ThirdParty.fbmod:True|Mu_Other.fbmod:True"


def write_config(path: Path, extra_enabled=None):
    test_pack = PACK_TEST
    if extra_enabled:
        test_pack += "|" + "|".join(f"{n}:True" for n in extra_enabled)
    cfg = {
        "Games": {
            "Madden27": {
                "Packs": {
                    "Mu Base": PACK_BASE,
                    "Mu Test": test_pack,
                    "Mu Tune": PACK_TUNE,
                },
                "Options": {"SelectedPack": "Mu Base"},
            }
        },
        "CollegeFB27": {"Packs": {"Default": "x.fbmod:True"}},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return cfg


def make_mods_dir(root: Path, *, legacy_version=BUILD_OLD, collector_guid=COLLECTOR_OLD):
    mods = root / "Mods" / "Madden27"
    write_mod(mods / "Mu_FranchiseOnlyB3491796.fbmod", game_version=legacy_version,
              title="Mu Franchise Only", legacy_file="common/ui/node_fe/mainmenu/corenode.ast",
              legacy_collector=(collector_guid, "ContentShared/global/RtamStorages/Presentation_Common"))
    write_mod(mods / "ThirdParty.fbmod", game_version=BUILD_OLD, title="Third Party",
              ebx_targets=("content/objects/foo", "content/objects/missing_asset"), add_extra=True)
    write_mod(mods / "Mu_Other.fbmod", game_version=BUILD_OLD, title="Mu Other",
              ebx_targets=("content/objects/foo",))
    write_mod(mods / "Mu_Off.fbmod", game_version=BUILD_OLD, title="Mu Off")
    write_mod(mods / "Mu_Extra.fbmod", game_version=BUILD_OLD, title="Mu Extra")
    write_mod(mods / "Mu_FranchiseOnlyB3500000.fbmod", game_version=BUILD_NEW,
              title="Mu Franchise Only", legacy_file="common/ui/node_fe/mainmenu/corenode.ast",
              legacy_collector=(COLLECTOR_NEW, "ContentShared/global/RtamStorages/Presentation_Common"))
    return mods


def make_builds_dir(root: Path):
    folder = root / "franchise_only_b3491796"
    (folder / "work").mkdir(parents=True, exist_ok=True)
    (folder / "work" / "corenode_franchise_only.ast").write_bytes(b"EDITED-AST")
    (folder / "work" / "corenode_vanilla.ast").write_bytes(b"VANILLA-AST")
    recipe = {
        "slug": "franchise_only_b3491796",
        "title": "Mu Franchise Only",
        "author": "JR (Project Mu)",
        "version": "1.0-b3491796",
        "category": "User Interface",
        "description": "franchise only",
        "route": "harness",
        "ops": [{"op": "legacy-replace", "path": "common/ui/node_fe/mainmenu/corenode.ast",
                 "file": "work/corenode_franchise_only.ast"}],
    }
    (folder / "recipe.json").write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
    write_mod(folder / "franchise_only_b3491796.fbmod", game_version=BUILD_OLD,
              title="Mu Franchise Only")
    other = root / "yellow_first_down"
    other.mkdir(parents=True, exist_ok=True)
    (other / "recipe.json").write_text(json.dumps({
        "slug": "yellow_first_down", "title": "Mu Yellow", "author": "JR (Project Mu)",
        "version": "1.0", "category": "Cosmetic", "description": "x", "route": "harness",
        "ops": [{"op": "texture-recolor", "asset": "content/x", "recolor": {"mode": "tint", "color": "#FFD400"}}],
    }), encoding="utf-8")
    return root


def make_coord_db(path: Path, leases):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE leases (resource_key TEXT PRIMARY KEY, holder_label TEXT, lease_kind TEXT, "
        "purpose TEXT, expires_at TEXT)")
    for row in leases:
        conn.execute("INSERT INTO leases VALUES (?,?,?,?,?)", row)
    conn.commit()
    conn.close()
    return path


# ------------------------------------------------------------------------------------- signals
def test_cache_header_and_local_signals(tmp_path):
    meta = make_metadata(tmp_path)
    hdr = sig.read_cache_header(Path(meta["manager_dir"]) / "Caches" / "madden27.cache")
    assert hdr["magic_ok"] and hdr["build"] == BUILD_OLD and hdr["fingerprint"] == FP_OLD
    signals = sig.collect_local_signals(**meta)
    assert signals["ea_installed_version"] == EA_OLD
    assert signals["exe"]["exists"] and signals["exe"]["size"] == 1024
    assert signals["mmc"]["manager_sdk"]["sha256"]
    assert signals["manager_config"]["sha256"]
    base = sig.baseline_from_signals(signals)
    assert base["game_build"] == BUILD_OLD and base["fingerprint"] == FP_OLD
    assert base["source"] == "local_metadata"


def test_classify_mtime_touch_only_not_update(tmp_path):
    meta = make_metadata(tmp_path)
    base = sig.baseline_from_signals(sig.collect_local_signals(**meta))
    exe = Path(meta["game_dir"]) / "Madden27.exe"
    os.utime(exe, (time.time() + 120, time.time() + 120))
    signals = sig.collect_local_signals(**meta)
    cls = sig.classify(signals, base)
    assert cls["status"] == sig.STATUS_TOUCH_ONLY
    assert cls["hints"] == ["exe_mtime_changed"]
    # with harness info confirming the same build it stays a touch, never an update
    with_h = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_OLD,
                                         "cache_build": BUILD_OLD, "fingerprint": FP_OLD,
                                         "ebx_readable": True})
    cls2 = sig.classify(with_h, base)
    assert cls2["status"] == sig.STATUS_TOUCH_ONLY


def test_classify_hint_only_without_harness_then_confirmed(tmp_path):
    meta = make_metadata(tmp_path)
    base = sig.baseline_from_signals(sig.collect_local_signals(**meta))
    # size change is a stronger local hint, but still not authoritative without harness info
    (Path(meta["game_dir"]) / "Madden27.exe").write_bytes(b"MZ" + b"\x00" * 100)
    write_ea_log(Path(meta["ea_log_dir"]) / "EADesktop.log", EA_NEW)
    signals = sig.collect_local_signals(**meta)
    cls = sig.classify(signals, base)
    assert cls["status"] == sig.STATUS_UPDATE_HINT
    assert "exe_size_changed" in cls["hints"] and "ea_installed_version_changed" in cls["hints"]
    assert cls["authoritative"] is False
    # harness confirms the build moved -> UPDATE_CONFIRMED
    confirmed = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_NEW,
                                            "cache_build": BUILD_NEW, "fingerprint": FP_NEW,
                                            "ebx_readable": True})
    cls2 = sig.classify(confirmed, base)
    assert cls2["status"] == sig.STATUS_UPDATE_CONFIRMED
    assert cls2["game_build"] == BUILD_NEW and "layout fingerprint moved" in " ".join(cls2["reasons"])


def test_classify_cache_stale_writer_blocked_layout_and_unchanged(tmp_path):
    meta = make_metadata(tmp_path)
    base = sig.baseline_from_signals(sig.merge_signals(
        sig.collect_local_signals(**meta),
        {"ok": True, "game_build": BUILD_OLD, "cache_build": BUILD_OLD,
         "fingerprint": FP_OLD, "ebx_readable": True}))
    signals = sig.collect_local_signals(**meta)
    stale = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_OLD,
                                        "cache_build": BUILD_OLD - 1, "fingerprint": FP_OLD,
                                        "ebx_readable": True})
    assert sig.classify(stale, base)["status"] == sig.STATUS_CACHE_STALE
    blocked = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_OLD,
                                          "cache_build": BUILD_OLD, "fingerprint": FP_OLD,
                                          "ebx_readable": False})
    assert sig.classify(blocked, base)["status"] == sig.STATUS_WRITER_BLOCKED
    layout = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_OLD,
                                         "cache_build": BUILD_OLD, "fingerprint": FP_NEW,
                                         "ebx_readable": True})
    assert sig.classify(layout, base)["status"] == sig.STATUS_LAYOUT_CHANGED
    same = sig.merge_signals(signals, {"ok": True, "game_build": BUILD_OLD,
                                       "cache_build": BUILD_OLD, "fingerprint": FP_OLD,
                                       "ebx_readable": True})
    assert sig.classify(same, base)["status"] == sig.STATUS_UNCHANGED


# -------------------------------------------------------------------------------------- compat
def test_audit_packs_collector_targets_and_invariant(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    listing = {"ebx": ["content/objects/foo"], "res": [], "chunk": [], "legacy": []}
    expected = {"ContentShared/global/RtamStorages/Presentation_Common": COLLECTOR_NEW}
    report = compat.audit_packs(config_path=meta["config_path"], mods_dir=mods, new_build=BUILD_NEW,
                                listing=listing, expected_collectors=expected)
    assert report["packs"]["Mu Base"]["enabled"] == 3
    assert report["packs"]["Mu Test"]["enabled"] == 4
    fo = report["mods"]["Mu_FranchiseOnlyB3491796.fbmod"]
    assert fo["mu_owned"]
    assert fo["verdict"] == "BROKEN"
    codes = {i["code"] for i in fo["issues"]}
    assert "STALE_BUILD" in codes and "LEGACY_COLLECTOR_STALE" in codes
    third = report["mods"]["ThirdParty.fbmod"]
    assert third["verdict"] == "BROKEN"
    assert third["missing"]["ebx"] == ["content/objects/missing_asset"]
    # added record must not be treated as a target
    assert "added/only/asset" not in (third.get("target_names") or {}).get("ebx", [])
    other = report["mods"]["Mu_Other.fbmod"]
    assert other["verdict"] == "STALE_UNVERIFIED"
    assert report["mu_test_invariant"]["ok"] is True


def test_audit_packs_without_listing_flags_legacy_rebuild_and_sqlite_listing(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    report = compat.audit_packs(config_path=meta["config_path"], mods_dir=mods, new_build=BUILD_NEW)
    fo = report["mods"]["Mu_FranchiseOnlyB3491796.fbmod"]
    assert fo["target_presence"] == "UNCHECKED"
    assert "LEGACY_REBUILD_REQUIRED" in {i["code"] for i in fo["issues"]}
    assert fo["verdict"] == "REBUILD_REQUIRED"
    # sqlite listing read-only support
    db = tmp_path / "idx.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE assets (name TEXT, kind TEXT)")
    conn.executemany("INSERT INTO assets VALUES (?,?)",
                     [("content/objects/foo", "ebx"), ("content/objects/missing_asset", "res")])
    conn.commit()
    conn.close()
    listing = compat.load_asset_listing(db)
    rep2 = compat.audit_packs(config_path=meta["config_path"], mods_dir=mods, new_build=BUILD_NEW,
                              listing=listing)
    third = rep2["mods"]["ThirdParty.fbmod"]
    # missing_asset is listed as res, not ebx, so the ebx target is absent
    assert "content/objects/missing_asset" in third["missing"].get("ebx", [])


def test_mu_test_invariant_detects_violation(tmp_path):
    p = tmp_path / "cfg.json"
    write_config(p, extra_enabled=["Mu_SecondExtra.fbmod"])
    cfg = compat.load_manager_config(p)
    inv = compat.check_mu_test_invariant(cfg)
    assert inv["ok"] is False and len(inv["extra_enabled"]) == 2


# ------------------------------------------------------------------------------------- planner
def test_plan_rebuilds_new_slug_precheck_and_existing_folder(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    builds = make_builds_dir(tmp_path / "mod_builds")
    expected = {"ContentShared/global/RtamStorages/Presentation_Common": COLLECTOR_NEW}
    audit = compat.audit_packs(config_path=meta["config_path"], mods_dir=mods, new_build=BUILD_NEW,
                               expected_collectors=expected)
    plan = planner.plan_rebuilds(audit, builds, BUILD_NEW)
    assert plan["summary"]["rebuild_builds"] == 1
    entry = plan["rebuilds"][0]
    assert entry["old_mod"] == "Mu_FranchiseOnlyB3491796.fbmod"
    assert entry["new_slug"] == "franchise_only_b3500000"
    assert entry["new_mod"] == "Mu_FranchiseOnlyB3500000.fbmod"
    assert entry["new_version"] == "1.0-b3500000"
    assert entry["recipe_proposal"]["slug"] == "franchise_only_b3500000"
    assert entry["blocked"] is None
    assert any("tools.mod_builder build franchise_only_b3500000" in c for c in entry["commands"])
    assert entry["steps"][0]["kind"] == "vanilla_precheck"
    assert entry["steps"][1]["kind"] == "harness_precheck"
    assert entry["old_file_untouched"] is True
    # third-party mod is never auto-rebuilt; it is a JR decision
    manual_mods = {m["mod"] for m in plan["manual"]}
    assert "ThirdParty.fbmod" in manual_mods
    tm = next(m for m in plan["manual"] if m["mod"] == "ThirdParty.fbmod")
    assert tm["owner"] == "third_party" and len(tm["options"]) >= 2
    # an existing new build folder blocks overwrite
    (builds / "franchise_only_b3500000").mkdir()
    plan2 = planner.plan_rebuilds(audit, builds, BUILD_NEW)
    entry2 = plan2["rebuilds"][0]
    assert entry2["blocked"] and entry2["commands"] == []
    assert entry2["new_dir_exists"] is True


# ---------------------------------------------------------------------------------------- swap
def _swap_fixture(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    return meta, mods


def test_swap_plan_preserves_order_flags_and_apply_rollback(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg_path = Path(meta["config_path"])
    original = cfg_path.read_bytes()
    plan = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                          mods_dir=mods, now="20261217-120000")
    assert plan["dry_run"] is True and plan["changes"]
    assert plan["packs_touched"] == ["Mu Base", "Mu Test", "Mu Tune"]
    assert plan["missing_new_files"] == []
    assert plan["mu_test_invariant_before"]["ok"] is True
    assert plan["mu_test_invariant_after"]["ok"] is True
    assert not Path(plan["backup_path"]).exists()
    assert cfg_path.read_bytes() == original
    for change in plan["changes"]:
        assert change["enabled"] is True and change["position_preserved"] is True
    # dry-run apply writes nothing
    dry = swap.apply_swap(plan, dry_run=True)
    assert dry["applied"] is False and "new_config" not in dry
    assert cfg_path.read_bytes() == original
    # real apply: backup written, config swapped in place
    applied = swap.apply_swap(plan, dry_run=False, rollback_record_path=tmp_path / "rollback.json")
    assert applied["applied"] is True
    assert Path(applied["backup_path"]).read_bytes() == original
    new_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    base_entries = compat.parse_pack(new_cfg["Games"]["Madden27"]["Packs"]["Mu Base"])
    assert base_entries[0] == ("Mu_FranchiseOnlyB3500000.fbmod", True)
    assert len(base_entries) == 4
    assert base_entries[3] == ("Mu_Off.fbmod", False)
    assert Path(mods / "Mu_FranchiseOnlyB3491796.fbmod").exists()  # old file untouched
    # old name gone from every touched pack
    for pack in ("Mu Base", "Mu Test", "Mu Tune"):
        assert "Mu_FranchiseOnlyB3491796.fbmod" not in new_cfg["Games"]["Madden27"]["Packs"][pack]
    # rollback dry-run then apply restores exact bytes
    rec = json.loads((tmp_path / "rollback.json").read_text(encoding="utf-8"))
    r_dry = swap.rollback_swap(rec, dry_run=True)
    assert r_dry["restored"] is False and cfg_path.read_bytes() != original
    r = swap.rollback_swap(rec, dry_run=False)
    assert r["restored"] is True and cfg_path.read_bytes() == original


def test_swap_refuses_stale_plan_missing_new_and_clears_moddata_only_when_gated(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg_path = Path(meta["config_path"])
    plan = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                          mods_dir=mods)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(
            swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "NoSuchFile.fbmod"},
                           mods_dir=mods), dry_run=False)
    plan_missing = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "NoSuchFile.fbmod"},
                                  mods_dir=mods)
    assert plan_missing["missing_new_files"] == ["NoSuchFile.fbmod"]
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan_missing, dry_run=False)
    # allow_missing_new opt-in still applies (test fixture path)
    # stale plan refused when config changed after planning
    cfg_path.write_text(cfg_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan, dry_run=False)
    # moddata clearing gated behind clear_moddata + moddata_dir
    cfg_path.write_text(json.dumps(json.loads(cfg_path.read_text(encoding="utf-8")), indent=2), encoding="utf-8")
    moddata = tmp_path / "ModData"
    for pack in ("Mu Base", "Mu Test", "Mu Tune", "Mu Other"):
        (moddata / pack).mkdir(parents=True, exist_ok=True)
        (moddata / pack / "file.txt").write_text("x", encoding="utf-8")
    plan2 = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                           mods_dir=mods, clear_moddata=True, moddata_dir=moddata)
    res = swap.apply_swap(plan2, dry_run=False, clear_moddata=False, moddata_dir=moddata)
    assert res["moddata_cleared"] == []
    assert (moddata / "Mu Base").exists()
    # second run with clearing on
    cfg_path.write_text(json.dumps({"Games": {"Madden27": {
        "Packs": {"Mu Base": PACK_BASE, "Mu Test": PACK_TEST, "Mu Tune": PACK_TUNE},
        "Options": {"SelectedPack": "Mu Base"}}}}, indent=2), encoding="utf-8")
    plan3 = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                           mods_dir=mods, clear_moddata=True, moddata_dir=moddata)
    res3 = swap.apply_swap(plan3, dry_run=False, clear_moddata=True, moddata_dir=moddata)
    assert set(res3["moddata_cleared"]) == {str((moddata / p).resolve()) for p in ("Mu Base", "Mu Test", "Mu Tune")}
    assert not (moddata / "Mu Base").exists()
    assert (moddata / "Mu Other").exists()


# ---------------------------------------------------------------------------------------- coord
def test_coord_lease_and_process_busy(tmp_path):
    now = "2026-12-17T12:00:00Z"
    db = make_coord_db(tmp_path / "coord.db", [
        ("Madden PC", "new-build-recovery-dec17", "general", "recovery", "2026-12-17T13:00:00Z"),
        ("pc:pc2", "other", "general", "pc2", "2026-12-17T13:00:00Z"),
        ("file:x", "builder", "file", "work", "2026-12-17T13:00:00Z"),
        ("old PC", "dead", "general", "expired", "2026-12-17T11:00:00Z"),
    ])
    snap = coord.read_coord_leases(db, now=now)
    assert snap["available"] and len(snap["leases"]) == 3
    busy = coord.check_pc_busy(coord_snapshot=snap, processes=["/usr/bin/python3 -m tools.madden_pilot launch"],
                               self_label="mod-update-watcher", now=now)
    assert busy["busy"] and any("Madden PC" in r for r in busy["reasons"])
    assert any("madden_pilot" in r for r in busy["reasons"])
    # own lease ignored; non-PC file lease ignored
    only_file = coord.read_coord_leases(make_coord_db(tmp_path / "c2.db", [
        ("file:y", "builder", "file", "work", "2026-12-17T13:00:00Z")]), now=now)
    assert coord.check_pc_busy(coord_snapshot=only_file, now=now)["busy"] is False
    own = coord.read_coord_leases(make_coord_db(tmp_path / "c3.db", [
        ("pc:pc1", "mod-update-watcher", "harness", "own harness", "2026-12-17T13:00:00Z")]), now=now)
    assert coord.check_pc_busy(coord_snapshot=own, self_label="mod-update-watcher", now=now)["busy"] is False
    procs = ["C:\\Program Files\\EA Games\\Madden NFL 27\\Madden27.exe", "python3 -m pipeline.watch_save"]
    reasons = coord.process_busy_reasons(procs)
    assert any("Madden27.exe" in r for r in reasons) and any("watch_save" in r for r in reasons)
    missing = coord.read_coord_leases(tmp_path / "none.db", now=now)
    assert missing["available"] is False and not (tmp_path / "none.db").exists()


def test_apply_swap_clear_moddata_without_dir_refuses_before_writing(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg_path = Path(meta["config_path"])
    original = cfg_path.read_bytes()
    plan = swap.plan_swap(cfg_path, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                          mods_dir=mods)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan, dry_run=False, clear_moddata=True, moddata_dir=None)
    assert cfg_path.read_bytes() == original


def test_coord_db_unavailable_is_fail_closed_for_pc_work(tmp_path):
    res = coord.check_pc_busy(coord_db=tmp_path / "missing.db")
    assert res["busy"] is True
    assert any("fail closed" in r for r in res["reasons"])


# ----------------------------------------------------------------------------------------- tick
def _tick_fixture(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    builds = make_builds_dir(tmp_path / "mod_builds")
    state_path = tmp_path / "state.json"
    base_signals = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    old_info = {"ok": True, "game_build": BUILD_OLD, "cache_build": BUILD_OLD,
                "fingerprint": FP_OLD, "ebx_readable": True, "ebx_count": 1456892}
    base = sig.baseline_from_signals(sig.merge_signals(base_signals, old_info))
    doc = st.empty_state()
    st.init_baseline(doc, base)
    st.save_state(state_path, doc)
    new_info = {"ok": True, "game_build": BUILD_NEW, "cache_build": BUILD_NEW,
                "fingerprint": FP_NEW, "ebx_readable": True, "ebx_count": 1456892}
    return meta, mods, builds, state_path, new_info


def test_tick_no_baseline_then_unchanged_and_touch_ignored(tmp_path):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    empty = st.empty_state()
    res = tick.run_tick(signals=sig.collect_local_signals(**{k: meta[k] for k in (
        "game_dir", "ea_log_dir", "manager_dir", "editor_dir", "config_path")}),
        state=empty, config_path=meta["config_path"], mods_dir=mods, builds_dir=builds,
        coord_snapshot={"available": True, "leases": []})
    assert res["status"] == "NO_BASELINE"
    # unchanged tick
    base_signals = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    cur = st.load_state(state_path)
    res2 = tick.run_tick(signals=sig.merge_signals(base_signals, {
        "ok": True, "game_build": BUILD_OLD, "cache_build": BUILD_OLD,
        "fingerprint": FP_OLD, "ebx_readable": True}), state=cur,
        config_path=meta["config_path"], mods_dir=mods, builds_dir=builds)
    assert res2["status"] == "NO_CHANGE"
    # mtime-only touch never builds a report or notification
    exe = Path(meta["game_dir"]) / "Madden27.exe"
    os.utime(exe, (time.time() + 300, time.time() + 300))
    touch_signals = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    res3 = tick.run_tick(signals=touch_signals, state=cur, config_path=meta["config_path"],
                         mods_dir=mods, builds_dir=builds)
    assert res3["status"] == "TOUCH_IGNORED" and res3["report"] is None and res3["notification"] is None


def test_tick_confirmed_ready_dry_run_and_deferred_when_pc_busy(tmp_path):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    base_signals = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    signals = sig.merge_signals(base_signals, new_info)
    # busy -> deferred, no audit/report/notification
    busy_snap = {"available": True, "leases": [{
        "resource_key": "Madden PC", "holder_label": "new-build-recovery-dec17",
        "lease_kind": "general", "purpose": "recovery", "expires_at": "2099-01-01T00:00:00Z"}]}
    res = tick.run_tick(signals=signals, state=doc, config_path=meta["config_path"],
                        mods_dir=mods, builds_dir=builds, coord_snapshot=busy_snap,
                        listing={"ebx": ["content/objects/foo"], "res": [], "chunk": [], "legacy": []})
    assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True
    assert res["report"] is None and res["notification"] is None
    assert any("Madden PC" in r for r in res["defer_reasons"])
    # free PC -> offline audit + rebuild + swap plans + QUESTION preview
    free_snap = {"available": True, "leases": []}
    calls = []
    res2 = tick.run_tick(signals=signals, state=doc, config_path=meta["config_path"],
                         mods_dir=mods, builds_dir=builds, coord_snapshot=free_snap,
                         listing={"ebx": ["content/objects/foo"], "res": [], "chunk": [], "legacy": []},
                         expected_collectors={"ContentShared/global/RtamStorages/Presentation_Common": COLLECTOR_NEW},
                         dry_run=True, persist=True, post=True, notify_runner=lambda m: calls.append(m),
                         state_path=state_path)
    assert res2["status"] == "UPDATE_CONFIRMED_READY"
    assert res2["notification_sent"] is False and calls == []
    assert res2["state_written"] is False and "dry_run" in str(res2.get("state_write_skipped"))
    rep = res2["report"]
    assert rep["build"]["old_game_build"] == BUILD_OLD and rep["build"]["new_build"] == BUILD_NEW
    assert rep["audit"]["summary"]["verdict_counts"]["BROKEN"] >= 1
    assert rep["rebuild_plan"]["rebuilds"][0]["new_mod"] == "Mu_FranchiseOnlyB3500000.fbmod"
    assert rep["swap_plan"]["changes"]
    msg = res2["notification"]
    assert msg["kind"] == "QUESTION" and "jr" in msg["to"] and "orchestrator-19" in msg["to"]
    assert f"{BUILD_OLD} -> {BUILD_NEW}" in msg["body"]
    assert not any(line.startswith("## ") or line.startswith("**Kind:**") for line in msg["body"].splitlines())
    # baseline unchanged in state
    assert st.load_state(state_path)["baseline"]["game_build"] == BUILD_OLD


def test_tick_apply_persist_post_and_accept_baseline(tmp_path):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    base_signals = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    signals = sig.merge_signals(base_signals, new_info)
    calls, ntfy_calls = [], []
    res = tick.run_tick(
        signals=signals, state=doc, config_path=meta["config_path"], mods_dir=mods,
        builds_dir=builds, coord_snapshot={"available": True, "leases": []},
        state_path=state_path, report_path=tmp_path / "last_report.json",
        persist=True, dry_run=False, post=True,
        notify_runner=lambda m: (calls.append(m), {"sent": True})[1],
        ntfy_runner=lambda p: (ntfy_calls.append(p), {"sent": True})[1],
    )
    assert res["notification_sent"] is True and len(calls) == 1 and len(ntfy_calls) == 1
    assert res["state_written"] is True and (tmp_path / "last_report.json").exists()
    saved = st.load_state(state_path)
    assert saved["baseline"]["game_build"] == BUILD_OLD  # baseline only moves explicitly
    assert any(e["event"] == "update.confirmed" for e in saved["history"])
    assert saved["last_tick"]["status"] == "UPDATE_CONFIRMED_READY"
    # accept new baseline explicitly
    new_sig = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    new_sig = sig.merge_signals(new_sig, new_info)
    st.init_baseline(saved, sig.baseline_from_signals(new_sig), event="baseline.accepted")
    st.save_state(state_path, saved)
    saved2 = st.load_state(state_path)
    assert saved2["baseline"]["game_build"] == BUILD_NEW
    assert any(e["event"] == "baseline.accepted" for e in saved2["history"])


# ---------------------------------------------------------------------------------------- notify
def test_notify_send_gated_dry_run_and_runner():
    preview = notify.compose_hint_message(
        {"hints": ["exe_size_changed"], "reasons": []}, baseline={"game_build": BUILD_OLD})
    msg = preview["message"]
    assert msg["kind"] == "NOTICE" and "exe_size_changed" in msg["body"]
    calls = []
    dry = notify.send_board_message(msg, dry_run=True, runner=lambda m: calls.append(m) or {"sent": True})
    assert dry["sent"] is False and dry["dry_run"] is True and calls == []
    sent = notify.send_board_message(msg, dry_run=False, runner=lambda m: calls.append(m) or {"sent": True})
    assert sent == {"sent": True} and len(calls) == 1
    n_calls = []
    nt = notify.send_ntfy({"title": "t", "message": "m", "priority": "high"}, dry_run=True,
                          runner=lambda p: n_calls.append(p))
    assert nt["sent"] is False and n_calls == []
    nt2 = notify.send_ntfy({"title": "t", "message": "m"}, dry_run=False,
                           runner=lambda p: n_calls.append(p) or {"sent": True})
    assert nt2 == {"sent": True} and len(n_calls) == 1


# ------------------------------------------------------------------------------------------- CLI
def test_cli_audit_plan_swap_apply_rollback_dry_run(tmp_path, capsys):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    cfg = Path(meta["config_path"])
    original = cfg.read_bytes()
    # audit exits 2 when issues exist and writes nothing
    rc = cli.main(["audit", "--config", str(cfg), "--mods-dir", str(mods),
                   "--new-build", str(BUILD_NEW), "--json"])
    assert rc == 2
    out = json.loads(capsys.readouterr().out)
    assert out["new_build"] == BUILD_NEW
    # plan-swap is dry-run by default
    rc = cli.main(["plan-swap", "--config", str(cfg),
                   "--replace", "Mu_FranchiseOnlyB3491796.fbmod=Mu_FranchiseOnlyB3500000.fbmod",
                   "--mods-dir", str(mods), "--json"])
    assert rc == 0
    plan_out = json.loads(capsys.readouterr().out)
    assert plan_out["dry_run"] is True and plan_out["changes"]
    assert cfg.read_bytes() == original
    # apply-swap without --apply stays dry-run
    rc = cli.main(["apply-swap", "--config", str(cfg),
                   "--replace", "Mu_FranchiseOnlyB3491796.fbmod=Mu_FranchiseOnlyB3500000.fbmod",
                   "--mods-dir", str(mods), "--json"])
    assert rc == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["applied"] is False
    assert cfg.read_bytes() == original
    # apply with --apply and rollback file, then rollback dry-run/apply
    rec = tmp_path / "rollback.json"
    rc = cli.main(["apply-swap", "--config", str(cfg),
                   "--replace", "Mu_FranchiseOnlyB3491796.fbmod=Mu_FranchiseOnlyB3500000.fbmod",
                   "--mods-dir", str(mods), "--rollback-record", str(rec), "--apply", "--json"])
    assert rc == 0
    ap = json.loads(capsys.readouterr().out)
    assert ap["applied"] is True and rec.exists() and cfg.read_bytes() != original
    rc = cli.main(["rollback", "--record", str(rec), "--json"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["restored"] is False
    assert cfg.read_bytes() != original
    rc = cli.main(["rollback", "--record", str(rec), "--apply", "--json"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["restored"] is True
    assert cfg.read_bytes() == original


def test_audit_without_mods_dir_marks_unchecked_not_broken(tmp_path):
    meta = make_metadata(tmp_path)
    report = compat.audit_packs(config_path=meta["config_path"], mods_dir=None, new_build=BUILD_NEW)
    assert report["summary"]["unchecked_file"]
    assert report["summary"]["broken"] == []


def test_cli_init_tick_and_accept_baseline_offline(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    # rewrite state path and run init with info json for the old build
    old_info_path = tmp_path / "old_info.json"
    old_info_path.write_text(json.dumps({"ok": True, "game_build": BUILD_OLD,
                                         "cache_build": BUILD_OLD, "fingerprint": FP_OLD,
                                         "ebx_readable": True}), encoding="utf-8")
    state2 = tmp_path / "state2.json"
    rc = cli.main(["init", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                   "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                   "--config", meta["config_path"], "--info-json", str(old_info_path),
                   "--state", str(state2), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["baseline"]["game_build"] == BUILD_OLD
    new_info_path = tmp_path / "new_info.json"
    new_info_path.write_text(json.dumps(new_info), encoding="utf-8")
    # tick without --apply is read-only even with --save-state/--post
    free_coord = make_coord_db(tmp_path / "free_cli_coord.db", [])
    with patch.object(coord, "collect_processes", return_value=[]):
        rc = cli.main(["tick", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                       "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                       "--config", meta["config_path"], "--mods-dir", str(mods),
                       "--builds-dir", str(builds), "--state", str(state2),
                       "--coord-db", str(free_coord),
                       "--info-json", str(new_info_path), "--save-state", "--post", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "UPDATE_CONFIRMED_READY" and out["dry_run"] is True
    assert out["notification_sent"] is False and out["state_written"] is False
    # accept-baseline without harness info is refused unless --allow-local
    rc = cli.main(["accept-baseline", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                   "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                   "--config", meta["config_path"], "--state", str(state2), "--json"])
    assert rc == 2
    capsys.readouterr()
    rc = cli.main(["accept-baseline", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                   "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                   "--config", meta["config_path"], "--info-json", str(new_info_path),
                   "--state", str(state2), "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["baseline"]["game_build"] == BUILD_NEW
    assert st.load_state(state2)["baseline"]["game_build"] == BUILD_NEW


# ------------------------------------------------------------------- M-5417/M-5470 regressions
def _confirmed_signals(meta, new_info):
    base = sig.collect_local_signals(
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"])
    return sig.merge_signals(base, new_info)


def test_tick_live_probe_gated_by_all_busy_sources_and_timeout_reason(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    signals = _confirmed_signals(meta, new_info)
    free = {"available": True, "leases": []}
    foreign = {"available": True, "leases": [{
        "resource_key": "Madden PC", "holder_label": "other-session", "lease_kind": "general",
        "purpose": "work", "expires_at": "2099-01-01T00:00:00Z"}]}
    # missing coord DB is fail-closed: no live probe, no send, deferred
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        calls = []
        res = tick.run_tick(signals=signals, state=doc, config_path=meta["config_path"],
                            mods_dir=mods, builds_dir=builds, coord_db=tmp_path / "absent.db",
                            probe_harness=True, post=True, dry_run=False,
                            notify_runner=lambda m: calls.append(m) or {"sent": True})
        assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True
        assert probe.call_count == 0 and calls == [] and res["notification_sent"] is False
        assert any("fail closed" in r for r in res["defer_reasons"])
    # live foreign lease and process each defer before probing, zero sends
    for kwargs in ({"coord_snapshot": foreign},
                   {"coord_snapshot": free, "processes": ["Madden27.exe"]}):
        with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
            calls = []
            res = tick.run_tick(signals=signals, state=doc, config_path=meta["config_path"],
                                mods_dir=mods, builds_dir=builds, probe_harness=True,
                                post=True, dry_run=False,
                                notify_runner=lambda m: calls.append(m) or {"sent": True}, **kwargs)
            assert res["status"] == "DEFERRED_PC_BUSY" and probe.call_count == 0
            assert calls == [] and res["notification"] is None
    # free explicit opt-in probes once
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res = tick.run_tick(signals=sig.collect_local_signals(**meta), state=doc,
                            config_path=meta["config_path"], mods_dir=mods, builds_dir=builds,
                            coord_snapshot=free, processes=[], probe_harness=True)
        assert res["status"] == "UPDATE_CONFIRMED_READY" and probe.call_count == 1
    # default never probes, and a busy hint posts nothing
    hint_meta_signals = sig.collect_local_signals(**meta)
    Path(hint_meta_signals["exe"]["path"]).write_bytes(b"MZ" + b"\x00" * 200)
    hint_signals = sig.collect_local_signals(**meta)
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        calls = []
        res = tick.run_tick(signals=hint_signals, state=doc, config_path=meta["config_path"],
                            mods_dir=mods, builds_dir=builds, coord_snapshot=foreign,
                            probe_harness=True, post=True, dry_run=False,
                            notify_runner=lambda m: calls.append(m) or {"sent": True})
        assert res["status"] == "DEFERRED_PC_BUSY" and probe.call_count == 0 and calls == []
        res_default = tick.run_tick(signals=hint_signals, state=doc,
                                    config_path=meta["config_path"], mods_dir=mods,
                                    builds_dir=builds, coord_snapshot=free)
        assert res_default["status"] == "HINT_UNCONFIRMED" and probe.call_count == 0
    # check-pc uses the same fail-closed configured-source check
    with patch.object(coord, "collect_processes", return_value=[]):
        rc = cli.main(["check-pc", "--coord-db", str(tmp_path / "absent.db"), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["busy"] is True and out["coord_available"] is False
    assert any("fail closed" in r for r in out["reasons"])
    # probe timeout keeps its reason as cache processing, never authority
    with patch("tools.mod_builder.harness.run",
               side_effect=Exception("MmcHarness info timed out after 600s")):
        res_timeout = tick.run_tick(signals=sig.collect_local_signals(**meta), state=doc,
                                    config_path=meta["config_path"], mods_dir=mods,
                                    builds_dir=builds, coord_snapshot=free, processes=[],
                                    probe_harness=True)
        cls = res_timeout["classification"]
        assert cls["authoritative"] is False
        assert "cache processing" in " ".join(cls["reasons"])
        assert "timed out" in " ".join(cls["reasons"])


def test_swap_apply_and_rollback_default_dry_run(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg = Path(meta["config_path"])
    original = cfg.read_bytes()
    plan = swap.plan_swap(cfg, {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"},
                          mods_dir=mods, now="20261217-120001", backup_dir=tmp_path / "backups")
    before_files = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
    applied_default = swap.apply_swap(plan)
    assert applied_default["applied"] is False and applied_default["dry_run"] is True
    assert cfg.read_bytes() == original
    assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")) == before_files
    assert not (tmp_path / "backups").exists()
    rec_path = tmp_path / "rollback.json"
    applied = swap.apply_swap(plan, dry_run=False, rollback_record_path=rec_path)
    assert applied["applied"] is True and cfg.read_bytes() != original
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    dry = swap.rollback_swap(rec)
    assert dry["restored"] is False and dry["dry_run"] is True and cfg.read_bytes() != original
    restored = swap.rollback_swap(rec, dry_run=False)
    assert restored["restored"] is True and cfg.read_bytes() == original


def test_swap_apply_verifies_replacements_before_any_write(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg = Path(meta["config_path"])
    original = cfg.read_bytes()
    repl = {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"}
    new_file = mods / "Mu_FranchiseOnlyB3500000.fbmod"
    # plan without mods_dir: location unknown, apply refuses without backup/write
    plan_no_dir = swap.plan_swap(cfg, repl)
    assert plan_no_dir["missing_new_files"] == ["Mu_FranchiseOnlyB3500000.fbmod"]
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan_no_dir, dry_run=False)
    assert cfg.read_bytes() == original and not Path(plan_no_dir["backup_path"]).exists()
    # deleted after plan
    plan = swap.plan_swap(cfg, repl, mods_dir=mods, now="20261217-120002",
                          backup_dir=tmp_path / "b2")
    saved = new_file.read_bytes()
    new_file.unlink()
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan, dry_run=False)
    assert cfg.read_bytes() == original and not (tmp_path / "b2").exists()
    # changed bytes after plan
    new_file.write_bytes(saved)
    plan2 = swap.plan_swap(cfg, repl, mods_dir=mods, now="20261217-120003",
                           backup_dir=tmp_path / "b3")
    new_file.write_bytes(saved + b"changed")
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan2, dry_run=False)
    assert cfg.read_bytes() == original and not (tmp_path / "b3").exists()
    # same bytes still applies explicitly
    new_file.write_bytes(saved)
    ok = swap.apply_swap(plan2, dry_run=False)
    assert ok["applied"] is True and Path(ok["backup_path"]).read_bytes() == original


def test_swap_clear_moddata_rejects_unsafe_targets_and_restores_on_rmtree_failure(tmp_path, monkeypatch):
    meta, mods = _swap_fixture(tmp_path)
    cfg = Path(meta["config_path"])
    original = cfg.read_bytes()
    repl = {"Mu_FranchiseOnlyB3491796.fbmod": "Mu_FranchiseOnlyB3500000.fbmod"}
    root = tmp_path / "ModData"
    root.mkdir()
    (root / "B").mkdir()
    (root / "B" / "keep").write_bytes(b"sentinel")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_bytes(b"outside")
    # direct pack symlink to sibling inside root and outside link; reject before any write
    (root / "Mu Base").symlink_to(root / "B", target_is_directory=True)
    plan = swap.plan_swap(cfg, repl, mods_dir=mods, clear_moddata=True, moddata_dir=root)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan, dry_run=False, clear_moddata=True, moddata_dir=root)
    assert cfg.read_bytes() == original and (root / "B" / "keep").read_bytes() == b"sentinel"
    (root / "Mu Base").unlink()
    (root / "Mu Base").symlink_to(outside, target_is_directory=True)
    plan = swap.plan_swap(cfg, repl, mods_dir=mods, clear_moddata=True, moddata_dir=root)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan, dry_run=False, clear_moddata=True, moddata_dir=root)
    assert cfg.read_bytes() == original and (outside / "keep").exists()
    (root / "Mu Base").unlink()
    # unsafe pack aliases/absolute/nested separators in config are rejected before writes
    for bad_name in ("../B", "/abs", "Mu Base/Sub"):
        bad_cfg = tmp_path / f"bad_{abs(hash(bad_name))}.json"
        bad_cfg.write_text(json.dumps({"Games": {"Madden27": {"Packs": {
            bad_name: "Mu_FranchiseOnlyB3491796.fbmod:True"}}}}), encoding="utf-8")
        bad_before = bad_cfg.read_bytes()
        bad_plan = swap.plan_swap(bad_cfg, repl, mods_dir=mods, clear_moddata=True,
                                  moddata_dir=root)
        with pytest.raises(swap.SwapError):
            swap.apply_swap(bad_plan, dry_run=False, clear_moddata=True, moddata_dir=root)
        assert bad_cfg.read_bytes() == bad_before and not Path(bad_plan["backup_path"]).exists()
    assert (root / "B" / "keep").exists() and (outside / "keep").exists()
    # mixed batch: valid first target and invalid final target -> first target survives too
    mixed = tmp_path / "mixed.json"
    mixed.write_text(json.dumps({"Games": {"Madden27": {"Packs": {
        "A": "Mu_FranchiseOnlyB3491796.fbmod:True",
        "Z": "Mu_FranchiseOnlyB3491796.fbmod:True"}}}}), encoding="utf-8")
    mixed_before = mixed.read_bytes()
    (root / "A").mkdir()
    (root / "A" / "keep").write_bytes(b"A-sentinel")
    (root / "Z").symlink_to(root / "B", target_is_directory=True)
    plan_mixed = swap.plan_swap(mixed, repl, mods_dir=mods, clear_moddata=True, moddata_dir=root)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan_mixed, dry_run=False, clear_moddata=True, moddata_dir=root)
    assert mixed.read_bytes() == mixed_before and (root / "A" / "keep").exists()
    assert (root / "B" / "keep").exists() and not Path(plan_mixed["backup_path"]).exists()
    # successful direct child clear
    (root / "Z").unlink()
    (root / "Z").mkdir()
    (root / "Z" / "x").write_bytes(b"Z")
    (root / "Other").mkdir()
    (root / "Other" / "keep").write_bytes(b"other")
    res = swap.apply_swap(plan_mixed, dry_run=False, clear_moddata=True, moddata_dir=root)
    assert set(res["moddata_cleared"]) == {str((root / "A").resolve()), str((root / "Z").resolve())}
    assert not (root / "A").exists() and not (root / "Z").exists()
    assert (root / "Other" / "keep").exists()
    # rmtree failure restores config
    cfg2 = Path(meta["config_path"])
    cfg2.write_bytes(original)
    (root / "Mu Base").mkdir()
    plan_fail = swap.plan_swap(cfg2, repl, mods_dir=mods, clear_moddata=True, moddata_dir=root)
    def boom(_target):
        raise OSError("simulated rmtree failure")
    monkeypatch.setattr(swap.shutil, "rmtree", boom)
    with pytest.raises(swap.SwapError):
        swap.apply_swap(plan_fail, dry_run=False, clear_moddata=True, moddata_dir=root)
    assert cfg2.read_bytes() == original


def test_target_audit_find_format_truncated_missing_kinds_and_sqlite_chunk(tmp_path):
    meta, mods = _swap_fixture(tmp_path)
    cfg = Path(meta["config_path"])
    # actual find output: records with name/kind; absent target flagged only with complete listing
    find_doc = {"ok": True, "pattern": "*", "count": 1, "truncated": False,
                "matches": [{"name": "a", "kind": "ebx", "type": "T"}]}
    listing_path = tmp_path / "find.json"
    listing_path.write_text(json.dumps(find_doc), encoding="utf-8")
    mod_ebx = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a", "gone"))
    rec = compat.audit_mod_bytes(mod_ebx, mod_name="a.fbmod", new_build=BUILD_NEW,
                                 listing=compat.load_asset_listing(listing_path))
    assert rec["verdict"] == "BROKEN" and rec["missing"] == {"ebx": ["gone"]}
    assert rec["target_presence"] == "CHECKED" and rec["listing_coverage"]["ebx"] == "complete"
    # truncated find result never claims missing
    listing_path.write_text(json.dumps(dict(find_doc, truncated=True)), encoding="utf-8")
    rec_trunc = compat.audit_mod_bytes(mod_ebx, mod_name="a.fbmod", new_build=BUILD_NEW,
                                       listing=compat.load_asset_listing(listing_path))
    assert rec_trunc["missing"] == {} and rec_trunc["verdict"] == "OK"
    assert rec_trunc["target_presence"] == "UNCHECKED"
    # JSON mapping lacking a kind leaves that kind unavailable, not checked/broken
    guid = "aaaaaaaa-1111-2222-3333-444444444444"
    raw_chunk = build_fbmod([b"x"], [record(3, 0, guid) + chunk_fields(0, 0, 0)], game_version=BUILD_NEW)
    partial = compat.audit_mod_bytes(raw_chunk, mod_name="chunk.fbmod", new_build=BUILD_NEW,
                                     listing={"ebx": ["a"]})
    assert partial["target_presence"] == "UNCHECKED" and partial["missing"] == {}
    assert partial["verdict"] == "OK" and partial["listing_coverage"]["chunk"] == "absent"
    # production-shaped SQLite index never emits chunks -> ordinary chunk mod not BROKEN
    db = tmp_path / "production_index.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE assets (name TEXT NOT NULL, kind TEXT NOT NULL, type TEXT, "
                 "PRIMARY KEY (name, kind)) WITHOUT ROWID")
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO meta VALUES ('schema', '2')")
    conn.execute("INSERT INTO assets VALUES ('a', 'ebx', 'T')")
    conn.execute("INSERT INTO assets VALUES ('r', 'res', 'Texture')")
    conn.commit()
    conn.close()
    sq = compat.audit_mod_bytes(raw_chunk, mod_name="chunk.fbmod", new_build=BUILD_NEW,
                                listing=compat.load_asset_listing(db))
    assert sq["missing"] == {} and sq["verdict"] == "OK"
    assert sq["target_presence"] == "UNCHECKED"
    assert sq["listing_coverage"]["ebx"] == "complete" and sq["listing_coverage"]["chunk"] == "absent"
    # explicit complete empty chunk list is real evidence and flags the missing chunk
    explicit_empty = compat.audit_mod_bytes(
        raw_chunk, mod_name="chunk.fbmod", new_build=BUILD_NEW,
        listing={"ebx": ["a"], "res": [], "chunk": [], "legacy": []})
    assert explicit_empty["missing"] == {"chunk": [guid]}
    assert explicit_empty["verdict"] == "BROKEN"
    assert explicit_empty["target_presence"] == "CHECKED"


def test_tick_failed_audit_reports_incomplete_and_never_sends(tmp_path):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    signals = _confirmed_signals(meta, new_info)
    cfg = Path(meta["config_path"])
    cases = [
        ("missing", lambda p: p.unlink() if p.exists() else None),
        ("invalid-json", lambda p: p.write_text("{not json", encoding="utf-8")),
        ("wrong-profile", lambda p: p.write_text(json.dumps(
            {"Games": {"CollegeFB27": {"Packs": {"Default": "x.fbmod:True"}}}}), encoding="utf-8")),
    ]
    for name, mutate in cases:
        if name != "missing":
            write_config(cfg)
        mutate(cfg)
        raw_before = cfg.read_bytes() if cfg.exists() else None
        calls, ntfy_calls = [], []
        res = tick.run_tick(signals=signals, state=doc, config_path=str(cfg), mods_dir=mods,
                            builds_dir=builds, coord_snapshot={"available": True, "leases": []},
                            post=True, dry_run=False,
                            notify_runner=lambda m: calls.append(m) or {"sent": True},
                            ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True})
        assert res["status"] == "UPDATE_CONFIRMED_AUDIT_FAILED", name
        assert res["deferred"] is False
        report = res["report"]
        assert report["incomplete"] is True and report["assessment_error"]
        assert report["audit"]["error"] and report["rebuild_plan"] is None and report["swap_plan"] is None
        assert res["notification"] is None and res.get("ntfy") is None
        assert res["notification_sent"] is False and calls == [] and ntfy_calls == []
        assert "update confirmed" in res["action"].lower()
        cur = cfg.read_bytes() if cfg.exists() else None
        assert cur == raw_before
        assert st.load_state(state_path)["baseline"]["game_build"] == BUILD_OLD


def test_invalid_receipt_not_authority_and_cli_rejects(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    baseline = (st.load_state(state_path))["baseline"]
    bad_build = sig.merge_signals({}, {"ebx_readable": True, "game_build": "bad"})
    cls = sig.classify(bad_build, baseline)
    assert cls["status"] != sig.STATUS_UNCHANGED and cls["authoritative"] is False
    assert cls["game_build"] is None and "invalid" in " ".join(cls["reasons"]).lower()
    timeout_cls = sig.classify(
        sig.merge_signals({}, {"ok": False, "error": "MmcHarness info timed out after 600s"}),
        baseline)
    assert timeout_cls["authoritative"] is False
    assert "cache processing" in " ".join(timeout_cls["reasons"]).lower()
    # baseline_from_signals never promotes invalid/failed receipt build
    assert sig.baseline_from_signals(bad_build)["game_build"] != "bad"
    failed = tmp_path / "failed_info.json"
    failed.write_text(json.dumps({"ok": False, "game_build": 4, "ebx_readable": False}),
                      encoding="utf-8")
    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps({"schema": 1, "baseline": baseline, "history": []}),
                          encoding="utf-8")
    before_state = state_file.read_bytes()
    for cmd in (
        ["init", "--state", str(state_file), "--info-json", str(failed)],
        ["accept-baseline", "--state", str(state_file), "--info-json", str(failed),
         "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
         "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
         "--config", meta["config_path"]],
        ["audit", "--config", meta["config_path"], "--info-json", str(failed)],
        ["plan-rebuild", "--info-json", str(failed), "--builds-dir", str(builds),
         "--config", meta["config_path"], "--mods-dir", str(mods)],
    ):
        rc = cli.main(cmd)
        assert rc == 2, cmd
        capsys.readouterr()
        assert state_file.read_bytes() == before_state
    # tick with invalid receipt reports invalid, keeps baseline and no ready state/report
    res = tick.run_tick(signals=sig.collect_local_signals(**meta),
                        state=st.load_state(state_path), config_path=meta["config_path"],
                        mods_dir=mods, builds_dir=builds,
                        coord_snapshot={"available": True, "leases": []},
                        info_json=failed)
    assert res["status"] == "INVALID_RECEIPT" and res["report"] is None
    assert res["classification"]["authoritative"] is False
    assert st.load_state(state_path)["baseline"]["game_build"] == BUILD_OLD
    # explicit local-only mode still works
    rc = cli.main(["accept-baseline", "--state", str(tmp_path / "local_state.json"),
                   "--allow-local", "--game-dir", meta["game_dir"],
                   "--ea-log-dir", meta["ea_log_dir"], "--manager-dir", meta["manager_dir"],
                   "--editor-dir", meta["editor_dir"], "--config", meta["config_path"], "--json"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["baseline"]["source"] == "local_metadata"


def test_vanilla_precheck_uses_prior_vanilla_export_multi_ops_and_blocks(tmp_path):
    builds = make_builds_dir(tmp_path / "builds")
    recipe = planner.scan_recipes(builds)[0]
    plan = planner.plan_recipe_rebuild(recipe, 3495249, builds)
    assert plan["blocked"] is None and plan["commands"]
    pre = next(s for s in plan["steps"] if s["kind"] == "harness_precheck")
    edited = Path(recipe["folder"]) / "work" / "corenode_franchise_only.ast"
    vanilla = (Path(recipe["folder"]) / "work" / "corenode_vanilla.ast").resolve()
    assert Path(pre["compare"][1]) == vanilla
    assert Path(pre["compare"][1]) != edited.resolve()
    assert vanilla.read_bytes() == b"VANILLA-AST" and edited.read_bytes() == b"EDITED-AST"
    assert pre["vanilla_file"] == str(vanilla) and pre["edited_file"] == "work/corenode_franchise_only.ast"
    # multiple ops each compare only their own prior vanilla export
    multi = tmp_path / "multi"
    (multi / "work").mkdir(parents=True)
    (multi / "work" / "a_edit.ast").write_bytes(b"EDIT-A")
    (multi / "work" / "a_vanilla.ast").write_bytes(b"VAN-A")
    (multi / "work" / "b_edit.ast").write_bytes(b"EDIT-B")
    (multi / "work" / "b_vanilla.ast").write_bytes(b"VAN-B")
    recipe_multi = {
        "slug": "multi_edit", "title": "Mu Multi", "author": "JR (Project Mu)",
        "version": "1.0", "category": "User Interface", "description": "x", "route": "harness",
        "ops": [
            {"op": "legacy-replace", "path": "a/vanilla.ast", "file": "work/a_edit.ast"},
            {"op": "legacy-replace", "path": "b/vanilla.ast", "file": "work/b_edit.ast"},
        ],
    }
    (multi / "recipe.json").write_text(json.dumps(recipe_multi), encoding="utf-8")
    recs = planner.scan_recipes(tmp_path)
    rec_multi = next(r for r in recs if r["slug"] == "multi_edit")
    plan_multi = planner.plan_recipe_rebuild(rec_multi, 3500000, tmp_path)
    compares = [s["compare"][1] for s in plan_multi["steps"] if s["kind"] == "harness_precheck"]
    assert len(compares) == 2
    assert {Path(c).name for c in compares} == {"a_vanilla.ast", "b_vanilla.ast"}
    assert all("_edit" not in Path(c).name for c in compares)
    assert plan_multi["blocked"] is None
    assert planner.plan_rebuilds_for_mods(["Mu_MultiEdit.fbmod"], tmp_path, 3500000
                                          )["rebuilds"][0]["steps"]
    # absent vanilla baseline blocks the plain rebuild
    (multi / "work" / "a_vanilla.ast").unlink()
    plan_absent = planner.plan_recipe_rebuild(rec_multi, 3500000, tmp_path)
    assert plan_absent["blocked"] and "vanilla" in plan_absent["blocked"].lower()
    assert plan_absent["commands"] == []
    # baseline identical to edited bytes (changed/unmodified evidence gone) blocks
    (multi / "work" / "a_vanilla.ast").write_bytes(b"EDIT-A")
    plan_same = planner.plan_recipe_rebuild(rec_multi, 3500000, tmp_path)
    assert plan_same["blocked"] and plan_same["commands"] == []
    # explicit baseline evidence with mismatched sha blocks; edited file as baseline blocks
    (multi / "work" / "a_vanilla.ast").write_bytes(b"VAN-A")
    rec_changed = json.loads((multi / "recipe.json").read_text(encoding="utf-8"))
    rec_changed["ops"][0]["vanilla_file"] = "work/a_vanilla.ast"
    rec_changed["ops"][0]["vanilla_sha256"] = "00" * 32
    (multi / "recipe.json").write_text(json.dumps(rec_changed), encoding="utf-8")
    rec_multi2 = next(r for r in planner.scan_recipes(tmp_path) if r["slug"] == "multi_edit")
    plan_changed = planner.plan_recipe_rebuild(rec_multi2, 3500000, tmp_path)
    assert plan_changed["blocked"] and plan_changed["commands"] == []
    rec_changed["ops"][0]["vanilla_file"] = "work/a_edit.ast"
    rec_changed["ops"][0].pop("vanilla_sha256")
    (multi / "recipe.json").write_text(json.dumps(rec_changed), encoding="utf-8")
    rec_multi3 = next(r for r in planner.scan_recipes(tmp_path) if r["slug"] == "multi_edit")
    plan_edited = planner.plan_recipe_rebuild(rec_multi3, 3500000, tmp_path)
    assert plan_edited["blocked"] and plan_edited["commands"] == []


# ------------------------------------------------------------------- M-5542/M-5567 regressions
def test_probe_requires_available_coord_clearance(tmp_path):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    # missing source and unavailable snapshot (with or without coord_db) are fail-closed busy
    for kwargs in ({},
                   {"coord_snapshot": {"available": False, "leases": [], "error": "db gone"}},
                   {"coord_db": tmp_path / "absent.db"}):
        busy = coord.check_pc_busy(**kwargs)
        assert busy["busy"] is True and busy["coord_available"] is False
        assert any("fail closed" in r for r in busy["reasons"])
    # no available clearance -> zero mocked probe calls, zero sends, zero report/state writes
    state_before = state_path.read_bytes()
    local_signals = sig.collect_local_signals(**meta)
    for name, extra_kwargs in (
        ("no-source", {}),
        ("unavailable-snapshot", {"coord_snapshot": {"available": False, "leases": [],
                                                     "error": "snapshot unavailable"}}),
        ("missing-db", {"coord_db": tmp_path / "missing.db"}),
    ):
        report_path = tmp_path / f"report_{name}.json"
        board_calls, ntfy_calls = [], []
        with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
            res = tick.run_tick(
                signals=local_signals, state=doc, config_path=meta["config_path"],
                mods_dir=mods, builds_dir=builds, report_path=report_path,
                state_path=state_path, probe_harness=True, post=True, persist=True,
                dry_run=False, notify_runner=lambda m: board_calls.append(m) or {"sent": True},
                ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
                **extra_kwargs,
            )
        assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True, name
        assert res["pc_busy"]["coord_available"] is False
        assert probe.call_count == 0, name
        assert board_calls == [] and ntfy_calls == [], name
        assert res["notification"] is None and res["report"] is None, name
        assert res["notification_sent"] is False and res["state_written"] is False, name
        assert not report_path.exists(), name
        assert state_path.read_bytes() == state_before, name
    # an explicitly available free snapshot remains the only gate that lets the probe run
    free = {"available": True, "leases": []}
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res = tick.run_tick(signals=local_signals, state=doc, config_path=meta["config_path"],
                            mods_dir=mods, builds_dir=builds, coord_snapshot=free,
                            processes=[], probe_harness=True)
        assert res["status"] == "UPDATE_CONFIRMED_READY" and probe.call_count == 1


def test_filtered_find_pattern_leaves_out_of_scope_targets_unchecked(tmp_path):
    # filtered find a* only proves names matching a*: b_gone is out of scope -> unchecked, OK
    filtered = {"ok": True, "pattern": "a*", "count": 1, "truncated": False,
                "matches": [{"name": "a", "kind": "ebx", "type": "T"}]}
    mod = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a", "b_gone"))
    rec = compat.audit_mod_bytes(mod, mod_name="a.fbmod", new_build=BUILD_NEW,
                                 listing=compat.load_asset_listing(filtered))
    assert rec["missing"] == {} and rec["verdict"] == "OK"
    assert rec["listing_coverage"]["ebx"] == "incomplete"
    assert rec["target_presence"] == "PARTIAL"
    # a mod with only out-of-scope targets is unchecked, never BROKEN
    only_out = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("b_gone",))
    rec_out = compat.audit_mod_bytes(only_out, mod_name="b.fbmod", new_build=BUILD_NEW,
                                     listing=compat.load_asset_listing(filtered))
    assert rec_out["missing"] == {} and rec_out["verdict"] == "OK"
    assert rec_out["target_presence"] == "UNCHECKED"
    # an in-scope absent target is still checkable evidence when the filtered result is complete
    in_scope_mod = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a", "a_gone"))
    rec_in = compat.audit_mod_bytes(in_scope_mod, mod_name="c.fbmod", new_build=BUILD_NEW,
                                    listing=compat.load_asset_listing(filtered))
    assert rec_in["missing"] == {"ebx": ["a_gone"]} and rec_in["verdict"] == "BROKEN"
    assert rec_in["listing_coverage"]["ebx"] == "incomplete"
    # an unfiltered wildcard find is complete coverage and flags any absent target
    wildcard = {"ok": True, "pattern": "*", "count": 1, "truncated": False,
                "matches": [{"name": "a", "kind": "ebx", "type": "T"}]}
    rec_star = compat.audit_mod_bytes(mod, mod_name="a.fbmod", new_build=BUILD_NEW,
                                      listing=compat.load_asset_listing(wildcard))
    assert rec_star["missing"] == {"ebx": ["b_gone"]} and rec_star["verdict"] == "BROKEN"
    assert rec_star["listing_coverage"]["ebx"] == "complete"
    assert rec_star["target_presence"] == "CHECKED"


def test_negative_zero_and_signed_build_values_are_invalid_receipts(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    baseline = st.load_state(state_path)["baseline"]
    for bad in (-1, "-1", 0, "0", "+3495249", True, 3495249.0,
                False, 10**12, 0xFFFFFFFF + 1, "4294967296",
                "\u0663\u0664\u0669\u0665\u0662\u0664\u0669", "\u00b2", "5" * 5000):
        info = {"ok": True, "game_build": bad, "cache_build": bad, "ebx_readable": True}
        assert sig.harness_info_errors(info), bad
        cls = sig.classify(sig.merge_signals({}, info), baseline)
        assert cls["status"] == sig.STATUS_INVALID_RECEIPT and cls["authoritative"] is False, bad
        assert cls["game_build"] is None, bad
        norm = sig.normalize_harness_info(info)
        assert norm["game_build"] is None and norm["_errors"], bad
        assert sig.baseline_from_signals(sig.merge_signals({}, info))["game_build"] is None, bad
    assert sig.valid_build_id(0xFFFFFFFF) and sig.valid_build_id("3495249")
    assert not sig.valid_build_id(0xFFFFFFFF + 1) and not sig.valid_build_id("4294967296")
    # cache_build -1 is also invalid even with a valid positive game_build
    assert sig.harness_info_errors({"ok": True, "game_build": 3495249, "cache_build": -1,
                                    "ebx_readable": True})
    # CLI init/accept-baseline refuse a -1 receipt with zero state writes
    bad_receipt = tmp_path / "bad_minus_one.json"
    bad_receipt.write_text(json.dumps({"ok": True, "game_build": -1, "cache_build": -1,
                                       "ebx_readable": True}), encoding="utf-8")
    state_file = tmp_path / "neg_state.json"
    state_file.write_text(json.dumps({"schema": 1, "baseline": baseline, "history": []}),
                          encoding="utf-8")
    before = state_file.read_bytes()
    for cmd in (
        ["init", "--state", str(state_file), "--info-json", str(bad_receipt)],
        ["accept-baseline", "--state", str(state_file), "--info-json", str(bad_receipt),
         "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
         "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
         "--config", meta["config_path"]],
    ):
        rc = cli.main(cmd)
        assert rc == 2, cmd
        capsys.readouterr()
        assert state_file.read_bytes() == before
    # tick with the -1 receipt is INVALID_RECEIPT, no report/ready notice, state untouched
    calls = []
    res = tick.run_tick(signals=sig.collect_local_signals(**meta),
                        state=st.load_state(state_path), config_path=meta["config_path"],
                        mods_dir=mods, builds_dir=builds, info_json=bad_receipt,
                        coord_snapshot={"available": True, "leases": []},
                        post=True, dry_run=False,
                        notify_runner=lambda m: calls.append(m) or {"sent": True})
    assert res["status"] == "INVALID_RECEIPT" and res["classification"]["authoritative"] is False
    assert res["report"] is None and res["notification"] is None and calls == []
    assert st.load_state(state_path)["baseline"]["game_build"] == BUILD_OLD
    # CLI --new-build -1 and 0 are refused with exit 2 and emit no build commands
    for bad_build in ("-1", "0"):
        for cmd in (
            ["plan-rebuild", "--new-build", bad_build, "--builds-dir", str(builds),
             "--config", meta["config_path"], "--mods-dir", str(mods)],
            ["plan-rebuild", "--new-build", bad_build, "--builds-dir", str(builds),
             "--mods", "Mu_FranchiseOnlyB3491796.fbmod"],
            ["audit", "--config", meta["config_path"], "--new-build", bad_build],
        ):
            rc = cli.main(cmd)
            assert rc == 2, cmd
            out_text = capsys.readouterr().out
            assert "mod_builder build" not in out_text and "rebuild plan" not in out_text
    # init from a local cache header with build 0 writes no state baseline
    meta0 = make_metadata(tmp_path / "zero_cache", build=0, fp=FP_OLD)
    zero_state = tmp_path / "zero_state.json"
    rc = cli.main(["init", "--game-dir", meta0["game_dir"], "--ea-log-dir", meta0["ea_log_dir"],
                   "--manager-dir", meta0["manager_dir"], "--editor-dir", meta0["editor_dir"],
                   "--config", meta0["config_path"], "--state", str(zero_state)])
    assert rc == 1 and not zero_state.exists()
    capsys.readouterr()


def test_same_prefix_legacy_ops_never_borrow_vanilla_or_emit_commands(tmp_path):
    root = tmp_path / "builds_same_prefix"
    folder = root / "same_prefix_b3491796"
    work = folder / "work"
    work.mkdir(parents=True)
    (work / "core_a_edit.ast").write_bytes(b"EDIT-A")
    (work / "core_b_edit.ast").write_bytes(b"EDIT-B")
    (work / "core_vanilla.ast").write_bytes(b"VANILLA-CORE")
    recipe = {
        "slug": "same_prefix_b3491796", "title": "Mu Same Prefix",
        "author": "JR (Project Mu)", "version": "1.0-b3491796",
        "category": "User Interface", "description": "same-prefix vanilla borrowing",
        "route": "harness",
        "ops": [
            {"op": "legacy-replace", "path": "ui/a/corenode.ast", "file": "work/core_a_edit.ast"},
            {"op": "legacy-replace", "path": "ui/b/othernode.ast", "file": "work/core_b_edit.ast"},
        ],
    }
    (folder / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
    rec = next(r for r in planner.scan_recipes(root) if r["slug"] == "same_prefix_b3491796")
    files_before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
    plan = planner.plan_recipe_rebuild(rec, 3500000, root)
    assert plan["blocked"] and "already claimed" in plan["blocked"]
    assert plan["commands"] == []
    prechecks = [s for s in plan["steps"] if s["kind"] == "harness_precheck"]
    blocked_steps = [s for s in plan["steps"] if s["kind"] == "vanilla_precheck_missing"]
    assert len(prechecks) == 1 and len(blocked_steps) == 1 and blocked_steps[0]["blocked"] is True
    assert prechecks[0]["compare"][1] == str((work / "core_vanilla.ast").resolve())
    assert not Path(plan["new_folder"]).exists()
    assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")) == files_before
    # distinct per-op vanilla evidence still plans with commands and per-op comparisons
    (work / "a_vanilla_only.ast").write_bytes(b"VAN-A")
    (work / "b_vanilla_only.ast").write_bytes(b"VAN-B")
    recipe["ops"][0]["vanilla_file"] = "work/a_vanilla_only.ast"
    recipe["ops"][1]["vanilla_file"] = "work/b_vanilla_only.ast"
    (folder / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
    rec_ok = next(r for r in planner.scan_recipes(root) if r["slug"] == "same_prefix_b3491796")
    plan_ok = planner.plan_recipe_rebuild(rec_ok, 3500000, root)
    assert plan_ok["blocked"] is None and plan_ok["commands"]
    compares = [Path(s["compare"][1]).name for s in plan_ok["steps"]
                if s["kind"] == "harness_precheck"]
    assert compares == ["a_vanilla_only.ast", "b_vanilla_only.ast"]
    assert not Path(plan_ok["new_folder"]).exists()


def test_known_builds_records_measured_3495249_without_state_baseline():
    path = Path("data/mod_update_watch/known_builds.json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = next(r for r in doc["builds"] if r["game_build"] == 3495249)
    assert row["date"] == "2026-12-17"
    assert row["fingerprint"] == "343073c30899681b4b3abb55820c6d7968178361"
    assert row["ebx_count"] == 1456894 and row["ebx_readable"] is True
    assert tick.known_collectors_for_build(3495249, path) == {
        "ContentShared/global/RtamStorages/Presentation_Common":
            "955b4f17-2cdb-6e10-b0d3-56ff65ebdf41"}
    assert not Path("data/mod_update_watch/state.json").exists()


class _RaisingIterable:
    def __iter__(self):
        raise RuntimeError("reader boom")


def test_process_list_must_be_collected_for_probe_and_check_pc(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    local_signals = sig.collect_local_signals(**meta)
    free = {"available": True, "leases": []}
    state_before = state_path.read_bytes()
    report_path = tmp_path / "proc_report.json"
    board_calls, ntfy_calls = [], []
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res = tick.run_tick(
            signals=local_signals, state=doc, config_path=meta["config_path"],
            mods_dir=mods, builds_dir=builds, report_path=report_path,
            state_path=state_path, probe_harness=True, post=True, persist=True,
            dry_run=False, coord_snapshot=free, processes=None,
            notify_runner=lambda m: board_calls.append(m) or {"sent": True},
            ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        )
    assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True
    assert res["pc_busy"]["processes_available"] is False
    assert probe.call_count == 0
    assert board_calls == [] and ntfy_calls == []
    assert res["notification"] is None and res["report"] is None
    assert res["state_written"] is False and res["state_write_skipped"] == "deferred"
    assert not report_path.exists() and state_path.read_bytes() == state_before
    assert any("process list" in r.lower() for r in res["defer_reasons"])
    # collected-empty process list is explicit clearance -> exactly one probe
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res_ok = tick.run_tick(signals=local_signals, state=doc, config_path=meta["config_path"],
                               mods_dir=mods, builds_dir=builds, coord_snapshot=free,
                               processes=[], probe_harness=True)
    assert res_ok["status"] == "UPDATE_CONFIRMED_READY" and probe.call_count == 1
    # without opt-in no probe is made even with an empty collected process list
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        tick.run_tick(signals=local_signals, state=doc, config_path=meta["config_path"],
                      mods_dir=mods, builds_dir=builds, coord_snapshot=free,
                      processes=[], probe_harness=False)
    assert probe.call_count == 0
    # CLI tick with a free DB: collector None/raise/busy process -> 0 probes; [] -> 1 probe
    free_coord = make_coord_db(tmp_path / "free_proc_coord.db", [])
    cli_args = ["tick", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                "--config", meta["config_path"], "--mods-dir", str(mods),
                "--builds-dir", str(builds), "--state", str(state_path),
                "--coord-db", str(free_coord), "--probe-harness", "--json"]
    for mock_kwargs in ({"return_value": None},
                        {"side_effect": RuntimeError("collector boom")},
                        {"return_value": ["C:/Games/Madden NFL 27/Madden27.exe"]}):
        with patch.object(tick, "_probe_harness", return_value=new_info) as probe, \
             patch.object(coord, "collect_processes", **mock_kwargs):
            rc = cli.main(cli_args)
        out = json.loads(capsys.readouterr().out)
        assert rc == 0 and probe.call_count == 0 and out["status"] == "DEFERRED_PC_BUSY"
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe, \
         patch.object(coord, "collect_processes", return_value=[]):
        rc = cli.main(cli_args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and probe.call_count == 1 and out["status"] == "UPDATE_CONFIRMED_READY"
    # a raising process or lease iterable is a deferred result, never an exception
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res_raise = tick.run_tick(signals=local_signals, state=doc, config_path=meta["config_path"],
                                  mods_dir=mods, builds_dir=builds, coord_snapshot=free,
                                  processes=_RaisingIterable(), probe_harness=True)
    assert res_raise["status"] == "DEFERRED_PC_BUSY" and probe.call_count == 0
    assert any("process list" in r.lower() for r in res_raise["defer_reasons"])
    with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        res_lease_raise = tick.run_tick(
            signals=local_signals, state=doc, config_path=meta["config_path"],
            mods_dir=mods, builds_dir=builds,
            coord_snapshot={"available": True, "leases": _RaisingIterable()},
            processes=[], probe_harness=True)
    assert res_lease_raise["status"] == "DEFERRED_PC_BUSY" and probe.call_count == 0
    assert any("fail closed" in r for r in res_lease_raise["defer_reasons"])


def test_find_scope_matcher_follows_harness_make_matcher_rule():
    cases = [
        ("common/ui", ["common/ui/menu_gone", "content/common/ui/deep_gone", "content/other/gone"],
         ["common/ui/menu_gone", "content/common/ui/deep_gone"]),
        ("menu", ["common/ui/menu_gone", "other/menu_thing", "other/hero"],
         ["common/ui/menu_gone", "other/menu_thing"]),
        ("/common/ui/*", ["common/ui/menu_gone", "content/common/ui/deep_gone", "other/x"],
         ["common/ui/menu_gone"]),
        ("Common\\UI\\*", ["common/ui/menu_gone", "content/common/ui/deep_gone"],
         ["common/ui/menu_gone"]),
        ("Common/UI/Menu", ["common/ui/menu_gone", "other/menu"],
         ["common/ui/menu_gone"]),
        ("x[1]/*", ["x[1]/y_gone", "x1/y_gone", "x[1]/keep"],
         ["x[1]/keep", "x[1]/y_gone"]),
        ("x1/*", ["x1/y_gone", "x[1]/y_gone"], ["x1/y_gone"]),
    ]
    for pattern, targets, in_scope in cases:
        listing = compat.load_asset_listing({
            "ok": True, "pattern": pattern, "count": 1, "truncated": False,
            "matches": [{"name": "present/asset", "kind": "ebx"}],
        })
        mod = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=tuple(targets))
        rec = compat.audit_mod_bytes(mod, mod_name="scope.fbmod", new_build=BUILD_NEW,
                                     listing=listing)
        assert rec["missing"].get("ebx", []) == sorted(in_scope), pattern
        assert rec["verdict"] == "BROKEN", pattern
        assert rec["listing_coverage"]["ebx"] == "incomplete", pattern
        assert rec["target_presence"] == "PARTIAL", pattern
    # brackets are literal in each direction
    assert compat._scope_matches("x[1]/y_gone", "x[1]/*")
    assert not compat._scope_matches("x1/y_gone", "x[1]/*")
    assert compat._scope_matches("x1/y_gone", "x1/*")
    assert not compat._scope_matches("x[1]/y_gone", "x1/*")
    # truncated filtered find never makes a missing claim
    trunc = compat.load_asset_listing({
        "ok": True, "pattern": "a*", "count": 1, "truncated": True,
        "matches": [{"name": "a", "kind": "ebx"}],
    })
    rec_trunc = compat.audit_mod_bytes(
        make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a_gone",)),
        mod_name="trunc.fbmod", new_build=BUILD_NEW, listing=trunc)
    assert rec_trunc["missing"] == {} and rec_trunc["verdict"] == "OK"
    assert rec_trunc["target_presence"] == "UNCHECKED"
    # zero-hit find without a kind stays conservative; an explicit kind flags the removed asset
    no_kind = compat.load_asset_listing({
        "ok": True, "pattern": "a_gone", "count": 0, "truncated": False, "matches": []})
    mod_gone = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a_gone",))
    rec_nk = compat.audit_mod_bytes(mod_gone, mod_name="nk.fbmod", new_build=BUILD_NEW,
                                    listing=no_kind)
    assert rec_nk["missing"] == {} and rec_nk["target_presence"] == "UNCHECKED"
    with_kind = compat.load_asset_listing({
        "ok": True, "pattern": "a_gone", "kind": "ebx", "count": 0, "truncated": False,
        "matches": []})
    rec_wk = compat.audit_mod_bytes(mod_gone, mod_name="wk.fbmod", new_build=BUILD_NEW,
                                    listing=with_kind)
    assert rec_wk["missing"] == {"ebx": ["a_gone"]} and rec_wk["verdict"] == "BROKEN"


def test_planner_duplicate_vanilla_leftovers_hardlink_symlink_and_no_path(tmp_path):
    root = tmp_path / "builds_dup"

    def write_recipe(ops, *, slug, folder_name):
        folder = root / folder_name
        work = folder / "work"
        work.mkdir(parents=True, exist_ok=True)
        (work / "a_edit.ast").write_bytes(b"EDIT-A")
        (work / "b_edit.ast").write_bytes(b"EDIT-B")
        (work / "van_a.ast").write_bytes(b"VANILLA-A")
        recipe = {"slug": slug, "title": "Mu Dup", "author": "JR (Project Mu)",
                  "version": "1.0", "category": "User Interface", "description": "dup",
                  "route": "harness", "ops": ops}
        (folder / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
        return next(r for r in planner.scan_recipes(root) if r["folder"] == str(folder))

    ops_a = {"op": "legacy-replace", "path": "ui/a.ast", "file": "work/a_edit.ast",
             "vanilla_file": "work/van_a.ast"}
    # hard link to the same vanilla counts as the same baseline
    folder_hard = root / "hard"
    rec_hard0 = write_recipe([ops_a, {"op": "legacy-replace", "path": "ui/b.ast",
                                      "file": "work/b_edit.ast",
                                      "vanilla_file": "work/van_b.ast"}],
                             slug="dup_hard_b3491796", folder_name="hard")
    os.link(folder_hard / "work" / "van_a.ast", folder_hard / "work" / "van_b.ast")
    plan_hard = planner.plan_recipe_rebuild(rec_hard0, 3500000, root)
    assert plan_hard["blocked"] and "already claimed" in plan_hard["blocked"]
    assert plan_hard["commands"] == []
    assert len([s for s in plan_hard["steps"] if s["kind"] == "vanilla_precheck_missing"]) == 1
    # symlink to the same vanilla counts as the same baseline
    folder_link = root / "symlink"
    rec_link0 = write_recipe([ops_a, {"op": "legacy-replace", "path": "ui/b.ast",
                                      "file": "work/b_edit.ast",
                                      "vanilla_file": "work/van_b_link.ast"}],
                             slug="dup_link_b3491796", folder_name="symlink")
    os.symlink(folder_link / "work" / "van_a.ast", folder_link / "work" / "van_b_link.ast")
    plan_link = planner.plan_recipe_rebuild(rec_link0, 3500000, root)
    assert plan_link["blocked"] and "already claimed" in plan_link["blocked"]
    assert plan_link["commands"] == []
    # a different spelling of the same path resolves to the same vanilla
    rec_spell = write_recipe([ops_a, {"op": "legacy-replace", "path": "ui/b.ast",
                                      "file": "work/b_edit.ast",
                                      "vanilla_file": "./work/./van_a.ast"}],
                             slug="dup_spell_b3491796", folder_name="spell")
    plan_spell = planner.plan_recipe_rebuild(rec_spell, 3500000, root)
    assert plan_spell["blocked"] and "already claimed" in plan_spell["blocked"]
    assert plan_spell["commands"] == []
    # first op without a path still records its claim; second op cannot share it
    rec_nopath = write_recipe([{"op": "legacy-replace", "file": "work/a_edit.ast",
                                "vanilla_file": "work/van_a.ast"},
                               {"op": "legacy-replace", "path": "ui/b.ast",
                                "file": "work/b_edit.ast",
                                "vanilla_file": "work/van_a.ast"}],
                              slug="dup_nopath_b3491796", folder_name="nopath")
    plan_nopath = planner.plan_recipe_rebuild(rec_nopath, 3500000, root)
    assert plan_nopath["blocked"] and "already claimed" in plan_nopath["blocked"]
    assert plan_nopath["commands"] == []
    # already-target slug + shared baseline keeps both reasons and emits no commands
    rec_target = write_recipe([ops_a, {"op": "legacy-replace", "path": "ui/b.ast",
                                       "file": "work/b_edit.ast",
                                       "vanilla_file": "work/van_a.ast"}],
                              slug="targetshared_b3500000", folder_name="target_shared_src")
    plan_target = planner.plan_recipe_rebuild(rec_target, 3500000, root)
    assert "already carries this build suffix" in plan_target["blocked"]
    assert "already claimed" in plan_target["blocked"]
    assert plan_target["commands"] == []
    # already-target alone also emits no read-only check command when blocked
    rec_solo = write_recipe([], slug="targetsolo_b3500000", folder_name="target_solo_src")
    plan_solo = planner.plan_recipe_rebuild(rec_solo, 3500000, root)
    assert plan_solo["blocked"] == "recipe slug already carries this build suffix"
    assert plan_solo["commands"] == []


def test_deferred_confirmed_tick_texts_and_cli_state_skip(tmp_path, capsys):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    doc = st.load_state(state_path)
    signals = _confirmed_signals(meta, new_info)
    state_before = state_path.read_bytes()
    report_path = tmp_path / "deferred_confirmed.json"
    res = tick.run_tick(
        signals=signals, state=doc, config_path=meta["config_path"],
        mods_dir=mods, builds_dir=builds, report_path=report_path,
        state_path=state_path, processes=[], persist=True, dry_run=False,
    )
    assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True
    assert "PC session holds the lease" not in res["action"]
    steps = " ".join(res["next_steps"]).lower()
    assert "is recorded" not in steps and "recorded;" not in steps
    assert "not been saved to watcher state" in steps
    assert res["state_written"] is False and res["state_write_skipped"] == "deferred"
    assert not report_path.exists() and state_path.read_bytes() == state_before
    # CLI text names the deferred skip, not dry_run
    new_info_path = tmp_path / "new_info_text.json"
    new_info_path.write_text(json.dumps(new_info), encoding="utf-8")
    with patch.object(coord, "collect_processes", return_value=[]):
        rc = cli.main(["tick", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                       "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                       "--config", meta["config_path"], "--mods-dir", str(mods),
                       "--builds-dir", str(builds), "--state", str(state_path),
                       "--info-json", str(new_info_path), "--save-state", "--apply"])
    out = capsys.readouterr().out
    assert rc == 0 and "DEFERRED_PC_BUSY" in out
    assert "state not written: deferred" in out
    assert "state not written: dry_run" not in out
    assert state_path.read_bytes() == state_before


def test_check_pc_exit_code_and_process_unavailable(tmp_path, capsys):
    free = make_coord_db(tmp_path / "free_pc.db", [])
    rc = cli.main(["check-pc", "--coord-db", str(free), "--process", "notepad.exe", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["busy"] is False and out["processes_available"] is True
    rc = cli.main(["check-pc", "--coord-db", str(free),
                   "--process", "C:/Games/Madden27.exe", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["busy"] is True
    assert any("Madden27.exe" in r for r in out["reasons"])
    with patch.object(coord, "collect_processes", return_value=None):
        rc = cli.main(["check-pc", "--coord-db", str(free), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["busy"] is True and out["processes_available"] is False
    assert any("process list" in r.lower() for r in out["reasons"])
    with patch.object(coord, "collect_processes", side_effect=RuntimeError("ps broke")):
        rc = cli.main(["check-pc", "--coord-db", str(free)])
    out_text = capsys.readouterr().out
    assert rc == 1
    assert "pc_busy: True" in out_text and "(free)" not in out_text
    assert "processes available: False" in out_text


def _proc_done(stdout, rc=0):
    return subprocess.CompletedProcess(["fake"], rc, stdout, "")


def _patch_collector(tasklist_result, ps_result, tasklist_exe="/mnt/c/Windows/System32/tasklist.exe"):
    """Patch the two real collector sources (Windows tasklist hidden launcher + Linux ps)."""
    seen = []

    def hidden(argv, **kwargs):
        seen.append(("win", list(argv)))
        if isinstance(tasklist_result, BaseException):
            raise tasklist_result
        return tasklist_result

    def run(cmd, **kwargs):
        seen.append(("posix", list(cmd)))
        if isinstance(ps_result, BaseException):
            raise ps_result
        return ps_result

    return (
        patch.object(coord, "_find_tasklist_exe", return_value=tasklist_exe),
        patch.object(coord.win_hidden, "hidden_run", side_effect=hidden),
        patch.object(coord.subprocess, "run", side_effect=run),
        seen,
    )


def test_collect_processes_reads_tasklist_and_ps_both_required(tmp_path, capsys):
    row = lambda name: f'"{name}","4321","Console","1","2,000,000 K"'
    clean_win = row("System") + "\n" + row("svchost.exe") + "\n"
    clean_ps = _proc_done("/sbin/init\npython3 -m tools.mod_update_watch tick --probe-harness\n")
    win_busy = _proc_done(clean_win + row("Madden27.exe") + "\n")
    free_coord = make_coord_db(tmp_path / "free_collector.db", [])
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    cli_args = ["tick", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                "--config", meta["config_path"], "--mods-dir", str(mods),
                "--builds-dir", str(builds), "--state", str(state_path),
                "--coord-db", str(free_coord), "--probe-harness", "--json"]

    # Both sources healthy and clean: tasklist is launched hidden with CSV args, one opt-in probe.
    p_exe, p_hidden, p_ps, seen = _patch_collector(_proc_done(clean_win), clean_ps)
    with p_exe, p_hidden, p_ps, patch.object(tick, "_probe_harness", return_value=new_info) as probe:
        collected = coord.collect_processes()
        assert "System" in collected and "svchost.exe" in collected
        assert any("tools.mod_update_watch" in line for line in collected)
        assert seen[0][0] == "win" and seen[0][1][1:] == ["/FO", "CSV", "/NH"]
        assert seen[1][0] == "posix" and seen[1][1][0] == "ps"
        assert coord.process_busy_reasons(collected) == []
        rc = cli.main(cli_args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and probe.call_count == 1 and out["status"] == "UPDATE_CONFIRMED_READY"

    # A Windows program opened by hand is seen even though ps shows only Linux processes.
    for exe in ("Madden27.exe", "MMCModManager.exe", "MmcHarness.exe"):
        p_exe, p_hidden, p_ps, _ = _patch_collector(_proc_done(clean_win + row(exe) + "\n"),
                                                     clean_ps)
        with p_exe, p_hidden, p_ps, patch.object(tick, "_probe_harness", return_value=new_info) as probe:
            assert any(exe in reason for reason in coord.process_busy_reasons(coord.collect_processes()))
            rc = cli.main(cli_args)
            out = json.loads(capsys.readouterr().out)
            assert rc == 0 and probe.call_count == 0 and out["status"] == "DEFERRED_PC_BUSY"
            rc_pc = cli.main(["check-pc", "--coord-db", str(free_coord), "--json"])
            out_pc = json.loads(capsys.readouterr().out)
            assert rc_pc == 1 and out_pc["busy"] is True
            assert any(exe in reason for reason in out_pc["reasons"])

    # Both healthy and clean through check-pc: exit 0.
    p_exe, p_hidden, p_ps, _ = _patch_collector(_proc_done(clean_win), clean_ps)
    with p_exe, p_hidden, p_ps:
        rc_pc = cli.main(["check-pc", "--coord-db", str(free_coord), "--json"])
    out_pc = json.loads(capsys.readouterr().out)
    assert rc_pc == 0 and out_pc["busy"] is False and out_pc["processes_available"] is True

    # Missing tasklist.exe with a healthy ps, or either source failed/empty/error/None: unavailable.
    failures = [
        _proc_done(""), _proc_done("\n  \n"), _proc_done(None), _proc_done("x", rc=1),
        _proc_done("ERROR: The RPC server is unavailable."), _proc_done("ps: cannot read"),
        subprocess.TimeoutExpired("cmd", 10), OSError("missing exe"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), _proc_done(b"bytes"),
    ]
    healthy_ps = clean_ps
    for bad in failures:
        p_exe, p_hidden, p_ps, _ = _patch_collector(bad, healthy_ps)
        with p_exe, p_hidden, p_ps:
            assert coord.collect_processes() is None
    # missing tasklist with healthy ps
    p_exe, p_hidden, p_ps, _ = _patch_collector(_proc_done(clean_win), clean_ps, tasklist_exe=None)
    with p_exe, p_hidden, p_ps:
        assert coord.collect_processes() is None
        with patch.object(tick, "_probe_harness", return_value=new_info) as probe:
            rc = cli.main(cli_args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and probe.call_count == 0 and out["status"] == "DEFERRED_PC_BUSY"
    # tasklist healthy but ps failed/empty/error/None: unavailable
    for bad in failures:
        p_exe, p_hidden, p_ps, _ = _patch_collector(_proc_done(clean_win), bad)
        with p_exe, p_hidden, p_ps:
            assert coord.collect_processes() is None


def test_process_busy_reasons_matches_exe_boundaries_and_job_invocations():
    row = '"Madden27.exe","4321","Console","1","2,000,000 K"'
    busy = [
        "Madden27.exe",
        "madden27.exe -x",
        "C:\\G\\Madden NFL 27\\Madden27.exe",
        "C:\\G\\Madden NFL 27\\Madden27.exe -dataPath ModData",
        '"C:\\G\\Madden27.exe" -dataPath x',
        "/mnt/c/t/MmcHarness.exe info",
        row,
        "/opt/MMC/MMCModManager.exe --launch Mu Test",
        "python3 -m pipeline.watch_save",
        "python3 -m tools.madden_pilot launch",
        "python3 /home/jrereyi/Project-Mu/tools/madden_pilot/agent.py",
        "./tools/madden_pilot/run.py",
        "python3 ./pipeline/watch_save.py",
    ]
    for proc in busy:
        assert coord.process_busy_reasons([proc]), proc
    idle = [
        "notepad.exe",
        "NotMadden27.exe",
        "C:/Games/NotMadden27.exe",
        "vim Madden27.exe.txt",
        "claude --prompt 'read tools/madden_pilot docs'",
        "claude --prompt 'check pipeline.watch_save docs'",
        "grep -n tools/madden_pilot docs/reference/MADDEN_PILOT.md",
    ]
    for proc in idle:
        assert coord.process_busy_reasons([proc]) == [], proc
    reasons = coord.process_busy_reasons(["Magick Madden27.exe", "/x/MMCModManager.exe",
                                          "C:/x/MmcHarness.exe", "python3 -m pipeline.watch_save",
                                          "python3 -m tools.madden_pilot launch"])
    assert "Madden27.exe is running" in reasons
    assert "MMCModManager.exe is running" in reasons
    assert "MmcHarness.exe is running" in reasons
    assert "pipeline.watch_save is running" in reasons
    assert "a madden_pilot job is running" in reasons and len(reasons) == 5


def test_scope_pattern_normalised_once_for_leading_slash_space():
    assert not compat._scope_matches("a", "/ a*")
    assert not compat._scope_matches("a_gone", " / a* ")
    assert compat._scope_matches("a", "a*")
    listing = compat.load_asset_listing({
        "ok": True, "pattern": "/ a*", "count": 1, "truncated": False,
        "matches": [{"name": "present/asset", "kind": "ebx"}],
    })
    mod = make_mod_bytes(game_version=BUILD_NEW, ebx_targets=("a_gone",))
    rec = compat.audit_mod_bytes(mod, mod_name="lead_space.fbmod", new_build=BUILD_NEW,
                                 listing=listing)
    assert rec["missing"] == {} and rec["verdict"] == "OK"
    assert rec["target_presence"] == "UNCHECKED"
    assert compat._scope_matches("a", "/   a*") is False
    assert compat._scope_matches("common/ui/x", "/common/ui/*")


# ------------------------------------------------------------- M-6260 live/web/auto-rebuild/scheduler
NEWS_BASE = "https://www.ea.com/games/madden-nfl/madden-nfl-27/news"


def make_ea_news_html(title="Madden NFL 27 Title Update - December 18, 2026",
                      slug="title-update-december-18-2026",
                      desc="Patch notes: gameplay and stability fixes.",
                      older_title="Madden NFL 27 Title Update - December 8, 2026",
                      older_slug="title-update-december-8-2026", embed_json=False):
    article = (
        f'<article><a href="/games/madden-nfl/madden-nfl-27/news/{slug}">{title}</a>'
        f"<p>{desc}</p></article>"
    )
    older = (
        f'<article><a href="/games/madden-nfl/madden-nfl-27/news/{older_slug}">{older_title}</a>'
        "<p>Earlier patch notes.</p></article>"
    )
    script = ""
    if embed_json:
        payload = {"props": {"pageProps": {"items": [
            {"title": title, "publishedDate": "2026-12-18", "url": f"/games/madden-nfl/madden-nfl-27/news/{slug}",
             "description": desc},
            {"title": older_title, "publishedDate": "2026-12-08",
             "url": f"/games/madden-nfl/madden-nfl-27/news/{older_slug}", "description": "Earlier patch notes."},
        ]}}}
        script = ('<script id="__NEXT_DATA__" type="application/json">'
                  + json.dumps(payload) + "</script>")
    return (
        "<html><head><title>Madden NFL 27 News</title>" + script + "</head><body>"
        f'<nav><a href="/games/madden-nfl/madden-nfl-27/news">News &amp; Updates</a></nav>'
        + article + older + "</body></html>"
    )


def _live_fixture(tmp_path, *, third_party_recipe=False):
    meta, mods, builds, state_path, new_info = _tick_fixture(tmp_path)
    coord_db = make_coord_db(tmp_path / "live_coord.db", [])
    if third_party_recipe:
        folder = builds / "third_party"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "recipe.json").write_text(json.dumps({
            "slug": "third_party", "title": "Third Party", "author": "Third Party Author",
            "version": "1.0", "category": "Cosmetic", "description": "x", "route": "harness",
            "ops": [{"op": "texture-recolor", "asset": "content/x",
                     "recolor": {"mode": "tint", "color": "#FFFFFF"}}],
        }), encoding="utf-8")
    return {"meta": meta, "mods": mods, "builds": builds, "state_path": state_path,
            "new_info": new_info, "coord_db": coord_db}


def _live_kwargs(fx, html, **overrides):
    meta = fx["meta"]
    base = dict(
        news_url=NEWS_BASE, fetcher=lambda url: html, state_path=fx["state_path"],
        report_path=Path(fx["state_path"]).parent / "live_report.json",
        game_dir=meta["game_dir"], ea_log_dir=meta["ea_log_dir"], manager_dir=meta["manager_dir"],
        editor_dir=meta["editor_dir"], config_path=meta["config_path"],
        mods_dir=fx["mods"], builds_dir=fx["builds"], coord_db=fx["coord_db"],
        processes=[], dry_run=False, post=True, auto_rebuild=True,
    )
    base.update(overrides)
    return base


def test_web_updates_parse_html_json_and_fail_closed():
    html = make_ea_news_html()
    check = web.fetch_news_updates(NEWS_BASE, fetcher=lambda url: html,
                                   now="2026-12-18T12:00:00Z")
    assert check["ok"] is True and check["available"] is True
    newest = check["newest"]
    assert "Title Update" in newest["title"] and newest["date"] == "2026-12-18"
    assert newest["url"] == NEWS_BASE + "/title-update-december-18-2026"
    assert newest["fingerprint"] == web.entry_fingerprint(
        newest["title"], newest["date"], newest["url"], newest["content"])
    assert check["entries"][1]["date"] == "2026-12-08"
    # embedded Next.js JSON entries are also parsed and carry the description content
    embedded = web.fetch_news_updates(NEWS_BASE, fetcher=lambda url: make_ea_news_html(embed_json=True))
    assert embedded["ok"] and "gameplay and stability fixes" in embedded["newest"]["content"]
    # a changed Title Update entry changes the fingerprint
    changed = web.fetch_news_updates(
        NEWS_BASE, fetcher=lambda url: make_ea_news_html(
            title="Madden NFL 27 Title Update 2 - December 19, 2026",
            slug="title-update-2-december-19-2026", desc="New patch."))
    assert changed["newest"]["fingerprint"] != newest["fingerprint"]
    # no Title Update entry -> ok with newest None, no candidate
    none = web.fetch_news_updates(NEWS_BASE, fetcher=lambda url: (
        '<html><body><a href="/news/roster-update">Roster update</a></body></html>'))
    assert none["ok"] and none["newest"] is None
    decision = web.evaluate_web_update({"baseline": {"game_build": BUILD_OLD}}, none)
    assert decision["web_status"] == web.WEB_STATUS_NO_ENTRY and decision["candidate"] is False
    # fetch failure fails closed: no candidate, never a launch trigger
    def boom(url):
        raise OSError("offline fixture")
    failed = web.fetch_news_updates(NEWS_BASE, fetcher=boom)
    assert failed["ok"] is False and failed["available"] is False and "offline fixture" in failed["error"]
    decision2 = web.evaluate_web_update(
        {"baseline": {"game_build": BUILD_OLD},
         "web_updates": {"baseline": newest}}, failed)
    assert decision2["web_status"] == web.WEB_STATUS_FAILED and decision2["candidate"] is False


def test_live_daily_web_gate_auto_post_auto_rebuild_and_third_party(tmp_path):
    fx = _live_fixture(tmp_path, third_party_recipe=True)
    html1 = make_ea_news_html()
    html2 = make_ea_news_html(
        title="Madden NFL 27 Title Update - December 19, 2026",
        slug="title-update-december-19-2026",
        desc="New title update notes.",
        older_title="Madden NFL 27 Title Update - December 18, 2026",
        older_slug="title-update-december-18-2026")
    probe_calls, board_calls, ntfy_calls, command_calls = [], [], [], []

    def fake_probe():
        probe_calls.append(True)
        return fx["new_info"]

    def fake_lease(**_kwargs):
        raise AssertionError("lease must not be claimed for the web check with no new post")

    # day 1: first successful check seeds the web baseline; no probe/post/rebuild
    res = live.run_live(**_live_kwargs(
        fx, html1, harness_runner=fake_probe, lease_claim=fake_lease,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res["status"] == "WEB_BASELINE_INITIALIZED" and res["candidate"] is False
    assert probe_calls == [] and board_calls == [] and ntfy_calls == [] and command_calls == []
    saved = st.load_state(fx["state_path"])
    assert saved["web_updates"]["baseline"]["fingerprint"] == res["web_check"]["newest"]["fingerprint"]
    assert saved["web_updates"]["baseline"]["title"].startswith("Madden NFL 27 Title Update")
    # same newest post on day 2 -> no probe/launch/rebuild
    res2 = live.run_live(**_live_kwargs(
        fx, html1, harness_runner=fake_probe, lease_claim=fake_lease,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res2["status"] == "NO_NEW_UPDATE_POST" and probe_calls == []
    assert board_calls == [] and command_calls == []
    # day 3: a newly posted Title Update triggers the updater; injected MmcHarness receipt confirms
    cfg_before = Path(fx["meta"]["config_path"]).read_bytes()
    res3 = live.run_live(**_live_kwargs(
        fx, html2, harness_info=fx["new_info"],
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res3["status"] == "UPDATE_CONFIRMED_READY"
    assert res3["web_status"] == "UPDATE_POSTED" and res3["new_post"] is True
    assert res3["notification_sent"] is True and len(board_calls) == 1 and len(ntfy_calls) == 1
    assert board_calls[0]["kind"] == "QUESTION" and "jr" in board_calls[0]["to"]
    # Q3: planned rebuild commands ran for Mu-owned and third-party recipe mods with receipts
    ar = res3["auto_rebuild"]
    completed = {c["mod"] for c in ar["completed"]}
    assert "Mu_FranchiseOnlyB3491796.fbmod" in completed
    assert "ThirdParty.fbmod" in completed
    assert ar["gated"] == ["swap_apply", "accept_baseline"]
    assert len(ar["receipts"]) >= 4 and all(r["ok"] for r in ar["receipts"])
    assert len(command_calls) == len(ar["receipts"])
    assert any("tools.mod_builder build" in " ".join(argv) for argv in command_calls)
    assert ar["blocked"] == []
    # swap plan is report-only and baseline stays old until JR accepts it
    assert res3["report"]["swap_plan"]["changes"]
    assert Path(fx["meta"]["config_path"]).read_bytes() == cfg_before
    saved3 = st.load_state(fx["state_path"])
    assert saved3["baseline"]["game_build"] == BUILD_OLD
    assert saved3["pending_update"]["status"] == "CONFIRMED_HANDLED"
    assert saved3["pending_update"]["handled_for_build"] == BUILD_NEW
    assert saved3["last_rebuild"]["completed"] and saved3["last_rebuild"]["receipts"]
    assert (Path(fx["state_path"]).parent / "live_report.json").is_file()
    report_doc = json.loads((Path(fx["state_path"]).parent / "live_report.json").read_text())
    assert report_doc["auto_rebuild"]["receipts"]
    # day 4: same post, already handled -> no duplicate post/rebuild/probe
    res4 = live.run_live(**_live_kwargs(
        fx, html2, harness_info=fx["new_info"],
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res4["status"] == "NO_NEW_UPDATE_POST"
    assert len(board_calls) == 1 and len(ntfy_calls) == 1 and len(command_calls) == len(ar["receipts"])


def test_live_pending_when_game_not_patched_then_retry_confirm(tmp_path):
    fx = _live_fixture(tmp_path)
    html1 = make_ea_news_html()
    html2 = make_ea_news_html(
        title="Madden NFL 27 Title Update - December 19, 2026",
        slug="title-update-december-19-2026", desc="New patch.")
    board_calls, command_calls = [], []
    old_info = {"ok": True, "game_build": BUILD_OLD, "cache_build": BUILD_OLD,
                "fingerprint": FP_OLD, "ebx_readable": True}
    # seed baseline
    live.run_live(**_live_kwargs(fx, html1, harness_info=old_info, post=False, auto_rebuild=False))
    # posted update but MmcHarness info still shows old build -> pending, never rebuild/post
    res = live.run_live(**_live_kwargs(
        fx, html2, harness_info=old_info,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res["status"] == "UPDATE_POSTED_PENDING_PATCH"
    assert res["notification"] is None and board_calls == [] and command_calls == []
    saved = st.load_state(fx["state_path"])
    assert saved["pending_update"]["status"] == "PENDING_GAME_PATCH"
    assert saved["pending_update"]["web_update"]["title"].startswith("Madden NFL 27 Title Update - December 19")
    # next daily run: same post, no new web post, pending retried; now MmcHarness confirms new build
    res2 = live.run_live(**_live_kwargs(
        fx, html2, harness_info=fx["new_info"],
        poster=lambda m: board_calls.append(m) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res2["web_status"] == "NO_NEW_UPDATE_POST" and res2["candidate"] is True
    assert res2["status"] == "UPDATE_CONFIRMED_READY"
    assert len(board_calls) == 1 and command_calls
    assert st.load_state(fx["state_path"])["pending_update"]["status"] == "CONFIRMED_HANDLED"


def test_live_writer_blocked_posts_sdk_question_once_and_never_launches(tmp_path):
    fx = _live_fixture(tmp_path)
    html1 = make_ea_news_html()
    html2 = make_ea_news_html(
        title="Madden NFL 27 Title Update - December 19, 2026",
        slug="title-update-december-19-2026", desc="New patch.")
    blocked_info = {"ok": True, "game_build": BUILD_NEW, "cache_build": BUILD_NEW,
                    "fingerprint": FP_NEW, "ebx_readable": False}
    board_calls, ntfy_calls, command_calls = [], [], []
    live.run_live(**_live_kwargs(fx, html1, harness_info=blocked_info, post=False, auto_rebuild=False))
    res = live.run_live(**_live_kwargs(
        fx, html2, harness_info=blocked_info,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res["status"] == "UPDATE_CONFIRMED_WRITER_BLOCKED"
    assert res["auto_rebuild"] is None and command_calls == []
    assert res["notification_sent"] is True and len(board_calls) == 1 and len(ntfy_calls) == 1
    body = board_calls[0]["body"]
    assert "Update Profile SDK" in body and "vanilla" in body.lower()
    saved = st.load_state(fx["state_path"])
    assert saved["pending_update"]["status"] == "WAITING_SDK_UPDATE"
    # retry same day/post does not spam the board
    res2 = live.run_live(**_live_kwargs(
        fx, html2, harness_info=blocked_info,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        ntfy_runner=lambda p: ntfy_calls.append(p) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res2["status"] == "UPDATE_CONFIRMED_WRITER_BLOCKED"
    assert len(board_calls) == 1 and len(ntfy_calls) == 1
    assert res2.get("notification_skipped") == "already_posted_for_this_update"
    assert command_calls == []


def test_live_coord_missing_or_busy_fails_closed_no_probe_post_rebuild(tmp_path):
    fx = _live_fixture(tmp_path)
    html1 = make_ea_news_html()
    html2 = make_ea_news_html(
        title="Madden NFL 27 Title Update - December 19, 2026",
        slug="title-update-december-19-2026", desc="New patch.")
    live.run_live(**_live_kwargs(fx, html1, harness_info=fx["new_info"], post=False, auto_rebuild=False))
    probe_calls, board_calls, command_calls, lease_calls = [], [], [], []

    def fail_lease(**kwargs):
        lease_calls.append(kwargs)
        raise AssertionError("no lease claim while missing coord DB is fail-closed")

    missing_db = tmp_path / "absent_live_coord.db"
    res = live.run_live(**_live_kwargs(
        fx, html2, harness_info=fx["new_info"], coord_db=str(missing_db),
        harness_runner=lambda: probe_calls.append(True) or fx["new_info"],
        lease_claim=fail_lease,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res["status"] == "DEFERRED_PC_BUSY" and res["deferred"] is True
    assert res["pc_busy"]["coord_available"] is False
    assert any("fail closed" in r for r in res["defer_reasons"])
    assert lease_calls == [] and probe_calls == [] and board_calls == [] and command_calls == []
    saved = st.load_state(fx["state_path"])
    assert saved["pending_update"]["status"] == "WAITING_PC_FREE"
    # foreign lease also defers before any probe/post/rebuild
    busy_snap = {"available": True, "leases": [{
        "resource_key": "pc:pc1", "holder_label": "other-session", "lease_kind": "general",
        "purpose": "Madden launch", "expires_at": "2099-01-01T00:00:00Z"}]}
    res2 = live.run_live(**_live_kwargs(
        fx, html2, harness_info=fx["new_info"], coord_snapshot=busy_snap,
        lease_claim=fail_lease,
        poster=lambda m: board_calls.append(m) or {"sent": True},
        command_runner=lambda argv: command_calls.append(argv) or {"ok": True, "returncode": 0}))
    assert res2["status"] == "DEFERRED_PC_BUSY"
    assert any("other-session" in r for r in res2["defer_reasons"])
    assert lease_calls == [] and board_calls == [] and command_calls == []
    assert res2["report"] is None


def test_live_claims_and_releases_short_lease_around_probe(tmp_path):
    fx = _live_fixture(tmp_path)
    html1 = make_ea_news_html()
    html2 = make_ea_news_html(
        title="Madden NFL 27 Title Update - December 19, 2026",
        slug="title-update-december-19-2026", desc="New patch.")
    live.run_live(**_live_kwargs(fx, html1, harness_info=fx["new_info"], post=False, auto_rebuild=False))
    claims, releases, probe_calls = [], [], []

    def fake_claim(**kwargs):
        claims.append(kwargs)
        return {"ok": True, "lease": {"resource_key": kwargs.get("resource"), "fencing_token": 7}}

    def fake_release(**kwargs):
        releases.append(kwargs)
        return {"ok": True, "release": {"released": True}}

    def fake_probe():
        probe_calls.append(True)
        return fx["new_info"]

    res = live.run_live(**_live_kwargs(
        fx, html2, harness_runner=fake_probe, lease_claim=fake_claim, lease_release=fake_release,
        coord_snapshot={"available": True, "leases": []}, post=False, auto_rebuild=False))
    assert res["status"] == "UPDATE_CONFIRMED_READY"
    assert len(claims) == 1 and claims[0]["resource"] == "pc:pc1"
    assert claims[0]["kind"] == "harness" and claims[0]["ttl"] == 600
    assert probe_calls == [True]
    assert len(releases) == 1 and releases[0]["resource"] == "pc:pc1"
    assert res["lease"]["claimed"] is True and res["lease"]["released"] is True
    saved = st.load_state(fx["state_path"])
    assert saved["last_live_run"]["lease"]["released"] is True
    # dry-run candidate never claims a lease or probes the live harness
    fx_dry = _live_fixture(tmp_path / "dry")
    live.run_live(**_live_kwargs(fx_dry, html1, harness_info=fx_dry["new_info"],
                                post=False, auto_rebuild=False))
    dry_claims, dry_probes = [], []
    res_dry = live.run_live(**_live_kwargs(
        fx_dry, html2, dry_run=True,
        harness_runner=lambda: dry_probes.append(True) or fx_dry["new_info"],
        lease_claim=lambda **kw: dry_claims.append(kw) or {"ok": True},
        coord_snapshot={"available": True, "leases": []}))
    assert res_dry["status"] == "UPDATE_POSTED_DRY_RUN"
    assert dry_claims == [] and dry_probes == [] and res_dry["state_written"] is False
    # lease claim failure fails closed before probing
    fx2 = _live_fixture(tmp_path / "second")
    live.run_live(**_live_kwargs(fx2, html1, harness_info=fx2["new_info"], post=False, auto_rebuild=False))
    probe2 = []
    board2, cmds2 = [], []
    res2 = live.run_live(**_live_kwargs(
        fx2, html2, harness_runner=lambda: probe2.append(True) or fx2["new_info"],
        lease_claim=lambda **kw: {"ok": False, "error": "held by other"},
        lease_release=fake_release,
        poster=lambda m: board2.append(m) or {"sent": True},
        command_runner=lambda argv: cmds2.append(argv) or {"ok": True, "returncode": 0}))
    assert res2["status"] == "DEFERRED_PC_BUSY" and res2["lease"]["claimed"] is False
    assert probe2 == [] and board2 == [] and cmds2 == []
    # a probe exception still releases the lease
    fx3 = _live_fixture(tmp_path / "third")
    live.run_live(**_live_kwargs(fx3, html1, harness_info=fx3["new_info"], post=False, auto_rebuild=False))
    rel3 = []

    def raise_probe():
        raise RuntimeError("harness crashed")

    def claim3(**kwargs):
        return {"ok": True, "lease": {"resource_key": "pc:pc1"}}

    res3 = live.run_live(**_live_kwargs(
        fx3, html2, harness_runner=raise_probe, lease_claim=claim3,
        lease_release=lambda **kw: rel3.append(kw) or {"ok": True, "release": {"released": True}},
        coord_snapshot={"available": True, "leases": []}, post=False, auto_rebuild=False))
    assert res3["status"] == "UPDATE_POSTED_INVALID_RECEIPT"
    assert len(rel3) == 1 and res3["lease"]["released"] is True


def test_third_party_mod_with_recipe_is_planned_for_rebuild(tmp_path):
    meta = make_metadata(tmp_path)
    mods = make_mods_dir(tmp_path)
    builds = make_builds_dir(tmp_path / "mod_builds")
    folder = builds / "third_party"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "recipe.json").write_text(json.dumps({
        "slug": "third_party", "title": "Third Party", "author": "Third Party Author",
        "version": "1.0", "category": "Cosmetic", "description": "x", "route": "harness",
        "ops": [{"op": "texture-recolor", "asset": "content/x",
                 "recolor": {"mode": "tint", "color": "#FFFFFF"}}],
    }), encoding="utf-8")
    expected = {"ContentShared/global/RtamStorages/Presentation_Common": COLLECTOR_NEW}
    audit = compat.audit_packs(config_path=meta["config_path"], mods_dir=mods, new_build=BUILD_NEW,
                               expected_collectors=expected)
    plan = planner.plan_rebuilds(audit, builds, BUILD_NEW)
    third = [r for r in plan["rebuilds"] if r.get("mod") == "ThirdParty.fbmod"]
    assert len(third) == 1 and third[0]["owner"] == "third_party"
    assert third[0]["new_slug"] == "third_party_b3500000"
    assert any("tools.mod_builder build third_party_b3500000" in c for c in third[0]["commands"])
    assert not any(m["mod"] == "ThirdParty.fbmod" for m in plan["manual"])
    assert plan["summary"]["third_party_rebuilds"] >= 1


def test_scheduler_render_dry_run_and_refusal(tmp_path, capsys):
    sched = scheduler.render_scheduler_template(
        task_name="Mu-Watch-Test", daily_time="07:30",
        repo_dir=r"C:\Users\newuser\Project-Mu", distro="Ubuntu")
    assert sched["schedule"] == "daily" and sched["daily_time"] == "07:30"
    assert sched["dry_run"] is True and sched["created"] is False and sched["writes"] == []
    xml = sched["task_xml"]
    assert "<ScheduleByDay>" in xml and "<DaysInterval>1</DaysInterval>" in xml
    assert "T07:30:00" in xml and "tools.mod_update_watch" in xml and " live " in xml
    assert "--apply" in sched["live_args"] and "--coord-db" in sched["live_args"]
    assert r"C:\Users\newuser\Project-Mu" in sched["working_dir"]
    assert sched["wsl_repo_dir"] == "/mnt/c/Users/newuser/Project-Mu"
    assert "wsl.exe" in xml and "Ubuntu" in xml
    cmds = sched["install_commands"]
    assert "schtasks /Create" in cmds["schtasks"] and "/SC DAILY /ST 07:30" in cmds["schtasks"]
    assert "Register-ScheduledTask" in cmds["powershell"] and "-Daily" in cmds["powershell"]
    assert cmds["cron"].startswith("30 7 * * *")
    # defaults carry clear new-PC placeholders and never create a task
    default_tpl = scheduler.render_scheduler_template()
    assert "<NEW_PC_USER>" in default_tpl["repo_dir"]
    assert "<WSL_DISTRO>" in default_tpl["distro"]
    assert default_tpl["created"] is False
    # CLI dry-run renders and refuses creation (no filesystem writes)
    before = set(Path(tmp_path).iterdir())
    with patch.object(subprocess, "run", side_effect=AssertionError("dry-run must not run commands")):
        rc = cli.main(["install-scheduler", "--dry-run", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True and out["created"] is False and out["writes"] == []
    assert out["template"]["task_xml"] and out["template"]["install_commands"]["schtasks"]
    assert set(Path(tmp_path).iterdir()) == before
    # --apply is refused in this build (no Task Scheduler task on PC-1)
    with patch.object(subprocess, "run", side_effect=AssertionError("refusal must not run commands")):
        rc2 = cli.main(["install-scheduler", "--apply", "--json"])
    captured = capsys.readouterr()
    assert rc2 == 2
    out2 = json.loads(captured.out)
    assert out2["refused"] is True and out2["created"] is False and "PC-1" in out2["reason"]


def test_cli_live_dry_run_offline_wiring(tmp_path, capsys):
    fx = _live_fixture(tmp_path)
    html = make_ea_news_html()
    with patch.object(web, "fetch_news_updates", return_value={
        "ok": True, "available": True, "url": NEWS_BASE, "checked_at": "2026-12-18T12:00:00Z",
        "entries": [], "entry_count": 0, "newest": None, "error": None,
    }):
        rc = cli.main(["live", "--game-dir", fx["meta"]["game_dir"],
                       "--ea-log-dir", fx["meta"]["ea_log_dir"],
                       "--manager-dir", fx["meta"]["manager_dir"],
                       "--editor-dir", fx["meta"]["editor_dir"],
                       "--config", fx["meta"]["config_path"], "--mods-dir", str(fx["mods"]),
                       "--builds-dir", str(fx["builds"]), "--state", str(tmp_path / "cli_state.json"),
                       "--coord-db", str(fx["coord_db"]), "--process", "none", "--dry-run", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True and out["status"] == "NO_TITLE_UPDATE_FOUND"
    assert out["state_written"] is False
