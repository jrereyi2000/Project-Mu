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
import time

from pathlib import Path

import pytest

from tests.test_fbmod_inspect import build_fbmod, chunk_fields, record
from tools.fbmod_inspect import ENCRYPTED_MAGIC, parse_fbmod
from tools.mod_update_watch import __main__ as cli
from tools.mod_update_watch import compat, coord, notify, planner, signals as sig, state as st, swap, tick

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
    (folder / "work" / "corenode_franchise_only.ast").write_bytes(b"AST")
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
    rc = cli.main(["tick", "--game-dir", meta["game_dir"], "--ea-log-dir", meta["ea_log_dir"],
                   "--manager-dir", meta["manager_dir"], "--editor-dir", meta["editor_dir"],
                   "--config", meta["config_path"], "--mods-dir", str(mods),
                   "--builds-dir", str(builds), "--state", str(state2),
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
