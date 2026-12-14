"""tools/draft_class_store.py: one class per draft season, atomic staging into the saves folder, and read-back
verification against the manifest (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN §2.1, §2.2, §4)."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import draft_class_store as store

REPO_ROOT = Path(__file__).resolve().parents[1]


def write_class(directory, season, payload=b"CFB class bytes", ext="fbmod", *, names=None, prospects=None,
                manifest_sha=None, write_manifest=True, name=None):
    """A class file plus its manifest in `directory`. Returns (class_path, manifest_path)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name or f"cfb_{season}.{ext}")
    path.write_bytes(payload)
    manifest = {
        "draft_season": season,
        "file": path.name,
        "sha256": manifest_sha if manifest_sha is not None else hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "writer": "MyDynasty Tool (test)",
        "writer_version": "1.0",
        "tuning_version": "test",
        "created_at": "2026-12-14T00:00:00Z",
    }
    if names is not None:
        manifest["names"] = names
    if prospects is not None:
        manifest["prospects"] = prospects
    manifest_file = path.with_name(path.name.split(".", 1)[0] + ".manifest.json")
    if write_manifest:
        manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    return path, manifest_file


@pytest.fixture
def class_dir(tmp_path, monkeypatch):
    directory = tmp_path / "classes"
    directory.mkdir()
    monkeypatch.setenv(store.ENV_CLASS_DIR, str(directory))
    return directory


def snapshot(*names, extra_players=(), with_entry_names=False):
    """A save-reader snapshot with a `draft_class` keyed on pgids and Draft-status players carrying the names."""
    players = []
    draft_class = []
    for index, name in enumerate(names):
        first, _, last = name.partition(" ")
        pgid = 1000 + index
        players.append({"pgid": pgid, "status": "Draft", "first_name": first, "last_name": last})
        entry = {"pgid": pgid, "draft_position": index, "initial_draft_rank": index,
                 "true_overall_ranking": index, "visible": True}
        if with_entry_names:
            entry["first_name"] = first
            entry["last_name"] = last
        draft_class.append(entry)
    players.extend(extra_players)
    return {"players": players, "draft_class": draft_class}


# --- source_path: one candidate, never guessed -------------------------------------------------


def test_source_path_returns_the_seasons_only_file(class_dir):
    path, _ = write_class(class_dir, 2030)

    assert store.source_path(2030) == path


def test_source_path_refuses_zero_candidates(class_dir):
    with pytest.raises(SystemExit) as caught:
        store.source_path(2030)

    message = str(caught.value)
    assert "no class file for season 2030" in message
    assert "cfb_2030.<ext>" in message


def test_source_path_refuses_two_candidates_without_guessing(class_dir):
    write_class(class_dir, 2030)
    write_class(class_dir, 2030, payload=b"other class", ext="xlsx")

    with pytest.raises(SystemExit) as caught:
        store.source_path(2030)

    message = str(caught.value)
    assert "2 class files for season 2030" in message
    assert "cfb_2030.fbmod" in message and "cfb_2030.xlsx" in message
    assert "never guessed" in message


def test_source_path_ignores_the_manifest_and_other_seasons(class_dir):
    path, _ = write_class(class_dir, 2031)
    write_class(class_dir, 2030)

    assert store.source_path(2031) == path


def test_source_path_refuses_a_missing_manifest(class_dir):
    write_class(class_dir, 2030, write_manifest=False)

    with pytest.raises(SystemExit) as caught:
        store.source_path(2030)

    assert "has no manifest cfb_2030.manifest.json" in str(caught.value)


def test_source_path_refuses_a_manifest_hash_mismatch(class_dir):
    write_class(class_dir, 2030, manifest_sha="0" * 64)

    with pytest.raises(SystemExit) as caught:
        store.source_path(2030)

    message = str(caught.value)
    assert "sha256" in message
    assert "disagree" in message


# --- stage: atomic, fixed name, one entry -------------------------------------------------------


