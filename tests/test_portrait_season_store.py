"""Year-keyed seasonal portrait store and migration (SEASONAL_PORTRAIT_PLAN.md §2.2, §4, U1).

All tests are offline and synthetic: a `tmp_path` portrait tree through `MU_PORTRAIT_DIR`, tiny generated
PNG bytes, no database, no network and no live portrait tree.
"""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import season_review, season_store, store
from tools import portrait_slots


@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def png(color=(20, 40, 60), size=(8, 12)):
    image = Image.new("RGBA", size, (*color, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def write_base(key, *, class_season=2035, **fields):
    fields.setdefault("name", key)
    fields.setdefault("class_season", class_season)
    return store.save(key, store.new_manifest(**fields))


def snapshot(path):
    return path.read_bytes()


# --- roots, keys and seasons ----------------------------------------------------------------------
def test_roots_and_paths_follow_mu_portrait_dir(portrait_root):
    assert season_store.seasons_root() == portrait_root / "seasons"
    assert season_store.season_dir(2035) == portrait_root / "seasons" / "2035"
    assert season_store.season_dir("2035") == portrait_root / "seasons" / "2035"
    assert season_store.player_season_dir("pg1325", 2035) == portrait_root / "pg1325" / "seasons" / "2035"
    assert season_store.season_manifest_path("pg1325", 2035) == \
        portrait_root / "pg1325" / "seasons" / "2035" / "manifest.json"
    assert season_store.season_portrait_path("pg1325", 2035) == \
        portrait_root / "pg1325" / "seasons" / "2035" / "portrait.png"
    assert season_store.attempts_dir("pg1325", 2035) == \
        portrait_root / "pg1325" / "seasons" / "2035" / "attempts"
    assert season_store.attempt_dir("pg1325", 2035, 2) == \
        portrait_root / "pg1325" / "seasons" / "2035" / "attempts" / "002"
    assert season_store.plan_path(2035) == portrait_root / "seasons" / "2035" / "plan.json"
    # Path helpers never create folders.
    assert not portrait_root.exists()


@pytest.mark.parametrize("bad", [
    True, False, 0, 999, 10000, -2035, 2035.0, None, "",
    "2035.0", "2035x", "../2035", "20/35", "203 5", "02035", "0000", " 2035 /x",
])
def test_season_validation_refuses_bool_negative_non_4_digit_and_escapes(portrait_root, bad):
    with pytest.raises(ValueError):
        season_store.validate_season(bad)
    with pytest.raises(ValueError):
        season_store.season_dir(bad)
    with pytest.raises(ValueError):
        season_store.player_season_dir("pg1", bad)


def test_season_validation_accepts_ints_and_numeric_strings(portrait_root):
    assert season_store.validate_season(2035) == 2035
    assert season_store.validate_season("2035") == 2035
    assert season_store.validate_season(1000) == 1000
    assert season_store.validate_season("9999") == 9999


@pytest.mark.parametrize("bad", ["", ".", "..", "../x", "a/b", "a\\b", "seasons", None])
def test_key_validation_refuses_escaping_keys_and_reserved_seasons(portrait_root, bad):
    with pytest.raises(ValueError):
        season_store.validate_key(bad)
    with pytest.raises(ValueError):
        season_store.player_season_dir(bad, 2035)


@pytest.mark.parametrize("bad", [True, False, 0, -1, 1.5, "0", "-1", "abc", "1/2", None])
def test_attempt_number_validation_refuses_bad_numbers(portrait_root, bad):
    with pytest.raises(ValueError):
        season_store.validate_attempt_number(bad)


# --- approved season manifests --------------------------------------------------------------------
def test_new_season_manifest_defaults_and_isolated_mutable_fields(portrait_root):
    first = season_store.new_season_manifest("pg1", 2035, unknown_future={"n": 1})
    second = season_store.new_season_manifest("pg1", 2035)
    assert first["schema_version"] == 1
    assert first["kind"] == "season_portrait"
    assert first["season"] == 2035 and first["player_key"] == "pg1"
    assert first["carry_forward"] is False and first["passes"] == []
    assert first["unknown_future"] == {"n": 1}
    first["passes"].append({"kind": "hair"})
    assert second["passes"] == []
    for field in season_store.SEASON_DEFAULTS:
        assert field in first


def test_manifest_round_trip_preserves_unknown_keys_and_stamps_updated_at(portrait_root):
    key = "pg1325"
    manifest = season_store.new_season_manifest(
        key, 2035, name="Jalen Coker", position="WR", pgid=1325, person_kind="generated",
        release_eligible=True, team={"abbr": "CAR", "jersey_number": 18}, age=27, portrait_id=6001,
        approval={"eyeball": "ok", "note": "", "approved": True, "at": "2026-12-16T00:00:00Z"})
    manifest["later_unit_field"] = {"by": "U4", "n": 2}
    path = season_store.save_manifest_atomic(key, 2035, manifest)
    assert path == portrait_root / key / "seasons" / "2035" / "manifest.json"
    assert path.is_file()
    assert not list(path.parent.glob("*.tmp"))

    loaded = season_store.load_manifest(key, 2035)
    assert loaded["later_unit_field"] == {"by": "U4", "n": 2}
    assert loaded["name"] == "Jalen Coker" and loaded["team"] == {"abbr": "CAR", "jersey_number": 18}
    assert loaded["updated_at"].endswith("Z")

    # A second save fills omitted defaults from the loaded record without dropping unknown fields.
    loaded["passes"] = [{"kind": "hair", "rule": "STEP"}]
    season_store.save_manifest_atomic(key, 2035, loaded)
    assert season_store.load_manifest(key, 2035)["later_unit_field"] == {"by": "U4", "n": 2}
    assert season_store.load_manifest(key, 2035)["passes"][0]["kind"] == "hair"


def test_load_manifest_refuses_missing_corrupt_and_mismatched_manifests(portrait_root):
    with pytest.raises(FileNotFoundError):
        season_store.load_manifest("pg404", 2035)

    path = season_store.season_manifest_path("pg1", 2035)
    path.parent.mkdir(parents=True)

    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        season_store.load_manifest("pg1", 2035)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        season_store.load_manifest("pg1", 2035)

    good = season_store.new_season_manifest("pg1", 2035)
    variants = [
        {**good, "schema_version": 2},
        {**good, "kind": "other"},
        {**good, "season": 2036},
        {**good, "player_key": "pg2"},
    ]
    for variant in variants:
        path.write_text(json.dumps(variant), encoding="utf-8")
        with pytest.raises(ValueError):
            season_store.load_manifest("pg1", 2035)

    # save_manifest_atomic refuses a mismatched identity instead of relocating it.
    with pytest.raises(ValueError):
        season_store.save_manifest_atomic("pg1", 2035, {**good, "season": 2036})
    with pytest.raises(ValueError):
        season_store.save_manifest_atomic("pg1", 2035, {**good, "player_key": "pg2"})
    with pytest.raises(ValueError):
        season_store.save_manifest_atomic("pg1", 2035, {**good, "kind": "other"})


def test_iter_season_sorted_and_tolerant_of_seasons_root_and_damage(portrait_root):
    season_store.save_manifest_atomic("pg2", 2035, season_store.new_season_manifest("pg2", 2035))
    season_store.save_manifest_atomic("mu9", 2035, season_store.new_season_manifest("mu9", 2035))
    season_store.save_manifest_atomic("pg1", 2035, season_store.new_season_manifest("pg1", 2035))
    # A ledger root without a manifest.json, plus a corrupt player leader folder and another season.
    season_store.save_plan(2035, {"plan_version": 1, "players": []})
    season_store.write_run_log(2035, {"season": 2035}, utc_stamp="20261216T120000Z")
    (season_store.season_manifest_path("pg3", 2035)).parent.mkdir(parents=True)
    season_store.season_manifest_path("pg3", 2035).write_text("{bad", encoding="utf-8")
    season_store.save_manifest_atomic("pg4", 2034, season_store.new_season_manifest("pg4", 2034))

    rows = season_store.iter_season(2035)
    assert [row["player_key"] for row in rows] == ["mu9", "pg1", "pg2"]
    assert [row["player_key"] for row in season_store.iter_season(2034)] == ["pg4"]
    assert season_store.iter_season(2040) == []
    # An empty/missing tree is fine too.
    assert season_store.iter_season(2035) != []


def test_latest_approved_prior_and_approved_up_to_include_carry_forward(portrait_root):
    assert season_store.latest_approved("pg1", 2035) is None
    assert season_store.prior_approved("pg1", 2035) is None
    assert season_store.approved_up_to("pg1", 2035) is None

    for season in (2033, 2034, 2035):
        manifest = season_store.new_season_manifest("pg1", season)
        if season == 2034:
            manifest["carry_forward"] = True
        season_store.save_manifest_atomic("pg1", season, manifest)

    assert season_store.latest_approved("pg1", 2035)["season"] == 2035
    assert season_store.latest_approved("pg1", 2036) is None
    assert season_store.prior_approved("pg1", 2035)["season"] == 2034
    assert season_store.prior_approved("pg1", 2035)["carry_forward"] is True
    assert season_store.approved_up_to("pg1", 2034)["season"] == 2034
    assert season_store.prior_approved("pg1", 2033) is None


def test_record_carry_forward_copies_image_and_pointer_without_touching_prior(portrait_root):
    write_base("pg1", name="Jalen Coker")
    attempt = season_store.save_attempt("pg1", 2034, {"route": "codex"}, png((1, 2, 3)))
    prior = season_store.promote_approved("pg1", 2034, attempt["attempt"])
    prior_manifest_path = season_store.season_manifest_path("pg1", 2034)
    prior_portrait_path = season_store.season_portrait_path("pg1", 2034)
    prior_manifest_bytes = snapshot(prior_manifest_path)
    prior_image_bytes = snapshot(prior_portrait_path)

    carried = season_store.record_carry_forward("pg1", 2035, prior)
    assert carried["season"] == 2035 and carried["player_key"] == "pg1"
    assert carried["carry_forward"] is True
    assert carried["prior"]["season"] == 2034
    assert carried["prior"]["portrait_sha256"] == hashlib.sha256(prior_image_bytes).hexdigest()
    assert carried["prior"]["manifest"] == "seasons/2034/manifest.json"
    assert carried["portrait_sha256"] == prior["portrait_sha256"]
    assert carried["approval"]["approved"] is True and carried["approval"]["eyeball"] == "ok"
    assert carried["name"] == prior["name"] and carried["portrait_id"] == prior["portrait_id"]
    assert snapshot(season_store.season_portrait_path("pg1", 2035)) == prior_image_bytes
    assert season_store.latest_approved("pg1", 2035)["carry_forward"] is True
    assert season_store.prior_approved("pg1", 2036)["carry_forward"] is True

    # The prior approved year is byte-identical, and the target is not overwritten.
    assert snapshot(prior_manifest_path) == prior_manifest_bytes
    assert snapshot(prior_portrait_path) == prior_image_bytes
    with pytest.raises(FileExistsError):
        season_store.record_carry_forward("pg1", 2035, prior)
    with pytest.raises(ValueError):
        season_store.record_carry_forward("pg1", 2034, prior)


# --- attempts and promotion -----------------------------------------------------------------------
def test_attempt_numbering_writes_atomically_and_never_deletes_prior(portrait_root):
    assert season_store.next_attempt_number("pg1", 2035) == 1
    first_png = png((10, 20, 30))
    first = season_store.save_attempt("pg1", 2035, {"route": "codex", "backend": "codex",
                                                    "prompt_sha256": "a" * 64}, first_png)
    assert first["attempt"] == 1
    assert first["schema_version"] == 1 and first["kind"] == "season_attempt"
    assert first["portrait_sha256"] == hashlib.sha256(first_png).hexdigest()
    folder = portrait_root / "pg1" / "seasons" / "2035" / "attempts" / "001"
    assert (folder / "portrait.png").read_bytes() == first_png
    assert (folder / "attempt.json").is_file()
    assert not list(folder.glob("*.tmp"))
    assert season_store.next_attempt_number("pg1", 2035) == 2

    second_png = png((40, 50, 60))
    second = season_store.save_attempt("pg1", 2035, {"route": "antigravity"}, second_png)
    assert second["attempt"] == 2
    assert (folder / "portrait.png").read_bytes() == first_png
    assert season_store.next_attempt_number("pg1", 2035) == 3
    assert [a["attempt"] for a in season_store.list_attempts("pg1", 2035)] == [1, 2]
    assert season_store.load_attempt("pg1", 2035, 2)["route"] == "antigravity"
    assert season_store.latest_successful_attempt("pg1", 2035)["attempt"] == 2

    # Explicit number works, but an existing attempt is never overwritten.
    seventh = season_store.save_attempt("pg1", 2035, {}, png(), number=7)
    assert seventh["attempt"] == 7
    assert season_store.next_attempt_number("pg1", 2035) == 8
    with pytest.raises(FileExistsError):
        season_store.save_attempt("pg1", 2035, {}, png(), number=1)
    assert season_store.load_attempt("pg1", 2035, 1)["portrait_sha256"] == first["portrait_sha256"]


def test_save_attempt_validates_png_identity_and_missing_attempt(portrait_root):
    for bad in (b"", b"not a png", b"\x89PNG\r\n\x1a\n", "text"):
        with pytest.raises(ValueError):
            season_store.save_attempt("pg1", 2035, {}, bad)
    assert season_store.next_attempt_number("pg1", 2035) == 1

    with pytest.raises(ValueError):
        season_store.save_attempt("pg1", 2035, {"player_key": "pg2"}, png())
    with pytest.raises(ValueError):
        season_store.save_attempt("pg1", 2035, {"season": 2036}, png())
    with pytest.raises(ValueError):
        season_store.save_attempt("pg1", 2035, {"attempt": 3}, png(), number=2)
    with pytest.raises(FileNotFoundError):
        season_store.load_attempt("pg1", 2035, 99)
    season_store.attempt_dir("pg1", 2035, 5).mkdir(parents=True)
    season_store.attempt_dir("pg1", 2035, 5).joinpath("attempt.json").write_text("{bad", encoding="utf-8")
    assert season_store.list_attempts("pg1", 2035) == []
    assert season_store.latest_successful_attempt("pg1", 2035) is None


def test_reject_attempt_updates_attempt_only_and_prior_approved_stays_byte_identical(portrait_root):
    write_base("pg1", name="Jalen Coker", portrait_id=6001)
    (portrait_root / "pg1" / "normalized.png").write_bytes(png((1, 1, 1)))
    attempt = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png((2, 2, 2)))
    approved = season_store.promote_approved("pg1", 2035, attempt["attempt"])
    manifest_path = season_store.season_manifest_path("pg1", 2035)
    portrait_path = season_store.season_portrait_path("pg1", 2035)
    manifest_bytes, portrait_bytes = snapshot(manifest_path), snapshot(portrait_path)

    second = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png((3, 3, 3)))
    rejected = season_store.reject_attempt("pg1", 2035, second["attempt"], "mouth wrong")
    assert rejected["qa"] == {"eyeball": "reject", "note": "mouth wrong"}
    assert rejected["attempt"] == 2 and rejected["portrait_sha256"] == second["portrait_sha256"]
    assert season_store.load_attempt("pg1", 2035, 2)["qa"]["eyeball"] == "reject"

    # Approved season files are untouched by a rejected attempt; the attempt image still exists.
    assert snapshot(manifest_path) == manifest_bytes
    assert snapshot(portrait_path) == portrait_bytes
    assert season_store.load_manifest("pg1", 2035)["attempt"] == approved["attempt"]
    assert season_store.attempt_dir("pg1", 2035, 2).joinpath("portrait.png").read_bytes() == png((3, 3, 3))

    # Rejecting makes the attempt not the latest successful candidate.
    assert season_store.latest_successful_attempt("pg1", 2035)["attempt"] == 1


