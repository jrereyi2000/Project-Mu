"""Seasonal DDS install (`headshots.portraits.install --season-source`, SEASONAL_PORTRAIT_PLAN §2.8).

Everything here is offline: a scratch portrait tree (`MU_PORTRAIT_DIR`), a scratch DDS root, tiny
synthetic RGBA PNGs, a synthetic library JSON and a synthetic snapshot JSON. The converter is the real
pure-Python `to_portrait`, so the texture assertions read a real DDS header. No test builds or installs
a pack, calls the harness/mod_builder, opens a database or touches the network.
"""

import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from headshots.portrait_converter.converter import to_portrait
from headshots.portrait_converter.dds import decode_dds_header
from headshots.portraits import install, season_store, store
from tools import portrait_slots

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSET_DIR = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/"
SEASON = 2035
SEASON_COLUMNS = ["portrait_id", "dds_file", "player_key", "name", "season"]


def _quiet(*_args, **_kwargs):
    pass


def _png(seed=0, size=(64, 64)):
    image = Image.new("RGBA", size, (90 + seed % 60, 60, 40, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 8, size[0] - 8, size[1] - 8), fill=(200, 160 + seed % 50, 120, 255))
    return image


def _png_bytes(seed=0):
    import io

    buffer = io.BytesIO()
    _png(seed).save(buffer, format="PNG")
    return buffer.getvalue()


def _asset(name, folder=ASSET_DIR):
    return f"{folder}{name}"


