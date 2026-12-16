"""Canonical cast portrait ingest (P8-15, PORTRAIT_PIPELINE_PLAN §2.8, §4, U6).

Everything here is offline: fixture canonical appearance folders live in `tmp_path`, the portrait tree is
a scratch `MU_PORTRAIT_DIR`, and the CLI runs as a subprocess against the same fixtures. No test reads
or writes a live database, network, PC or save, and the canonical tree is only ever read — every test
checks its fixture tree (and the real repo canonical tree, where read) is byte- and mtime-unchanged.
"""

import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import store
from tools import portrait_batch, portrait_cast, portrait_slots

REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_CANONICAL_ROOT = REPO_ROOT / "docs" / "canonical_profiles" / "appearances" / "characters"

def _image_bytes(fmt: str, color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 20), color).save(buffer, format=fmt)
    return buffer.getvalue()


MASTER_BYTES = _image_bytes("PNG", (10, 20, 30))
PREVIEW_BYTES = _image_bytes("WEBP", (40, 50, 60))


# --- fixtures -------------------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def snapshot_tree(root: Path) -> dict:
    """Every file under `root` with its sha256, size and mtime_ns; directories are recorded too."""
    result = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_dir():
            result[rel] = ("dir",)
        else:
            stat = path.stat()
            result[rel] = (hashlib.sha256(path.read_bytes()).hexdigest(), stat.st_size,
                           stat.st_mtime_ns)
    return result


def make_canonical(root: Path) -> Path:
    """A fixture canonical characters root with two characters: davis (master) and franklin (preview)."""
    davis = root / "davis"
    (davis / "sheet").mkdir(parents=True)
    (davis / "previews").mkdir(parents=True)
    (davis / "sheet" / "davis_nfl_portrait_20s.png").write_bytes(MASTER_BYTES)
    (davis / "previews" / "davis_nfl_portrait_20s.webp").write_bytes(b"DAVIS-PREVIEW-STALE")
    (davis / "status.json").write_text(json.dumps({
        "nfl_portrait_20s": {
            "output": "docs/canonical_profiles/appearances/characters/davis/sheet/"
                      "davis_nfl_portrait_20s.png",
        },
        "nfl_portrait_30s": {
            "output": "sheet/davis_nfl_portrait_30s.png",
        },
    }, indent=2), encoding="utf-8")
    (davis / "manifest.json").write_text(json.dumps({
        "slug": "davis",
        "display_name": "Trey'mane Davis",
        "profile": "../../cast/treymane-davis-wr.md",
    }, indent=2), encoding="utf-8")

    franklin = root / "franklin"
    (franklin / "previews").mkdir(parents=True)
    (franklin / "previews" / "franklin_nfl_portrait_20s.webp").write_bytes(PREVIEW_BYTES)
    (franklin / "status.json").write_text(json.dumps({
        "nfl_portrait_20s": {
            "output": "docs/canonical_profiles/appearances/characters/franklin/sheet/"
                      "franklin_nfl_portrait_20s.png",
        },
    }, indent=2), encoding="utf-8")
    (franklin / "manifest.json").write_text(json.dumps({
        "slug": "franklin",
        "display_name": "Ka'Von Franklin",
    }, indent=2), encoding="utf-8")
    return root


@pytest.fixture
def canonical_root(tmp_path):
    return make_canonical(tmp_path / "canonical" / "characters")


@pytest.fixture
def canonical_snapshot(canonical_root):
    return snapshot_tree(canonical_root)


def run_cli(*args, portrait_tree: Path | None = None, canonical: Path | None = None):
    env = dict(os.environ)
    if portrait_tree is not None:
        env["MU_PORTRAIT_DIR"] = str(portrait_tree)
    if canonical is not None:
        args = (*args, "--canonical-root", str(canonical))
    return subprocess.run(
        [sys.executable, "-m", "tools.portrait_cast", *args],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False,
    )