def test_promote_approved_writes_image_and_manifest_from_successful_attempt(portrait_root):
    write_base("pg1", name="Jalen Coker", position="WR", pgid=1325, source_kind="generated",
               portrait_id=6001, unknown_base={"keep": True})
    base_image = png((5, 5, 5))
    (portrait_root / "pg1" / "normalized.png").write_bytes(base_image)
    attempt_png = png((9, 8, 7))
    attempt = season_store.save_attempt("pg1", 2035, {
        "route": "codex", "backend": "codex",
        "team": {"abbr": "CAR", "jersey_number": 18}, "age": 27,
        "appearance_after": {"hair_texture": "coily", "age": 27},
        "plan": {"jersey": {"changed": False}},
        "passes": [{"kind": "hair", "rule": "HOLD"}],
        "prompt_sha256": "b" * 64,
    }, attempt_png)

    approved = season_store.promote_approved("pg1", 2035, 1)
    assert approved["schema_version"] == 1 and approved["kind"] == "season_portrait"
    assert approved["season"] == 2035 and approved["player_key"] == "pg1"
    assert approved["attempt"] == 1
    assert approved["portrait_sha256"] == hashlib.sha256(attempt_png).hexdigest()
    assert approved["approval"]["eyeball"] == "ok"
    assert approved["approval"]["approved"] is True
    assert approved["approval"]["at"].endswith("Z")
    assert approved["updated_at"].endswith("Z")
    assert approved["name"] == "Jalen Coker" and approved["position"] == "WR"
    assert approved["pgid"] == 1325 and approved["portrait_id"] == 6001
    assert approved["person_kind"] == "generated" and approved["release_eligible"] is True
    assert approved["base"]["sha256"] == hashlib.sha256(base_image).hexdigest()
    assert approved["base"]["path"].endswith("pg1/normalized.png")
    assert approved["base"]["source_kind"] == "generated"
    assert approved["prior"] is None and approved["carry_forward"] is False
    assert approved["team"] == {"abbr": "CAR", "jersey_number": 18}
    assert approved["plan"] == {"jersey": {"changed": False}}
    assert approved["passes"] == [{"kind": "hair", "rule": "HOLD"}]
    assert approved["prompt_sha256"] == "b" * 64
    assert season_store.season_portrait_path("pg1", 2035).read_bytes() == attempt_png
    assert not list(season_store.player_season_dir("pg1", 2035).glob("*.tmp"))
    assert season_store.load_manifest("pg1", 2035) == approved
    # The attempt and base manifest are never consumed or modified.
    assert season_store.load_attempt("pg1", 2035, 1)["portrait_sha256"] == attempt["portrait_sha256"]
    assert store.load("pg1")["portrait_id"] == 6001