def test_stage_copies_under_the_sources_name_and_returns_the_plan(class_dir, tmp_path):
    path, _ = write_class(class_dir, 2030, payload=b"staged class")
    saves = tmp_path / "saves"
    saves.mkdir()

    result = store.stage(2030, saves)

    assert set(result) == {"source", "target", "sha256", "bytes", "dry_run"}
    assert result["source"] == str(path)
    assert result["target"] == str(saves / "cfb_2030.fbmod")
    assert result["sha256"] == hashlib.sha256(b"staged class").hexdigest()
    assert result["bytes"] == len(b"staged class")
    assert result["dry_run"] is False
    assert (saves / "cfb_2030.fbmod").read_bytes() == b"staged class"
    assert list(saves.glob(".cfb_2030*")) == []


def test_stage_keeps_the_games_own_name_and_no_extension(class_dir, tmp_path):
    """The real PC-2 files are `CAREERDRAFT-CFB<season>` with no extension, and the game lists a class by its name."""
    path, manifest = write_class(class_dir, 2030, payload=b"game class", name="CAREERDRAFT-CFB2030")
    assert manifest.name == "CAREERDRAFT-CFB2030.manifest.json"
    saves = tmp_path / "saves"

    result = store.stage(2030, saves)

    assert result["source"] == str(path)
    assert result["target"] == str(saves / "CAREERDRAFT-CFB2030")
    assert (saves / "CAREERDRAFT-CFB2030").read_bytes() == b"game class"


def test_stage_overwrites_and_leaves_exactly_one_class(class_dir, tmp_path):
    write_class(class_dir, 2030, payload=b"first class")
    saves = tmp_path / "saves"
    saves.mkdir()
    store.stage(2030, saves)

    # The tuning changed: the writer emitted a new class with a different extension.
    (class_dir / "cfb_2030.fbmod").unlink()
    write_class(class_dir, 2030, payload=b"second class", ext="zip")
    result = store.stage(2030, saves)

    assert result["target"].endswith("cfb_2030.zip")
    assert sorted(p.name for p in saves.iterdir()) == ["cfb_2030.zip"]
    assert (saves / "cfb_2030.zip").read_bytes() == b"second class"


def test_stage_leaves_another_seasons_class_alone(class_dir, tmp_path):
    write_class(class_dir, 2030, payload=b"2030 class")
    write_class(class_dir, 2031, payload=b"2031 class")
    saves = tmp_path / "saves"
    store.stage(2030, saves)
    store.stage(2031, saves)

    store.stage(2030, saves, dry_run=True)

    assert sorted(p.name for p in saves.iterdir()) == ["cfb_2030.fbmod", "cfb_2031.fbmod"]


def test_stage_creates_a_missing_saves_folder(class_dir, tmp_path):
    write_class(class_dir, 2030)
    saves = tmp_path / "not-yet"

    store.stage(2030, saves)

    assert (saves / "cfb_2030.fbmod").is_file()


def test_stage_copies_through_a_tmp_file_and_cleans_it_up(class_dir, tmp_path, monkeypatch):
    write_class(class_dir, 2030)
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "cfb_2030.fbmod").write_bytes(b"the previous class")
    seen = {}

    def failing_replace(src, dst):
        seen["tmp"] = Path(src)
        seen["tmp_bytes"] = Path(src).read_bytes()
        raise OSError("disk full")

    monkeypatch.setattr(store.os, "replace", failing_replace)

    with pytest.raises(OSError):
        store.stage(2030, saves)

    assert seen["tmp"] == saves / ".cfb_2030.fbmod.tmp"
    assert seen["tmp_bytes"] == b"CFB class bytes"
    # The old class is untouched and no temporary file is left behind.
    assert (saves / "cfb_2030.fbmod").read_bytes() == b"the previous class"
    assert list(saves.glob(".cfb_2030*")) == []


def test_stage_dry_run_writes_nothing(class_dir, tmp_path):
    path, _ = write_class(class_dir, 2030)
    saves = tmp_path / "saves"

    result = store.stage(2030, saves, dry_run=True)

    assert result["dry_run"] is True
    assert result["source"] == str(path)
    assert result["target"] == str(saves / "cfb_2030.fbmod")
    assert result["sha256"] == hashlib.sha256(b"CFB class bytes").hexdigest()
    assert not saves.exists()
    assert list(tmp_path.iterdir()) == [class_dir]