def _write_library(path, assets=None, blocked_ids=(6100,)):
    assets = assets if assets is not None else {
        6001: _asset("plpo_AlphaOne"),
        6002: _asset("plpo_BetaTwo"),
        6003: _asset("plpo_GammaThree"),
        3301: _asset("plpo_generic_1_001_morphed"),
        5400: _asset("plpo_CoachMan"),
        6100: _asset("plpo_BlockedGuy"),
        7001: _asset("plpo_LivePlayer"),
        7003: _asset("plpo_LiveCoach"),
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
def portrait_root(tmp_path, monkeypatch):
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


@pytest.fixture
def library_and_snapshot(tmp_path):
    library = _write_library(tmp_path / "library.json")
    snapshot = _write_snapshot(
        tmp_path / "snapshot.json",
        players=[(101, 7001)],
        coaches=[(201, 7003)],
    )
    return library, snapshot


def make_season(root, key, *, season=SEASON, name=None, portrait_id=6001, pgid=101,
                release_eligible=True, approval="default", image=True, png=None, **overrides):
    manifest = season_store.new_season_manifest(
        key, season,
        name=name or key, position="WR", person_kind="generated", pgid=pgid,
        release_eligible=release_eligible, portrait_id=portrait_id,
        approval=({"eyeball": "ok", "note": "", "approved": True, "at": "2026-01-01T00:00:00Z"}
                  if approval == "default" else approval),
    )
    manifest.update(overrides)
    path = season_store.season_manifest_path(key, season)
    path.parent.mkdir(parents=True, exist_ok=True)
    if image:
        portrait = season_store.season_portrait_path(key, season)
        data = png if png is not None else _png_bytes()
        portrait.write_bytes(data)
        if "portrait_sha256" not in overrides:
            manifest["portrait_sha256"] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def make_base(root, key, *, portrait_id=6001, pgid=101, name=None):
    store.save(key, store.new_manifest(
        name=name or key, position="WR", pgid=pgid, portrait_id=portrait_id,
    ))
    return store.portrait_dir(key) / store.MANIFEST_NAME


def read_rows(pack):
    with open(pack / install.MANIFEST_NAME, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


# --- the strict approved-season gate --------------------------------------------------------------
def test_season_installable_requires_an_approved_season_manifest_strictly():
    approved = {"schema_version": 1, "kind": "season_portrait",
                "approval": {"eyeball": "ok", "approved": True}}
    assert install.season_installable(approved)
    assert not install.season_installable(
        {"schema_version": 1, "kind": "season_portrait",
         "approval": {"eyeball": "ok", "approved": "yes"}})
    assert not install.season_installable(
        {"schema_version": 1, "kind": "season_portrait",
         "approval": {"eyeball": "ok", "approved": False}})
    assert not install.season_installable(
        {"schema_version": 1, "kind": "season_portrait",
         "approval": {"eyeball": "reject", "approved": True}})
    assert not install.season_installable(
        {"schema_version": 1, "kind": "season_portrait", "approval": None})
    # A class/base manifest with qa ok or approved=True is not a season manifest.
    assert not install.season_installable(
        {"qa": {"eyeball": "ok", "note": ""}, "approved": True})
    assert not install.season_installable(
        {"schema_version": 1, "kind": "class_portrait",
         "approval": {"eyeball": "ok", "approved": True}})
    assert not install.season_installable(
        {"schema_version": 2, "kind": "season_portrait",
         "approval": {"eyeball": "ok", "approved": True}})
    assert not install.season_installable({})


def test_season_pack_dir_starts_with_pack_():
    pack = install.season_pack_dir(SEASON, "/tmp/root")
    assert pack.name == "pack_season_2035"
    assert pack.name.startswith("pack_")
    with pytest.raises(ValueError):
        install.season_pack_dir("nope", "/tmp/root")


# --- the seasonal pack ----------------------------------------------------------------------------
def test_approved_season_portrait_becomes_pack_season_dds_csv_and_receipt(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_base(portrait_root, "pg1", portrait_id=6001, pgid=101)
    make_season(portrait_root, "pg1", name="Jalen Coker", portrait_id=6001, pgid=101)
    base_before = (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes()
    season_manifest_before = season_store.season_manifest_path("pg1", SEASON).read_bytes()
    season_image = season_store.season_portrait_path("pg1", SEASON)
    image_before = season_image.read_bytes()

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)

    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    dds = pack / "6001.dds"
    assert dds.is_file()
    header = decode_dds_header(dds.read_bytes())
    assert (header["width"], header["height"]) == (512, 512)
    assert header["format"] == "BC3" and header["fourcc"] == "DXT5"

    header_row, rows = read_rows(pack)
    assert header_row == SEASON_COLUMNS
    assert rows == [{"portrait_id": "6001", "dds_file": "6001.dds", "player_key": "pg1",
                     "name": "Jalen Coker", "season": "2035"}]

    assert report["season"] == SEASON
    assert report["installed"] == 1
    assert report["skipped_unapproved"] == 0
    assert report["needs_id"] == []
    assert report["refused_not_release_eligible"] == []
    assert report["local_only"] is False
    assert report["pack_dir"] == str(pack)
    assert report["manifest"] == str(pack / install.MANIFEST_NAME)
    assert report["dry_run"] is False
    assert report["skipped_no_image"] == []
    receipt_path = portrait_root / "season_install_2035.json"
    assert report["receipt"] == str(receipt_path)
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["season"] == SEASON
    assert receipt["local_only"] is False
    assert [(row["portrait_id"], row["player_key"], row["season"]) for row in receipt["rows"]] == [
        (6001, "pg1", SEASON)]

    # The pack_season_* folder is automatically scanned by portrait_slots ownership.
    assert portrait_slots.pack_manifest_owners(tmp_path)[6001] == {"pg1"}
    # The base manifest, season manifest and approved image are untouched.
    assert (portrait_root / "pg1" / store.MANIFEST_NAME).read_bytes() == base_before
    assert season_store.season_manifest_path("pg1", SEASON).read_bytes() == season_manifest_before
    assert season_image.read_bytes() == image_before
    assert not list(tmp_path.rglob("*.fbmod"))
    assert not list(tmp_path.rglob("recipe.json"))


def test_legacy_default_conversion_matches_converter_and_madden_portrait_is_refused(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    png = _png_bytes(seed=3)
    make_season(portrait_root, "pg1", portrait_id=6001, png=png)

    with pytest.raises(ValueError, match="PROVISIONAL"):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               frame_profile="madden_portrait", log_fn=_quiet)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists()
    assert not (portrait_root / "season_install_2035.json").exists()

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)
    assert report["installed"] == 1
    expected = to_portrait(png, width=512, height=512, fmt="DDS_BC3")
    assert (pack / "6001.dds").read_bytes() == expected


def test_unapproved_rejected_and_non_season_manifests_are_skipped(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, name="Approved")
    make_season(portrait_root, "pg2", portrait_id=6002, approval=None)
    make_season(portrait_root, "pg3", portrait_id=6003,
                approval={"eyeball": "reject", "note": "bad", "approved": False})
    make_season(portrait_root, "pg4", portrait_id=6002,
                approval={"eyeball": "ok", "approved": "yes"})
    # A class-style base manifest at the root is not a season manifest.
    make_base(portrait_root, "pg_class", portrait_id=6002)
    store.save("pg_class", {**store.load("pg_class"), "qa": {"eyeball": "ok", "note": ""},
                            "approved": True})

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)

    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6001.dds"]
    _, rows = read_rows(pack)
    assert [row["player_key"] for row in rows] == ["pg1"]
    assert report["installed"] == 1
    assert report["skipped_unapproved"] == 3


def test_release_eligible_false_is_refused_unless_local_only_and_local_only_is_recorded(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, release_eligible=True)
    make_season(portrait_root, "pg_real", portrait_id=6002, release_eligible=False)
    make_season(portrait_root, "pg_unknown", portrait_id=6003, release_eligible=None)
    base_real = make_base(portrait_root, "pg_real", portrait_id=6002)
    base_real_before = base_real.read_bytes()

    root1 = tmp_path / "dds1"
    report = install.install_season(SEASON, dds_root=root1, library=library, snapshot=snapshot,
                                    log_fn=_quiet)
    pack = root1 / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert report["installed"] == 1
    assert report["refused_not_release_eligible"] == ["pg_real", "pg_unknown"]
    assert report["local_only"] is False
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6001.dds"]
    assert base_real.read_bytes() == base_real_before
    assert json.loads((portrait_root / "season_install_2035.json").read_text(
        encoding="utf-8"))["local_only"] is False

    root2 = tmp_path / "dds2"
    local = install.install_season(SEASON, dds_root=root2, library=library, snapshot=snapshot,
                                   local_only=True, log_fn=_quiet)
    pack2 = root2 / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert local["installed"] == 2
    assert local["refused_not_release_eligible"] == ["pg_unknown"]
    assert local["local_only"] is True
    assert sorted(path.name for path in pack2.glob("*.dds")) == ["6001.dds", "6002.dds"]
    _, rows = read_rows(pack2)
    assert [row["player_key"] for row in rows] == ["pg1", "pg_real"]
    receipt = json.loads((portrait_root / "season_install_2035.json").read_text(encoding="utf-8"))
    assert receipt["local_only"] is True
    assert not list(tmp_path.rglob("*.fbmod"))


def test_missing_or_zero_portrait_id_is_needs_id_and_writes_nothing(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=None)
    make_season(portrait_root, "pg2", portrait_id=0)

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)

    assert report["needs_id"] == ["pg1", "pg2"]
    assert report["installed"] == 0
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists()
    assert not (portrait_root / "season_install_2035.json").exists()
    assert report["receipt"] is None
    assert report["manifest"] is None
    # No ID is written back to the season or base tree.
    assert json.loads(season_store.season_manifest_path("pg1", SEASON).read_text(
        encoding="utf-8"))["portrait_id"] is None
    assert json.loads(season_store.season_manifest_path("pg2", SEASON).read_text(
        encoding="utf-8"))["portrait_id"] == 0