def test_promote_refuses_failed_missing_rejected_and_mismatched_attempts(portrait_root):
    write_base("pg1", name="A", source_kind="generated")
    failed = season_store.save_attempt("pg1", 2035, {"error": "backend timeout"}, png())
    with pytest.raises(ValueError):
        season_store.promote_approved("pg1", 2035, failed["attempt"])

    missing_image = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png())
    season_store.attempt_dir("pg1", 2035, missing_image["attempt"]).joinpath("portrait.png").unlink()
    with pytest.raises(FileNotFoundError):
        season_store.promote_approved("pg1", 2035, missing_image["attempt"])

    rejected = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png())
    season_store.reject_attempt("pg1", 2035, rejected["attempt"], "bad")
    with pytest.raises(ValueError):
        season_store.promote_approved("pg1", 2035, rejected["attempt"])
    # A deliberate explicit re-review is allowed.
    reviewed = season_store.promote_approved(
        "pg1", 2035, rejected["attempt"],
        approval={"eyeball": "ok", "note": "re-reviewed", "approved": True})
    assert reviewed["approval"]["note"] == "re-reviewed"
    assert reviewed["attempt"] == rejected["attempt"]

    tampered = season_store.save_attempt("pg1", 2036, {"route": "codex"}, png())
    season_store.attempt_dir("pg1", 2036, tampered["attempt"]).joinpath("portrait.png").write_bytes(png((0, 0, 0)))
    with pytest.raises(ValueError):
        season_store.promote_approved("pg1", 2036, tampered["attempt"])