def test_stage_src_override_keeps_the_sources_name(class_dir, tmp_path):
    write_class(class_dir, 2030)
    other = tmp_path / "drop" / "handmade.bin"
    other.parent.mkdir()
    other.write_bytes(b"handmade")
    saves = tmp_path / "saves"

    result = store.stage(2030, saves, src=other)

    assert result["target"] == str(saves / "handmade.bin")
    assert (saves / "handmade.bin").read_bytes() == b"handmade"


# --- the staged name must stay outside the save watcher's pattern --------------------------------


def test_assert_unwatched_refuses_the_save_watchers_pattern():
    with pytest.raises(SystemExit) as caught:
        store.assert_unwatched("CAREER-MU2026")

    message = str(caught.value)
    assert "CAREER-*" in message
    assert "pipeline/watch_save.py" in message


def test_assert_unwatched_accepts_the_class_names():
    store.assert_unwatched("CAREERDRAFT-CFB2030")
    store.assert_unwatched("cfb_2030.fbmod")
    store.assert_unwatched(os.path.join("some", "saves", "CAREERDRAFT-CFB2030"))


def test_stage_refuses_a_career_staged_name(class_dir, tmp_path):
    write_class(class_dir, 2030)
    saves = tmp_path / "saves"
    saves.mkdir()

    with pytest.raises(SystemExit) as caught:
        store.stage(2030, saves, name="CAREER-CLASS")

    assert "CAREER-*" in str(caught.value)
    assert list(saves.iterdir()) == []


# --- verify: the manifest against a snapshot's draft_class --------------------------------------


def test_verify_ok_through_name_normalisation(class_dir):
    write_class(class_dir, 2030, names=["Ja'Marr O'Brien-Smith Jr.", "Aidan Hutchinson", "Sam LaPorta"])

    result = store.verify(2030, snapshot("JaMarr OBrien Smith", "aidan hutchinson", "Sam LAPORTA"))

    assert result == {"ok": True, "expected_count": 3, "actual_count": 3,
                      "missing_names": [], "extra_names": []}


def test_verify_reports_missing_extra_and_a_count_mismatch(class_dir):
    write_class(class_dir, 2030, names=["Aidan Hutchinson", "Sam LaPorta", "Jack Campbell"])

    result = store.verify(2030, snapshot("Aidan Hutchinson", "Sam LaPorta", "Brian Branch"))

    assert result["ok"] is False
    assert result["expected_count"] == 3
    assert result["actual_count"] == 3
    assert result["missing_names"] == ["Jack Campbell"]
    assert result["extra_names"] == ["Brian Branch"]


def test_verify_reports_a_short_class_as_missing(class_dir):
    write_class(class_dir, 2030, names=["Aidan Hutchinson", "Sam LaPorta", "Jack Campbell"])

    result = store.verify(2030, snapshot("Aidan Hutchinson", "Sam LaPorta"))

    assert result["ok"] is False
    assert result["expected_count"] == 3
    assert result["actual_count"] == 2
    assert result["missing_names"] == ["Jack Campbell"]


def test_verify_compares_a_count_only_manifest_on_the_count(class_dir):
    write_class(class_dir, 2030, prospects=2)

    assert store.verify(2030, snapshot("Aidan Hutchinson", "Sam LaPorta"))["ok"] is True
    short = store.verify(2030, snapshot("Aidan Hutchinson"))
    assert short["ok"] is False
    assert short["expected_count"] == 2 and short["actual_count"] == 1
    assert short["missing_names"] == [] and short["extra_names"] == []


def test_verify_reads_prospect_dicts_and_names_off_the_entry(class_dir):
    write_class(class_dir, 2030, prospects=[
        {"first_name": "Amon-Ra", "last_name": "St. Brown"},
        {"full_name": "Penei Sewell"},
    ])

    result = store.verify(2030, snapshot("Amon Ra St Brown", "PENEI SEWELL", with_entry_names=True))

    assert result["ok"] is True


def test_verify_refuses_a_manifest_with_nothing_to_compare(class_dir):
    write_class(class_dir, 2030)

    with pytest.raises(SystemExit) as caught:
        store.verify(2030, snapshot("Aidan Hutchinson"))

    assert "no prospects count and no names" in str(caught.value)


def test_verify_accepts_a_snapshot_path(class_dir, tmp_path):
    write_class(class_dir, 2030, names=["Aidan Hutchinson"])
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(snapshot("Aidan Hutchinson")), encoding="utf-8")

    assert store.verify(2030, str(snap))["ok"] is True


