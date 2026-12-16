"""The draft-class portrait install: approved portraits become a DDS pack with portrait IDs
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.9, §4, U8).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the DDS root is
another, and the portraits are tiny PIL PNGs. The converter is the real one (`to_portrait` is pure
Python), so the texture assertions read a real DDS header. No test opens a database or touches the
network.
"""

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portrait_converter.dds import decode_dds_header
from headshots.portraits import install, store

REPO_ROOT = Path(__file__).resolve().parents[1]
PACK = Path("data") / "headshots" / "dds" / "players" / "pack_2030"
COLUMNS = ["portrait_id", "dds_file", "player_key", "name"]
ASSET_DIR = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/"


def _quiet(*_args, **_kwargs):
    pass


# --- fixtures -------------------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def make_portrait(root, key, *, season=2030, name=None, qa=None, approved=False, portrait_id=None,
                  image=True, pgid=None):
    """One portrait folder with its reviewed result and its manifest row."""
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    if image:
        Image.new("RGB", (64, 82), (120, 90, 60)).save(folder / "portrait.png")
    store.save(key, store.new_manifest(
        name=name or key, position="QB", class_season=season, pgid=pgid,
        qa=qa or {"eyeball": None, "note": ""}, approved=approved, portrait_id=portrait_id,
    ))
    return folder


def read_rows(pack):
    with open(pack / install.MANIFEST_NAME, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


# --- the gate -------------------------------------------------------------------------------------
def test_installable_reads_the_verdict_and_approved_strictly():
    assert install.installable({"qa": {"eyeball": "ok", "note": ""}})
    assert install.installable({"approved": True})
    assert not install.installable({"qa": {"eyeball": "reject", "note": "too old"}, "approved": False})
    assert not install.installable({"qa": {"eyeball": None, "note": ""}, "approved": False})
    assert not install.installable({})
    # `approved` is an explicit True, not any truthy value.
    assert not install.installable({"qa": {"eyeball": None, "note": ""}, "approved": "yes"})


# --- the pack -------------------------------------------------------------------------------------
def test_an_ok_portrait_becomes_a_512_bc3_dds_with_a_csv_row(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", name="John Smith", qa={"eyeball": "ok", "note": ""}, portrait_id=6001)

    report = install.install(2030, dds_root=tmp_path, log_fn=_quiet)

    pack = tmp_path / PACK
    dds = pack / "6001.dds"
    assert dds.is_file()
    header = decode_dds_header(dds.read_bytes())
    assert (header["width"], header["height"]) == (512, 512)
    assert header["format"] == "BC3" and header["fourcc"] == "DXT5"

    header_row, rows = read_rows(pack)
    assert header_row == COLUMNS
    assert rows == [{"portrait_id": "6001", "dds_file": "6001.dds", "player_key": "pg1",
                     "name": "John Smith"}]

    assert report["season"] == 2030
    assert report["installed"] == 1
    assert report["skipped_unapproved"] == 0
    assert report["needs_id"] == []
    assert report["allocated"] == []
    assert report["pack_dir"] == str(pack)
    assert report["manifest"] == str(pack / install.MANIFEST_NAME)


def test_a_rejected_or_unreviewed_portrait_is_skipped(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=6001)
    make_portrait(portrait_root, "pg2", qa={"eyeball": "reject", "note": "too old"},
                  portrait_id=6002)
    make_portrait(portrait_root, "pg3", portrait_id=6003)

    report = install.install(2030, dds_root=tmp_path, log_fn=_quiet)

    pack = tmp_path / PACK
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6001.dds"]
    _, rows = read_rows(pack)
    assert [row["player_key"] for row in rows] == ["pg1"]
    assert report["installed"] == 1
    assert report["skipped_unapproved"] == 2


def test_an_approved_portrait_without_an_image_is_not_allocated(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, image=False)

    report = install.install(2030, id_range=(6000, 6010), dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == []
    assert report["skipped_no_image"] == ["pg1"]
    assert not (tmp_path / PACK).exists()
    assert store.load("pg1")["portrait_id"] is None


# --- IDs ------------------------------------------------------------------------------------------
def test_no_range_and_no_id_is_needs_id_and_writes_nothing(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})

    report = install.install(2030, dds_root=tmp_path, log_fn=_quiet)

    assert report["needs_id"] == ["pg1"]
    assert report["allocated"] == []
    assert report["installed"] == 0
    assert not (tmp_path / PACK).exists()
    assert report["manifest"] is None
    assert store.load("pg1")["portrait_id"] is None


def test_a_range_allocates_the_lowest_free_id_once(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=6001)
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg3", qa={"eyeball": "ok", "note": ""})

    report = install.install(2030, id_range=(6000, 6010), dds_root=tmp_path, log_fn=_quiet)

    pack = tmp_path / PACK
    # pg2 and pg3 get the lowest free IDs, in player_key order; 6001 is already taken.
    assert report["allocated"] == [{"player_key": "pg2", "portrait_id": 6000},
                                   {"player_key": "pg3", "portrait_id": 6002}]
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6000.dds", "6001.dds", "6002.dds"]
    assert store.load("pg2")["portrait_id"] == 6000
    assert store.load("pg3")["portrait_id"] == 6002
    assert report["needs_id"] == []

    before_manifest = (portrait_root / "pg2" / store.MANIFEST_NAME).read_bytes()
    before_csv = (pack / install.MANIFEST_NAME).read_bytes()

    again = install.install(2030, id_range=(6000, 6010), dds_root=tmp_path, log_fn=_quiet)

    assert again["allocated"] == []
    assert again["installed"] == 0
    assert again["needs_id"] == []
    assert (portrait_root / "pg2" / store.MANIFEST_NAME).read_bytes() == before_manifest
    assert (pack / install.MANIFEST_NAME).read_bytes() == before_csv


def test_an_earlier_pack_manifest_reserves_its_ids(portrait_root, tmp_path):
    earlier = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_2029"
    earlier.mkdir(parents=True)
    with open(earlier / install.MANIFEST_NAME, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(install.MANIFEST_COLUMNS))
        writer.writeheader()
        writer.writerow({"portrait_id": "6000", "dds_file": "6000.dds", "player_key": "pg9",
                         "name": "Earlier"})
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})

    report = install.install(2030, id_range=(6000, 6000), dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == []
    assert report["needs_id"] == ["pg1"]
    assert store.load("pg1")["portrait_id"] is None


def test_the_coach_range_is_refused(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})

    with pytest.raises(ValueError, match="coach"):
        install.install(2030, id_range=install.COACH_PORTRAIT_RANGE, dds_root=tmp_path,
                        log_fn=_quiet)

    # A portrait that already carries a coach's ID is refused too, before anything is written.
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""}, portrait_id=5400)
    with pytest.raises(ValueError, match="coach"):
        install.install(2030, id_range=(6000, 6010), dds_root=tmp_path, log_fn=_quiet)
    assert not (tmp_path / PACK).exists()