def test_later_season_never_edits_earlier_approved_year(portrait_root):
    write_base("pg1", name="Jalen Coker", source_kind="generated")
    first_png = png((11, 11, 11))
    first = season_store.save_attempt("pg1", 2035, {"route": "codex"}, first_png)
    season_store.promote_approved("pg1", 2035, 1)
    manifest_2035 = season_store.season_manifest_path("pg1", 2035)
    portrait_2035 = season_store.season_portrait_path("pg1", 2035)
    bank_manifest, bank_portrait = snapshot(manifest_2035), snapshot(portrait_2035)

    second_png = png((22, 22, 22))
    second = season_store.save_attempt("pg1", 2036, {"route": "codex"}, second_png)
    season_store.reject_attempt("pg1", 2036, second["attempt"], "wrong")
    assert snapshot(manifest_2035) == bank_manifest
    assert snapshot(portrait_2035) == bank_portrait

    approved_2036 = season_store.promote_approved("pg1", 2036, second["attempt"],
                                                  approval={"eyeball": "ok", "approved": True})
    assert approved_2036["prior"]["season"] == 2035
    assert approved_2036["prior"]["portrait_sha256"] == hashlib.sha256(first_png).hexdigest()
    assert approved_2036["prior"]["manifest"] == "seasons/2035/manifest.json"
    assert snapshot(manifest_2035) == bank_manifest
    assert snapshot(portrait_2035) == bank_portrait

    # A later season depending on 2035 (prior.season == 2035) blocks replacing the 2035 year.
    manifest_2036 = season_store.season_manifest_path("pg1", 2036)
    bank_2036_manifest = snapshot(manifest_2036)
    retry_2035 = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png((33, 33, 33)))
    assert retry_2035["attempt"] == 2  # attempts are numbered per player-season
    with pytest.raises(FileExistsError):
        season_store.promote_approved(
            "pg1", 2035, retry_2035["attempt"],
            approval={"eyeball": "ok", "note": "re-review", "approved": True})
    with pytest.raises(ValueError):
        season_store.promote_approved(
            "pg1", 2035, retry_2035["attempt"],
            approval={"eyeball": "ok", "note": "re-review", "approved": True},
            replace_approved=True)
    assert snapshot(manifest_2036) == bank_2036_manifest
    assert snapshot(manifest_2035) == bank_manifest
    assert snapshot(portrait_2035) == bank_portrait
    assert first is not None and second is not None