@pytest.mark.parametrize("bad_id, pgid, pattern", [
    (5400, 101, "coach"),
    (6100, 101, "blocked"),
    (3301, 101, "generic"),
    (9999, 101, "not in the library"),
    (7001, 999, "live player"),
    (7003, 101, "live coach"),
])
def test_slot_validation_refusals_write_nothing(portrait_root, tmp_path, library_and_snapshot,
                                                bad_id, pgid, pattern):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=bad_id, pgid=pgid)
    before = season_store.season_manifest_path("pg1", SEASON).read_bytes()

    with pytest.raises(ValueError, match=pattern):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               log_fn=_quiet)

    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists()
    assert not (portrait_root / "season_install_2035.json").exists()
    assert season_store.season_manifest_path("pg1", SEASON).read_bytes() == before


def test_live_player_replace_in_slot_for_same_pgid_is_allowed(portrait_root, tmp_path,
                                                               library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=7001, pgid=101)

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)
    assert report["installed"] == 1
    assert (tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035" /
            "7001.dds").is_file()


def test_duplicate_ids_owner_conflict_and_missing_library_or_snapshot_are_refused(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001)
    make_season(portrait_root, "pg2", portrait_id=6001)
    with pytest.raises(ValueError, match="share a face"):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               log_fn=_quiet)
    assert not (tmp_path / "data").exists()

    # An ID already carried by another key's base manifest is refused.
    season_store.season_manifest_path("pg2", SEASON).unlink()
    make_base(portrait_root, "pg_other", portrait_id=6001)
    with pytest.raises(ValueError, match="already carried|reserved"):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               log_fn=_quiet)
    assert not (tmp_path / "data").exists()

    with pytest.raises(ValueError, match="--season-source requires --library"):
        install.install_season(SEASON, dds_root=tmp_path, snapshot=snapshot, log_fn=_quiet)
    with pytest.raises(ValueError, match="snapshot"):
        install.install_season(SEASON, dds_root=tmp_path, library=library, log_fn=_quiet)
    assert not (tmp_path / "data").exists()
    assert not (portrait_root / "season_install_2035.json").exists()