def test_dry_run_prints_the_plan_and_writes_nothing(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    printed = []

    report = install.install(2030, id_range=(6000, 6010), dry_run=True, dds_root=tmp_path,
                             log_fn=printed.append)

    assert report["dry_run"] is True
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6000}]
    assert report["installed"] == 1
    assert any("would install pg1 as portrait 6000" in line for line in printed)
    assert not (tmp_path / PACK).exists()
    assert report["manifest"] is None
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before
    assert store.load("pg1")["portrait_id"] is None


# --- CLI ------------------------------------------------------------------------------------------
def test_cli_help_exits_zero():
    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "--class-season" in result.stdout and "--range" in result.stdout


def test_cli_refuses_the_coach_range(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--range", "5324-5484", "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 2
    assert "coach portrait range" in result.stderr
    assert not (tmp_path / PACK).exists()


def test_cli_dry_run_writes_nothing(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--range", "6000-6010", "--dry-run", "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 0, result.stderr
    assert "would install pg1 as portrait 6000" in result.stdout
    assert '"needs_id": []' in result.stdout
    assert not (tmp_path / PACK).exists()


# --- existing-library allocation (--library, --snapshot) -----------------------------------------
def _asset(name, folder=ASSET_DIR):
    return f"{folder}{name}"


def _write_library(path, assets=None, blocked_ids=()):
    assets = assets if assets is not None else {
        6001: _asset("plpo_AlphaOne"),
        6002: _asset("plpo_BetaTwo"),
        6003: _asset("plpo_GammaThree"),
        3301: _asset("plpo_generic_1_001_morphed"),
        5400: _asset("plpo_CoachMan"),
        6100: _asset("plpo_BlockedGuy"),
        7001: _asset("plpo_LivePlayer"),
        7002: _asset("plpo_LiveShared"),
        7003: _asset("plpo_LiveCoach"),
        385: _asset("plpo_JeffersonJustin"),
    }
    payload = {
        "source": "fixture assetlibrary_playerportraits_brt build 3491796",
        "blocked_ids": list(blocked_ids),
        "assets": {str(key): value for key, value in assets.items()},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _write_snapshot(path, players=(), coaches=()):
    payload = {
        "players": [{"pgid": pgid, "appearance": {"portrait_id": pid}} for pgid, pid in players],
        "coaches": [{"pgid": pgid, "portrait": pid} for pgid, pid in coaches],
        "meta": {"reader_version": 9},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def library_and_snapshot(tmp_path):
    library = _write_library(tmp_path / "library.json", blocked_ids=[6100])
    snapshot = _write_snapshot(
        tmp_path / "snapshot.json",
        players=[(101, 7001), (102, 7002), (103, 7002), (105, 385)],
        coaches=[(201, 7003)],
    )
    return library, snapshot


def test_library_allocates_only_eligible_existing_ids_deterministically(portrait_root, tmp_path,
                                                                        library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})

    report = install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path,
                             log_fn=_quiet)

    # candidates are the eligible library IDs ascending, assigned by player_key
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6001},
                                   {"player_key": "pg2", "portrait_id": 6002}]
    assert report["installed"] == 2
    assert report["needs_id"] == []
    assert store.load("pg1")["portrait_id"] == 6001
    assert store.load("pg2")["portrait_id"] == 6002

    pack = tmp_path / PACK
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6001.dds", "6002.dds"]
    header_row, rows = read_rows(pack)
    assert header_row == COLUMNS
    assert rows == [
        {"portrait_id": "6001", "dds_file": "6001.dds", "player_key": "pg1", "name": "pg1"},
        {"portrait_id": "6002", "dds_file": "6002.dds", "player_key": "pg2", "name": "pg2"},
    ]
    receipt = portrait_root / "slots_2030.json"
    assert receipt.is_file()
    receipt_data = json.loads(receipt.read_text(encoding="utf-8"))
    assert receipt_data["season"] == 2030
    assert [(row["player_key"], row["portrait_id"]) for row in receipt_data["rows"]] == [
        ("pg1", 6001), ("pg2", 6002)]

    # idempotent: allocates nothing, rewrites no manifest, leaves CSV and receipt byte-identical
    before_csv = (pack / install.MANIFEST_NAME).read_bytes()
    before_manifest = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    before_receipt = receipt.read_bytes()

    again = install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path,
                            log_fn=_quiet)

    assert again["allocated"] == []
    assert again["installed"] == 0
    assert again["needs_id"] == []
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before_manifest
    assert (pack / install.MANIFEST_NAME).read_bytes() == before_csv
    assert receipt.read_bytes() == before_receipt