# --- season ledger: plan and run logs -------------------------------------------------------------
def test_save_plan_refuses_overwrite_and_force_records_new_replan(portrait_root):
    plan = {"plan_version": 1, "config_hash": "abc123",
            "players": [{"player_key": "pg1", "seed": 42}]}
    saved = season_store.save_plan(2035, plan)
    path = portrait_root / "seasons" / "2035" / "plan.json"
    assert path.is_file()
    assert saved["season"] == 2035 and saved["plan_version"] == 1
    assert saved["plan_id"] and saved["created_at"].endswith("Z") and saved["updated_at"].endswith("Z")
    assert season_store.load_plan(2035) == saved
    original_bytes = path.read_bytes()

    with pytest.raises(FileExistsError):
        season_store.save_plan(2035, {**plan, "players": []})
    assert path.read_bytes() == original_bytes

    replanned = season_store.save_plan(
        2035, {**plan, "players": [{"player_key": "pg1", "seed": 43}], "replan_reason": "trade"},
        force=True)
    assert replanned["plan_id"] != saved["plan_id"]
    assert replanned["replan"]["count"] == 2
    assert replanned["replan"]["previous_plan_id"] == saved["plan_id"]
    assert replanned["replan"]["previous_plan_sha256"] == hashlib.sha256(original_bytes).hexdigest()
    assert replanned["replan"]["reason"] == "trade"
    assert replanned["created_at"] == saved["created_at"]
    assert season_store.load_plan(2035)["plan_id"] == replanned["plan_id"]
    second_bytes = path.read_bytes()

    third = season_store.save_plan(2035, plan, force=True)
    assert third["plan_id"] not in {saved["plan_id"], replanned["plan_id"]}
    assert third["replan"]["count"] == 3
    assert third["replan"]["previous_plan_sha256"] == hashlib.sha256(second_bytes).hexdigest()

    with pytest.raises(ValueError):
        season_store.save_plan(2036, {"season": 2035})


def test_load_plan_refuses_missing_corrupt_and_mismatched(portrait_root):
    with pytest.raises(FileNotFoundError):
        season_store.load_plan(2035)
    path = season_store.plan_path(2035)
    path.parent.mkdir(parents=True)
    path.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError):
        season_store.load_plan(2035)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        season_store.load_plan(2035)
    path.write_text(json.dumps({"season": 2036}), encoding="utf-8")
    with pytest.raises(ValueError):
        season_store.load_plan(2035)


def test_write_and_list_run_logs(portrait_root):
    assert season_store.list_run_logs(2035) == []
    path = season_store.write_run_log(2035, {"season": 2035, "ran": 2, "failed": 0},
                                      utc_stamp="20261216T120000Z")
    assert path == portrait_root / "seasons" / "2035" / "run_20261216T120000Z.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"season": 2035, "ran": 2, "failed": 0}
    assert not list(path.parent.glob("*.tmp"))

    stamp = datetime(2026, 12, 16, 13, 30, 5, tzinfo=timezone.utc)
    second = season_store.write_run_log(2035, {"season": 2035, "ran": 1}, utc_stamp=stamp)
    assert second.name == "run_20261216T133005Z.json"
    earlier = season_store.write_run_log(2035, {"season": 2035}, utc_stamp="20261216T090000Z")
    logs = season_store.list_run_logs(2035)
    assert logs == [earlier, path, second]
    assert season_store.list_run_logs(2036) == []

    for bad in ("", "../x", "a/b", "a\\b", "..", None, 123):
        with pytest.raises(ValueError):
            season_store.write_run_log(2035, {}, utc_stamp=bad)
    with pytest.raises(ValueError):
        season_store.write_run_log(2035, {"season": 2036}, utc_stamp="20261216T120000Z")