def test_duplicate_player_key_is_refused(portrait_root, tmp_path, library_and_snapshot, monkeypatch):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, name="One")
    first = json.loads(season_store.season_manifest_path("pg1", SEASON).read_text(encoding="utf-8"))
    duplicate = dict(first, name="Two")
    monkeypatch.setattr(season_store, "iter_season", lambda season: [first, duplicate])
    with pytest.raises(ValueError, match="duplicate player_key"):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               log_fn=_quiet)
    assert not (tmp_path / "data").exists()


def test_idempotent_second_run_reconverts_only_changed_dds_and_cleans_stale_rows(
        portrait_root, tmp_path, library_and_snapshot, monkeypatch):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, name="One")
    make_season(portrait_root, "pg2", portrait_id=6002, name="Two")
    install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                           log_fn=_quiet)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    csv_before = (pack / install.MANIFEST_NAME).read_bytes()
    dds_before = (pack / "6001.dds").read_bytes()
    receipt_before = (portrait_root / "season_install_2035.json").read_bytes()

    calls = []
    real = install.to_portrait

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(install, "to_portrait", counting)
    again = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                   log_fn=_quiet)
    assert again["installed"] == 0
    assert calls == []
    assert (pack / install.MANIFEST_NAME).read_bytes() == csv_before
    assert (pack / "6001.dds").read_bytes() == dds_before
    assert (portrait_root / "season_install_2035.json").read_bytes() == receipt_before

    # Change one approved image (and its recorded sha): only that DDS is reconverted and rewritten.
    changed_portrait = season_store.season_portrait_path("pg1", SEASON)
    _png(seed=7).save(changed_portrait)
    manifest_pg1 = json.loads(
        season_store.season_manifest_path("pg1", SEASON).read_text(encoding="utf-8"))
    manifest_pg1["portrait_sha256"] = hashlib.sha256(changed_portrait.read_bytes()).hexdigest()
    season_store.season_manifest_path("pg1", SEASON).write_text(
        json.dumps(manifest_pg1, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    changed = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                     log_fn=_quiet)
    assert changed["installed"] == 1
    assert len(calls) == 1
    assert (pack / "6001.dds").read_bytes() != dds_before
    assert (pack / install.MANIFEST_NAME).read_bytes() == csv_before
    dds2_before = (pack / "6002.dds").read_bytes()

    # A season manifest that becomes unapproved drops its stale row and DDS.
    manifest = json.loads(season_store.season_manifest_path("pg2", SEASON).read_text(encoding="utf-8"))
    manifest["approval"] = {"eyeball": "reject", "note": "", "approved": False}
    season_store.season_manifest_path("pg2", SEASON).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    cleaned = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                     log_fn=_quiet)
    assert cleaned["installed"] == 0
    assert cleaned["skipped_unapproved"] == 1
    assert sorted(path.name for path in pack.glob("*.dds")) == ["6001.dds"]
    _, rows = read_rows(pack)
    assert [row["player_key"] for row in rows] == ["pg1"]
    assert not (pack / "6002.dds").exists()
    assert (pack / "6001.dds").read_bytes() != dds_before
    # pg2's DDS removal does not touch the fresh pg1 DDS.
    assert (pack / "6001.dds").is_file()
    assert dds2_before != b""


