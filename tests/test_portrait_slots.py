"""Existing-library portrait slot allocator and inventory (tools/portrait_slots.py, P8-15 U2).

Everything here is offline: a tmp-path portrait tree through MU_PORTRAIT_DIR, a tmp DDS root for earlier
pack manifests, and synthetic JSON library/snapshot fixtures. No database, network, PC or pack write.
"""

import csv
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from headshots.portraits import store
from tools import portrait_pack, portrait_slots
from tools.portrait_slots import PortraitSlotsError

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/"


def asset(name, folder=ASSET_DIR):
    return f"{folder}{name}"


def base_assets():
    return {
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        6003: asset("plpo_GammaThree"),
        6004: asset("plpo_DeltaFour"),
        3301: asset("plpo_generic_1_001_morphed"),
        5400: asset("plpo_CoachMan"),
        6100: asset("plpo_BlockedGuy"),
        7001: asset("plpo_LivePlayer"),
        7002: asset("plpo_LiveShared"),
        7003: asset("plpo_LiveCoach"),
        10036: asset("plpo_CokerJalen"),
    }


def write_library(path, assets, blocked_ids=None, *, as_list=False):
    payload = {
        "source": "fixture assetlibrary_playerportraits_brt build 3491796",
        "blocked_ids": list(blocked_ids or []),
        "assets": ([{"portrait_id": int(k), "asset": v} for k, v in assets.items()] if as_list
                   else {str(k): v for k, v in assets.items()}),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def player(pgid, portrait_id, **extra):
    entry = {
        "pgid": pgid,
        "first_name": "Test",
        "last_name": f"Player{pgid}",
        "position": "QB",
        "team_index": 0,
        "status": "Signed",
        "appearance": {"portrait_id": portrait_id},
    }
    entry.update(extra)
    return entry


def coach(pgid, portrait_id, **extra):
    entry = {
        "pgid": pgid,
        "first_name": "Test",
        "last_name": f"Coach{pgid}",
        "position": "HC",
        "team_index": 0,
        "portrait": portrait_id,
    }
    entry.update(extra)
    return entry


def write_snapshot(path, players=(), coaches=(), *, include_coaches=True, meta=None):
    payload = {"players": list(players), "meta": meta if meta is not None else {"reader_version": 9}}
    if include_coaches:
        payload["coaches"] = list(coaches)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def base_snapshot(path):
    return write_snapshot(
        path,
        players=[
            player(101, 7001),
            player(102, 7002),
            player(103, 7002),
            player(104, 0),
        ],
        coaches=[coach(201, 7003)],
    )


def make_portrait(root, key, *, season=2030, name=None, qa=None, approved=False, portrait_id=None,
                  image=True, pgid=None):
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    if image:
        Image.new("RGB", (16, 20), (120, 90, 60)).save(folder / "portrait.png")
    store.save(key, store.new_manifest(
        name=name or key, position="QB", class_season=season, pgid=pgid,
        qa=qa if qa is not None else {"eyeball": None, "note": ""},
        approved=approved, portrait_id=portrait_id,
    ))
    return folder


def write_pack_manifest(dds_root, season, portrait_ids):
    pack = (Path(dds_root) / "data" / "headshots" / "dds" / "players" / f"pack_{season}")
    pack.mkdir(parents=True, exist_ok=True)
    path = pack / "portrait_manifest.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["portrait_id", "dds_file", "player_key", "name"])
        writer.writeheader()
        for portrait_id in portrait_ids:
            writer.writerow({"portrait_id": str(portrait_id), "dds_file": f"{portrait_id}.dds",
                             "player_key": f"pg{portrait_id}", "name": f"P {portrait_id}"})
    return path


def tree(root):
    """Every directory and file under root with its bytes, so a write of any kind changes the map."""
    root = Path(root)
    if not root.exists():
        return {}
    result = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_dir():
            result[rel + "/"] = b""
        else:
            result[rel] = path.read_bytes()
    return result


def run_cli(args, portrait_root):
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))
    return subprocess.run(
        [sys.executable, "-m", "tools.portrait_slots", *args],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return SimpleNamespace(root=root, tmp=tmp_path, dds_root=tmp_path / "dds-root")


def reviewed():
    return {"eyeball": "ok", "note": ""}


# --- candidates and refusals ----------------------------------------------------------------------
def test_candidate_slots_only_existing_library_entries_not_used_by_live_holders(env):
    library = write_library(env.tmp / "library.json", base_assets(), blocked_ids=[6100])
    snapshot = base_snapshot(env.tmp / "snapshot.json")

    candidates = portrait_slots.candidate_ids(library, snapshot)

    assert candidates == [6001, 6002, 6003, 6004, 10036]
    assert portrait_slots.live_referenced_ids(snapshot) == {7001, 7002, 7003}

    # A snapshot without a coaches key is refused fail-closed (audit-cp F2): it would free coach-only IDs.
    old_library = write_library(env.tmp / "old_lib.json", {
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        5400: asset("plpo_CoachMan"),
    })
    old_snapshot = write_snapshot(env.tmp / "old_snap.json", players=[player(1, 6001)],
                                  include_coaches=False)
    with pytest.raises(PortraitSlotsError, match="coaches"):
        portrait_slots.candidate_ids(old_library, old_snapshot)
    # Only an explicit fixture flag keeps the coaches-less tolerance.
    assert portrait_slots.candidate_ids(old_library, old_snapshot, allow_no_coaches=True) == [6002]


def test_coach_block_blocked_generic_and_shared_live_ids_are_refused(env):
    library = write_library(env.tmp / "library.json", base_assets(), blocked_ids=[6100])
    snapshot = base_snapshot(env.tmp / "snapshot.json")

    candidates = portrait_slots.candidate_ids(library, snapshot)
    for refused in (3301, 5400, 6100, 7001, 7002, 7003):
        assert refused not in candidates

    report = portrait_slots.inventory(library, snapshot)
    assert report["library_entries"] == 11
    assert report["blocked_library_ids"] == [6100]
    assert report["coach_block_ids"] == [5400]
    assert report["generic_asset_ids"] == [3301]
    assert report["shared_live_ids"] == [7002]
    assert report["live_referenced_ids"] == [7001, 7002, 7003]
    assert [row["portrait_id"] for row in report["eligible"]] == candidates
    assert report["eligible"][0] == {
        "portrait_id": 6001, "asset_name": "plpo_AlphaOne", "asset_path": asset("plpo_AlphaOne"),
    }


def test_coach_block_edges_are_exact(env):
    """Repro r5: 5323 and 5485 are outside the coach block; 5324, 5355 and 5484 are inside."""
    assets = {str(pid): asset(f"plpo_X{pid}") for pid in (5323, 5324, 5355, 5484, 5485)}
    library = write_library(env.tmp / "edges.json", {int(k): v for k, v in assets.items()})
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    assert portrait_slots.candidate_ids(library, snapshot) == [5323, 5485]


def test_snapshot_fail_closed_on_missing_coaches_meta_and_appearance(env):
    library = write_library(env.tmp / "library.json", {6001: asset("plpo_AlphaOne")})
    good = write_snapshot(env.tmp / "good.json", players=[player(1, 6001)], coaches=[])
    assert portrait_slots.candidate_ids(library, good) == []

    no_coaches = write_snapshot(env.tmp / "no_coaches.json", players=[player(1, 6001)],
                                include_coaches=False)
    with pytest.raises(PortraitSlotsError, match="coaches"):
        portrait_slots.plan_allocations(2030, library, no_coaches, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="coaches"):
        portrait_slots.apply_allocations(2030, library, no_coaches, dds_root=env.dds_root)

    old_meta = write_snapshot(env.tmp / "old_meta.json", players=[player(1, 6001)], coaches=[],
                              meta={"reader_version": 7})
    with pytest.raises(PortraitSlotsError, match="reader_version"):
        portrait_slots.plan_allocations(2030, library, old_meta, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="reader_version"):
        portrait_slots.apply_allocations(2030, library, old_meta, dds_root=env.dds_root)

    no_meta = env.tmp / "no_meta.json"
    no_meta.write_text(json.dumps({"players": [player(1, 6001)], "coaches": []}), encoding="utf-8")
    with pytest.raises(PortraitSlotsError, match="reader_version"):
        portrait_slots.plan_allocations(2030, library, no_meta, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="reader_version"):
        portrait_slots.apply_allocations(2030, library, no_meta, dds_root=env.dds_root)

    no_appearance = env.tmp / "no_appearance.json"
    no_appearance.write_text(json.dumps({
        "players": [{"pgid": 1, "portrait_id": 6001}], "coaches": [],
        "meta": {"reader_version": 9},
    }), encoding="utf-8")
    with pytest.raises(PortraitSlotsError, match="appearance.portrait_id"):
        portrait_slots.plan_allocations(2030, library, no_appearance, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="appearance.portrait_id"):
        portrait_slots.apply_allocations(2030, library, no_appearance, dds_root=env.dds_root)


def test_cross_class_duplicate_existing_id_is_refused(env):
    """Repro R4: an ID another class's manifest already carries is refused, not kept."""
    library = write_library(env.tmp / "library.json", {6001: asset("plpo_AlphaOne"),
                                                       6002: asset("plpo_BetaTwo")})
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pgA", season=2030, qa=reviewed(), image=True, portrait_id=6001)
    make_portrait(env.root, "pgB", season=2032, qa=reviewed(), image=True, portrait_id=6001)
    before = tree(env.root)
    with pytest.raises(PortraitSlotsError, match="also carried"):
        portrait_slots.plan_allocations(2032, library, snapshot, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="also carried"):
        portrait_slots.apply_allocations(2032, library, snapshot, dds_root=env.dds_root)
    assert tree(env.root) == before


def test_unreadable_manifest_reservation_fails_closed(env):
    library = write_library(env.tmp / "library.json", {6001: asset("plpo_AlphaOne")})
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    bad = env.root / "pg_bad"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    make_portrait(env.root, "pg1", qa=reviewed(), image=True)
    before = tree(env.root)
    with pytest.raises(PortraitSlotsError, match="cannot read portrait manifest"):
        portrait_slots.stored_portrait_ids()
    with pytest.raises(PortraitSlotsError, match="cannot read portrait manifest"):
        portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert tree(env.root) == before


def test_generic_asset_rule_matches_the_plpo_generic_family_only():
    assert portrait_slots.is_generic_asset(asset("plpo_generic_1_001_morphed"))
    assert portrait_slots.is_generic_asset("content/ui/ImageAssetLibraries/global/Portraits/generic/plpo_Foo")
    assert portrait_slots.is_generic_asset(asset("plpo_Blank"))
    assert portrait_slots.is_generic_asset(asset("plpo_Foo_morphed"))
    assert not portrait_slots.is_generic_asset(asset("plpo_CokerJalen"))
    assert not portrait_slots.is_generic_asset(asset("plpo_AlphaOne"))


def test_retired_slot_becomes_eligible_once_no_live_player_references_it(env):
    library = write_library(env.tmp / "library.json", {10036: asset("plpo_CokerJalen")})
    live = write_snapshot(env.tmp / "live.json", players=[player(1325, 10036)], coaches=[])
    assert portrait_slots.candidate_ids(library, live) == []

    retired = write_snapshot(env.tmp / "retired.json", players=[player(1325, 0)], coaches=[])
    assert portrait_slots.candidate_ids(library, retired) == [10036]

    make_portrait(env.root, "pg1", qa=reviewed(), image=True)
    report = portrait_slots.plan_allocations(2030, library, retired, dds_root=env.dds_root)
    assert report["rows"] == [{
        "portrait_id": 10036, "asset_name": "plpo_CokerJalen",
        "asset_path": asset("plpo_CokerJalen"), "player_key": "pg1",
    }]


def test_reserved_ids_from_manifests_packs_and_every_reserve_form_are_excluded(env):
    assets = {**base_assets(), **{6005: asset("plpo_EpsilonFive"), 6006: asset("plpo_ZetaSix"),
                                  6007: asset("plpo_EtaSeven")}}
    library = write_library(env.tmp / "library.json", assets, blocked_ids=[6100])
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[player(101, 7001), player(102, 7002),
                                                                    player(103, 7002)],
                              coaches=[coach(201, 7003)])

    # Stored portrait manifest in another class reserves 6001.
    make_portrait(env.root, "pg_stored", season=2029, portrait_id=6001, image=False)
    assert portrait_slots.stored_portrait_ids() == {6001}
    # Earlier pack manifest reserves 6002.
    write_pack_manifest(env.dds_root, 2029, [6002])
    assert portrait_slots.pack_manifest_ids(env.dds_root) == {6002}

    # Every accepted --reserve form.
    receipt = env.tmp / "slots_2029.json"
    receipt.write_text(json.dumps({"season": 2029, "rows": [
        {"portrait_id": 6003, "player_key": "pg9"}]}), encoding="utf-8")
    rows_list = env.tmp / "rows_list.json"
    rows_list.write_text(json.dumps([{"portrait_id": 6004}]), encoding="utf-8")
    ids_list = env.tmp / "ids_list.json"
    ids_list.write_text(json.dumps([6005]), encoding="utf-8")
    mapping = env.tmp / "mapping.json"
    mapping.write_text(json.dumps({"6006": "some note"}), encoding="utf-8")
    csv_path = env.tmp / "reserve.csv"
    csv_path.write_text("portrait_id,dds_file\n6007,6007.dds\n", encoding="utf-8")

    assert portrait_slots.load_reserve(receipt) == {6003}
    assert portrait_slots.load_reserve(rows_list) == {6004}
    assert portrait_slots.load_reserve(ids_list) == {6005}
    assert portrait_slots.load_reserve(mapping) == {6006}
    assert portrait_slots.load_reserve(csv_path) == {6007}

    # With all seven reserved, only the unreferenced real slot 10036 is left.
    reserved = {6001, 6002, 6003, 6004, 6005, 6006, 6007}
    assert portrait_slots.candidate_ids(library, snapshot, reserve_ids=reserved) == [10036]

    report = portrait_slots.plan_allocations(
        2030, library, snapshot,
        reserve_paths=[receipt, rows_list, ids_list, mapping, csv_path],
        dds_root=env.dds_root,
    )
    assert report["eligible_ids"] == [10036]
    make_portrait(env.root, "pg1", qa=reviewed(), image=True)
    target_report = portrait_slots.plan_allocations(
        2030, library, snapshot, reserve_paths=[receipt, csv_path], dds_root=env.dds_root,
    )
    eligible = target_report["eligible_ids"]
    for reserved_id in (6001, 6002, 6003, 6007):
        assert reserved_id not in eligible
    assert target_report["allocated"][0]["portrait_id"] == eligible[0]