# --- staging from the master sheet -----------------------------------------------------------------
def test_stage_copies_master_bytes_and_writes_manifest(canonical_root, portrait_root,
                                                       canonical_snapshot):
    report = portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345",
                                 canonical_root=canonical_root, class_season=2032)

    portrait = portrait_root / "pg12345" / "portrait.png"
    assert portrait.read_bytes() == MASTER_BYTES
    manifest = store.load("pg12345")
    assert manifest["player_key"] == "pg12345"
    assert manifest["pgid"] == 12345
    assert manifest["name"] == "Trey'mane Davis"
    assert manifest["source_kind"] == "generated"
    assert manifest["source_note"].endswith(
        "characters/davis/sheet/davis_nfl_portrait_20s.png")
    assert "characters/davis/sheet/davis_nfl_portrait_20s.png" in manifest["source_note"]
    assert manifest["approved"] is False
    assert manifest["qa"] == {"eyeball": None, "note": ""}
    assert manifest["updated_at"]
    # position is not reliably present in this fixture's canonical files: left empty, not invented.
    assert manifest["position"] is None

    assert report["dry_run"] is False and report["wrote"] is True
    assert report["source_origin"] == "sheet"
    assert report["key"] == "pg12345"
    assert report["manifest"]["source_kind"] == "generated"
    assert snapshot_tree(canonical_root) == canonical_snapshot


def test_stage_reads_position_from_canonical_profile_when_present(tmp_path, portrait_root):
    root = make_canonical(tmp_path / "canonical" / "characters")
    profile = tmp_path / "canonical" / "cast" / "treymane-davis-wr.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("# Trey'mane Davis — WR\n\nBody text.\n", encoding="utf-8")
    # The fixture's characters dir is <tmp>/canonical/characters, so .../cast resolves under its parent.
    before = snapshot_tree(root)
    portrait_cast.stage("davis", "nfl_portrait_20s", "pg7", canonical_root=root,
                        class_season=2032)
    assert store.load("pg7")["position"] == "WR"
    assert snapshot_tree(root) == before


def test_stage_non_pg_key_leaves_pgid_default(canonical_root, portrait_root):
    portrait_cast.stage("davis", "nfl_portrait_20s", "mu42", canonical_root=canonical_root,
                        class_season=2032)
    manifest = store.load("mu42")
    assert manifest["player_key"] == "mu42"
    assert manifest["pgid"] is None
    assert (portrait_root / "mu42" / "portrait.png").read_bytes() == MASTER_BYTES


# --- preview fallback ------------------------------------------------------------------------------
def test_stage_falls_back_to_preview_when_master_is_absent(canonical_root, portrait_root,
                                                           canonical_snapshot):
    report = portrait_cast.stage("franklin", "nfl_portrait_20s", "pg99",
                                 canonical_root=canonical_root, class_season=2032)

    staged = (portrait_root / "pg99" / "portrait.png").read_bytes()
    assert staged[:8] == b"\x89PNG\r\n\x1a\n"
    assert staged != PREVIEW_BYTES
    with Image.open(io.BytesIO(staged)) as image:
        assert image.format == "PNG"
        assert image.size == (16, 20)
    manifest = store.load("pg99")
    assert manifest["name"] == "Ka'Von Franklin"
    assert manifest["source_kind"] == "generated"
    assert manifest["approved"] is False
    assert manifest["qa"] == {"eyeball": None, "note": ""}
    assert "characters/franklin/previews/franklin_nfl_portrait_20s.webp" in manifest["source_note"]
    assert report["source_origin"] == "preview"
    assert snapshot_tree(canonical_root) == canonical_snapshot


# --- dry run ---------------------------------------------------------------------------------------
def test_dry_run_writes_nothing_and_reports_the_plan(canonical_root, portrait_root, capsys,
                                                     canonical_snapshot):
    report = portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345",
                                 canonical_root=canonical_root, class_season=2032, dry_run=True)

    assert not portrait_root.exists()
    assert report["dry_run"] is True and report["wrote"] is False
    assert report["source_origin"] == "sheet"
    assert report["destination"].endswith("pg12345/portrait.png")
    assert report["manifest"]["source_kind"] == "generated"
    assert report["manifest"]["approved"] is False
    assert report["manifest"]["source_note"].endswith("davis_nfl_portrait_20s.png")
    assert snapshot_tree(canonical_root) == canonical_snapshot