def test_verify_normalises_every_name_through_load_save(class_dir, monkeypatch):
    write_class(class_dir, 2030, names=["Aidan Hutchinson"])
    calls = []

    def fake_normalize(name):
        calls.append(name)
        return (name or "").strip().casefold()

    from pipeline import load_save

    monkeypatch.setattr(load_save, "normalize_player_name", fake_normalize)

    result = store.verify(2030, snapshot("AIDAN HUTCHINSON"))

    assert result["ok"] is True
    assert calls == ["Aidan Hutchinson", "AIDAN HUTCHINSON"]


# --- CLI ----------------------------------------------------------------------------------------


def run_cli(*args, env=None):
    environment = dict(os.environ)
    environment.pop("DATABASE_URL", None)
    environment.update(env or {})
    return subprocess.run(
        [sys.executable, "-m", "tools.draft_class_store", *args],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
    )


def test_cli_help_exits_zero_without_a_database():
    result = run_cli("--help")

    assert result.returncode == 0, result.stderr
    assert "stage" in result.stdout and "verify" in result.stdout


def test_cli_module_import_loads_no_database_modules():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys, tools.draft_class_store; "
         "assert 'pipeline.load_save' not in sys.modules, 'load_save imported eagerly'; "
         "assert 'psycopg' not in sys.modules, 'psycopg imported eagerly'"],
        cwd=REPO_ROOT,
        env={k: v for k, v in os.environ.items() if k != "DATABASE_URL"},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr


def test_cli_stage_dry_run_prints_the_plan_and_writes_nothing(class_dir, tmp_path):
    path, _ = write_class(class_dir, 2030)
    saves = tmp_path / "saves"

    result = run_cli("stage", "--season", "2030", "--saves", str(saves), "--dry-run",
                     env={store.ENV_CLASS_DIR: str(class_dir)})

    assert result.returncode == 0, result.stderr
    assert f"source: {path}" in result.stdout
    assert f"target: {saves / 'cfb_2030.fbmod'}" in result.stdout
    assert f"sha256: {hashlib.sha256(b'CFB class bytes').hexdigest()}" in result.stdout
    assert not saves.exists()


def test_cli_stage_refuses_zero_candidates(class_dir, tmp_path):
    result = run_cli("stage", "--season", "2030", "--saves", str(tmp_path / "saves"),
                     env={store.ENV_CLASS_DIR: str(class_dir)})

    assert result.returncode != 0
    assert "no class file for season 2030" in result.stderr


def test_cli_stage_refuses_two_candidates(class_dir, tmp_path):
    write_class(class_dir, 2030)
    write_class(class_dir, 2030, payload=b"another", ext="csv")

    result = run_cli("stage", "--season", "2030", "--saves", str(tmp_path / "saves"),
                     env={store.ENV_CLASS_DIR: str(class_dir)})

    assert result.returncode != 0
    assert "2 class files for season 2030" in result.stderr


def test_cli_verify_reports_the_comparison(class_dir, tmp_path):
    write_class(class_dir, 2030, names=["Aidan Hutchinson", "Sam LaPorta"])
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(snapshot("Aidan Hutchinson", "Sam LaPorta")), encoding="utf-8")

    result = run_cli("verify", "--season", "2030", "--snapshot", str(snap),
                     env={store.ENV_CLASS_DIR: str(class_dir)})

    assert result.returncode == 0, result.stderr
    body = json.loads(result.stdout[: result.stdout.rindex("}") + 1])
    assert body["ok"] is True and body["actual_count"] == 2


def test_cli_verify_exits_nonzero_on_a_mismatch(class_dir, tmp_path):
    write_class(class_dir, 2030, names=["Aidan Hutchinson", "Sam LaPorta"])
    snap = tmp_path / "snapshot.json"
    snap.write_text(json.dumps(snapshot("Aidan Hutchinson", "Someone Else")), encoding="utf-8")

    result = run_cli("verify", "--season", "2030", "--snapshot", str(snap),
                     env={store.ENV_CLASS_DIR: str(class_dir)})

    assert result.returncode == 1
    assert "FAILED" in result.stderr
    assert "1 missing, 1 extra" in result.stderr