def test_malformed_reserve_files_are_refused(env):
    bad_json = env.tmp / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    no_column = env.tmp / "no_column.csv"
    no_column.write_text("foo,bar\n1,2\n", encoding="utf-8")
    bad_csv = env.tmp / "bad.csv"
    bad_csv.write_text("portrait_id\nabc\n", encoding="utf-8")
    rows_not_list = env.tmp / "rows_not_list.json"
    rows_not_list.write_text(json.dumps({"rows": {}}), encoding="utf-8")
    row_missing = env.tmp / "row_missing.json"
    row_missing.write_text(json.dumps({"rows": [{"player_key": "pg1"}]}), encoding="utf-8")
    bad_object = env.tmp / "bad_object.json"
    bad_object.write_text(json.dumps({"season": 2030}), encoding="utf-8")
    negative = env.tmp / "negative.json"
    negative.write_text(json.dumps([-1]), encoding="utf-8")
    scalar = env.tmp / "scalar.json"
    scalar.write_text("123", encoding="utf-8")

    for path in (env.tmp / "missing.json", bad_json, no_column, bad_csv, rows_not_list,
                 row_missing, bad_object, negative, scalar):
        with pytest.raises(PortraitSlotsError):
            portrait_slots.load_reserve(path)


def test_library_list_flat_mapping_and_loaded_dict_forms_agree(env):
    snapshot = base_snapshot(env.tmp / "snapshot.json")
    list_library = write_library(env.tmp / "list.json", base_assets(), blocked_ids=[6100], as_list=True)
    map_library = write_library(env.tmp / "map.json", base_assets(), blocked_ids=[6100])
    flat = {str(k): v for k, v in base_assets().items()}
    flat["blocked_ids"] = [6100]
    flat_library = env.tmp / "flat.json"
    flat_library.write_text(json.dumps(flat), encoding="utf-8")

    expected = [6001, 6002, 6003, 6004, 10036]
    assert portrait_slots.candidate_ids(list_library, snapshot) == expected
    assert portrait_slots.candidate_ids(map_library, snapshot) == expected
    assert portrait_slots.candidate_ids(flat_library, snapshot) == expected
    loaded = portrait_pack.load_library(map_library)
    assert portrait_slots.candidate_ids(loaded, snapshot) == expected