def test_cli_dry_run_writes_nothing_and_prints_plan(canonical_root, portrait_root,
                                                    canonical_snapshot):
    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg12345", "--class-season", "2032", "--dry-run",
                     portrait_tree=portrait_root, canonical=canonical_root)
    assert result.returncode == 0, result.stderr
    assert "would stage" in result.stdout
    assert "davis_nfl_portrait_20s.png ->" in result.stdout
    assert '"source_kind": "generated"' in result.stdout
    assert not portrait_root.exists()
    assert snapshot_tree(canonical_root) == canonical_snapshot


def test_existing_manifest_with_garbage_class_season_is_a_clean_refusal(canonical_root,
                                                                       portrait_root):
    store.save("pg12345", store.new_manifest(
        name="Old Name", position="QB", class_season="abc", pgid=999,
    ))
    before = (portrait_root / "pg12345" / "manifest.json").read_bytes()

    with pytest.raises(portrait_cast.PortraitCastError, match="class_season"):
        portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345",
                            canonical_root=canonical_root)
    assert (portrait_root / "pg12345" / "manifest.json").read_bytes() == before
    assert not (portrait_root / "pg12345" / "portrait.png").exists()

    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg12345", portrait_tree=portrait_root, canonical=canonical_root)
    assert result.returncode == 2
    assert "class_season" in result.stderr
    assert "Traceback" not in result.stderr
    assert (portrait_root / "pg12345" / "manifest.json").read_bytes() == before
    assert not (portrait_root / "pg12345" / "portrait.png").exists()


# --- existing manifest preservation -----------------------------------------------------------------
def test_existing_manifest_fields_preserved_while_approval_and_qa_reset(canonical_root,
                                                                        portrait_root,
                                                                        canonical_snapshot):
    store.save("pg12345", store.new_manifest(
        name="Old Name", position="QB", class_season=2032, route="browser", pgid=999,
        passes=[{"kind": "base", "years": 0}], portrait_id=6001,
        source_kind="photo", source_note="old/photo.jpg",
        qa={"eyeball": "ok", "note": "looks good"}, approved=True,
        custom_field={"kept": True},
    ))
    (portrait_root / "pg12345" / "portrait.png").write_bytes(b"OLD-IMAGE")

    portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345", canonical_root=canonical_root)

    manifest = store.load("pg12345")
    assert manifest["portrait_id"] == 6001
    assert manifest["passes"] == [{"kind": "base", "years": 0}]
    assert manifest["class_season"] == 2032
    assert manifest["pgid"] == 999                      # existing pgid preserved (audit-cp NIT)
    assert manifest["cast_stage"] == "davis/nfl_portrait_20s"
    assert manifest["position"] == "QB"
    assert manifest["route"] == "browser"
    assert manifest["custom_field"] == {"kept": True}
    assert manifest["player_key"] == "pg12345"
    # Updated / reset fields.
    assert manifest["name"] == "Trey'mane Davis"
    assert manifest["source_kind"] == "generated"
    assert manifest["source_note"].endswith("davis_nfl_portrait_20s.png")
    assert manifest["approved"] is False
    assert manifest["qa"] == {"eyeball": None, "note": ""}
    assert (portrait_root / "pg12345" / "portrait.png").read_bytes() == MASTER_BYTES
    assert snapshot_tree(canonical_root) == canonical_snapshot


def test_stage_requires_class_season_for_a_new_key(canonical_root, portrait_root):
    with pytest.raises(portrait_cast.PortraitCastError, match="class_season"):
        portrait_cast.stage("davis", "nfl_portrait_20s", "pg1", canonical_root=canonical_root)
    assert not portrait_root.exists()

    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg1", portrait_tree=portrait_root, canonical=canonical_root)
    assert result.returncode == 2
    assert "class_season" in result.stderr
    assert not portrait_root.exists()