def test_library_respects_earlier_pack_reserve_and_limit(portrait_root, tmp_path,
                                                          library_and_snapshot):
    library, snapshot = library_and_snapshot
    earlier = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_2029"
    earlier.mkdir(parents=True)
    with open(earlier / install.MANIFEST_NAME, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(install.MANIFEST_COLUMNS))
        writer.writeheader()
        writer.writerow({"portrait_id": "6001", "dds_file": "6001.dds", "player_key": "pg9",
                         "name": "Earlier"})
    reserve_file = tmp_path / "reserve.json"
    reserve_file.write_text(json.dumps([6002]), encoding="utf-8")
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""})

    report = install.install(2030, library=library, snapshot=snapshot, reserve=[reserve_file],
                             limit=1, dds_root=tmp_path, log_fn=_quiet)

    # 6001 (earlier pack) and 6002 (--reserve) are held; pg1 gets 6003, limit leaves pg2 needing one.
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6003}]
    assert report["needs_id"] == ["pg2"]
    assert store.load("pg1")["portrait_id"] == 6003
    assert store.load("pg2")["portrait_id"] is None
    assert sorted(path.name for path in (tmp_path / PACK).glob("*.dds")) == ["6003.dds"]


@pytest.mark.parametrize("bad_id, pattern", [
    (5400, "coach"),
    (6100, "blocked"),
    (3301, "generic"),
    (9999, "not in the library"),
])
def test_library_refuses_invalid_existing_ids_before_any_write(portrait_root, tmp_path,
                                                               library_and_snapshot, bad_id, pattern):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=bad_id)
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()

    with pytest.raises(ValueError, match=pattern):
        install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before
    assert not (portrait_root / "slots_2030.json").exists()


def test_library_refuses_duplicate_existing_ids(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=6001)
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""}, portrait_id=6001)

    with pytest.raises(ValueError, match="share a face"):
        install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()


