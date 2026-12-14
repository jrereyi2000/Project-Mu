"""The draft-class portrait install: approved portraits become a DDS pack with portrait IDs
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.9, §4, U8).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the DDS root is
another, and the portraits are tiny PIL PNGs. The converter is the real one (`to_portrait` is pure
Python), so the texture assertions read a real DDS header. No test opens a database or touches the
network.
"""

import csv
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
                  image=True):
    """One portrait folder with its reviewed result and its manifest row."""
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    if image:
        Image.new("RGB", (64, 82), (120, 90, 60)).save(folder / "portrait.png")
    store.save(key, store.new_manifest(
        name=name or key, position="QB", class_season=season,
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