def test_staged_cast_reaches_iter_class_slots_and_is_skipped_by_batch(
        canonical_root, portrait_root, tmp_path):
    portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345",
                        canonical_root=canonical_root, class_season=2032)
    manifest = store.load("pg12345")
    assert manifest["class_season"] == 2032
    assert manifest["cast_stage"] == "davis/nfl_portrait_20s"
    assert [row["player_key"] for row in store.iter_class(2032)] == ["pg12345"]

    library = tmp_path / "library.json"
    library.write_text(json.dumps({
        "assets": {"6001": "content/ui/ImageAssetLibraries/global/Portraits/"
                           "PlayerPortraits/assets/plpo_AlphaOne"},
        "blocked_ids": [],
    }), encoding="utf-8")
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({"players": [], "coaches": [],
                                    "meta": {"reader_version": 9}}), encoding="utf-8")
    store.set_qa("pg12345", "ok", "")
    plan = portrait_slots.plan_allocations(2032, library, snapshot, dds_root=tmp_path / "dds")
    assert [(row["player_key"], row["portrait_id"]) for row in plan["allocated"]] == [
        ("pg12345", 6001)]

    before = (portrait_root / "pg12345" / "portrait.png").read_bytes()
    calls = []

    def fake_generate(**kwargs):
        calls.append(kwargs)
        return b"never"

    report = portrait_batch.run_batch(2032, generate=fake_generate)
    assert report["counts"]["skipped_done"] == 1
    assert report["counts"]["planned"] == 0
    assert report["results"][0]["status"] == "skipped_done"
    assert calls == []
    assert (portrait_root / "pg12345" / "portrait.png").read_bytes() == before


# --- refusals: exit 2 / error, write nothing -------------------------------------------------------
@pytest.mark.parametrize("case", [
    ("unknown-character", "nobody", "nfl_portrait_20s"),
    ("unknown-stage", "davis", "nfl_portrait_99s"),
    ("missing-both", "davis", "nfl_portrait_30s"),
])
def test_stage_refuses_unknown_character_stage_or_missing_source(canonical_root, portrait_root,
                                                                   case):
    label, character, stage = case
    with pytest.raises(portrait_cast.PortraitCastError):
        portrait_cast.stage(character, stage, "pg1", canonical_root=canonical_root)
    assert not portrait_root.exists()

    result = run_cli("stage", "--character", character, "--stage", stage, "--key", "pg1",
                     portrait_tree=portrait_root, canonical=canonical_root)
    assert result.returncode == 2, (label, result.stdout, result.stderr)
    assert result.stderr.strip()
    assert not portrait_root.exists()


def test_malformed_status_json_is_refused(tmp_path, portrait_root):
    root = make_canonical(tmp_path / "canonical" / "characters")
    (root / "davis" / "status.json").write_text("{not json", encoding="utf-8")
    before = snapshot_tree(root)
    with pytest.raises(portrait_cast.PortraitCastError):
        portrait_cast.stage("davis", "nfl_portrait_20s", "pg1", canonical_root=root)
    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg1", portrait_tree=portrait_root, canonical=root)
    assert result.returncode == 2
    assert not portrait_root.exists()
    assert snapshot_tree(root) == before


def test_escaping_output_path_is_refused(tmp_path, portrait_root):
    root = make_canonical(tmp_path / "canonical" / "characters")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"SECRET-OUTSIDE")
    for output in ("../../../../outside.png", str(outside),
                   "sheet/../../outside.png", "sheet/other_name.png"):
        (root / "davis" / "status.json").write_text(
            json.dumps({"nfl_portrait_20s": {"output": output}}), encoding="utf-8")
        with pytest.raises(portrait_cast.PortraitCastError):
            portrait_cast.stage("davis", "nfl_portrait_20s", "pg1", canonical_root=root)
        result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                         "--key", "pg1", portrait_tree=portrait_root, canonical=root)
        assert result.returncode == 2, output
        assert not portrait_root.exists()


def test_unsafe_character_stage_or_key_is_refused(canonical_root, portrait_root):
    for character, stage_key, key in [
        ("../davis", "nfl_portrait_20s", "pg1"),
        ("davis/../davis", "nfl_portrait_20s", "pg1"),
        ("davis", "../nfl_portrait_20s", "pg1"),
        ("davis", "nfl_portrait_20s", "../escape"),
        ("davis", "nfl_portrait_20s", "a/b"),
        ("davis", "nfl_portrait_20s", ""),
    ]:
        with pytest.raises(portrait_cast.PortraitCastError):
            portrait_cast.stage(character, stage_key, key, canonical_root=canonical_root)
        assert not portrait_root.exists()