def test_dry_run_prints_the_plan_and_writes_nothing(portrait_root, tmp_path,
                                                    library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, name="One")
    before = season_store.season_manifest_path("pg1", SEASON).read_bytes()
    printed = []

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    dry_run=True, log_fn=printed.append)

    assert report["dry_run"] is True
    assert report["installed"] == 1
    assert report["manifest"] is None
    assert report["receipt"] is None
    assert any("would install pg1 as portrait 6001" in line for line in printed)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists()
    assert not (portrait_root / "season_install_2035.json").exists()
    assert season_store.season_manifest_path("pg1", SEASON).read_bytes() == before


def test_no_pack_build_install_or_harness_is_called(portrait_root, tmp_path,
                                                     library_and_snapshot, monkeypatch):
    library, snapshot = library_and_snapshot
    builds = tmp_path / "mod_builds_sentinel"
    monkeypatch.setenv("MU_MOD_BUILDS", str(builds))
    make_season(portrait_root, "pg1", portrait_id=6001)

    report = install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                                    log_fn=_quiet)

    assert report["installed"] == 1
    assert not builds.exists()
    assert not list(tmp_path.rglob("*.fbmod"))
    assert not list(tmp_path.rglob("recipe.json"))


# --- CLI ------------------------------------------------------------------------------------------
def test_cli_seasonal_mode_installs_and_exits_zero(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001, name="Jalen Coker")
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--season-source",
         "--season", str(SEASON), "--library", str(library), "--snapshot", str(snapshot),
         "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout[result.stdout.index("{"):])
    assert data["installed"] == 1
    assert data["local_only"] is False
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert (pack / "6001.dds").is_file()
    _, rows = read_rows(pack)
    assert rows[0]["season"] == str(SEASON)


def test_cli_seasonal_local_only_records_marker(portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg_real", portrait_id=6002, release_eligible=False)
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))

    result = subprocess.run(
        [sys.executable, "-m", "headshots.portraits.install", "--season-source",
         "--season", str(SEASON), "--library", str(library), "--snapshot", str(snapshot),
         "--local-only", "--dds-root", str(tmp_path)],
        cwd=REPO_ROOT, capture_output=True, text=True, env=environment,
    )

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout[result.stdout.index("{"):])
    assert data["installed"] == 1
    assert data["local_only"] is True
    receipt = json.loads((portrait_root / "season_install_2035.json").read_text(encoding="utf-8"))
    assert receipt["local_only"] is True