def test_library_refuses_a_slot_held_by_another_live_player(portrait_root, tmp_path,
                                                             library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=7001,
                  pgid=555)

    with pytest.raises(ValueError, match="live player"):
        install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()


def test_library_allows_replace_in_slot_for_the_same_pgid(portrait_root, tmp_path,
                                                           library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=7001,
                  pgid=101)

    report = install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path,
                             log_fn=_quiet)

    assert report["allocated"] == []
    assert report["installed"] == 1
    assert report["needs_id"] == []
    assert store.load("pg1")["portrait_id"] == 7001
    assert (tmp_path / PACK / "7001.dds").is_file()


def test_library_requires_a_snapshot_and_refuses_range(portrait_root, tmp_path,
                                                        library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})

    with pytest.raises(ValueError, match="snapshot"):
        install.install(2030, library=library, dds_root=tmp_path, log_fn=_quiet)
    with pytest.raises(ValueError, match="--range"):
        install.install(2030, library=library, snapshot=snapshot, id_range=(6000, 6010),
                        dds_root=tmp_path, log_fn=_quiet)
    with pytest.raises(ValueError, match="--library"):
        install.install(2030, snapshot=snapshot, dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()
    assert store.load("pg1")["portrait_id"] is None


def test_library_with_no_eligible_slot_reports_needs_id_and_writes_nothing(portrait_root, tmp_path):
    library = _write_library(
        tmp_path / "library.json",
        assets={3301: _asset("plpo_generic_1_001_morphed"), 7001: _asset("plpo_LivePlayer")},
    )
    snapshot = _write_snapshot(tmp_path / "snapshot.json", players=[(101, 7001)])
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()

    report = install.install(2030, library=library, snapshot=snapshot, dds_root=tmp_path,
                             log_fn=_quiet)

    assert report["needs_id"] == ["pg1"]
    assert report["allocated"] == []
    assert report["installed"] == 0
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before
    assert store.load("pg1")["portrait_id"] is None
    assert not (portrait_root / "slots_2030.json").exists()


def test_library_dry_run_writes_nothing(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    printed = []

    report = install.install(2030, library=library, snapshot=snapshot, dry_run=True,
                             dds_root=tmp_path, log_fn=printed.append)

    assert report["dry_run"] is True
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6001}]
    assert report["installed"] == 1
    assert report["needs_id"] == []
    assert any("would install pg1 as portrait 6001" in line for line in printed)
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before
    assert store.load("pg1")["portrait_id"] is None
    assert not (portrait_root / "slots_2030.json").exists()


# --- precomputed slots (--slots) -------------------------------------------------------------------
def _write_slots_json(path, rows):
    path.write_text(json.dumps({"season": 2030, "rows": rows}), encoding="utf-8")
    return path


def _write_slots_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(install.MANIFEST_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def test_slots_receipt_installs_the_assigned_slot_per_key(portrait_root, tmp_path,
                                                           library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [{
        "portrait_id": 6001, "asset_name": "plpo_AlphaOne",
        "asset_path": _asset("plpo_AlphaOne"), "player_key": "pg1",
    }])

    report = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6001}]
    assert report["installed"] == 1
    assert report["needs_id"] == []
    assert store.load("pg1")["portrait_id"] == 6001
    assert (tmp_path / PACK / "6001.dds").is_file()
    _, rows = read_rows(tmp_path / PACK)
    assert rows == [{"portrait_id": "6001", "dds_file": "6001.dds", "player_key": "pg1",
                     "name": "pg1"}]

    before_csv = (tmp_path / PACK / install.MANIFEST_NAME).read_bytes()
    before_manifest = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    again = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                            dds_root=tmp_path, log_fn=_quiet)
    assert again["allocated"] == []
    assert again["installed"] == 0
    assert again["needs_id"] == []
    assert (tmp_path / PACK / install.MANIFEST_NAME).read_bytes() == before_csv
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before_manifest


def test_slots_accepts_a_pack_manifest_csv(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_csv(tmp_path / "portrait_manifest.csv", [{
        "portrait_id": "6002", "dds_file": "6002.dds", "player_key": "pg1", "name": "One",
    }])

    report = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             dry_run=False, dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6002}]
    assert store.load("pg1")["portrait_id"] == 6002
    assert (tmp_path / PACK / "6002.dds").is_file()