# --- immutable base reference ---------------------------------------------------------------------
def test_base_reference_selects_normalized_then_approved_portrait_then_source(portrait_root):
    folder = portrait_root / "pg1"
    folder.mkdir(parents=True)

    assert season_store.base_reference("pg1") == {
        "player_key": "pg1",
        "path": None,
        "sha256": None,
        "source_kind": None,
        "available": False,
        "reason": "needs_base",
    }

    source_bytes = png((1, 2, 3))
    source_path = folder / "source.png"
    source_path.write_bytes(source_bytes)
    from_source = season_store.base_reference("pg1")
    assert from_source["available"] is True
    assert from_source["image_kind"] == "source"
    assert from_source["source_kind"] == "photo"
    assert Path(from_source["path"]).resolve() == source_path.resolve()
    assert from_source["sha256"] == hashlib.sha256(source_bytes).hexdigest()
    assert source_path.read_bytes() == source_bytes

    # An unapproved entry portrait never becomes the base; source.* still wins.
    portrait_bytes = png((4, 5, 6))
    (folder / "portrait.png").write_bytes(portrait_bytes)
    write_base("pg1", name="Jalen", source_kind="generated", qa={"eyeball": None, "note": ""},
               approved=False)
    assert season_store.base_reference("pg1")["image_kind"] == "source"

    # Entry-approved portrait (approved True) becomes the base.
    write_base("pg1", name="Jalen", source_kind="generated", approved=True)
    from_portrait = season_store.base_reference("pg1")
    assert from_portrait["image_kind"] == "entry_portrait"
    assert from_portrait["source_kind"] == "generated"
    assert from_portrait["sha256"] == hashlib.sha256(portrait_bytes).hexdigest()

    # qa.eyeball == "ok" is also entry-approved.
    write_base("pg1", name="Jalen", source_kind="generated", qa={"eyeball": "ok", "note": ""})
    assert season_store.base_reference("pg1")["image_kind"] == "entry_portrait"

    # normalized.png wins over everything.
    normalized_bytes = png((7, 8, 9))
    normalized_path = folder / "normalized.png"
    normalized_path.write_bytes(normalized_bytes)
    from_normalized = season_store.base_reference("pg1")
    assert from_normalized["image_kind"] == "normalized"
    assert from_normalized["sha256"] == hashlib.sha256(normalized_bytes).hexdigest()
    assert Path(from_normalized["path"]).name == "normalized.png"
    assert source_path.read_bytes() == source_bytes


def test_base_sha256_base_manifest_tolerance_and_no_mutation(portrait_root):
    folder = portrait_root / "pg2"
    folder.mkdir(parents=True)
    image = folder / "source.png"
    data = png((2, 3, 4))
    image.write_bytes(data)
    assert season_store.base_sha256(image) == hashlib.sha256(data).hexdigest()
    assert season_store.base_sha256(str(image)) == hashlib.sha256(data).hexdigest()
    with pytest.raises(FileNotFoundError):
        season_store.base_sha256(folder / "missing.png")

    assert season_store.base_manifest("pg404") == {}
    folder.joinpath("manifest.json").write_text("{bad", encoding="utf-8")
    assert season_store.base_manifest("pg2") == {}

    write_base("pg2", name="Player Two", source_kind="generated", extra_base={"keep": 1})
    manifest = season_store.base_manifest("pg2")
    assert manifest["name"] == "Player Two" and manifest["extra_base"] == {"keep": 1}
    before = snapshot(folder / "manifest.json")
    season_store.base_reference("pg2")
    assert snapshot(folder / "manifest.json") == before
    assert image.read_bytes() == data


# --- appearance_state_v1 migration and release eligibility ---------------------------------------
def test_get_and_migrate_appearance_state_previews_then_writes_only_state(portrait_root):
    state = {
        "hair_texture": "coily", "hair_length": "short", "hair_style": "short locs",
        "hair_color": "black", "facial_hair": "short trimmed beard",
        "jewelry": ["thin silver chain"], "age": 27, "unknown_future": {"seed": 7},
    }
    assert season_store.get_appearance_state("pg404") is None
    write_base("pg1", name="Jalen Coker", portrait_id=6001, passes=[{"kind": "base"}],
               qa={"eyeball": "ok", "note": "kept"}, unknown_base={"keep": True})
    base_image = png((7, 7, 7))
    normalized = portrait_root / "pg1" / "normalized.png"
    normalized.write_bytes(base_image)
    manifest_path = store.manifest_path("pg1")
    before_bytes = snapshot(manifest_path)
    assert season_store.get_appearance_state("pg1") is None

    preview = season_store.migrate_appearance_state("pg1", state)
    assert preview["write"] is False and preview["written"] is False
    assert preview["changed"] is True
    assert preview["appearance_state_v1"] == state
    assert snapshot(manifest_path) == before_bytes
    assert season_store.get_appearance_state("pg1") is None

    written = season_store.migrate_appearance_state("pg1", state, write=True)
    assert written["changed"] is True and written["written"] is True
    assert snapshot(normalized) == base_image
    manifest = store.load("pg1")
    assert manifest["appearance_state_v1"] == state
    assert manifest["portrait_id"] == 6001
    assert manifest["name"] == "Jalen Coker"
    assert manifest["passes"] == [{"kind": "base"}]
    assert manifest["qa"] == {"eyeball": "ok", "note": "kept"}
    assert manifest["unknown_base"] == {"keep": True}
    assert season_store.get_appearance_state("pg1") == state

    # Idempotent write: same state writes nothing.
    after_bytes = snapshot(manifest_path)
    again = season_store.migrate_appearance_state("pg1", state, write=True)
    assert again["written"] is False and again["changed"] is False
    assert snapshot(manifest_path) == after_bytes

    with pytest.raises(FileNotFoundError):
        season_store.migrate_appearance_state("pg404", state)


@pytest.mark.parametrize("bad", [
    [], "state", {}, None,
    {"jewelry": "thin chain"},
    {"jewelry": [1]},
    {"age": True},
    {"age": -1},
    {"age": "27"},
    {"schema_version": 2},
    {"hair_texture": ""},
    {"age_up_done": "yes"},
])
def test_migrate_appearance_state_refuses_bad_shapes_without_writing(portrait_root, bad):
    write_base("pg1", name="Jalen", portrait_id=6001)
    manifest_path = store.manifest_path("pg1")
    before_bytes = snapshot(manifest_path)
    with pytest.raises(ValueError):
        season_store.migrate_appearance_state("pg1", bad, write=True)
    assert snapshot(manifest_path) == before_bytes