def test_cli_seasonal_refusals_exit_two_without_writing(portrait_root, tmp_path,
                                                         library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001)
    environment = dict(os.environ, MU_PORTRAIT_DIR=str(portrait_root))
    slots = tmp_path / "slots.json"
    slots.write_text(json.dumps({"rows": [{"portrait_id": 6001, "player_key": "pg1"}]}),
                     encoding="utf-8")
    base_args = [sys.executable, "-m", "headshots.portraits.install"]
    seasonal = ["--season-source", "--season", str(SEASON), "--dds-root", str(tmp_path)]
    cases = [
        (base_args + seasonal + ["--snapshot", str(snapshot)], "library"),
        (base_args + seasonal + ["--library", str(library)], "snapshot"),
        (base_args + seasonal + ["--library", str(library), "--snapshot", str(snapshot),
                                 "--range", "6000-6010"], "--range"),
        (base_args + seasonal + ["--library", str(library), "--snapshot", str(snapshot),
                                 "--slots", str(slots)], "--slots"),
        (base_args + seasonal + ["--library", str(library), "--snapshot", str(snapshot),
                                 "--reassign"], "--reassign"),
        (base_args + seasonal + ["--library", str(library), "--snapshot", str(snapshot),
                                 "--limit", "1"], "--limit"),
        (base_args + seasonal + ["--class-season", "2030", "--library", str(library),
                                 "--snapshot", str(snapshot)], "--class-season"),
        (base_args + ["--class-season", "2030", "--local-only"], "--local-only"),
        (base_args + ["--season", str(SEASON)], "--season requires --season-source"),
        (base_args + ["--season-source", "--library", str(library), "--snapshot", str(snapshot)],
         "--season-source requires --season"),
    ]
    for args, expected in cases:
        result = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True,
                                env=environment)
        assert result.returncode == 2, (args, result.stdout, result.stderr)
        assert expected in result.stderr, (args, result.stderr)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists()
    assert not (portrait_root / "season_install_2035.json").exists()


# --- audit-c5 F2/F4: install sha verification and local-only marker ------------------------------
def test_install_season_skips_tampered_portrait_sha_mismatch(portrait_root, tmp_path,
                                                             library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001)
    # Tamper with the approved portrait after the manifest recorded its sha256.
    season_store.season_portrait_path("pg1", SEASON).write_bytes(_png_bytes(seed=99))
    dds = tmp_path / "dds"
    report = install.install_season(SEASON, dds_root=dds, library=library, snapshot=snapshot,
                                    log_fn=_quiet)
    assert report["installed"] == 0
    assert report["sha_mismatch"] == ["pg1"]
    pack = dds / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    assert not pack.exists() or not (pack / "6001.dds").exists()


def test_local_only_install_writes_marker_and_reinstall_without_flag_clears_it(
        portrait_root, tmp_path, library_and_snapshot):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"
    install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                           local_only=True, log_fn=_quiet)
    marker = pack / install.LOCAL_ONLY_MARKER
    assert marker.is_file() and "local_only=1" in marker.read_text(encoding="utf-8")
    install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                           local_only=False, log_fn=_quiet)
    assert not marker.exists()


def test_local_only_marker_is_written_before_any_dds_or_csv_file(
        portrait_root, tmp_path, library_and_snapshot, monkeypatch):
    library, snapshot = library_and_snapshot
    make_season(portrait_root, "pg1", portrait_id=6001)
    pack = tmp_path / "data" / "headshots" / "dds" / "players" / "pack_season_2035"

    def crash(*_args, **_kwargs):
        raise RuntimeError("simulated crash during conversion")

    monkeypatch.setattr(install, "to_portrait", crash)
    with pytest.raises(RuntimeError):
        install.install_season(SEASON, dds_root=tmp_path, library=library, snapshot=snapshot,
                               local_only=True, log_fn=_quiet)
    marker = pack / install.LOCAL_ONLY_MARKER
    assert marker.is_file() and "local_only=1" in marker.read_text(encoding="utf-8")
    assert not list(pack.glob("*.dds"))
    assert not (pack / install.MANIFEST_NAME).exists()