# --- planning, determinism and targets ------------------------------------------------------------
def test_deterministic_assignment_one_id_per_player_and_limit(env):
    library = write_library(env.tmp / "library.json", {
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        6003: asset("plpo_GammaThree"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    for key in ("pg3", "pg1", "pg2"):
        make_portrait(env.root, key, qa=reviewed(), image=True)

    first = portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    second = portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)

    assert first == second
    assert [(row["player_key"], row["portrait_id"]) for row in first["allocated"]] == [
        ("pg1", 6001), ("pg2", 6002), ("pg3", 6003),
    ]
    assert len({row["portrait_id"] for row in first["allocated"]}) == 3
    assert [row["player_key"] for row in first["rows"]] == ["pg1", "pg2", "pg3"]
    assert first["needs_id"] == []

    limited = portrait_slots.plan_allocations(2030, library, snapshot, limit=2, dds_root=env.dds_root)
    assert [(row["player_key"], row["portrait_id"]) for row in limited["allocated"]] == [
        ("pg1", 6001), ("pg2", 6002),
    ]
    assert limited["needs_id"] == ["pg3"]

    zero = portrait_slots.plan_allocations(2030, library, snapshot, limit=0, dds_root=env.dds_root)
    assert zero["allocated"] == [] and zero["kept"] == []
    assert zero["needs_id"] == ["pg1", "pg2", "pg3"]

    with pytest.raises(PortraitSlotsError, match="limit"):
        portrait_slots.plan_allocations(2030, library, snapshot, limit=-1, dds_root=env.dds_root)


def test_plan_writes_nothing_at_all(env):
    library = write_library(env.tmp / "library.json", {
        6001: asset("plpo_AlphaOne"), 6002: asset("plpo_BetaTwo"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True)

    before = tree(env.tmp)
    report = portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert [row["portrait_id"] for row in report["allocated"]] == [6001]
    assert report["dry_run"] is True and report["applied"] is False and report["changed"] is False

    result = run_cli([
        "plan", "--season", "2030", "--library", str(library), "--snapshot", str(snapshot),
        "--dds-root", str(env.dds_root), "--json",
    ], env.root)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["allocated"][0]["portrait_id"] == 6001
    assert tree(env.tmp) == before
    assert not (env.root / "slots_2030.json").exists()


def test_approval_and_image_gate_with_include_all(env):
    library = write_library(env.tmp / "library.json", {
        6000: asset("plpo_ZeroZero"),
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        6003: asset("plpo_GammaThree"),
        6004: asset("plpo_DeltaFour"),
        6005: asset("plpo_EpsilonFive"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg_ok", qa=reviewed(), image=True)
    make_portrait(env.root, "pg_reject", qa={"eyeball": "reject", "note": "old"}, image=True)
    make_portrait(env.root, "pg_unreviewed", image=True)
    make_portrait(env.root, "pg_noimg", qa=reviewed(), image=False)
    make_portrait(env.root, "pg_existing", qa=reviewed(), image=True, portrait_id=6000)

    report = portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert [row["player_key"] for row in report["kept"]] == ["pg_existing"]
    assert [(row["player_key"], row["portrait_id"]) for row in report["allocated"]] == [("pg_ok", 6001)]
    assert report["skipped_unapproved"] == ["pg_reject", "pg_unreviewed"]
    assert report["skipped_no_image"] == ["pg_noimg"]

    portrait_slots.apply_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert store.load("pg_ok")["portrait_id"] == 6001
    assert store.load("pg_reject")["portrait_id"] is None
    assert store.load("pg_unreviewed")["portrait_id"] is None
    assert store.load("pg_noimg")["portrait_id"] is None
    assert store.load("pg_existing")["portrait_id"] == 6000

    report_all = portrait_slots.plan_allocations(2030, library, snapshot, include_all=True,
                                                 dds_root=env.dds_root)
    assert [row["player_key"] for row in report_all["kept"]] == ["pg_existing", "pg_ok"]
    assert [row["player_key"] for row in report_all["allocated"]] == ["pg_noimg", "pg_reject", "pg_unreviewed"]
    assert report_all["skipped_unapproved"] == [] and report_all["skipped_no_image"] == []
    ids = [row["portrait_id"] for row in report_all["kept"] + report_all["allocated"]]
    assert len(ids) == len(set(ids)) == 5


# --- apply, receipt and idempotence ---------------------------------------------------------------
def test_apply_writes_manifests_receipt_and_is_idempotent(env):
    library = write_library(env.tmp / "library.json", {
        6001: asset("plpo_AlphaOne"), 6002: asset("plpo_BetaTwo"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True, pgid=1325)
    make_portrait(env.root, "pg2", approved=True, image=True)

    report = portrait_slots.apply_allocations(2030, library, snapshot, dds_root=env.dds_root)

    assert report["dry_run"] is False and report["applied"] is True and report["changed"] is True
    assert report["written_manifests"] == ["pg1", "pg2"]
    assert report["receipt_written"] is True
    assert store.load("pg1")["portrait_id"] == 6001
    assert store.load("pg2")["portrait_id"] == 6002

    receipt_path = env.root / "slots_2030.json"
    assert report["receipt_path"] == str(receipt_path)
    assert receipt_path.is_file()
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["season"] == 2030
    assert receipt["rows"] == [
        {"portrait_id": 6001, "asset_name": "plpo_AlphaOne",
         "asset_path": asset("plpo_AlphaOne"), "player_key": "pg1", "pgid": 1325},
        {"portrait_id": 6002, "asset_name": "plpo_BetaTwo",
         "asset_path": asset("plpo_BetaTwo"), "player_key": "pg2"},
    ]

    manifest1 = (env.root / "pg1" / "manifest.json").read_bytes()
    manifest2 = (env.root / "pg2" / "manifest.json").read_bytes()
    receipt_bytes = receipt_path.read_bytes()

    again = portrait_slots.apply_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert again["allocated"] == []
    assert [row["portrait_id"] for row in again["kept"]] == [6001, 6002]
    assert again["changed"] is False
    assert again["written_manifests"] == []
    assert again["receipt_written"] is False
    assert (env.root / "pg1" / "manifest.json").read_bytes() == manifest1
    assert (env.root / "pg2" / "manifest.json").read_bytes() == manifest2
    assert receipt_path.read_bytes() == receipt_bytes


def test_apply_dry_run_and_cli_plan_write_nothing_then_apply_out(env):
    library = write_library(env.tmp / "library.json", {
        6001: asset("plpo_AlphaOne"), 6002: asset("plpo_BetaTwo"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True)
    before = tree(env.tmp)
    common = ["--season", "2030", "--library", str(library), "--snapshot", str(snapshot),
              "--dds-root", str(env.dds_root)]

    text_plan = run_cli(["plan", *common], env.root)
    assert text_plan.returncode == 0, text_plan.stderr
    assert "pg1" in text_plan.stdout and "6001" in text_plan.stdout
    assert tree(env.tmp) == before

    dry = run_cli(["apply", *common, "--dry-run", "--json"], env.root)
    assert dry.returncode == 0, dry.stderr
    dry_report = json.loads(dry.stdout)
    assert dry_report["dry_run"] is True and dry_report["applied"] is False
    assert dry_report["allocated"][0]["portrait_id"] == 6001
    assert tree(env.tmp) == before
    assert store.load("pg1")["portrait_id"] is None

    out = env.tmp / "receipts" / "custom.json"
    applied = run_cli(["apply", *common, "--out", str(out), "--json"], env.root)
    assert applied.returncode == 0, applied.stderr
    applied_report = json.loads(applied.stdout)
    assert applied_report["changed"] is True
    assert applied_report["receipt_path"] == str(out)
    assert store.load("pg1")["portrait_id"] == 6001
    assert out.is_file()
    assert not (env.root / "slots_2030.json").exists()
    receipt = json.loads(out.read_text(encoding="utf-8"))
    assert receipt["rows"][0]["portrait_id"] == 6001


def test_existing_library_id_is_kept_and_only_new_portrait_is_saved(env):
    library = write_library(env.tmp / "library.json", {
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        6003: asset("plpo_GammaThree"),
    })
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True, portrait_id=6001)
    make_portrait(env.root, "pg2", qa=reviewed(), image=True)
    pg1_manifest = (env.root / "pg1" / "manifest.json").read_bytes()

    report = portrait_slots.apply_allocations(2030, library, snapshot, dds_root=env.dds_root)

    assert [(row["player_key"], row["portrait_id"]) for row in report["kept"]] == [("pg1", 6001)]
    assert [(row["player_key"], row["portrait_id"]) for row in report["allocated"]] == [("pg2", 6002)]
    assert report["written_manifests"] == ["pg2"]
    assert (env.root / "pg1" / "manifest.json").read_bytes() == pg1_manifest
    assert store.load("pg1")["portrait_id"] == 6001
    assert store.load("pg2")["portrait_id"] == 6002
    receipt = json.loads((env.root / "slots_2030.json").read_text(encoding="utf-8"))
    assert [row["portrait_id"] for row in receipt["rows"]] == [6001, 6002]


@pytest.mark.parametrize("case", [
    "outside", "coach_block", "blocked", "generic", "duplicate", "coach_live", "live_other",
])
def test_invalid_existing_ids_are_refused_before_any_write(env, case):
    assets = {
        6001: asset("plpo_AlphaOne"),
        6002: asset("plpo_BetaTwo"),
        5400: asset("plpo_CoachMan"),
        6100: asset("plpo_BlockedGuy"),
        3301: asset("plpo_generic_1_001_morphed"),
    }
    blocked = [6100] if case == "blocked" else []
    library = write_library(env.tmp / "library.json", assets, blocked_ids=blocked)
    players, coaches, bad_id = [], [], 6001
    if case == "outside":
        bad_id = 7777
    elif case == "coach_block":
        bad_id = 5400
    elif case == "blocked":
        bad_id = 6100
    elif case == "generic":
        bad_id = 3301
    elif case == "coach_live":
        coaches = [coach(9, 6001)]
    elif case == "live_other":
        players = [player(9, 6001)]
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=players, coaches=coaches)
    make_portrait(env.root, "pg_bad", qa=reviewed(), image=True, portrait_id=bad_id, pgid=5)
    if case == "duplicate":
        make_portrait(env.root, "pg_dup", qa=reviewed(), image=True, portrait_id=bad_id)
    make_portrait(env.root, "pg_new", qa=reviewed(), image=True)
    root_before = tree(env.root)

    expected = {
        "outside": "not in the library",
        "coach_block": "coach portrait range",
        "blocked": "blocked_ids",
        "generic": "generic/shared",
        "duplicate": "also carried",
        "coach_live": "live coach",
        "live_other": "live player",
    }[case]
    with pytest.raises(PortraitSlotsError, match=expected):
        portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match=expected):
        portrait_slots.apply_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert tree(env.root) == root_before
    assert not (env.root / "slots_2030.json").exists()
    assert store.load("pg_new")["portrait_id"] is None


def test_existing_id_referenced_by_its_own_live_player_is_kept(env):
    library = write_library(env.tmp / "library.json", {6001: asset("plpo_AlphaOne")})
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[player(77, 6001)], coaches=[])
    make_portrait(env.root, "pg7", qa=reviewed(), image=True, portrait_id=6001, pgid=77)

    report = portrait_slots.plan_allocations(2030, library, snapshot, dds_root=env.dds_root)
    assert [(row["player_key"], row["portrait_id"]) for row in report["kept"]] == [("pg7", 6001)]
    assert report["allocated"] == []


# --- malformed inputs and CLI ---------------------------------------------------------------------
def test_malformed_library_and_snapshot_are_refused_before_writes(env):
    good_library = write_library(env.tmp / "good_library.json", {6001: asset("plpo_AlphaOne")})
    good_snapshot = write_snapshot(env.tmp / "good_snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True)

    bad_library_json = env.tmp / "bad_library.json"
    bad_library_json.write_text("{not json", encoding="utf-8")
    library_list = env.tmp / "library_list.json"
    library_list.write_text("[1, 2]", encoding="utf-8")
    blocked_not_list = env.tmp / "blocked_not_list.json"
    blocked_not_list.write_text(json.dumps({"assets": {"6001": asset("plpo_AlphaOne")},
                                             "blocked_ids": 6001}), encoding="utf-8")
    empty_asset = env.tmp / "empty_asset.json"
    empty_asset.write_text(json.dumps({"assets": {"6001": ""}}), encoding="utf-8")
    list_missing_asset = env.tmp / "list_missing_asset.json"
    list_missing_asset.write_text(json.dumps({"assets": [{"portrait_id": 6001}]}), encoding="utf-8")

    bad_libraries = [env.tmp / "missing_library.json", bad_library_json, library_list,
                     blocked_not_list, empty_asset, list_missing_asset]
    root_before = tree(env.root)
    for path in bad_libraries:
        with pytest.raises(PortraitSlotsError, match="library"):
            portrait_slots.plan_allocations(2030, path, good_snapshot, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="library"):
        portrait_slots.apply_allocations(2030, bad_library_json, good_snapshot, dds_root=env.dds_root)
    assert tree(env.root) == root_before

    bad_snapshot_json = env.tmp / "bad_snapshot.json"
    bad_snapshot_json.write_text("{not json", encoding="utf-8")
    raw_bad_snapshots = {
        "list.json": [1, 2],
        "missing_players.json": {"coaches": []},
        "players_not_list.json": {"players": {}},
        "player_not_object.json": {"players": [1]},
        "appearance_not_object.json": {"players": [{"pgid": 1, "appearance": "x"}]},
        "live_id_text.json": {"players": [{"pgid": 1, "appearance": {"portrait_id": "abc"}}]},
        "coaches_not_list.json": {"players": [], "coaches": "x"},
        "coach_not_object.json": {"players": [], "coaches": [3]},
        "coach_negative.json": {"players": [], "coaches": [{"portrait": -5}]},
    }
    bad_snapshots = [env.tmp / "missing_snapshot.json", bad_snapshot_json]
    for name, payload in raw_bad_snapshots.items():
        path = env.tmp / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        bad_snapshots.append(path)
    for path in bad_snapshots:
        with pytest.raises(PortraitSlotsError, match="snapshot"):
            portrait_slots.plan_allocations(2030, good_library, path, dds_root=env.dds_root)
    with pytest.raises(PortraitSlotsError, match="snapshot"):
        portrait_slots.apply_allocations(2030, good_library, bad_snapshot_json, dds_root=env.dds_root)
    assert tree(env.root) == root_before
    assert store.load("pg1")["portrait_id"] is None


def test_cli_help_inventory_json_and_error_exit_codes(env):
    top = run_cli(["--help"], env.root)
    assert top.returncode == 0, top.stderr
    for command in ("plan", "apply", "inventory"):
        assert command in top.stdout

    plan_help = run_cli(["plan", "--help"], env.root)
    assert plan_help.returncode == 0, plan_help.stderr
    for flag in ("--season", "--library", "--snapshot", "--reserve", "--limit", "--json", "--include-all"):
        assert flag in plan_help.stdout
    apply_help = run_cli(["apply", "--help"], env.root)
    assert apply_help.returncode == 0, apply_help.stderr
    assert "--dry-run" in apply_help.stdout and "--out" in apply_help.stdout
    inventory_help = run_cli(["inventory", "--help"], env.root)
    assert inventory_help.returncode == 0, inventory_help.stderr
    assert "--library" in inventory_help.stdout

    library = write_library(env.tmp / "library.json", base_assets(), blocked_ids=[6100])
    snapshot = base_snapshot(env.tmp / "snapshot.json")
    before = tree(env.root)

    inv = run_cli(["inventory", "--library", str(library), "--snapshot", str(snapshot),
                   "--dds-root", str(env.dds_root), "--json"], env.root)
    assert inv.returncode == 0, inv.stderr
    report = json.loads(inv.stdout)
    assert report["library_entries"] == 11
    assert report["generic_asset_ids"] == [3301]
    assert report["shared_live_ids"] == [7002]
    assert report["coach_block_ids"] == [5400]
    assert report["blocked_library_ids"] == [6100]
    assert report["snapshot_provided"] is True
    assert [row["portrait_id"] for row in report["eligible"]] == [6001, 6002, 6003, 6004, 10036]

    inv_text = run_cli(["inventory", "--library", str(library), "--snapshot", str(snapshot),
                        "--dds-root", str(env.dds_root)], env.root)
    assert inv_text.returncode == 0, inv_text.stderr
    assert "eligible: 5" in inv_text.stdout

    inv_no_snapshot = run_cli(["inventory", "--library", str(library), "--dds-root", str(env.dds_root),
                               "--json"], env.root)
    assert inv_no_snapshot.returncode == 0, inv_no_snapshot.stderr
    no_snap_report = json.loads(inv_no_snapshot.stdout)
    assert no_snap_report["snapshot_provided"] is False
    assert 7001 in [row["portrait_id"] for row in no_snap_report["eligible"]]
    assert 3301 not in [row["portrait_id"] for row in no_snap_report["eligible"]]
    assert tree(env.root) == before

    bad_library = env.tmp / "bad_library.json"
    bad_library.write_text("[]", encoding="utf-8")
    bad = run_cli(["plan", "--season", "2030", "--library", str(bad_library), "--snapshot", str(snapshot),
                   "--dds-root", str(env.dds_root)], env.root)
    assert bad.returncode == 2
    assert "[portrait_slots]" in bad.stderr

    missing = env.tmp / "missing_snapshot.json"
    bad_snap = run_cli(["plan", "--season", "2030", "--library", str(library), "--snapshot", str(missing),
                        "--dds-root", str(env.dds_root)], env.root)
    assert bad_snap.returncode == 2
    assert "snapshot" in bad_snap.stderr

    missing_arg = run_cli(["plan", "--season", "2030"], env.root)
    assert missing_arg.returncode == 2

    bad_season = run_cli(["plan", "--season", "0", "--library", str(library), "--snapshot", str(snapshot),
                          "--dds-root", str(env.dds_root)], env.root)
    assert bad_season.returncode == 2
    assert "season" in bad_season.stderr

    bad_apply = run_cli(["apply", "--season", "2030", "--library", str(bad_library),
                         "--snapshot", str(snapshot), "--dds-root", str(env.dds_root)], env.root)
    assert bad_apply.returncode == 2
    assert tree(env.root) == before


def test_cli_refuses_invalid_existing_id_with_exit_2_and_no_write(env):
    library = write_library(env.tmp / "library.json", {6001: asset("plpo_AlphaOne")})
    snapshot = write_snapshot(env.tmp / "snapshot.json", players=[], coaches=[])
    make_portrait(env.root, "pg1", qa=reviewed(), image=True, portrait_id=7777)
    root_before = tree(env.root)

    result = run_cli(["apply", "--season", "2030", "--library", str(library), "--snapshot", str(snapshot),
                      "--dds-root", str(env.dds_root)], env.root)

    assert result.returncode == 2
    assert "not in the library" in result.stderr
    assert tree(env.root) == root_before
    assert not (env.root / "slots_2030.json").exists()