def test_migrate_all_and_iter_manifest_keys(portrait_root):
    write_base("pg1", name="One", portrait_id=6001)
    write_base("pg2", name="Two", portrait_id=6002)
    season_store.save_plan(2035, {"plan_version": 1, "players": []})
    (portrait_root / "orphan").mkdir()
    (portrait_root / "orphan" / "source.png").write_bytes(png())
    assert season_store.iter_manifest_keys() == ["pg1", "pg2"]

    states = {
        "pg1": {"hair_texture": "coily", "jewelry": ["thin chain"], "age": 25},
        "pg2": {"hair_texture": "straight", "jewelry": [], "age": 24},
    }
    pg1_before = snapshot(store.manifest_path("pg1"))
    preview = season_store.migrate_all(states)
    assert preview["write"] is False
    assert preview["keys"] == ["pg1", "pg2"]
    assert preview["migrated"] == ["pg1", "pg2"] and preview["written"] == []
    assert preview["missing_state"] == []
    assert snapshot(store.manifest_path("pg1")) == pg1_before

    written = season_store.migrate_all(states, write=True)
    assert written["written"] == ["pg1", "pg2"]
    assert season_store.get_appearance_state("pg1") == states["pg1"]
    assert season_store.get_appearance_state("pg2") == states["pg2"]
    assert store.load("pg1")["portrait_id"] == 6001
    assert store.load("pg2")["portrait_id"] == 6002

    # Existing states are re-adopted when no new states are supplied; missing ones are reported.
    existing = season_store.migrate_all(write=True)
    assert existing["migrated"] == ["pg1", "pg2"]
    assert existing["written"] == []
    write_base("pg3", name="Three", portrait_id=6003)
    partial = season_store.migrate_all(keys=["pg1", "pg3"], write=True)
    assert partial["missing_state"] == ["pg3"]
    assert partial["migrated"] == ["pg1"]
    assert season_store.get_appearance_state("pg3") is None

    # Callable builder also works.
    called = []

    def builder(key):
        called.append(key)
        return {"hair_texture": "wavy", "age": 23}

    callable_report = season_store.migrate_all(builder, keys=["pg3"], write=True)
    assert called == ["pg3"]
    assert callable_report["written"] == ["pg3"]
    assert season_store.get_appearance_state("pg3") == {"hair_texture": "wavy", "age": 23}


def test_release_eligibility_per_person_kind(portrait_root):
    for kind in ("canonical_cast", "generated", "cfb_fictional"):
        assert season_store.release_eligibility(kind) is True
    for kind in ("real_photo", "real_veteran"):
        assert season_store.release_eligibility(kind) is False
    for bad in ("unknown", "", None, "real", 5):
        with pytest.raises(ValueError):
            season_store.release_eligibility(bad)


# --- compatibility with the existing base tools ---------------------------------------------------
def test_existing_store_and_slot_tools_ignore_seasonal_folders(portrait_root):
    write_base("pg1", class_season=2035, name="Base One", portrait_id=6001)
    write_base("pg2", class_season=2035, name="Base Two", portrait_id=6002)
    write_base("pg9", class_season=2034, name="Other Class", portrait_id=6009)

    # Seasonal layers, attempts and ledger records under the same root.
    attempt = season_store.save_attempt("pg1", 2035, {"route": "codex"}, png((1, 2, 3)))
    approved = season_store.promote_approved("pg1", 2035, attempt["attempt"])
    approved["portrait_id"] = 9999  # deliberately different to catch false-positive ID scans
    season_store.save_manifest_atomic("pg1", 2035, approved)
    season_store.save_attempt("pg1", 2035, {"route": "codex"}, png((3, 2, 1)))
    season_store.save_manifest_atomic("pg2", 2035, season_store.new_season_manifest(
        "pg2", 2035, portrait_id=8888, name="Season Two"))
    season_store.save_plan(2035, {"plan_version": 1, "players": []})
    season_store.write_run_log(2035, {"season": 2035}, utc_stamp="20261216T120000Z")
    # A player-shaped folder with only seasonal data and no root manifest.
    season_store.save_manifest_atomic("ghost", 2035, season_store.new_season_manifest(
        "ghost", 2035, portrait_id=7777))

    rows = store.iter_class(2035)
    assert [row["player_key"] for row in rows] == ["pg1", "pg2"]
    assert [row["name"] for row in rows] == ["Base One", "Base Two"]
    assert store.keys(2035) == ["pg1", "pg2"]
    assert [row["player_key"] for row in store.iter_class(2034)] == ["pg9"]

    owners = portrait_slots.stored_portrait_owners()
    assert set(owners) == {6001, 6002, 6009}
    assert portrait_slots.stored_portrait_ids() == {6001, 6002, 6009}
    assert owners[6001] == {"pg1"}


def test_empty_tree_with_only_seasons_root_is_tolerated(portrait_root):
    season_store.season_dir(2035).mkdir(parents=True)
    assert store.iter_class(2035) == []
    assert store.keys(2035) == []
    assert portrait_slots.stored_portrait_ids() == set()
    assert season_store.iter_season(2035) == []
    assert season_store.iter_manifest_keys() == []
    assert season_store.list_run_logs(2035) == []