def test_corrupt_existing_manifest_is_refused_without_overwrite(canonical_root, portrait_root,
                                                                canonical_snapshot):
    folder = portrait_root / "pg1"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{bad json", encoding="utf-8")
    with pytest.raises(portrait_cast.PortraitCastError):
        portrait_cast.stage("davis", "nfl_portrait_20s", "pg1", canonical_root=canonical_root)
    assert not (folder / "portrait.png").exists()
    assert (folder / "manifest.json").read_text(encoding="utf-8") == "{bad json"
    assert snapshot_tree(canonical_root) == canonical_snapshot


# --- CLI inspection --------------------------------------------------------------------------------
def test_cli_stage_live_and_help(portrait_root):
    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg12345", "--class-season", "2032", "--dry-run",
                     "--canonical-root",
                     str(REPO_ROOT / "docs" / "canonical_profiles" / "appearances" / "characters"),
                     portrait_tree=portrait_root)
    assert result.returncode == 0, result.stderr
    assert "would stage davis/nfl_portrait_20s -> pg12345" in result.stdout
    assert not portrait_root.exists()

    help_result = subprocess.run(
        [sys.executable, "-m", "tools.portrait_cast", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert help_result.returncode == 0
    assert "stage" in help_result.stdout and "list" in help_result.stdout
    stage_help = subprocess.run(
        [sys.executable, "-m", "tools.portrait_cast", "stage", "--help"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert stage_help.returncode == 0
    for flag in ("--character", "--stage", "--key", "--class-season", "--canonical-root",
                 "--dry-run"):
        assert flag in stage_help.stdout
    bad = subprocess.run(
        [sys.executable, "-m", "tools.portrait_cast", "stage", "--character", "davis"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert bad.returncode == 2


def test_cli_live_stage_succeeds(canonical_root, portrait_root, canonical_snapshot):
    result = run_cli("stage", "--character", "davis", "--stage", "nfl_portrait_20s",
                     "--key", "pg12345", "--class-season", "2032", portrait_tree=portrait_root,
                     canonical=canonical_root)
    assert result.returncode == 0, result.stderr
    assert "staged davis/nfl_portrait_20s -> pg12345" in result.stdout
    assert (portrait_root / "pg12345" / "portrait.png").read_bytes() == MASTER_BYTES
    assert store.load("pg12345")["source_kind"] == "generated"
    assert snapshot_tree(canonical_root) == canonical_snapshot


def test_list_is_read_only_and_reports_sources(canonical_root, portrait_root, canonical_snapshot):
    rows = portrait_cast.list_cast(canonical_root=canonical_root)
    by_key = {(row["character"], row["stage"]): row["source_origin"] for row in rows}
    assert by_key[("davis", "nfl_portrait_20s")] == "sheet"
    assert by_key[("davis", "nfl_portrait_30s")] == "missing"
    assert by_key[("franklin", "nfl_portrait_20s")] == "preview"
    result = run_cli("list", canonical=canonical_root, portrait_tree=portrait_root)
    assert result.returncode == 0, result.stderr
    assert "davis/nfl_portrait_20s: sheet" in result.stdout
    assert not portrait_root.exists()
    assert snapshot_tree(canonical_root) == canonical_snapshot


# --- the real canonical tree is never modified -----------------------------------------------------
def test_real_canonical_tree_untouched_by_stage_and_dry_run(portrait_root):
    canonical = REAL_CANONICAL_ROOT
    assert (canonical / "davis" / "status.json").is_file()
    before = snapshot_tree(canonical)

    dry = portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345", class_season=2032,
                              dry_run=True)
    assert dry["dry_run"] is True
    assert not portrait_root.exists()

    live = portrait_cast.stage("davis", "nfl_portrait_20s", "pg12345", class_season=2032)
    assert (portrait_root / "pg12345" / "portrait.png").is_file()
    manifest = store.load("pg12345")
    assert manifest["source_kind"] == "generated"
    assert manifest["approved"] is False
    assert manifest["name"] == "Trey'mane Davis"
    assert manifest["source_note"] == (
        "docs/canonical_profiles/appearances/characters/davis/sheet/davis_nfl_portrait_20s.png"
        if live["source_origin"] == "sheet" else
        "docs/canonical_profiles/appearances/characters/davis/previews/davis_nfl_portrait_20s.webp"
    )
    assert snapshot_tree(canonical) == before