def test_slots_portrait_without_slot_is_needs_id_and_skipped(portrait_root, tmp_path,
                                                             library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])

    report = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6001}]
    assert report["needs_id"] == ["pg2"]
    assert sorted(path.name for path in (tmp_path / PACK).glob("*.dds")) == ["6001.dds"]
    assert store.load("pg2")["portrait_id"] is None


def test_slots_malformed_files_are_refused_before_any_write(portrait_root, tmp_path,
                                                             library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    bad_files = []
    bad_files.append(tmp_path / "missing.json")
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    bad_files.append(bad_json)
    bad_shape = tmp_path / "shape.json"
    bad_shape.write_text(json.dumps({"season": 2030, "rows": "nope"}), encoding="utf-8")
    bad_files.append(bad_shape)
    bad_row = tmp_path / "row.json"
    bad_row.write_text(json.dumps({"rows": [{"portrait_id": 6001}]}), encoding="utf-8")
    bad_files.append(bad_row)
    bad_id = tmp_path / "bad_id.json"
    bad_id.write_text(json.dumps({"rows": [{"portrait_id": "abc", "player_key": "pg1"}]}),
                      encoding="utf-8")
    bad_files.append(bad_id)
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("portrait_id,dds_file\n6001,6001.dds\n", encoding="utf-8")
    bad_files.append(bad_csv)

    for bad in bad_files:
        with pytest.raises(ValueError):
            install.install(2030, slots=bad, library=library, snapshot=snapshot,
                            dds_root=tmp_path, log_fn=_quiet)
        assert not (tmp_path / PACK).exists()
        assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


@pytest.mark.parametrize("rows, pattern", [
    ([{"portrait_id": 6001, "player_key": "pg1"}, {"portrait_id": 6001, "player_key": "pg2"}],
     "share a face"),
    ([{"portrait_id": 5400, "player_key": "pg1"}], "coach"),
    ([{"portrait_id": 6001, "player_key": "pg1"}, {"portrait_id": 6002, "player_key": "pg1"}],
     "twice"),
])
def test_slots_refuses_duplicates_and_coach_block_without_writing(portrait_root, tmp_path, rows,
                                                                   pattern, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg2", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", rows)
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()

    with pytest.raises(ValueError, match=pattern):
        install.install(2030, slots=slots, library=library, snapshot=snapshot,
                        dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


@pytest.mark.parametrize("bad_id, pattern", [
    (6100, "blocked"),
    (9999, "not in the library"),
    (3301, "generic"),
    (7001, "live player"),
    (385, "live player"),
])
def test_slots_with_library_refuses_invalid_slots_without_writing(portrait_root, tmp_path,
                                                                   library_and_snapshot, bad_id,
                                                                   pattern):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": bad_id, "player_key": "pg1"}])
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()

    with pytest.raises(ValueError, match=pattern):
        install.install(2030, slots=slots, library=library, snapshot=snapshot, dds_root=tmp_path,
                        log_fn=_quiet)

    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


def test_slots_with_library_installs_a_valid_eligible_slot(portrait_root, tmp_path,
                                                            library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6002, "player_key": "pg1"}])

    report = install.install(2030, slots=slots, library=library, snapshot=snapshot,
                             dds_root=tmp_path, log_fn=_quiet)

    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6002}]
    assert store.load("pg1")["portrait_id"] == 6002
    assert (tmp_path / PACK / "6002.dds").is_file()


def test_slots_refuses_range_and_requires_snapshot_with_library(portrait_root, tmp_path,
                                                                 library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])

    with pytest.raises(ValueError, match="--range"):
        install.install(2030, slots=slots, id_range=(6000, 6010), dds_root=tmp_path,
                        log_fn=_quiet)
    with pytest.raises(ValueError, match="snapshot"):
        install.install(2030, slots=slots, library=library, dds_root=tmp_path, log_fn=_quiet)

    assert not (tmp_path / PACK).exists()


def test_slots_dry_run_writes_nothing(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    printed = []

    report = install.install(2030, slots=slots, library=library, snapshot=snapshot, dry_run=True,
                             dds_root=tmp_path, log_fn=printed.append)

    assert report["dry_run"] is True
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6001}]
    assert report["installed"] == 1
    assert report["needs_id"] == []
    assert any("would install pg1 as portrait 6001" in line for line in printed)
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