# --- audit-c5 F2: approved years are immutable (re-promotion refused; explicit supersede archives) --
def test_promote_refuses_re_promotion_and_explicit_replace_archives_superseded(portrait_root):
    write_base("pg9", name="X", source_kind="generated", portrait_id=6001)
    a1 = season_store.save_attempt("pg9", 2035, {"route": "codex"}, png((10, 10, 10)))
    first = season_store.promote_approved("pg9", 2035, a1["attempt"])
    image1_path = season_store.season_portrait_path("pg9", 2035)
    image1 = image1_path.read_bytes()
    manifest1_path = season_store.season_manifest_path("pg9", 2035)
    manifest1_bytes = manifest1_path.read_bytes()

    a2 = season_store.save_attempt("pg9", 2035, {"route": "codex"}, png((200, 0, 0)))
    with pytest.raises(FileExistsError):
        season_store.promote_approved("pg9", 2035, a2["attempt"])
    with pytest.raises(FileExistsError):
        season_review.mark_attempt(2035, "pg9", "ok", attempt=a2["attempt"])
    assert image1_path.read_bytes() == image1
    assert manifest1_path.read_bytes() == manifest1_bytes

    # Explicit replace archives the old approved manifest/image and records supersedes.
    second = season_store.promote_approved(
        "pg9", 2035, a2["attempt"],
        approval={"eyeball": "ok", "note": "deliberate re-review", "approved": True},
        replace_approved=True)
    image2 = image1_path.read_bytes()
    assert image2 == png((200, 0, 0)) and second["attempt"] == a2["attempt"]
    assert second["supersedes"]["attempt"] == a1["attempt"]
    assert second["supersedes"]["portrait_sha256"] == hashlib.sha256(image1).hexdigest()
    superseded = season_store.player_season_dir("pg9", 2035) / "superseded" / "001"
    assert (superseded / "manifest.json").read_bytes() == manifest1_bytes
    assert (superseded / "portrait.png").read_bytes() == image1
    assert season_store.load_manifest("pg9", 2035)["attempt"] == a2["attempt"]

    # A second explicit replacement archives under 002.
    a3 = season_store.save_attempt("pg9", 2035, {"route": "codex"}, png((0, 200, 0)))
    third = season_store.promote_approved("pg9", 2035, a3["attempt"], replace_approved=True)
    assert third["supersedes"]["attempt"] == a2["attempt"]
    assert (season_store.player_season_dir("pg9", 2035) / "superseded" / "002" /
            "portrait.png").read_bytes() == image2

    # A later season carrying forward from 2035 refuses replacement even with replace_approved.
    carried = season_store.record_carry_forward("pg9", 2036, third)
    assert carried["prior"]["season"] == 2035
    a4 = season_store.save_attempt("pg9", 2035, {"route": "codex"}, png((1, 2, 3)))
    with pytest.raises(FileExistsError):
        season_store.promote_approved("pg9", 2035, a4["attempt"])
    with pytest.raises(ValueError):
        season_store.promote_approved("pg9", 2035, a4["attempt"], replace_approved=True)
    assert image1_path.read_bytes() == png((0, 200, 0))


# --- audit-c5 N-6: retry after a crashed replace records the true manifest sha, no mismatched pair --
def test_retry_after_crash_archives_manifest_only_and_records_true_supersedes_sha(portrait_root, monkeypatch):
    write_base("pg9", name="X", source_kind="generated", portrait_id=6001)
    a1 = season_store.save_attempt("pg9", 2035, {"route": "comfyui"}, png((10, 10, 10)))
    first = season_store.promote_approved("pg9", 2035, a1["attempt"])
    original_manifest_sha = first["portrait_sha256"]
    original_image = season_store.season_portrait_path("pg9", 2035).read_bytes()
    a2 = season_store.save_attempt("pg9", 2035, {"route": "comfyui"}, png((200, 0, 0)))

    real_save = season_store.save_manifest_atomic
    calls = {"n": 0}

    def crash_once(key, season, manifest):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash between image and manifest writes")
        return real_save(key, season, manifest)

    monkeypatch.setattr(season_store, "save_manifest_atomic", crash_once)
    with pytest.raises(RuntimeError):
        season_store.promote_approved("pg9", 2035, a2["attempt"], replace_approved=True)
    # The crash leaves the new image on disk under the old manifest (sha mismatch; fails closed).
    assert season_store.season_portrait_path("pg9", 2035).read_bytes() == png((200, 0, 0))
    assert season_store.load_manifest("pg9", 2035)["portrait_sha256"] == original_manifest_sha

    retried = season_store.promote_approved("pg9", 2035, a2["attempt"], replace_approved=True)
    assert retried["portrait_sha256"] == hashlib.sha256(png((200, 0, 0))).hexdigest()
    assert retried["supersedes"]["portrait_sha256"] == original_manifest_sha
    assert retried["supersedes"]["recovered_partial_replace"] is True
    assert retried["supersedes"]["superseded"].endswith("superseded/002")
    archive2 = season_store.player_season_dir("pg9", 2035) / "superseded" / "002"
    assert (archive2 / "manifest.json").is_file()
    assert not (archive2 / "portrait.png").exists()  # mismatched half-written image not archived
    # The original true pair is still safe in archive 001.
    archive1 = season_store.player_season_dir("pg9", 2035) / "superseded" / "001"
    assert (archive1 / "portrait.png").read_bytes() == original_image
