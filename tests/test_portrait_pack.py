"""The player-portrait pack -> mod_builder recipe bridge (tools/portrait_pack.py, P8-15).

Everything is offline: a tmp-path DDS root and build root, real 512x512 BC3 DDS bytes from the pure-Python
converter, and a JSON library fixture. No harness, no PC, no `.fbmod` and no database.
"""

import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portrait_converter.converter import to_portrait
from headshots.portrait_converter.dds import decode_dds_header
from tools import portrait_pack
from tools.mod_builder import recipe as recipe_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSET_A = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/plpo_AlphaOne"
ASSET_B = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/plpo_BetaTwo"


def _dds(width=512, height=512):
    image = Image.new("RGBA", (64, 64), (90, 60, 40, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return to_portrait(buffer.getvalue(), width=width, height=height, fmt="DDS_BC3")


def _write_pack(dds_root, season, rows):
    pack = portrait_pack.pack_dir(season, dds_root)
    pack.mkdir(parents=True, exist_ok=True)
    with open(pack / portrait_pack.MANIFEST_NAME, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["portrait_id", "dds_file", "player_key", "name"])
        writer.writeheader()
        for portrait_id, dds_file, name in rows:
            writer.writerow({"portrait_id": str(portrait_id), "dds_file": dds_file,
                             "player_key": f"pg{portrait_id}", "name": name})
    return pack


def _write_library(path, assets=None, blocked_ids=None, *, as_list=False):
    assets = assets if assets is not None else {6001: ASSET_A, 6002: ASSET_B}
    payload = {
        "source": "assetlibrary_playerportraits_brt, MmcHarness.exe ebx-dump, build 3491796",
        "blocked_ids": blocked_ids or [],
        "assets": [{"portrait_id": int(k), "asset": v} for k, v in assets.items()] if as_list
        else {str(k): v for k, v in assets.items()},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def dds_root(tmp_path):
    return tmp_path / "dds-root"


@pytest.fixture
def build_root(tmp_path):
    return tmp_path / "builds"


def test_build_writes_a_valid_recipe_and_work_dds(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6002, "6002.dds", "Beta Two"), (6001, "6001.dds", "Alpha One")])
    (pack / "6002.dds").write_bytes(_dds())
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    report = portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)

    assert report["slug"] == "portrait_pack_2030"
    assert report["ops"] == 2
    assert report["changed"] is True
    assert report["dry_run"] is False
    assert [p["portrait_id"] for p in report["portraits"]] == [6001, 6002]

    build_dir = build_root / "portrait_pack_2030"
    recipe = recipe_mod.load_recipe(build_dir / "recipe.json")
    assert recipe_mod.validate(recipe) == []
    assert recipe.slug == "portrait_pack_2030"
    assert recipe.route == "harness"
    assert json.loads((build_dir / "recipe.json").read_text(encoding="utf-8"))["season"] == 2030
    assert [(op.kind, op.asset, op.get("file")) for op in recipe.ops] == [
        ("texture-replace", ASSET_A, "work/6001.dds"),
        ("texture-replace", ASSET_B, "work/6002.dds"),
    ]
    assert decode_dds_header((build_dir / "work" / "6001.dds").read_bytes())["format"] == "BC3"

    # Idempotent: a second run changes nothing and rewrites no byte.
    recipe_bytes = (build_dir / "recipe.json").read_bytes()
    dds_bytes = (build_dir / "work" / "6001.dds").read_bytes()
    again = portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert again["changed"] is False
    assert (build_dir / "recipe.json").read_bytes() == recipe_bytes
    assert (build_dir / "work" / "6001.dds").read_bytes() == dds_bytes


def test_dry_run_reports_the_plan_and_writes_nothing(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    report = portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root, dry_run=True)

    assert report["dry_run"] is True
    assert report["changed"] is True
    assert report["ops"] == 1
    assert not build_root.exists()