# --- CLI library/slots ----------------------------------------------------------------------------
def test_cli_library_installs_and_exits_zero(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--library", str(library), "--snapshot", str(snapshot), "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 0, result.stderr
    assert '"installed": 1' in result.stdout
    assert '"portrait_id": 6001' in result.stdout
    assert (tmp_path / PACK / "6001.dds").is_file()


def test_cli_library_refusals_exit_two_without_writing(portrait_root, tmp_path,
                                                      library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""}, portrait_id=5400)
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    missing_snapshot = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--library", str(library), "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )
    assert missing_snapshot.returncode == 2
    assert "snapshot" in missing_snapshot.stderr

    coach_id = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--library", str(library), "--snapshot", str(snapshot), "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )
    assert coach_id.returncode == 2
    assert "coach" in coach_id.stderr

    range_conflict = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--range", "6000-6010", "--library", str(library), "--snapshot", str(snapshot),
         "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )
    assert range_conflict.returncode == 2
    assert "--range" in range_conflict.stderr

    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


def test_cli_slots_refuses_a_duplicate_and_exits_two(portrait_root, tmp_path,
                                                     library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"},
        {"portrait_id": 6001, "player_key": "pg2"},
    ])
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--slots", str(slots), "--library", str(library), "--snapshot", str(snapshot),
         "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 2
    assert "share a face" in result.stderr
    assert not (tmp_path / PACK).exists()


# --- audit-cp F1 regressions: slots fail-closed, changed slot refusal/reassign ----------------
def test_slots_without_library_is_refused_before_any_write(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    with pytest.raises(ValueError, match="--slots requires --library"):
        install.install(2030, slots=slots, dds_root=tmp_path, log_fn=_quiet)
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--class-season", "2030",
         "--slots", str(slots), "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )
    assert result.returncode == 2
    assert "--slots requires --library" in result.stderr
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


def test_slots_refuses_id_held_by_another_class_without_writing(portrait_root, tmp_path,
                                                                library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg_other", season=2029, qa={"eyeball": "ok", "note": ""},
                  portrait_id=6001)
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    slots = _write_slots_json(tmp_path / "slots_in.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])
    before_csv = (tmp_path / PACK / install.MANIFEST_NAME)
    before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()

    with pytest.raises(ValueError, match="already carried|reserved"):
        install.install(2030, slots=slots, library=library, snapshot=snapshot,
                        dds_root=tmp_path, log_fn=_quiet)
    assert not before_csv.exists()
    assert not (tmp_path / PACK).exists()
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == before


def test_slots_refuses_a_changed_slot_until_reassign_and_cleans_old_row_and_dds(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    first_slots = _write_slots_json(tmp_path / "slots_first.json", [
        {"portrait_id": 6001, "player_key": "pg1"}])
    install.install(2030, slots=first_slots, library=library, snapshot=snapshot,
                    dds_root=tmp_path, log_fn=_quiet)
    csv_path = tmp_path / PACK / install.MANIFEST_NAME
    csv_before = csv_path.read_bytes()
    assert sorted(path.name for path in (tmp_path / PACK).glob("*.dds")) == ["6001.dds"]

    second_slots = _write_slots_json(tmp_path / "slots_second.json", [
        {"portrait_id": 6002, "player_key": "pg1"}])
    with pytest.raises(ValueError, match="already carries portrait ID 6001"):
        install.install(2030, slots=second_slots, library=library, snapshot=snapshot,
                        dds_root=tmp_path, log_fn=_quiet)
    assert csv_path.read_bytes() == csv_before
    assert sorted(path.name for path in (tmp_path / PACK).glob("*.dds")) == ["6001.dds"]
    assert store.load("pg1")["portrait_id"] == 6001

    report = install.install(2030, slots=second_slots, library=library, snapshot=snapshot,
                             reassign=True, dds_root=tmp_path, log_fn=_quiet)
    assert report["allocated"] == [{"player_key": "pg1", "portrait_id": 6002}]
    assert store.load("pg1")["portrait_id"] == 6002
    assert sorted(path.name for path in (tmp_path / PACK).glob("*.dds")) == ["6002.dds"]
    _, rows = read_rows(tmp_path / PACK)
    assert rows == [{"portrait_id": "6002", "dds_file": "6002.dds", "player_key": "pg1",
                     "name": "pg1"}]


def test_an_unreadable_manifest_refuses_range_install(portrait_root, tmp_path):
    make_portrait(portrait_root, "pg1", qa={"eyeball": "ok", "note": ""})
    bad = portrait_root / "pg_bad"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot read portrait manifest"):
        install.install(2030, id_range=(6000, 6010), dds_root=tmp_path, log_fn=_quiet)
    assert not (tmp_path / PACK).exists()