def test_an_unmapped_portrait_id_is_refused_before_any_write(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One"), (7777, "7777.dds", "Unknown")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "7777.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    with pytest.raises(portrait_pack.PortraitPackError, match="no asset in the library for portrait_id 7777"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_coach_range_and_blocked_ids_are_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(5400, "5400.dds", "Coach ID")])
    (pack / "5400.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {5400: ASSET_A})
    with pytest.raises(portrait_pack.PortraitPackError, match="coach portrait range"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)

    pack = _write_pack(dds_root, 2031, [(6001, "6001.dds", "Blocked")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {6001: ASSET_A}, blocked_ids=[6001])
    with pytest.raises(portrait_pack.PortraitPackError, match="blocked_ids"):
        portrait_pack.build_pack(2031, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_duplicate_ids_and_shared_assets_are_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "One"), (6001, "6002.dds", "Duplicate")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {6001: ASSET_A, 6002: ASSET_B})
    with pytest.raises(portrait_pack.PortraitPackError, match="duplicate portrait_id"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)

    pack = _write_pack(dds_root, 2031, [(6001, "6001.dds", "One"), (6002, "6002.dds", "Two")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {6001: ASSET_A, 6002: ASSET_A})
    with pytest.raises(portrait_pack.PortraitPackError, match="also mapped by portrait 6001"):
        portrait_pack.build_pack(2031, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_a_bad_dds_is_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Small")])
    (pack / "6001.dds").write_bytes(_dds(width=256, height=256))
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="256x256"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)

    pack = _write_pack(dds_root, 2031, [(6001, "6001.dds", "Missing")])
    with pytest.raises(portrait_pack.PortraitPackError, match="does not exist"):
        portrait_pack.build_pack(2031, library, dds_root=dds_root, build_root=build_root)

    pack = _write_pack(dds_root, 2032, [(6001, "../escape.dds", "Escape")])
    with pytest.raises(portrait_pack.PortraitPackError, match="plain .dds file name"):
        portrait_pack.build_pack(2032, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_library_accepts_a_list_and_the_build_root_comes_from_mu_mod_builds(dds_root, tmp_path, monkeypatch):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", as_list=True)
    monkeypatch.setenv("MU_MOD_BUILDS", str(tmp_path / "mods"))

    report = portrait_pack.build_pack(2030, library, dds_root=dds_root)

    assert report["build_dir"] == str(tmp_path / "mods" / "portrait_pack_2030")
    assert (tmp_path / "mods" / "portrait_pack_2030" / "recipe.json").is_file()


def test_cli_help_dry_run_and_error_exit_code(dds_root, build_root, tmp_path):
    help_result = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "--library" in help_result.stdout and "--dry-run" in help_result.stdout

    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    ok = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--season", "2030",
         "--library", str(library), "--dds-root", str(dds_root), "--build-root", str(build_root),
         "--dry-run"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["ops"] == 1
    assert not build_root.exists()

    bad = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--season", "2030",
         "--library", str(tmp_path / "missing.json"), "--dds-root", str(dds_root),
         "--build-root", str(build_root)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert bad.returncode == 2
    assert "cannot read library" in bad.stderr


def test_cross_season_slug_reuse_is_refused_and_2030_build_untouched(dds_root, build_root, tmp_path):
    pack30 = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack30 / "6001.dds").write_bytes(_dds())
    pack31 = _write_pack(dds_root, 2031, [(6002, "6002.dds", "Alpha Two")])
    (pack31 / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {6001: ASSET_A, 6002: ASSET_B})

    portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    build_dir = build_root / "portrait_pack_2030"
    recipe_before = (build_dir / "recipe.json").read_bytes()
    work_before = (build_dir / "work" / "6001.dds").read_bytes()

    with pytest.raises(portrait_pack.PortraitPackError, match="season 2030.*refusing|refusing.*season 2030"):
        portrait_pack.build_pack(2031, library, dds_root=dds_root, build_root=build_root,
                                 slug="portrait_pack_2030")

    assert (build_dir / "recipe.json").read_bytes() == recipe_before
    assert sorted(path.name for path in (build_dir / "work").iterdir()) == ["6001.dds"]
    assert (build_dir / "work" / "6001.dds").read_bytes() == work_before
    assert json.loads(recipe_before)["season"] == 2030


def test_foreign_recipe_without_recorded_season_is_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    target = build_root / "portrait_pack_2030"
    target.mkdir(parents=True)
    recipe_path = target / "recipe.json"
    original = json.dumps({"slug": "portrait_pack_2030", "generator": "tools.portrait_pack",
                           "title": "Old", "ops": []}) + "\n"
    recipe_path.write_text(original, encoding="utf-8")

    with pytest.raises(portrait_pack.PortraitPackError, match="no recorded season"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert recipe_path.read_text(encoding="utf-8") == original
    assert not (target / "work").exists()


def test_slug_folder_with_work_dds_and_no_recipe_is_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    target = build_root / "portrait_pack_2030"
    work = target / "work"
    work.mkdir(parents=True)
    sentinel = target / "work" / "6001.dds"
    sentinel.write_bytes(b"FOREIGN-WORK")
    (work / "6002.dds").write_bytes(b"FOREIGN-STALE")

    with pytest.raises(portrait_pack.PortraitPackError, match="no recipe.json"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert sentinel.read_bytes() == b"FOREIGN-WORK"
    assert (work / "6002.dds").read_bytes() == b"FOREIGN-STALE"
    assert not (target / "recipe.json").exists()


# --- audit findings M-5131 F1-F4 regressions ------------------------------------------------------
@pytest.mark.parametrize("cut", [128, 200])
def test_a_truncated_dds_is_refused(dds_root, build_root, tmp_path, cut):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds()[:cut])
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="truncated|too short"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_a_bc1_dds_is_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    image = Image.new("RGBA", (64, 64), (90, 60, 40, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    (pack / "6001.dds").write_bytes(
        to_portrait(buffer.getvalue(), width=512, height=512, fmt="DDS_BC1"))
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="expected BC3/DXT5"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_duplicate_asset_check_is_case_insensitive(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "One"), (6002, "6002.dds", "Two")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json",
                             {6001: ASSET_A, 6002: ASSET_A.upper()})
    with pytest.raises(portrait_pack.PortraitPackError, match="also mapped"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


@pytest.mark.parametrize("portrait_id, refused", [
    (5324, True), (5355, True), (5484, True), (5323, False), (5485, False),
])
def test_coach_range_edges(dds_root, build_root, tmp_path, portrait_id, refused):
    pack = _write_pack(dds_root, 2030, [(portrait_id, f"{portrait_id}.dds", "Edge")])
    (pack / f"{portrait_id}.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {portrait_id: ASSET_A})
    if refused:
        with pytest.raises(portrait_pack.PortraitPackError, match="coach portrait range"):
            portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
        assert not build_root.exists()
    else:
        report = portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
        assert report["ops"] == 1
        assert (build_root / "portrait_pack_2030" / "recipe.json").is_file()


def test_unicode_digit_ids_are_refused(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [("²", "6001.dds", "Bad Id")])
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="not a positive integer"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()

    bad_library = tmp_path / "bad_library.json"
    bad_library.write_text(json.dumps({"assets": {"²": ASSET_A}}), encoding="utf-8")
    with pytest.raises(portrait_pack.PortraitPackError, match="not a positive integer"):
        portrait_pack.load_library(bad_library)

    result = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--season", "2030",
         "--library", str(library), "--dds-root", str(dds_root), "--build-root", str(build_root)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "[portrait_pack]" in result.stderr
    assert "not a positive integer" in result.stderr
    assert "Traceback" not in result.stderr


def test_duplicate_library_ids_and_flat_library_forms(tmp_path):
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(json.dumps({"assets": {"6001": ASSET_A, "06001": ASSET_B}}),
                         encoding="utf-8")
    with pytest.raises(portrait_pack.PortraitPackError, match="appears twice"):
        portrait_pack.load_library(duplicate)

    flat = tmp_path / "flat.json"
    flat.write_text(json.dumps({"6001": ASSET_A}), encoding="utf-8")
    assert portrait_pack.load_library(flat)["assets"] == {6001: ASSET_A}

    flat_with_source = tmp_path / "flat_source.json"
    flat_with_source.write_text(json.dumps({"source": "x", "6001": ASSET_A}), encoding="utf-8")
    with pytest.raises(portrait_pack.PortraitPackError, match="no 'assets' object"):
        portrait_pack.load_library(flat_with_source)


@pytest.mark.parametrize("bad_name", ["/abs.dds", "sub\\\\x.dds"])
def test_absolute_and_backslash_dds_names_are_refused(dds_root, build_root, tmp_path, bad_name):
    _write_pack(dds_root, 2030, [(6001, bad_name, "Bad Name")])
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="plain .dds file name"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_existing_foreign_recipe_is_refused_and_not_overwritten(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    foreign = build_root / "yellow_first_down"
    foreign.mkdir(parents=True)
    recipe_path = foreign / "recipe.json"
    original = '{"slug": "yellow_first_down", "title": "Someone else", "ops": []}\n'
    recipe_path.write_text(original, encoding="utf-8")

    with pytest.raises(portrait_pack.PortraitPackError, match="not written by tools.portrait_pack"):
        portrait_pack.build_pack(2030, library, slug="yellow_first_down", dds_root=dds_root,
                                 build_root=build_root)
    assert recipe_path.read_text(encoding="utf-8") == original
    assert not (foreign / "work").exists()


def test_recipe_validation_failure_refuses_before_write(dds_root, build_root, tmp_path, monkeypatch):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    monkeypatch.setattr(recipe_mod, "validate", lambda recipe: ["boom"])
    with pytest.raises(portrait_pack.PortraitPackError, match="invalid recipe: boom"):
        portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert not build_root.exists()


def test_stale_work_dds_is_reported_and_removed(dds_root, build_root, tmp_path):
    pack = _write_pack(dds_root, 2030, [(6001, "6001.dds", "One"), (6002, "6002.dds", "Two")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    work = build_root / "portrait_pack_2030" / "work"
    assert sorted(path.name for path in work.glob("*.dds")) == ["6001.dds", "6002.dds"]

    _write_pack(dds_root, 2030, [(6001, "6001.dds", "One")])
    report = portrait_pack.build_pack(2030, library, dds_root=dds_root, build_root=build_root)
    assert report["stale_work"] == ["6002.dds"]
    assert sorted(path.name for path in work.glob("*.dds")) == ["6001.dds"]


# --- seasonal pack source (SEASONAL_PORTRAIT_PLAN §2.8, U5) --------------------------------------
def _write_season_pack(dds_root, season, rows, *, include_season=True):
    pack = portrait_pack.seasonal_pack_dir(season, dds_root)
    pack.mkdir(parents=True, exist_ok=True)
    columns = ["portrait_id", "dds_file", "player_key", "name"]
    if include_season:
        columns.append("season")
    with open(pack / portrait_pack.MANIFEST_NAME, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            portrait_id, dds_file, name = row[:3]
            row_season = row[3] if len(row) > 3 else season
            payload = {"portrait_id": str(portrait_id), "dds_file": dds_file,
                       "player_key": f"pg{portrait_id}", "name": name}
            if include_season:
                payload["season"] = str(row_season)
            writer.writerow(payload)
    return pack


def test_season_source_builds_distinct_recipe_and_work_dds(dds_root, build_root, tmp_path):
    pack = _write_season_pack(dds_root, 2035, [(6002, "6002.dds", "Beta Two"),
                                               (6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                      build_root=build_root)

    assert report["source"] == "season"
    assert report["slug"] == "portrait_pack_season_2035"
    assert report["season"] == 2035
    assert report["pack_dir"] == str(pack)
    assert report["ops"] == 2
    assert report["changed"] is True
    assert [p["portrait_id"] for p in report["portraits"]] == [6001, 6002]

    build_dir = build_root / "portrait_pack_season_2035"
    raw = json.loads((build_dir / "recipe.json").read_text(encoding="utf-8"))
    assert raw["season_source"] == "season"
    assert raw["season"] == 2035
    assert raw["slug"] == "portrait_pack_season_2035"
    recipe = recipe_mod.load_recipe(build_dir / "recipe.json")
    assert recipe_mod.validate(recipe) == []
    assert [(op.kind, op.asset, op.get("file")) for op in recipe.ops] == [
        ("texture-replace", ASSET_A, "work/6001.dds"),
        ("texture-replace", ASSET_B, "work/6002.dds"),
    ]
    assert decode_dds_header((build_dir / "work" / "6001.dds").read_bytes())["format"] == "BC3"

    # Idempotent: second run changes nothing and rewrites no byte.
    recipe_bytes = (build_dir / "recipe.json").read_bytes()
    dds_bytes = (build_dir / "work" / "6001.dds").read_bytes()
    again = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                     build_root=build_root)
    assert again["changed"] is False
    assert (build_dir / "recipe.json").read_bytes() == recipe_bytes
    assert (build_dir / "work" / "6001.dds").read_bytes() == dds_bytes


def test_season_source_dry_run_writes_nothing(dds_root, build_root, tmp_path):
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                      build_root=build_root, dry_run=True)

    assert report["dry_run"] is True
    assert report["source"] == "season"
    assert report["changed"] is True
    assert report["ops"] == 1
    assert not build_root.exists()


def test_season_and_class_default_slugs_are_distinct_and_cross_overwrite_is_refused(
        dds_root, build_root, tmp_path):
    class_pack = _write_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (class_pack / "6001.dds").write_bytes(_dds())
    season_pack = _write_season_pack(dds_root, 2035, [(6002, "6002.dds", "Beta Two")])
    (season_pack / "6002.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", {6001: ASSET_A, 6002: ASSET_B})

    portrait_pack.build_pack(2035, library, dds_root=dds_root, build_root=build_root)
    class_dir = build_root / "portrait_pack_2035"
    class_raw = json.loads((class_dir / "recipe.json").read_text(encoding="utf-8"))
    assert class_raw["slug"] == "portrait_pack_2035"
    assert "season_source" not in class_raw
    class_recipe_before = (class_dir / "recipe.json").read_bytes()

    season_report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                             build_root=build_root)
    assert season_report["slug"] == "portrait_pack_season_2035"
    season_dir = build_root / "portrait_pack_season_2035"
    season_recipe_before = (season_dir / "recipe.json").read_bytes()
    assert json.loads(season_recipe_before)["season_source"] == "season"
    assert (class_dir / "recipe.json").read_bytes() == class_recipe_before
    assert sorted(path.name for path in (class_dir / "work").iterdir()) == ["6001.dds"]

    # A season recipe must never overwrite a class recipe, even with an explicit slug.
    with pytest.raises(portrait_pack.PortraitPackError,
                       match="class pack recipe|refusing to overwrite"):
        portrait_pack.build_pack(2035, library, source="season", slug="portrait_pack_2035",
                                 dds_root=dds_root, build_root=build_root)
    assert (class_dir / "recipe.json").read_bytes() == class_recipe_before
    assert sorted(path.name for path in (class_dir / "work").iterdir()) == ["6001.dds"]

    # ...and a class recipe must never overwrite a season recipe.
    with pytest.raises(portrait_pack.PortraitPackError,
                       match="season pack recipe|refusing to overwrite"):
        portrait_pack.build_pack(2035, library, source="class", slug="portrait_pack_season_2035",
                                 dds_root=dds_root, build_root=build_root)
    assert (season_dir / "recipe.json").read_bytes() == season_recipe_before
    assert sorted(path.name for path in (season_dir / "work").iterdir()) == ["6002.dds"]


@pytest.mark.parametrize("bad_row, make_dds, pattern", [
    ([5400, "5400.dds", "Coach ID"], True, "coach portrait range"),
    ([6001, "6001.dds", "Blocked"], True, "blocked_ids"),
    ([7777, "7777.dds", "Unknown"], True, "no asset in the library"),
    ([6001, "6001.dds", "One"], True, "duplicate portrait_id"),
    ([6001, "../escape.dds", "Escape"], True, "plain .dds file name"),
    ([6001, "missing.dds", "Missing"], False, "does not exist"),
])
def test_season_source_refuses_bad_rows_and_dds_before_any_write(
        dds_root, build_root, tmp_path, bad_row, make_dds, pattern):
    rows = [bad_row]
    if bad_row[2] == "One":
        rows.append([6001, "6002.dds", "Duplicate"])
    pack = _write_season_pack(dds_root, 2035, rows)
    if make_dds:
        for name in ("6001.dds", "6002.dds"):
            if name != bad_row[1]:
                (pack / name).write_bytes(_dds())
        if bad_row[1].endswith(".dds") and "/" not in bad_row[1] and ".." not in bad_row[1]:
            (pack / bad_row[1]).write_bytes(_dds())
    library = _write_library(tmp_path / "library.json", blocked_ids=[6001]
                             if bad_row[2] == "Blocked" else [])
    with pytest.raises(portrait_pack.PortraitPackError, match=pattern):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()


def test_season_source_refuses_bad_dds_shared_asset_and_bad_season_column(
        dds_root, build_root, tmp_path):
    # Wrong-size DDS.
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Small")])
    (pack / "6001.dds").write_bytes(_dds(width=256, height=256))
    library = _write_library(tmp_path / "library.json")
    with pytest.raises(portrait_pack.PortraitPackError, match="256x256"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)

    # Truncated DDS.
    pack = _write_season_pack(dds_root, 2036, [(6001, "6001.dds", "Short")])
    (pack / "6001.dds").write_bytes(_dds()[:200])
    with pytest.raises(portrait_pack.PortraitPackError, match="truncated|too short"):
        portrait_pack.build_pack(2036, library, source="season", dds_root=dds_root,
                                 build_root=build_root)

    # Two IDs mapping to the same asset.
    pack = _write_season_pack(dds_root, 2037, [(6001, "6001.dds", "One"),
                                               (6002, "6002.dds", "Two")])
    (pack / "6001.dds").write_bytes(_dds())
    (pack / "6002.dds").write_bytes(_dds())
    shared = _write_library(tmp_path / "shared.json", {6001: ASSET_A, 6002: ASSET_A})
    with pytest.raises(portrait_pack.PortraitPackError, match="also mapped by portrait 6001"):
        portrait_pack.build_pack(2037, shared, source="season", dds_root=dds_root,
                                 build_root=build_root)

    # A season column naming another season is refused.
    pack = _write_season_pack(dds_root, 2038, [(6001, "6001.dds", "Mismatch", 2037)])
    (pack / "6001.dds").write_bytes(_dds())
    with pytest.raises(portrait_pack.PortraitPackError, match="does not match season 2038"):
        portrait_pack.build_pack(2038, library, source="season", dds_root=dds_root,
                                 build_root=build_root)

    # A non-integer season column is refused.
    pack = _write_season_pack(dds_root, 2039, [(6001, "6001.dds", "Bad Season", "abc")])
    (pack / "6001.dds").write_bytes(_dds())
    with pytest.raises(portrait_pack.PortraitPackError, match="not a positive integer"):
        portrait_pack.build_pack(2039, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()


def test_season_source_refuses_a_manifest_without_the_season_column_and_validates_source(
        dds_root, build_root, tmp_path):
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")],
                              include_season=False)
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")

    with pytest.raises(portrait_pack.PortraitPackError, match="no 'season' column"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()

    with pytest.raises(portrait_pack.PortraitPackError, match="unknown pack source"):
        portrait_pack.build_pack(2035, library, source="bogus", dds_root=dds_root,
                                 build_root=build_root)


def test_season_source_cli_help_dry_run_and_exit_two(dds_root, build_root, tmp_path):
    help_result = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "--source" in help_result.stdout and "season" in help_result.stdout

    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    ok = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--season", "2035",
         "--source", "season", "--library", str(library), "--dds-root", str(dds_root),
         "--build-root", str(build_root), "--dry-run"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert ok.returncode == 0, ok.stderr
    report = json.loads(ok.stdout)
    assert report["source"] == "season"
    assert report["slug"] == "portrait_pack_season_2035"
    assert not build_root.exists()

    bad_pack = _write_season_pack(dds_root, 2036, [(6001, "6001.dds", "Mismatch", 2035)])
    (bad_pack / "6001.dds").write_bytes(_dds())
    bad = subprocess.run(
        [sys.executable, "-m", "tools.portrait_pack", "build", "--season", "2036",
         "--source", "season", "--library", str(library), "--dds-root", str(dds_root),
         "--build-root", str(build_root)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert bad.returncode == 2
    assert "does not match season 2036" in bad.stderr
    assert "Traceback" not in bad.stderr
    assert not build_root.exists()


def test_season_source_never_builds_or_installs_a_pack(dds_root, build_root, tmp_path):
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                      build_root=build_root)
    assert report["ops"] == 1
    assert not list(build_root.rglob("*.fbmod"))
    assert sorted(path.name for path in (build_root / "portrait_pack_season_2035").iterdir()) == [
        "recipe.json", "work"]


# --- audit-c5 F4: a --local-only seasonal install needs an explicit local_only build ---------------
def test_season_source_local_only_marker_requires_flag_and_marks_recipe(dds_root, build_root, tmp_path):
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    marker = pack / portrait_pack.LOCAL_ONLY_MARKER
    marker.write_text("local_only=1\nseason=2035\n", encoding="utf-8")

    with pytest.raises(portrait_pack.PortraitPackError, match="local-only"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()

    report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                      build_root=build_root, local_only=True)
    assert report["local_only"] is True
    recipe = json.loads(Path(report["recipe"]).read_text(encoding="utf-8"))
    assert recipe["local_only"] is True
    assert "(local only)" in recipe["title"].lower()
    assert recipe["season_source"] == "season" and len(recipe["ops"]) == 1

    # Switching an existing recipe's local_only state is refused rather than silently changing it.
    marker.unlink()
    with pytest.raises(portrait_pack.PortraitPackError, match="local_only"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)

    # A normal eligible-only pack (no marker) still builds unchanged and carries no local_only flag.
    pack2 = _write_season_pack(dds_root, 2036, [(6001, "6001.dds", "Alpha One")])
    (pack2 / "6001.dds").write_bytes(_dds())
    normal = portrait_pack.build_pack(2036, library, source="season", dds_root=dds_root,
                                      build_root=build_root)
    assert normal["local_only"] is False
    recipe2 = json.loads(Path(normal["recipe"]).read_text(encoding="utf-8"))
    assert "local_only" not in recipe2


# --- audit-c5 N-4: deleting LOCAL_ONLY is not a bypass (receipt and manifests also guard) ---------
def test_season_source_local_only_receipt_and_manifest_guard_after_marker_deleted(
        dds_root, build_root, tmp_path, monkeypatch):
    from headshots.portraits import season_store

    portrait_root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(portrait_root))
    pack = _write_season_pack(dds_root, 2035, [(6001, "6001.dds", "Alpha One")])
    (pack / "6001.dds").write_bytes(_dds())
    library = _write_library(tmp_path / "library.json")
    # No LOCAL_ONLY marker at all; the install receipt still records local_only: true.
    portrait_root.mkdir(parents=True, exist_ok=True)
    receipt_path = portrait_root / "season_install_2035.json"
    receipt_path.write_text(json.dumps({"season": 2035, "local_only": True, "rows": []}),
                            encoding="utf-8")
    with pytest.raises(portrait_pack.PortraitPackError, match="local-only"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()

    # Receipt gone/clean, but the row's season manifest is not release-eligible -> refused.
    receipt_path.write_text(json.dumps({"season": 2035, "local_only": False, "rows": []}),
                            encoding="utf-8")
    manifest = season_store.new_season_manifest(
        "pg6001", 2035, name="Real Veteran", position="WR", person_kind="real_veteran",
        release_eligible=False, portrait_id=6001)
    manifest_path = season_store.season_manifest_path("pg6001", 2035)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(portrait_pack.PortraitPackError, match="local-only"):
        portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                 build_root=build_root)
    assert not build_root.exists()

    # Explicit local_only=True still stamps the recipe and is recorded.
    report = portrait_pack.build_pack(2035, library, source="season", dds_root=dds_root,
                                      build_root=build_root, local_only=True)
    assert report["local_only"] is True
    recipe = json.loads(Path(report["recipe"]).read_text(encoding="utf-8"))
    assert recipe["local_only"] is True and "(local only)" in recipe["title"].lower()
