"""Offline synthetic tests for the seasonal portrait runner, review sheet and CLI
(SEASONAL_PORTRAIT_PLAN.md §2.2, §2.7, §4, U4).

Everything is synthetic under ``tmp_path`` via ``MU_PORTRAIT_DIR``: tiny Pillow PNGs, dict
snapshots, fake command scripts returning PNGs. No live DB, network, paid API, GPU, pack build or
install is touched.
"""
from __future__ import annotations

import ast
import base64
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import season_backends
from headshots.portraits import season_context
from headshots.portraits import season_policy
from headshots.portraits import season_prompts
from headshots.portraits import season_review
from headshots.portraits import season_runner
from headshots.portraits import season_store
from headshots.portraits import store
from tools import portrait_season as cli

REPO_ROOT = Path(__file__).resolve().parents[1]
FAST_HAIR_CONFIG = {
    "p_hair_change": 1.0,
    "p_facial_hair": 0.0,
    "p_jewelry_reroll": 0.0,
    "no_jewelry": True,
}
UNCHANGED_CONFIG = {
    "p_hair_change": 0.0,
    "p_facial_hair": 0.0,
    "p_jewelry_reroll": 0.0,
}
CLEAN_STATE = {
    "hair_texture": "straight",
    "hair_length": "short",
    "hair_style": "a short crew cut",
    "hair_color": "black",
    "facial_hair": "clean",
    "jewelry": [],
    "age": 27,
    "hairline": "normal",
    "age_up_done": False,
}


@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    donor_root = tmp_path / "donors"
    for team in ("CAR", "PHI"):
        folder = donor_root / team
        folder.mkdir(parents=True, exist_ok=True)
        for tier in ("tier1_speed", "tier2_skill", "tier3_power", "tier4_edge", "tier5_lineman"):
            (folder / f"{tier}_base.png").write_bytes(png((90, 60, 30)))
    monkeypatch.setenv("MU_DONOR_DIR", str(donor_root))
    return root


def png(color=(20, 40, 60), size=(8, 12)) -> bytes:
    image = Image.new("RGBA", size, (*color, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def write_base(key: str, *, base_image: bytes | None = None, with_image: bool = True, **fields) -> None:
    fields.setdefault("name", key)
    fields.setdefault("class_season", 2035)
    store.save(key, store.new_manifest(**fields))
    folder = store.portrait_dir(key)
    folder.mkdir(parents=True, exist_ok=True)
    if with_image:
        (folder / "normalized.png").write_bytes(base_image or png((5, 5, 5)))


def player(pgid=1325, *, name="Jalen Coker", position="WR", team="CAR", jersey=18, age=27,
           overall=84, popularity=58, person_kind="generated", portrait_id=6001, **extra):
    data = {
        "pgid": pgid,
        "name": name,
        "position": position,
        "team": team,
        "jersey": jersey,
        "age": age,
        "overall": overall,
        "popularity": popularity,
        "status": "Signed",
        "person_kind": person_kind,
        "appearance": {"portrait_id": portrait_id},
    }
    data.update(extra)
    return data


def snapshot_file(tmp_path: Path, players: list[dict], name: str = "snapshot.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({
        "players": players,
        "teams": [{"team_index": 0, "abbr": "CAR"}, {"team_index": 1, "abbr": "PHI"}],
        "meta": {"reader_version": 9},
    }), encoding="utf-8")
    return path


def contexts_for(players: list[dict], season: int = 2035):
    snap = {"players": players,
            "teams": [{"team_index": 0, "abbr": "CAR"}, {"team_index": 1, "abbr": "PHI"}]}
    return season_context.build_contexts(snap, season=season)


def make_plan(players, season=2035, config=None, **kwargs):
    return season_runner.build_season_plan(
        season, contexts_for(players, season), config=config if config is not None else FAST_HAIR_CONFIG,
        **kwargs)


def approve_attempt(key: str, season: int, image: bytes, *, team="CAR", number=18, age=27,
                    appearance=None, route="codex") -> dict:
    payload = {
        "route": route,
        "backend": route,
        "model": route,
        "team": {"abbr": team, "jersey_number": number},
        "age": age,
        "appearance_before": dict(CLEAN_STATE),
        "appearance_after": dict(appearance or {**CLEAN_STATE, "age": age}),
        "plan": {"jersey": {"changed": False}},
        "passes": [{"kind": "hair", "rule": "HOLD"}],
    }
    attempt = season_store.save_attempt(key, season, payload, image)
    return season_store.promote_approved(key, season, attempt["attempt"])


def write_fake_antigravity_script(tmp_path: Path, *, image: bytes | None = None,
                                  fail: bool = False) -> Path:
    path = tmp_path / "fake_agy.py"
    if fail:
        path.write_text("import sys\nsys.stderr.write('boom')\nsys.exit(3)\n", encoding="utf-8")
        return path
    encoded = base64.b64encode(image or png((77, 66, 55))).decode("ascii")
    path.write_text(
        "import base64, os, pathlib\n"
        f"data = base64.b64decode({encoded!r})\n"
        "out = pathlib.Path(os.environ.get('MU_PORTRAIT_OUTPUT_PATH') or "
        "(pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'out.png'))\n"
        "out.write_bytes(data)\n",
        encoding="utf-8",
    )
    return path


def antigravity_config(tmp_path: Path, script: Path) -> dict:
    return {
        "command": [sys.executable, str(script)],
        "out_dir": str(tmp_path / "agy_out"),
        "timeout": 10,
        "poll": 0.05,
    }


def file_snapshot(path: Path) -> bytes:
    return path.read_bytes()


def tree_files(root: Path) -> set[str]:
    if not root.exists():
        return set()
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


# --- plan ----------------------------------------------------------------------------------------
def test_plan_dry_run_writes_nothing_and_records_flags_and_shape(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001, source_kind="generated")
    players = [
        player(1325, name="Jalen Coker", phase="prospect"),
        player(2000, name="No Base", portrait_id=None),
    ]
    before = tree_files(portrait_root)
    plan = make_plan(players, dry_run=True)
    assert tree_files(portrait_root) == before
    assert not season_store.season_dir(2035).exists()
    assert season_store.plan_path(2035).is_file() is False

    assert plan["schema_version"] == 1 and plan["kind"] == "season_plan"
    assert plan["season"] == 2035
    assert plan["plan_version"] == season_policy.PLAN_VERSION
    assert plan["plan_id"].startswith("plan-2035-")
    assert plan["config_hash"] == season_policy.config_hash(FAST_HAIR_CONFIG)
    assert plan["route_order"] == list(season_policy.ROUTE_ORDER)
    assert plan["created_at"].endswith("Z")
    assert plan["counts"]["planned"] == 2
    assert plan["counts"]["needs_base"] == 1

    records = {rec["player_key"]: rec for rec in plan["players"]}
    first = records["pg1325"]
    assert first["seed"] == season_policy.player_seed(2035, "pg1325", FAST_HAIR_CONFIG)
    assert first["context_hash"] and len(first["context_hash"]) == 64
    assert first["needs_base"] is False and first["blocked"] is False
    assert first["eligible"] is True and first["needs_pgid"] is False
    assert first["appearance_before"] and first["appearance_after"]
    assert first["passes"] and first["prompts"]
    assert len(first["rendered_prompts"]) == len(first["passes"])
    assert first["passes"][0]["kind"] == "hair"
    assert first["rendered_prompts"][0]["prompt_sha256"] == \
        season_prompts.prompt_sha256(first["rendered_prompts"][0]["prompt"])
    assert first["plan_hash"] and len(first["plan_hash"]) == 64

    second = records["pg2000"]
    assert second["needs_base"] is True and second["eligible"] is False
    assert second["blocked"] is False
    assert second["needs_pgid"] is False  # pgid is present; only the base image is missing

    # only/limit/unknown filtering happens before any write.
    only_plan = make_plan(players, only=["pg1325"], dry_run=True)
    assert [rec["player_key"] for rec in only_plan["players"]] == ["pg1325"]
    limited = make_plan(players, limit=1, dry_run=True)
    assert [rec["player_key"] for rec in limited["players"]] == ["pg1325"]
    with pytest.raises(season_runner.SeasonRunnerError):
        make_plan(players, only=["pg404"], dry_run=True)
    with pytest.raises(season_runner.SeasonRunnerError):
        make_plan(players, limit=-1, dry_run=True)
    assert tree_files(portrait_root) == before


def test_plan_blocked_player_missing_team_records_needs_pgid_and_blocked(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    write_base("mu99", name="No Team", pgid=None, portrait_id=None)
    players = [
        player(1325, name="Jalen Coker"),
        {"player_id": 99, "name": "No Team", "position": "QB", "age": 24},  # no team/jersey/pgid
    ]
    plan = make_plan(players, dry_run=True)
    records = {rec["player_key"]: rec for rec in plan["players"]}
    blocked = records["mu99"]
    assert blocked["blocked"] is True
    assert blocked["needs_pgid"] is True
    assert blocked["eligible"] is False
    assert blocked["passes"] == [] and blocked["rendered_prompts"] == []
    assert plan["counts"]["blocked"] == 1 and plan["counts"]["needs_pgid"] == 1


def test_plan_saved_once_refuses_overwrite_and_force_replan_new_plan_id(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    players = [player(1325, name="Jalen Coker")]
    first = make_plan(players)
    plan_file = season_store.plan_path(2035)
    assert plan_file.is_file()
    first_bytes = file_snapshot(plan_file)
    assert first["plan_id"] == season_store.load_plan(2035)["plan_id"]

    with pytest.raises(FileExistsError):
        make_plan(players)
    assert file_snapshot(plan_file) == first_bytes

    with pytest.raises(season_runner.SeasonRunnerError):
        make_plan(players, force=True, replan_reason="   ")
    assert file_snapshot(plan_file) == first_bytes

    replanned = make_plan(players, force=True, replan_reason="fix config after review")
    assert replanned["plan_id"] != first["plan_id"]
    assert replanned["replan"]["previous_plan_id"] == first["plan_id"]
    assert replanned["replan"]["previous_plan_sha256"] == hashlib.sha256(first_bytes).hexdigest()
    assert replanned["replan"]["reason"] == "fix config after review"
    assert replanned["replan_reason"] == "fix config after review"
    assert replanned["replan"]["count"] == 2
    assert season_store.load_plan(2035)["plan_id"] == replanned["plan_id"]

    # A different config produces a different plan id and content hash.
    other = make_plan(
        players,
        config={**FAST_HAIR_CONFIG, "p_hair_change": 0.0},
        force=True, replan_reason="freeze hair",
    )
    assert other["plan_id"] != replanned["plan_id"]
    assert other["config_hash"] != replanned["config_hash"]


def test_plan_refuses_paid_route_order_before_writing(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    with pytest.raises(season_backends.SeasonBackendError):
        make_plan([player(1325)], route_order="openai,codex")
    assert not season_store.plan_path(2035).exists()


# --- run -----------------------------------------------------------------------------------------
def test_run_dry_run_calls_no_backend_and_writes_nothing(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    plan = make_plan([player(1325)])
    plan_file = season_store.plan_path(2035)
    plan_bytes = file_snapshot(plan_file)
    calls: list = []

    report = season_runner.run_season(
        2035, dry_run=True, generate=lambda request: calls.append(request) or png())
    assert calls == []
    assert report["dry_run"] is True and report["run_log"] is None
    assert report["counts"]["planned"] == 1
    assert report["counts"]["ran"] == 0 and report["counts"]["failed"] == 0
    assert report["results"][0]["status"] == season_runner.STATUS_PLANNED
    assert report["approved_written"] is False
    assert not season_store.attempts_dir("pg1325", 2035).exists()
    assert season_store.list_run_logs(2035) == []
    assert file_snapshot(plan_file) == plan_bytes
    assert season_store.latest_approved("pg1325", 2035) is None


def test_run_writes_attempt_provenance_and_never_approves(portrait_root):
    base_png = png((5, 5, 5))
    write_base("pg1325", name="Jalen Coker", position="WR", pgid=1325, portrait_id=6001,
               source_kind="generated", base_image=base_png)
    base_manifest_bytes = file_snapshot(store.manifest_path("pg1325"))
    make_plan([player(1325)])
    output_png = png((9, 8, 7))
    calls: list = []

    def fake_generate(request):
        calls.append(request)
        return output_png

    report = season_runner.run_season(2035, generate=fake_generate)
    assert len(calls) == 1
    request = calls[0]
    assert isinstance(request, season_backends.PortraitRequest)
    assert request.kind == "hair"
    assert "{" not in request.prompt and "}" not in request.prompt
    assert request.ref_images and request.ref_images[0] == base_png
    assert request.size == (896, 1152)
    assert report["counts"]["ran"] == 1 and report["counts"]["failed"] == 0
    assert report["approved_written"] is False
    assert report["results"][0]["status"] == season_runner.STATUS_RAN

    attempt = season_store.load_attempt("pg1325", 2035, 1)
    image_path = season_store.attempt_dir("pg1325", 2035, 1) / "portrait.png"
    assert image_path.read_bytes() == output_png
    assert attempt["portrait_sha256"] == hashlib.sha256(output_png).hexdigest()
    assert attempt["route"] == "comfyui" and attempt["backend"] == "comfyui"
    assert attempt["model"] and attempt["seed"] is not None
    record = season_store.load_plan(2035)["players"][0]
    assert attempt["seed"] == record["seed"]
    assert attempt["prompt_sha256"] == season_prompts.prompt_sha256(request.prompt)
    assert attempt["plan_hash"] == record["plan_hash"]
    assert attempt["plan_id"] == season_store.load_plan(2035)["plan_id"]
    assert attempt["config_hash"] == record["config_hash"]
    assert attempt["qa"] == {"eyeball": None, "note": ""}
    assert attempt["error"] is None
    assert attempt.get("approved") is not True
    assert attempt["team"] == {"abbr": "CAR", "jersey_number": 18}
    assert attempt["age"] == 27 and attempt["portrait_id"] == 6001
    assert attempt["appearance_before"] and attempt["appearance_after"]
    assert attempt["passes"] and len(attempt["passes"]) == 1
    prov = attempt["passes"][0]
    for field in ("kind", "rule", "route", "backend", "model", "prompt_sha256", "seed",
                  "sha256", "config_sha256", "ref_image_sha256"):
        assert field in prov, field
    assert prov["kind"] == "hair" and prov["sha256"] == hashlib.sha256(output_png).hexdigest()
    assert prov["prompt_sha256"] == season_prompts.prompt_sha256(request.prompt)
    assert prov["config_sha256"] and prov["ref_image_sha256"]

    # Never approved, never changes portrait_id, never touches the base manifest.
    assert season_store.latest_approved("pg1325", 2035) is None
    assert not season_store.season_portrait_path("pg1325", 2035).exists()
    assert not season_store.season_manifest_path("pg1325", 2035).exists()
    assert store.load("pg1325")["portrait_id"] == 6001
    assert file_snapshot(store.manifest_path("pg1325")) == base_manifest_bytes

    # A live run writes its run log under seasons/<YYYY>/run_<UTC>.json.
    logs = season_store.list_run_logs(2035)
    assert len(logs) == 1
    assert report["run_log"] == str(logs[0])
    logged = json.loads(logs[0].read_text(encoding="utf-8"))
    assert logged["season"] == 2035 and logged["dry_run"] is False
    assert logged["approved_written"] is False
    assert logged["counts"]["ran"] == 1 and logged["results"][0]["status"] == "ran"


def test_resume_skips_completed_attempts_and_approved_players_until_rerun(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    make_plan([player(1325)])
    calls: list = []

    def gen(color):
        def inner(request):
            calls.append(color)
            return png(color)
        return inner

    first = season_runner.run_season(2035, generate=gen((10, 10, 10)))
    assert first["counts"]["ran"] == 1 and len(calls) == 1

    second = season_runner.run_season(2035, generate=gen((20, 20, 20)))
    assert second["counts"]["skipped_resume"] == 1
    assert second["counts"]["ran"] == 0
    assert len(calls) == 1
    assert second["results"][0]["status"] == season_runner.STATUS_SKIPPED_RESUME
    assert second["results"][0]["attempt"] == 1
    assert season_store.next_attempt_number("pg1325", 2035) == 2

    # A rejected attempt is not a completed success: the next run makes a new attempt.
    season_review.mark_attempt(2035, "pg1325", "reject", "wrong hair", attempt=1)
    rej_run = season_runner.run_season(2035, generate=gen((30, 30, 30)))
    assert rej_run["counts"]["ran"] == 1 and len(calls) == 2
    assert season_store.load_attempt("pg1325", 2035, 2)["qa"]["eyeball"] is None

    # Approving attempt 2 makes the run skip the whole player until --rerun.
    season_review.mark_attempt(2035, "pg1325", "ok", attempt=2)
    approved_manifest = season_store.season_manifest_path("pg1325", 2035)
    approved_portrait = season_store.season_portrait_path("pg1325", 2035)
    manifest_bytes, portrait_bytes = file_snapshot(approved_manifest), file_snapshot(approved_portrait)
    skipped = season_runner.run_season(2035, generate=gen((40, 40, 40)))
    assert skipped["counts"]["skipped_approved"] == 1 and len(calls) == 2
    assert skipped["results"][0]["status"] == season_runner.STATUS_SKIPPED_APPROVED

    rerun = season_runner.run_season(2035, generate=gen((50, 50, 50)), rerun=True)
    assert rerun["counts"]["ran"] == 1 and len(calls) == 3
    assert season_store.next_attempt_number("pg1325", 2035) == 4
    # Rerun created a new candidate attempt but never touched the approved season files.
    assert file_snapshot(approved_manifest) == manifest_bytes
    assert file_snapshot(approved_portrait) == portrait_bytes
    assert season_store.load_attempt("pg1325", 2035, 3)["qa"]["eyeball"] is None

    # --no-resume ignores a completed attempt and makes the next one (fresh player/season).
    write_base("pg1400", name="No Resume", pgid=1400, portrait_id=6100)
    season_runner.build_season_plan(
        2036, contexts_for([player(1400, name="No Resume", portrait_id=6100)], season=2036),
        config=FAST_HAIR_CONFIG)
    season_runner.run_season(2036, generate=gen((60, 60, 60)))
    assert season_store.load_attempt("pg1400", 2036, 1)["error"] is None
    no_resume = season_runner.run_season(
        2036, generate=gen((61, 61, 61)), resume=False, only=["pg1400"])
    assert no_resume["counts"]["ran"] == 1
    assert season_store.load_attempt("pg1400", 2036, 2)["error"] is None


def test_retry_failed_only_with_retry_failed_or_rerun(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    make_plan([player(1325)])
    calls: list = []

    def failing(request):
        calls.append("fail")
        raise RuntimeError("backend boom")

    first = season_runner.run_season(2035, generate=failing)
    assert first["counts"]["failed"] == 1 and first["counts"]["ran"] == 0
    assert first["results"][0]["status"] == season_runner.STATUS_FAILED
    assert "backend boom" in first["results"][0]["error"]
    failed_attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert "backend boom" in failed_attempt["error"]
    assert failed_attempt["qa"] == {"eyeball": None, "note": ""}
    assert season_store.latest_approved("pg1325", 2035) is None
    assert (season_store.attempt_dir("pg1325", 2035, 1) / "portrait.png").read_bytes() == png((5, 5, 5))

    called = {"n": 0}

    def succeeds(request):
        called["n"] += 1
        return png((8, 8, 8))

    second = season_runner.run_season(2035, generate=succeeds)
    assert second["counts"]["skipped_failed"] == 1
    assert second["counts"]["failed"] == 0 and second["counts"]["ran"] == 0
    assert called["n"] == 0
    assert second["results"][0]["status"] == season_runner.STATUS_SKIPPED_FAILED
    assert season_store.next_attempt_number("pg1325", 2035) == 2

    third = season_runner.run_season(2035, generate=succeeds, retry_failed=True)
    assert third["counts"]["ran"] == 1 and called["n"] == 1
    assert third["results"][0]["status"] == season_runner.STATUS_RAN
    assert season_store.load_attempt("pg1325", 2035, 1)["error"]  # prior failed attempt kept
    assert season_store.load_attempt("pg1325", 2035, 2)["error"] is None
    assert season_store.latest_successful_attempt("pg1325", 2035)["attempt"] == 2

    # Resume now skips the successful attempt even with retry_failed set.
    fourth = season_runner.run_season(2035, generate=succeeds, retry_failed=True)
    assert fourth["counts"]["skipped_resume"] == 1 and called["n"] == 1


def test_per_player_failure_does_not_abort_season_and_records_error_attempt(portrait_root):
    write_base("pg1001", name="First Player", pgid=1001, portrait_id=7001)
    write_base("pg1002", name="Second Player", pgid=1002, portrait_id=7002)
    players = [player(1001, name="First Player", portrait_id=7001, base_jersey_differs=True),
               player(1002, name="Second Player", portrait_id=7002, base_jersey_differs=True)]
    make_plan(players, config=UNCHANGED_CONFIG)
    call_count = {"n": 0}

    def flaky(request):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise ValueError("bad generation for first")
        return png((4, 4, 4))

    report = season_runner.run_season(2035, generate=flaky)
    assert call_count["n"] == 2
    assert report["counts"]["planned"] == 2
    assert report["counts"]["failed"] == 1 and report["counts"]["ran"] == 1
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses == {"pg1001": "failed", "pg1002": "ran"}
    assert season_store.load_attempt("pg1001", 2035, 1)["error"]
    assert season_store.load_attempt("pg1002", 2035, 1)["error"] is None
    assert season_store.latest_approved("pg1001", 2035) is None
    assert season_store.latest_approved("pg1002", 2035) is None
    logs = season_store.list_run_logs(2035)
    assert len(logs) == 1
    logged = json.loads(logs[0].read_text(encoding="utf-8"))
    assert logged["counts"]["failed"] == 1 and logged["counts"]["ran"] == 1
    assert {row["key"]: row["status"] for row in logged["results"]} == statuses

    # --retry-failed retries only the failed player; the successful one stays skipped_resume.
    retry_calls: list = []

    def retry_gen(request):
        retry_calls.append(request)
        return png((6, 6, 6))

    retry = season_runner.run_season(2035, generate=retry_gen, retry_failed=True)
    retry_statuses = {row["key"]: row["status"] for row in retry["results"]}
    assert retry_statuses == {"pg1001": "ran", "pg1002": "skipped_resume"}
    assert len(retry_calls) == 1
    assert season_store.load_attempt("pg1001", 2035, 2)["error"] is None
    assert season_store.load_attempt("pg1002", 2035, 1)["error"] is None


def test_multi_pass_chain_orders_passes_and_records_each_pass_provenance(portrait_root):
    base_png = png((5, 5, 5))
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001, base_image=base_png)
    plan = make_plan([player(1325, base_jersey_differs=True)])
    record = plan["players"][0]
    assert [p["kind"] for p in record["passes"]] == ["jersey", "hair"]
    outputs = [png((11, 1, 1)), png((12, 2, 2))]
    requests: list = []

    def gen(request):
        requests.append(request)
        return outputs[len(requests) - 1]

    report = season_runner.run_season(2035, generate=gen)
    assert report["counts"]["ran"] == 1
    assert [req.kind for req in requests] == ["jersey", "hair"]
    donor_bytes = Path(record["donor_plate"]["path"]).read_bytes()
    assert requests[0].ref_images == [base_png, donor_bytes]
    assert requests[1].ref_images == [outputs[0]]
    attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert [entry["kind"] for entry in attempt["passes"]] == ["jersey", "hair"]
    assert attempt["passes"][0]["sha256"] == hashlib.sha256(outputs[0]).hexdigest()
    assert attempt["passes"][1]["sha256"] == hashlib.sha256(outputs[1]).hexdigest()
    assert attempt["passes"][0]["rule"] == record["passes"][0]["rule"] == "JERSEY_CHANGE"
    assert attempt["passes"][1]["rule"] == record["passes"][1]["rule"]
    assert attempt["passes"][1]["rule"].startswith("HAIR_")
    shas = [entry["prompt_sha256"] for entry in record["rendered_prompts"]]
    assert attempt["prompt_sha256"] == hashlib.sha256("\n".join(shas).encode("utf-8")).hexdigest()
    assert attempt["config_sha256"] and attempt["ref_image_sha256"]
    assert (season_store.attempt_dir("pg1325", 2035, 1) / "portrait.png").read_bytes() == outputs[1]
    assert season_store.latest_approved("pg1325", 2035) is None


def test_fallback_route_and_backend_provenance_recorded_with_fake_backend(portrait_root, tmp_path):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    make_plan([player(1325)])
    script = write_fake_antigravity_script(tmp_path, image=png((70, 60, 50)))
    agy_cfg = antigravity_config(tmp_path, script)

    report = season_runner.run_season(
        2035,
        backend_configs={"codex": {}, "antigravity": agy_cfg, "comfyui": {}},
    )
    assert report["counts"]["ran"] == 1
    attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert attempt["route"] == "antigravity"
    assert attempt["backend"] == "antigravity"
    assert attempt["model"] == season_backends.ANTIGRAVITY_MODEL
    assert attempt["error"] is None
    prov = attempt["passes"][0]
    assert prov["route"] == "antigravity" and prov["backend"] == "antigravity"
    assert prov["model"] == season_backends.ANTIGRAVITY_MODEL
    assert any(a.get("route") == "comfyui" and not a.get("ok") for a in prov["attempts"])
    assert any(a.get("route") == "antigravity" and a.get("ok") for a in prov["attempts"])
    assert not any(a.get("route") == "codex" for a in prov["attempts"])
    assert (season_store.attempt_dir("pg1325", 2035, 1) / "portrait.png").read_bytes() == \
        png((70, 60, 50))

    # An injected generator may also report the fallback provenance tuple.
    season2_players = [player(1325, name="Jalen Coker")]
    # Use a fresh season 2036 plan to avoid the resume/approved skip above.
    season_runner.build_season_plan(
        2036, contexts_for(season2_players, season=2036), config=FAST_HAIR_CONFIG)
    report2 = season_runner.run_season(
        2036,
        generate=lambda request: (png((1, 2, 3)),
                                  {"route": "antigravity", "backend": "antigravity",
                                   "model": "nano-banana-3"}),
    )
    assert report2["counts"]["ran"] == 1
    attempt2 = season_store.load_attempt("pg1325", 2036, 1)
    assert attempt2["route"] == "antigravity"
    assert attempt2["backend"] == "antigravity" and attempt2["model"] == "nano-banana-3"
    assert attempt2["passes"][0]["route"] == "antigravity"


def test_carry_forward_reuses_prior_approved_image_without_generation(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    prior_png = png((33, 44, 55))
    prior = approve_attempt("pg1325", 2034, prior_png, age=26,
                            appearance={**CLEAN_STATE, "age": 26})
    prior_manifest = season_store.season_manifest_path("pg1325", 2034)
    prior_portrait = season_store.season_portrait_path("pg1325", 2034)
    manifest_bytes, portrait_bytes = file_snapshot(prior_manifest), file_snapshot(prior_portrait)

    plan = make_plan([player(1325, age=27)], config=UNCHANGED_CONFIG)
    record = plan["players"][0]
    assert record["unchanged"] is True and record["carry_forward"] is True
    assert record["passes"] == [] and record["rendered_prompts"] == []

    calls: list = []

    def must_not_call(request):
        calls.append(request)
        raise AssertionError("carry-forward must not call the generator")

    report = season_runner.run_season(2035, generate=must_not_call)
    assert calls == []
    assert report["counts"]["carry_forward"] == 1
    assert report["counts"]["ran"] == 0 and report["counts"]["failed"] == 0
    assert report["results"][0]["status"] == season_runner.STATUS_CARRY_FORWARD
    assert report["results"][0]["carry_forward"] is True

    carried = season_store.load_manifest("pg1325", 2035)
    assert carried["carry_forward"] is True
    assert carried["prior"]["season"] == 2034
    assert carried["approval"]["eyeball"] == "ok"
    assert carried["portrait_sha256"] == prior["portrait_sha256"]
    assert season_store.season_portrait_path("pg1325", 2035).read_bytes() == prior_png
    assert not season_store.attempts_dir("pg1325", 2035).exists()
    assert season_store.next_attempt_number("pg1325", 2035) == 1
    # The prior approved year is byte-identical and untouched.
    assert file_snapshot(prior_manifest) == manifest_bytes
    assert file_snapshot(prior_portrait) == portrait_bytes

    # The carried-forward manifest is now an approved season manifest: a rerun skips it.
    again = season_runner.run_season(2035, generate=must_not_call)
    assert again["counts"]["skipped_approved"] == 1
    assert season_store.load_manifest("pg1325", 2035)["updated_at"] == carried["updated_at"]


def test_dry_run_carry_forward_writes_nothing(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    approve_attempt("pg1325", 2034, png((3, 3, 3)), age=26, appearance={**CLEAN_STATE, "age": 26})
    make_plan([player(1325, age=27)], config=UNCHANGED_CONFIG)
    before = tree_files(portrait_root)
    report = season_runner.run_season(2035, dry_run=True)
    assert report["counts"]["carry_forward"] == 1
    assert report["results"][0]["status"] == season_runner.STATUS_CARRY_FORWARD
    assert report["results"][0]["dry_run"] is True
    assert tree_files(portrait_root) == before
    assert season_store.latest_approved("pg1325", 2035) is None


def test_unchanged_without_prior_and_missing_base_are_reported_without_approval(portrait_root):
    write_base("pg1325", name="Base Present", pgid=1325, portrait_id=6001)
    # pg2000 has no base image at all (write_base with with_image=False still has manifest, no base).
    write_base("pg2000", name="No Base", pgid=2000, portrait_id=None, with_image=False)
    players = [player(1325, name="Base Present"), player(2000, name="No Base", portrait_id=None)]
    plan = make_plan(players, config=UNCHANGED_CONFIG)
    records = {r["player_key"]: r for r in plan["players"]}
    assert records["pg1325"]["unchanged"] is True
    assert records["pg2000"]["needs_base"] is True
    assert records["pg1325"]["eligible"] is True

    report = season_runner.run_season(2035, generate=lambda r: (_ for _ in ()).throw(AssertionError()))
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses["pg1325"] == season_runner.STATUS_UNCHANGED
    assert statuses["pg2000"] == season_runner.STATUS_NEEDS_BASE
    assert report["counts"]["unchanged"] == 1 and report["counts"]["needs_base"] == 1
    assert season_store.latest_approved("pg1325", 2035) is None
    assert season_store.latest_approved("pg2000", 2035) is None
    assert not season_store.attempts_dir("pg1325", 2035).exists()


def test_no_plan_run_builds_in_memory_and_writes_no_plan(portrait_root, tmp_path):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    snap = snapshot_file(tmp_path, [player(1325)])
    config = json.dumps(FAST_HAIR_CONFIG)
    script = write_fake_antigravity_script(tmp_path, image=png((12, 34, 56)))
    agy = {"command": [sys.executable, str(script)], "out_dir": str(tmp_path / "out"),
           "timeout": 10, "poll": 0.05}
    assert cli.main([
        "run", "--season", "2035", "--no-plan", "--snapshot", str(snap),
        "--config", config, "--backend", "antigravity", "--backend-config", json.dumps(agy),
    ]) == 0
    assert not season_store.plan_path(2035).exists()
    assert season_store.load_attempt("pg1325", 2035, 1)["route"] == "antigravity"


# --- review sheet --------------------------------------------------------------------------------
def test_review_sheet_static_html_has_images_reasons_gate_provenance_mark_commands_and_escapes(
    portrait_root, tmp_path,
):
    write_base("pg1325", name="<script>alert(1)</script>", pgid=1325, portrait_id=6001)
    write_base("pg2000", name="Missing Base", pgid=2000, portrait_id=None, with_image=False)
    # Prior approved 2034 image plus a distinct 2035 candidate attempt.
    prior_png = png((11, 22, 33))
    approve_attempt("pg1325", 2034, prior_png, age=26, appearance={**CLEAN_STATE, "age": 26})
    players = [
        player(1325, name="<script>alert(1)</script>"),
        player(2000, name="Missing Base", portrait_id=None),
    ]
    make_plan(players)
    candidate_png = png((99, 88, 77))
    report = season_runner.run_season(2035, generate=lambda request: candidate_png, only=["pg1325"])
    assert report["counts"]["ran"] == 1
    record = season_store.load_plan(2035)["players"][0]
    plan = season_store.load_plan(2035)

    sheet_path = season_review.build_review_sheet(2035)
    assert sheet_path == season_store.season_dir(2035) / "review.html"
    assert sheet_path.is_file()
    html = sheet_path.read_text(encoding="utf-8")

    assert html.startswith("<!DOCTYPE html>")
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "data:image/jpeg;base64," in html
    assert html.count("data:image/jpeg;base64,") == 2  # prior approved 2034 + 2035 candidate
    # Planned reasons and rule ids (escaped JSON).
    assert "Planned reasons" in html and "Planned changes / rule ids" in html
    for reason in (record.get("reasons") or []):
        assert reason.replace("&", "&amp;").replace("<", "&lt;") in html
    assert "HAIR_LENGTH_STEP" in html or "probability_gate_hit" in html
    # Jewelry gate numbers: personality primary + secondary.
    gate = record["plan"]["jewelry"]["gate"]
    assert "Jewelry gate (personality primary + secondary)" in html
    assert "swagger" in html and "allowed_max_tier" in html
    for key_name in ("overall", "popularity"):
        if key_name in gate:
            assert key_name in html
            assert str(gate[key_name]) in html
    assert str(gate.get("swagger")) in html
    assert str(gate.get("allowed_max_tier")) in html
    # Pass provenance (route/backend/prompt sha/seed).
    attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert attempt["prompt_sha256"] in html
    assert str(attempt["seed"]) in html
    assert attempt["route"] in html and attempt["backend"] in html
    # Exact mark commands with IDs.
    ok_cmd = "python3 -m tools.portrait_season mark --season 2035 --key pg1325 --attempt 1 --ok"
    reject_prefix = "python3 -m tools.portrait_season mark --season 2035 --key pg1325 --attempt 1 --reject"
    assert ok_cmd.replace("'", "&#x27;") in html or ok_cmd in html
    assert reject_prefix in html
    # Missing images labelled for the needs-base player.
    assert "missing base" in html
    assert "no candidate image yet" in html
    assert "no prior approved or base image (missing base)" in html
    assert "pg2000" in html
    # Custom out path works and the sheet has no server/network/script references.
    custom = season_review.build_review_sheet(2035, out_path=tmp_path / "season_sheet.html")
    assert custom == (tmp_path / "season_sheet.html").resolve()
    assert custom.is_file()
    text = custom.read_text(encoding="utf-8")
    assert "http://" not in text and "https://" not in text
    assert "<script" not in text.lower()

    # Plan-less review still renders approved season manifests.
    season_review.mark_attempt(2035, "pg1325", "ok", attempt=1)
    season_store.plan_path(2035).unlink()
    planless = season_review.build_review_sheet(2035, out_path=tmp_path / "planless.html")
    assert "pg1325" in planless.read_text(encoding="utf-8")


def test_review_sheet_shows_approved_season_image_when_no_attempt_exists(portrait_root, tmp_path):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    prior = approve_attempt("pg1325", 2034, png((50, 60, 70)), age=26,
                            appearance={**CLEAN_STATE, "age": 26})
    season_store.record_carry_forward("pg1325", 2035, prior)
    assert not season_store.attempts_dir("pg1325", 2035).exists()
    sheet = season_review.build_review_sheet(2035, out_path=tmp_path / "approved.html")
    html = sheet.read_text(encoding="utf-8")
    assert "approved season image" in html
    assert html.count("data:image/jpeg;base64,") >= 2


# --- mark ----------------------------------------------------------------------------------------
def test_mark_ok_promotes_chosen_or_latest_attempt_atomically(portrait_root):
    write_base("pg1325", name="Jalen Coker", position="WR", pgid=1325, portrait_id=6001)
    base_manifest_bytes = file_snapshot(store.manifest_path("pg1325"))
    make_plan([player(1325)])
    first_png, second_png = png((10, 1, 1)), png((20, 2, 2))
    season_runner.run_season(2035, generate=lambda r: first_png)
    season_runner.run_season(2035, generate=lambda r: second_png, resume=False)
    assert season_store.next_attempt_number("pg1325", 2035) == 3

    # Chosen attempt.
    approved = season_review.mark_attempt(2035, "pg1325", "ok", "looks right", attempt=1)
    assert approved["attempt"] == 1
    assert approved["approval"]["eyeball"] == "ok"
    assert approved["approval"]["approved"] is True
    assert approved["approval"]["note"] == "looks right"
    assert approved["portrait_sha256"] == hashlib.sha256(first_png).hexdigest()
    assert season_store.season_portrait_path("pg1325", 2035).read_bytes() == first_png
    assert season_store.load_manifest("pg1325", 2035)["attempt"] == 1
    assert not list(season_store.player_season_dir("pg1325", 2035).glob("*.tmp"))

    # Latest successful attempt when --attempt is omitted; approved years are immutable so a second
    # promotion is refused unless replace_approved=True is explicit.
    with pytest.raises(FileExistsError):
        season_review.mark_attempt(2035, "pg1325", "ok")
    assert season_store.season_portrait_path("pg1325", 2035).read_bytes() == first_png
    approved2 = season_review.mark_attempt(2035, "pg1325", "ok", replace_approved=True)
    assert approved2["attempt"] == 2
    assert approved2["portrait_sha256"] == hashlib.sha256(second_png).hexdigest()
    assert approved2["supersedes"]["attempt"] == 1
    assert season_store.season_portrait_path("pg1325", 2035).read_bytes() == second_png
    assert season_store.latest_approved("pg1325", 2035)["attempt"] == 2
    # Base manifest and portrait_id never change.
    assert store.load("pg1325")["portrait_id"] == 6001
    assert file_snapshot(store.manifest_path("pg1325")) == base_manifest_bytes
    # Attempts are never consumed or modified by approval.
    assert season_store.load_attempt("pg1325", 2035, 1)["portrait_sha256"] == \
        hashlib.sha256(first_png).hexdigest()
    assert season_store.load_attempt("pg1325", 2035, 2)["qa"]["eyeball"] is None


def test_mark_reject_changes_attempt_only_and_prior_approved_stays_byte_identical(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    approve_attempt("pg1325", 2034, png((1, 1, 1)), age=26, appearance={**CLEAN_STATE, "age": 26})
    prior_manifest = season_store.season_manifest_path("pg1325", 2034)
    prior_portrait = season_store.season_portrait_path("pg1325", 2034)
    prior_manifest_bytes, prior_portrait_bytes = file_snapshot(prior_manifest), file_snapshot(prior_portrait)

    make_plan([player(1325)])
    season_runner.run_season(2035, generate=lambda r: png((2, 2, 2)))
    season_review.mark_attempt(2035, "pg1325", "ok", attempt=1)
    manifest_2035 = season_store.season_manifest_path("pg1325", 2035)
    portrait_2035 = season_store.season_portrait_path("pg1325", 2035)
    manifest_2035_bytes, portrait_2035_bytes = file_snapshot(manifest_2035), file_snapshot(portrait_2035)

    season_runner.run_season(2035, generate=lambda r: png((3, 3, 3)), rerun=True)
    rejected = season_review.mark_attempt(2035, "pg1325", "reject", "too old", attempt=2)
    assert rejected["qa"] == {"eyeball": "reject", "note": "too old"}
    assert rejected["attempt"] == 2
    assert season_store.load_attempt("pg1325", 2035, 2)["qa"]["eyeball"] == "reject"
    # Approved years (both this season and the prior one) are byte-identical.
    assert file_snapshot(manifest_2035) == manifest_2035_bytes
    assert file_snapshot(portrait_2035) == portrait_2035_bytes
    assert file_snapshot(prior_manifest) == prior_manifest_bytes
    assert file_snapshot(prior_portrait) == prior_portrait_bytes
    assert season_store.load_manifest("pg1325", 2035)["attempt"] == 1
    # Rejected attempt image remains on disk; next attempt number is available.
    assert (season_store.attempt_dir("pg1325", 2035, 2) / "portrait.png").read_bytes() == png((3, 3, 3))
    assert season_store.next_attempt_number("pg1325", 2035) == 3

    # Without an approved season 2035, a rejected candidate is re-runnable with attempt number 2.
    write_base("pg2000", name="Second", pgid=2000, portrait_id=None)
    season_runner.build_season_plan(
        2036, contexts_for([player(2000, name="Second", portrait_id=None)], season=2036),
        config=FAST_HAIR_CONFIG)
    season_runner.run_season(2036, generate=lambda r: png((4, 4, 4)))
    season_review.mark_attempt(2036, "pg2000", "reject", "bad", attempt=1)
    assert season_store.latest_approved("pg2000", 2036) is None
    rerun = season_runner.run_season(2036, generate=lambda r: png((5, 5, 5)))
    assert rerun["counts"]["ran"] == 1
    assert season_store.load_attempt("pg2000", 2036, 2)["error"] is None


def test_mark_invalid_inputs_are_noops_and_cli_exits_2(portrait_root, capsys):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    make_plan([player(1325)])
    season_runner.run_season(2035, generate=lambda r: png((6, 6, 6)))
    before = tree_files(portrait_root)
    with pytest.raises(ValueError):
        season_review.mark_attempt(2035, "pg1325", "maybe", attempt=1)
    with pytest.raises(FileNotFoundError):
        season_review.mark_attempt(2035, "pg404", "ok")
    with pytest.raises(ValueError):
        season_review.mark_attempt(2035, "pg1325", "ok", attempt=0)
    with pytest.raises(FileNotFoundError):
        season_review.mark_attempt(2035, "pg1325", "ok", attempt=9)
    with pytest.raises(FileNotFoundError):
        season_review.mark_attempt(2035, "pg1325", "reject", attempt=9)
    with pytest.raises(FileNotFoundError):
        season_review.mark_attempt(2035, "pg404", "reject")
    assert tree_files(portrait_root) == before
    assert season_store.latest_approved("pg1325", 2035) is None

    capsys.readouterr()
    assert cli.main(["mark", "--season", "2035", "--key", "pg1325", "--ok", "--attempt", "0"]) == 2
    assert cli.main(["mark", "--season", "999", "--key", "pg1325", "--ok"]) == 2
    assert cli.main(["mark", "--season", "2035", "--key", "pg404", "--ok"]) == 2
    assert cli.main(["mark", "--season", "2035", "--key", "pg1325", "--ok", "--attempt", "9"]) == 2
    assert tree_files(portrait_root) == before


# --- status --------------------------------------------------------------------------------------
def test_status_counts_and_states_across_plan_attempt_approval_reject_missing_base_carry_forward(
    portrait_root,
):
    # 1. Base with passes -> ran -> approved.
    write_base("pg1001", name="Approved", pgid=1001, portrait_id=7001)
    # 2. Base with passes -> ran -> rejected attempt.
    write_base("pg1002", name="Rejected", pgid=1002, portrait_id=7002)
    # 3. No base -> missing_base.
    write_base("pg1003", name="No Base", pgid=1003, portrait_id=None, with_image=False)
    # 4. Prior approved + unchanged -> carry_forward.
    write_base("pg1004", name="Carry", pgid=1004, portrait_id=7004)
    approve_attempt("pg1004", 2034, png((7, 7, 7)), age=26, appearance={**CLEAN_STATE, "age": 26})
    # 5. Blocked (missing team) with base.
    write_base("mu5", name="Blocked", pgid=None, portrait_id=None)

    players = [
        player(1001, name="Approved", portrait_id=7001, base_jersey_differs=True),
        player(1002, name="Rejected", portrait_id=7002, base_jersey_differs=True),
        player(1003, name="No Base", portrait_id=None),
        player(1004, name="Carry", portrait_id=7004, age=27),
        {"player_id": 5, "name": "Blocked", "position": "QB", "age": 24, "appearance": {"portrait_id": None}},
    ]
    plan = make_plan(players, config=UNCHANGED_CONFIG)
    records = {r["player_key"]: r for r in plan["players"]}
    assert records["pg1003"]["needs_base"] is True
    assert records["mu5"]["blocked"] is True

    # First run: 1001/1002 run, 1003 needs_base, 1004 carry_forward, mu5 blocked.
    report = season_runner.run_season(2035, generate=lambda r: png((8, 8, 8)))
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses["pg1001"] == "ran"
    assert statuses["pg1002"] == "ran"
    assert statuses["pg1003"] == "needs_base"
    assert statuses["pg1004"] == "carry_forward"
    assert statuses["mu5"] == "blocked"
    assert season_store.latest_approved("pg1004", 2035)["carry_forward"] is True

    season_review.mark_attempt(2035, "pg1001", "ok", attempt=1)
    season_review.mark_attempt(2035, "pg1002", "reject", "wrong", attempt=1)

    status = season_runner.season_status(2035)
    assert status["season"] == 2035 and status["plan_exists"] is True
    assert status["plan_id"] == plan["plan_id"]
    counts = status["counts"]
    assert counts["planned"] == 5
    assert counts["attempted"] == 2  # pg1001 and pg1002 have attempts
    assert counts["approved"] == 2   # pg1001 approved + pg1004 carry-forward
    assert counts["carry_forward"] == 1
    assert counts["rejected"] == 1
    assert counts["missing_base"] == 1
    assert counts["blocked"] == 1
    players_status = status["players"]
    assert players_status["pg1001"]["state"] == "approved"
    assert players_status["pg1001"]["approved"] is True
    assert players_status["pg1001"]["approved_attempt"] == 1
    assert players_status["pg1002"]["state"] == "rejected"
    assert players_status["pg1002"]["rejected"] is True
    assert players_status["pg1002"]["approved"] is False
    assert players_status["pg1003"]["state"] == "missing_base"
    assert players_status["pg1003"]["missing_base"] is True
    assert players_status["pg1004"]["state"] == "carry_forward"
    assert players_status["pg1004"]["carry_forward"] is True
    assert players_status["mu5"]["state"] == "blocked"
    assert players_status["mu5"]["needs_pgid"] is True or players_status["mu5"]["blocked"] is True


# --- migrate -------------------------------------------------------------------------------------
def test_migrate_preview_and_write_state_only_touches_appearance_state(portrait_root, tmp_path):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001, source_kind="generated")
    source = portrait_root / "pg1325" / "source.jpg"
    source.write_bytes(b"fake-source-bytes")
    manifest_path = store.manifest_path("pg1325")
    before_bytes = file_snapshot(manifest_path)
    assert season_store.get_appearance_state("pg1325") is None

    preview = season_runner.migrate_states(2035, write=False)
    assert preview["write"] is False and preview["written"] == []
    assert preview["migrated"] == ["pg1325"]
    assert "pg1325" in preview["results"]
    state_preview = preview["results"]["pg1325"]["appearance_state_v1"]
    assert state_preview["hair_texture"] in ("straight", "wavy", "curly", "coily")
    assert state_preview["jewelry"] == []
    assert file_snapshot(manifest_path) == before_bytes
    assert source.read_bytes() == b"fake-source-bytes"

    written = season_runner.migrate_states(2035, write=True)
    assert written["write"] is True and written["written"] == ["pg1325"]
    manifest = store.load("pg1325")
    assert manifest["portrait_id"] == 6001
    assert manifest["source_kind"] == "generated"
    assert manifest["appearance_state_v1"] == state_preview
    assert season_store.get_appearance_state("pg1325") == state_preview
    assert source.read_bytes() == b"fake-source-bytes"
    # No season folders were created by migration.
    assert not season_store.season_dir(2035).exists()

    # A second write is idempotent (no changed state).
    again = season_runner.migrate_states(2035, write=True)
    assert again["written"] == []
    assert store.load("pg1325")["appearance_state_v1"] == state_preview


# --- CLI -----------------------------------------------------------------------------------------
def test_cli_help_subprocess_lists_all_commands(portrait_root):
    result = subprocess.run(
        [sys.executable, "-m", "tools.portrait_season", "--help"],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
    )
    assert result.returncode == 0
    for command in ("plan", "run", "review", "mark", "status", "migrate"):
        assert command in result.stdout


def test_cli_end_to_end_plan_run_review_mark_status_migrate(portrait_root, tmp_path, capsys):
    write_base("pg1325", name="Jalen Coker", position="WR", pgid=1325,
               portrait_id=6001, source_kind="generated")
    source = portrait_root / "pg1325" / "source.png"
    source.write_bytes(png((1, 2, 3)))
    snap = snapshot_file(tmp_path, [player(1325)])
    script = write_fake_antigravity_script(tmp_path, image=png((44, 55, 66)))
    agy = antigravity_config(tmp_path, script)
    cfg = json.dumps(FAST_HAIR_CONFIG)

    # plan: dry-run writes nothing.
    capsys.readouterr()
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg, "--dry-run",
    ]) == 0
    assert not season_store.plan_path(2035).exists()
    dry_out = capsys.readouterr().out
    assert "plan_id" in dry_out and "plan-2035-" in dry_out

    # plan live, then refusal to overwrite, then force replan with reason.
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg,
    ]) == 0
    first_plan_id = season_store.load_plan(2035)["plan_id"]
    plan_bytes = file_snapshot(season_store.plan_path(2035))
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg,
    ]) == 2
    assert file_snapshot(season_store.plan_path(2035)) == plan_bytes
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg,
        "--force-replan",
    ]) == 2
    assert file_snapshot(season_store.plan_path(2035)) == plan_bytes
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg,
        "--force-replan", "--replan-reason", "same inputs but explicit new attempt",
    ]) == 0
    replanned_id = season_store.load_plan(2035)["plan_id"]
    assert replanned_id != first_plan_id
    assert season_store.load_plan(2035)["replan"]["reason"] == "same inputs but explicit new attempt"

    # run dry-run: calls no backend, writes no attempt/log.
    capsys.readouterr()
    assert cli.main(["run", "--season", "2035", "--dry-run"]) == 0
    dry_report = capsys.readouterr().out
    assert "dry-run" in dry_report
    assert not season_store.attempts_dir("pg1325", 2035).exists()
    assert season_store.list_run_logs(2035) == []

    # run live with a fake subscription command backend.
    capsys.readouterr()
    assert cli.main([
        "run", "--season", "2035", "--backend", "antigravity",
        "--backend-config", json.dumps(agy),
    ]) == 0
    run_out = capsys.readouterr().out
    assert "ran 1" in run_out and "run log:" in run_out
    attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert attempt["route"] == "antigravity" and attempt["error"] is None
    assert season_store.latest_approved("pg1325", 2035) is None

    # CLI run resumes and skips the completed attempt (exit 0).
    assert cli.main(["run", "--season", "2035", "--backend", "antigravity",
                     "--backend-config", json.dumps(agy)]) == 0
    assert "skipped_resume 1" in capsys.readouterr().out
    assert season_store.next_attempt_number("pg1325", 2035) == 2

    # review writes the static HTML sheet.
    out_html = tmp_path / "review_out.html"
    assert cli.main(["review", "--season", "2035", "--out", str(out_html)]) == 0
    assert out_html.is_file() and "data:image/jpeg;base64," in out_html.read_text(encoding="utf-8")
    assert cli.main(["review", "--season", "2035"]) == 0
    assert (season_store.season_dir(2035) / "review.html").is_file()

    # status --json.
    capsys.readouterr()
    assert cli.main(["status", "--season", "2035", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["season"] == 2035 and status["plan_exists"] is True
    assert status["counts"]["planned"] == 1 and status["counts"]["attempted"] == 1
    assert status["players"]["pg1325"]["state"] == "attempted"
    assert cli.main(["status", "--season", "2035"]) == 0
    assert "pg1325: attempted" in capsys.readouterr().out

    # mark --ok approves the attempt; unknown attempt/key/season exit 2 and change nothing.
    assert cli.main(["mark", "--season", "2035", "--key", "pg1325", "--ok"]) == 0
    assert season_store.load_manifest("pg1325", 2035)["attempt"] == 1
    approved_manifest = file_snapshot(season_store.season_manifest_path("pg1325", 2035))
    approved_portrait = file_snapshot(season_store.season_portrait_path("pg1325", 2035))
    assert cli.main(["mark", "--season", "2035", "--key", "pg1325", "--reject", "--attempt", "9"]) == 2
    assert cli.main(["mark", "--season", "999", "--key", "pg1325", "--ok"]) == 2
    assert file_snapshot(season_store.season_manifest_path("pg1325", 2035)) == approved_manifest
    assert file_snapshot(season_store.season_portrait_path("pg1325", 2035)) == approved_portrait
    assert cli.main(["mark", "--season", "2035", "--key", "pg1325", "--reject",
                     "--attempt", "1", "--note", "re-review"]) == 0
    # Rejecting attempt 1 updated qa on the attempt only; approved files stay byte-identical.
    assert season_store.load_attempt("pg1325", 2035, 1)["qa"]["eyeball"] == "reject"
    assert file_snapshot(season_store.season_manifest_path("pg1325", 2035)) == approved_manifest
    assert file_snapshot(season_store.season_portrait_path("pg1325", 2035)) == approved_portrait

    # migrate preview writes nothing; --write-state writes appearance_state_v1 only.
    manifest_path = store.manifest_path("pg1325")
    before_bytes = file_snapshot(manifest_path)
    source_bytes = source.read_bytes()
    capsys.readouterr()
    assert cli.main(["migrate", "--season", "2035"]) == 0
    migrate_out = capsys.readouterr().out
    assert "write=False" in migrate_out and "written" in migrate_out
    assert file_snapshot(manifest_path) == before_bytes
    assert cli.main(["migrate", "--season", "2035", "--write-state"]) == 0
    capsys.readouterr()
    manifest = store.load("pg1325")
    assert "appearance_state_v1" in manifest and manifest["portrait_id"] == 6001
    assert source.read_bytes() == source_bytes
    assert cli.main(["migrate", "--season", "2035", "--write-state"]) == 0
    assert "written 0" in capsys.readouterr().out


def test_cli_run_failure_exit_1_and_invalid_inputs_exit_2_write_nothing(
    portrait_root, tmp_path, capsys,
):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    snap = snapshot_file(tmp_path, [player(1325)])
    cfg = json.dumps(FAST_HAIR_CONFIG)

    # Invalid season / unknown only / paid backend / paid config / missing plan: exit 2, no writes.
    before = tree_files(portrait_root)
    for argv in (
        ["plan", "--season", "999", "--snapshot", str(snap)],
        ["plan", "--season", "abc", "--snapshot", str(snap)],
        ["plan", "--season", "2035", "--snapshot", str(snap), "--only", "pg404"],
        ["plan", "--season", "2035", "--snapshot", str(tmp_path / "missing.json")],
        ["plan", "--season", "2035", "--snapshot", str(snap), "--config", "{bad json"],
        ["plan", "--season", "2035", "--snapshot", str(snap), "--route-order", "openai,codex"],
        ["run", "--season", "2035"],
        ["run", "--season", "999"],
        ["run", "--season", "2035", "--no-plan"],
        ["review", "--season", "999"],
        ["mark", "--season", "999", "--key", "pg1325", "--ok"],
        ["status", "--season", "999"],
        ["migrate", "--season", "999"],
    ):
        capsys.readouterr()
        assert cli.main(argv) == 2, argv
    assert tree_files(portrait_root) == before

    # A live plan exists after planning; invalid run configs still write nothing new.
    assert cli.main(["plan", "--season", "2035", "--snapshot", str(snap), "--config", cfg]) == 0
    after_plan = tree_files(portrait_root)
    for argv in (
        ["run", "--season", "2035", "--backend", "openai"],
        ["run", "--season", "2035", "--backend", "gemini"],
        ["run", "--season", "2035", "--backend-config", '{"api_key": "nope"}'],
        ["run", "--season", "2035", "--backend-config", '{"route": "gemini_api"}'],
        ["run", "--season", "2035", "--only", "pg404"],
        ["run", "--season", "2035", "--snapshot", str(snap)],
        ["run", "--season", "2035", "--backend", "antigravity",
         "--backend-config", '{"command": ["x"], "out_dir": "/x", "model": "gemini-nano-banana-2.1"}'],
    ):
        capsys.readouterr()
        assert cli.main(argv) == 2, argv
    assert tree_files(portrait_root) == after_plan
    assert season_store.list_run_logs(2035) == []
    assert not season_store.attempts_dir("pg1325", 2035).exists()

    # A backend command failure records a failed attempt and exits 1.
    fail_script = write_fake_antigravity_script(tmp_path, fail=True)
    fail_cfg = antigravity_config(tmp_path, fail_script)
    capsys.readouterr()
    assert cli.main([
        "run", "--season", "2035", "--backend", "antigravity",
        "--backend-config", json.dumps(fail_cfg),
    ]) == 1
    fail_out = capsys.readouterr().out
    assert "failed 1" in fail_out
    assert season_store.load_attempt("pg1325", 2035, 1)["error"]
    assert season_store.latest_approved("pg1325", 2035) is None
    # Retrying without --retry-failed still reports the unresolved failure (exit 1) and calls nothing.
    assert cli.main(["run", "--season", "2035", "--backend", "antigravity",
                     "--backend-config", json.dumps(fail_cfg)]) == 1
    assert "skipped_failed 1" in capsys.readouterr().out
    assert season_store.next_attempt_number("pg1325", 2035) == 2


def test_no_pack_build_install_or_paid_client_imports_in_new_modules():
    paths = [
        REPO_ROOT / "headshots" / "portraits" / "season_runner.py",
        REPO_ROOT / "headshots" / "portraits" / "season_review.py",
        REPO_ROOT / "tools" / "portrait_season.py",
    ]
    forbidden_modules = {
        "install", "portrait_pack", "portrait_batch", "headshot_batch_codex",
        "headshots.local.backends", "google", "openai", "anthropic",
        "pipeline.watch_save", "pipeline.weekly_engines",
    }
    for path in paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                imported.append(module)
                imported.extend(f"{module}.{alias.name}" for alias in node.names)
        for name in imported:
            for forbidden in forbidden_modules:
                assert not (name == forbidden or name.startswith(forbidden + ".")), \
                    f"{path.name} imports forbidden module {name}"
        assert "portrait_pack" not in source
        assert "mod_builder" not in source
        assert "GEMINI_API_KEY" not in source


# --- late amendments: Q-Pop eligibility gate and Q-Comfy per-pass routing ------------------------
def test_eligibility_gate_skips_non_signed_and_below_overall_in_plan_and_run(portrait_root):
    for pgid in (1101, 1102, 1103, 1104, 1105, 1106):
        write_base(f"pg{pgid}", name=f"Player {pgid}", pgid=pgid, portrait_id=6001)
    players = [
        player(1101, name="Signed Star", status="Signed", overall=84),
        player(1102, name="Free Agent", status="FreeAgent", overall=95),
        player(1103, name="Practice Squad", status="PracticeSquad", overall=95),
        player(1104, name="Draft Prospect", status="Draft", overall=95),
        player(1105, name="Signed Low", status="Signed", overall=74),
        player(1106, name="Signed Floor", status="Signed", overall=75),
    ]
    plan = make_plan(players, dry_run=True)
    assert plan["config"]["eligible_statuses"] == ["Signed"]
    assert plan["config"]["min_overall"] == 75
    assert plan["config"]["opponent_schedule_filter"] is False
    assert plan["eligibility_config"] == {
        "eligible_statuses": ["Signed"], "min_overall": 75,
        "opponent_schedule_filter": False, "user_team": None,
        "opponent_teams": None, "eligible_teams": None,
    }
    records = {rec["player_key"]: rec for rec in plan["players"]}
    assert records["pg1101"]["eligible"] is True and records["pg1101"]["passes"]
    assert records["pg1106"]["eligible"] is True and records["pg1106"]["passes"]
    for key, reason in (("pg1102", "status_not_eligible"), ("pg1103", "status_not_eligible"),
                        ("pg1104", "status_not_eligible"), ("pg1105", "overall_below_min")):
        rec = records[key]
        assert rec["eligible"] is False and rec["ineligible"] is True
        assert rec["passes"] == [] and rec["prompts"] == [] and rec["rendered_prompts"] == []
        assert reason in rec["eligibility"]["reasons"]
    assert plan["counts"]["ineligible"] == 4
    assert plan["counts"]["eligible"] == 2

    # Live run: ineligible players are reported and never get attempts or generation calls.
    make_plan(players)
    calls: list = []
    report = season_runner.run_season(
        2035, generate=lambda request: calls.append(request) or png((9, 9, 9)))
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses["pg1101"] == "ran" and statuses["pg1106"] == "ran"
    for key in ("pg1102", "pg1103", "pg1104", "pg1105"):
        assert statuses[key] == season_runner.STATUS_INELIGIBLE
        assert season_store.list_attempts(key, 2035) == []
    assert report["counts"]["ineligible"] == 4 and report["counts"]["ran"] == 2
    assert len(calls) == 2
    # --only on an ineligible key still plans/runs nothing.
    again = season_runner.run_season(
        2035, only=["pg1102"], generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))
    assert again["results"][0]["status"] == season_runner.STATUS_INELIGIBLE


def test_eligibility_optional_schedule_filter_and_cpu_fallback_in_plan_records(portrait_root):
    for pgid in (1, 2, 3):
        write_base(f"pg{pgid}", name=f"Player {pgid}", pgid=pgid, portrait_id=6001)
    base_players = [
        player(1, name="CAR One", team="CAR", jersey=9),
        player(2, name="PHI Two", team="PHI", jersey=1),
        player(3, name="DAL Three", team="DAL", jersey=4),
    ]
    snapshot = {
        "players": base_players,
        "teams": [{"team_index": 0, "abbr": "CAR"}, {"team_index": 1, "abbr": "PHI"},
                  {"team_index": 2, "abbr": "DAL"}],
        "games": [{"calendar_year": 2035, "home_team_index": 0, "away_team_index": 1}],
        "user_team": "CAR",
    }
    filter_cfg = {**FAST_HAIR_CONFIG, "opponent_schedule_filter": True}
    ctxs = season_context.build_contexts(snapshot, season=2035)
    filtered = season_runner.build_season_plan(2035, ctxs, config=filter_cfg, dry_run=True)
    records = {rec["player_key"]: rec for rec in filtered["players"]}
    assert records["pg1"]["eligible"] is True and records["pg2"]["eligible"] is True
    assert records["pg3"]["eligible"] is False
    assert records["pg3"]["eligibility"]["team_filter_source"] == "user_schedule"
    assert records["pg3"]["eligibility"]["allowed_teams"] == ["CAR", "PHI"]
    assert "team_not_in_scope" in records["pg3"]["eligibility"]["reasons"]
    # CPU-only season (no user team): all-teams fallback.
    cpu = season_runner.build_season_plan(
        2035, season_context.build_contexts({**snapshot, "user_team": None}, season=2035),
        config=filter_cfg, dry_run=True)
    assert all(rec["eligible"] for rec in cpu["players"])
    assert all(rec["eligibility"]["team_filter_source"] == "all_teams_fallback_no_user_team"
               for rec in cpu["players"])


def test_route_policy_defaults_in_plan_and_explicit_route_override_backcompat(portrait_root):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    plan = make_plan([player(1325)], dry_run=True)
    assert plan["route_policy"]["base"] == ["codex", "antigravity"]
    assert plan["route_policy"]["hair"] == ["comfyui", "antigravity"]
    assert plan["route_override"] is False
    record = plan["players"][0]
    assert record["prompts"][0]["route_order"] == ["comfyui", "antigravity"]
    assert record["route_policy"]["base"] == ["codex", "antigravity"]

    # Explicit --route-order override is stored and honored for every pass, but codex is
    # reserved for initial base headshots: an edit pass can never route to codex (M-5319/N-7).
    overridden = make_plan([player(1325)], dry_run=True, route_order="antigravity,comfyui")
    assert overridden["route_override"] is True
    rec2 = overridden["players"][0]
    assert rec2["prompts"][0]["route_order"] == ["antigravity", "comfyui"]
    with pytest.raises(season_runner.SeasonRunnerError, match="codex"):
        make_plan([player(1325)], dry_run=True, route_order="codex,antigravity")
    make_plan([player(1325)], route_order="antigravity,comfyui")
    report = season_runner.run_season(
        2035, generate=lambda request: (png((7, 7, 7)), {"route": "antigravity"}))
    assert report["counts"]["ran"] == 1
    attempt = season_store.load_attempt("pg1325", 2035, 1)
    assert attempt["route"] == "antigravity"
    assert report["route_override"] is True

    # Custom config route_policy edits override also works without route_order.
    season_runner.build_season_plan(
        2036, contexts_for([player(1325)], season=2036),
        config={**FAST_HAIR_CONFIG, "route_policy": {"edits": ["antigravity"]}})
    report2 = season_runner.run_season(
        2036, generate=lambda request: (png((8, 8, 8)), {"route": "antigravity"}))
    assert report2["counts"]["ran"] == 1
    assert season_store.load_attempt("pg1325", 2036, 1)["route"] == "antigravity"


def test_pass_reference_images_match_prompts_age_up_uses_base_and_missing_plate_blocks(portrait_root):
    base_png = png((5, 5, 5))
    write_base("pg1325", name="Veteran", pgid=1325, portrait_id=6001, base_image=base_png)
    approve_attempt("pg1325", 2034, png((40, 40, 40)), age=31,
                    appearance={**CLEAN_STATE, "age": 31})
    plan = make_plan([player(1325, age=32, base_age=22)],
                     config={"p_hair_change": 0.0, "p_facial_hair": 0.0,
                             "p_jewelry_reroll": 0.0, "no_jewelry": True})
    record = plan["players"][0]
    assert [p["kind"] for p in record["passes"]] == ["age_up"]
    calls: list = []
    report = season_runner.run_season(
        2035, generate=lambda request: calls.append(request) or png((70, 70, 70)))
    assert report["counts"]["ran"] == 1
    assert len(calls) == 1 and calls[0].kind == "age_up"
    assert calls[0].ref_images == [base_png]

    # Jersey pass with no donor plate for the team is blocked, never run.
    write_base("pg1326", name="No Plate", pgid=1326, portrait_id=6001, base_image=base_png)
    blocked_plan = make_plan([player(1326, name="No Plate", team="ZZZ", jersey=1,
                                     base_jersey_differs=True)], dry_run=True)
    blocked_record = blocked_plan["players"][0]
    assert blocked_record["blocked"] is True
    assert blocked_record["blocked_reason"] == "jersey_plate_missing"
    assert "jersey_plate_missing" in blocked_record["reasons"]
    assert blocked_record["passes"] == [] and blocked_record["eligible"] is False
    blocked_report = season_runner.run_season(
        2035, plan=blocked_plan, only=["pg1326"],
        generate=lambda request: (_ for _ in ()).throw(AssertionError("blocked jersey must not run")))
    assert blocked_report["results"][0]["status"] == season_runner.STATUS_BLOCKED


def test_first_season_migrated_veteran_at_threshold_is_entry_at_age_not_zero_delta_full(portrait_root):
    for pgid, name in ((11, "Vet NoState"), (12, "Vet Migrated")):
        write_base(f"pg{pgid}", name=name, pgid=pgid, portrait_id=6000 + pgid)
    players = [
        player(11, name="Vet NoState", position="QB", jersey=9, age=34,
               person_kind="real_veteran", portrait_id=6011, status="Signed"),
        player(12, name="Vet Migrated", position="QB", jersey=10, age=34,
               person_kind="real_veteran", portrait_id=6012, status="Signed"),
    ]
    ctxs = contexts_for(players, season=2035)
    season_store.migrate_appearance_state(
        "pg12", {**CLEAN_STATE, "age": 34, "age_up_done": False}, write=True)
    plan = season_runner.build_season_plan(
        2035, ctxs,
        config={"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
                "no_jewelry": True},
        dry_run=True)
    for rec in plan["players"]:
        assert rec["has_prior_season"] is False
        age_up = rec["plan"]["age_up"]
        assert age_up["action"] == "none"
        assert age_up["reason"] == "entry_at_age"
        assert age_up["rule"] == "AGE_UP_ENTRY"
        assert not any(p["kind"] == "age_up" for p in rec["passes"])


def test_portrait_id_mismatch_uses_base_allocator_id_and_blocks_row(portrait_root):
    write_base("pg41", name="Gen Rookie", pgid=41, portrait_id=6001)
    plan = make_plan([player(41, name="Gen Rookie", portrait_id=3301)], dry_run=True)
    rec = plan["players"][0]
    assert rec["portrait_id"] == 6001  # base manifest allocator ID wins, never the live snapshot ID
    assert rec["portrait_id_mismatch"] is True
    assert rec["snapshot_portrait_id"] == 3301
    assert rec["blocked"] is True and rec["eligible"] is False
    assert "portrait_id_mismatch" in rec["reasons"]
    assert rec["passes"] == []
    make_plan([player(41, name="Gen Rookie", portrait_id=3301)])
    report = season_runner.run_season(
        2035, generate=lambda request: (_ for _ in ()).throw(AssertionError("must not run")))
    assert report["results"][0]["status"] == season_runner.STATUS_BLOCKED
    assert season_store.list_attempts("pg41", 2035) == []


# --- JR late tuning (M-5319): backlog priority queue, overrides, alias and sheet fixes ----------
def test_backlog_priority_queue_limit_time_budget_deferred_and_clean_resume(portrait_root):
    for index, pgid in enumerate((2001, 2002, 2003, 2004), start=1):
        write_base(f"pg{pgid}", name=f"Player {pgid}", pgid=pgid, portrait_id=6000 + index)
    players = [
        player(2001, name="Required Trade", portrait_id=6001, base_jersey_differs=True,
               status="Signed", overall=84),
        player(2002, name="Optional Style", portrait_id=6002, status="Signed", overall=84),
        player(2003, name="Extra Unchanged", portrait_id=6003, status="Signed", overall=84),
        player(2004, name="Free Agent", portrait_id=6004, status="FreeAgent", overall=95,
               base_jersey_differs=True),
    ]
    cfg = {
        "p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
        "no_jewelry": True,
        "player_overrides": {
            "pg2002": {"hair": {
                "hair_texture": "straight", "hair_length": "short",
                "hair_style": "a short crew cut", "hair_color": "black"}},
        },
    }
    plan = make_plan(players, config=cfg)
    records = {rec["player_key"]: rec for rec in plan["players"]}
    assert records["pg2001"]["queue"]["tier"] == 1
    assert records["pg2001"]["queue"]["priority"] == "required"
    assert records["pg2001"]["queue"]["required_passes"] == ["jersey"]
    assert records["pg2002"]["queue"]["tier"] == 2
    assert records["pg2002"]["queue"]["priority"] == "optional_style"
    assert records["pg2002"]["queue"]["optional_passes"] == ["hair"]
    assert records["pg2003"]["queue"]["tier"] == 3
    assert records["pg2003"]["queue"]["priority"] == "extra_eligible"
    assert records["pg2004"]["eligible"] is False and records["pg2004"]["ineligible"] is True
    assert records["pg2004"]["queue"]["tier"] is None
    backlog = plan["backlog"]
    assert [entry["player_key"] for entry in backlog["queue"]] == ["pg2001", "pg2002", "pg2003"]
    assert [entry["tier"] for entry in backlog["queue"]] == [1, 2, 3]
    assert backlog["tiers"] == {"1": ["pg2001"], "2": ["pg2002"], "3": ["pg2003"]}
    assert backlog["counts"] == {"1": 1, "2": 1, "3": 1}
    assert backlog["policy"]["required_pass_kinds"] == ["jersey", "age_up"]

    # --limit 1 processes only the tier-1 required job; pg2003 is unchanged (no generation,
    # so it never consumes a slot and is reported unchanged, not deferred); leftovers defer.
    calls: list = []
    report = season_runner.run_season(
        2035, limit=1,
        generate=lambda request: calls.append(request) or png((9, 9, 9)),
    )
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses == {
        "pg2001": "ran", "pg2002": "deferred", "pg2003": "unchanged", "pg2004": "ineligible",
    }
    by_key = {row["key"]: row for row in report["results"]}
    assert by_key["pg2002"]["reason"] == "limit" and by_key["pg2002"]["tier"] == 2
    assert report["counts"]["deferred"] == 1 and report["counts"]["ran"] == 1
    assert report["counts"]["unchanged"] == 1
    assert len(calls) == 1 and calls[0].kind == "jersey"
    assert season_store.list_attempts("pg2002", 2035) == []
    assert season_store.list_attempts("pg2003", 2035) == []
    state = season_store.load_backlog(2035)
    assert state["plan_id"] == plan["plan_id"]
    assert state["entries"]["pg2001"]["status"] == "ran"
    assert state["entries"]["pg2002"]["status"] == "deferred"
    assert state["entries"]["pg2003"]["status"] == "unchanged"
    assert state["deferred"] == ["pg2002"]

    # Clean resume: completed pg2001 is skipped as resume, pg2002 runs, pg2003 unchanged; no rework.
    report2 = season_runner.run_season(
        2035, generate=lambda request: png((8, 8, 8)))
    statuses2 = {row["key"]: row["status"] for row in report2["results"]}
    assert statuses2["pg2001"] == "skipped_resume"
    assert statuses2["pg2002"] == "ran"
    assert statuses2["pg2003"] == "unchanged"
    assert statuses2["pg2004"] == "ineligible"
    assert len(season_store.list_attempts("pg2001", 2035)) == 1  # no duplicate/rework
    assert season_store.load_backlog(2035)["deferred"] == []

    # Time budget: a fresh season with budget 0 defers every queued job about to generate
    # (the unchanged tier-3 row costs nothing and stays unchanged); no backend call.
    make_plan(players, season=2036, config=cfg)
    budget_calls: list = []
    budget_report = season_runner.run_season(
        2036, time_budget=0,
        generate=lambda request: budget_calls.append(request) or png((1, 2, 3)),
    )
    budget_statuses = {row["key"]: row["status"] for row in budget_report["results"]}
    assert budget_statuses["pg2001"] == "deferred"
    assert budget_statuses["pg2002"] == "deferred"
    assert budget_statuses["pg2003"] == "unchanged"
    assert budget_statuses["pg2004"] == "ineligible"
    assert budget_report["counts"]["deferred"] == 2 and budget_report["counts"]["unchanged"] == 1
    assert budget_calls == []
    assert season_store.load_backlog(2036)["deferred"] == ["pg2001", "pg2002"]
    assert season_store.list_attempts("pg2001", 2036) == []


def test_run_refuses_stale_plan_version_config_mismatch_and_tampered_gate(portrait_root):
    write_base("pg3001", name="Star", pgid=3001, portrait_id=6001)
    write_base("pg3002", name="Free Agent", pgid=3002, portrait_id=6002)
    write_base("pg3003", name="Eligible", pgid=3003, portrait_id=6003)
    plan = make_plan([player(3001, name="Star", base_jersey_differs=True)], config=UNCHANGED_CONFIG,
                     dry_run=True)

    stale = copy.deepcopy(plan)
    stale["plan_version"] = "season-portrait-policy-v2"
    with pytest.raises(season_runner.SeasonRunnerError, match="plan_version"):
        season_runner.run_season(2035, plan=stale,
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))

    missing_route = copy.deepcopy(plan)
    missing_route.pop("route_policy")
    with pytest.raises(season_runner.SeasonRunnerError, match="route_policy|eligibility_config"):
        season_runner.run_season(2035, plan=missing_route,
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))

    legacy = copy.deepcopy(plan)
    legacy["plan_version"] = "season-portrait-policy-v1"
    legacy.pop("route_policy")
    legacy.pop("eligibility_config")
    with pytest.raises(season_runner.SeasonRunnerError, match="plan_version"):
        season_runner.run_season(2035, plan=legacy,
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))

    # --config passed to run cannot silently change the gate.
    saved = make_plan([player(3001, name="Star", base_jersey_differs=True)],
                      config=UNCHANGED_CONFIG)
    with pytest.raises(season_runner.SeasonRunnerError, match="config"):
        season_runner.run_season(2035, config={**UNCHANGED_CONFIG, "min_overall": 80},
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))

    # Tampered gate: an ineligible record flipped to eligible in plan.json is still skipped at run.
    fa_plan = make_plan([player(3002, name="Free Agent", portrait_id=6002, status="FreeAgent",
                                overall=60, base_jersey_differs=True)],
                        config=UNCHANGED_CONFIG, dry_run=True)
    tampered_eligible = copy.deepcopy(fa_plan)
    rec = tampered_eligible["players"][0]
    assert rec["ineligible"] is True
    rec["ineligible"] = False
    rec["eligibility"]["eligible"] = True
    calls: list = []
    report = season_runner.run_season(
        2035, plan=tampered_eligible,
        generate=lambda r: calls.append(r) or png())
    assert calls == []
    assert report["results"][0]["status"] == season_runner.STATUS_INELIGIBLE

    # Reverse tamper (eligible record marked ineligible) is blocked as eligibility_changed.
    ok_plan = make_plan([player(3003, name="Eligible", portrait_id=6003,
                                base_jersey_differs=True)],
                        config=UNCHANGED_CONFIG, dry_run=True)
    tampered_blocked = copy.deepcopy(ok_plan)
    tampered_blocked["players"][0]["ineligible"] = True
    report_b = season_runner.run_season(
        2035, plan=tampered_blocked,
        generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))
    assert report_b["results"][0]["status"] == season_runner.STATUS_BLOCKED
    assert report_b["results"][0]["error"] == "eligibility_changed"

    # Edit passes can never route to codex: config, route_order, tampered plan override, backend.
    with pytest.raises(ValueError):
        season_policy.normalize_config({"route_policy": {"edits": ["codex", "antigravity"]}})
    with pytest.raises(season_runner.SeasonRunnerError, match="codex"):
        make_plan([player(3003, name="Eligible")], config=UNCHANGED_CONFIG, dry_run=True,
                  route_order="codex,antigravity")
    tampered_route = copy.deepcopy(ok_plan)
    tampered_route["plan_id"] = saved.get("plan_id", tampered_route.get("plan_id"))
    tampered_route["route_override"] = True
    tampered_route["route_order"] = ["codex", "antigravity"]
    with pytest.raises(season_runner.SeasonRunnerError, match="codex"):
        season_runner.run_season(2035, plan=tampered_route,
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))
    with pytest.raises(season_runner.SeasonRunnerError, match="codex"):
        season_runner.run_season(2035, plan=ok_plan, backend="codex",
                                 generate=lambda r: (_ for _ in ()).throw(AssertionError("no call")))


def test_donor_plate_team_aliases_sanitisation_and_arizona_plan_not_blocked(
        portrait_root, tmp_path):
    donor_root = tmp_path / "donors"
    nfl_teams = ("ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN",
                 "DET", "GB", "HOU", "IND", "JAX", "KC", "LV", "LAC", "LAR", "MIA",
                 "MIN", "NE", "NO", "NYG", "NYJ", "PHI", "PIT", "SF", "SEA", "TB", "TEN", "WAS")
    for team in nfl_teams:
        folder = donor_root / team
        folder.mkdir(parents=True, exist_ok=True)
        for tier in ("tier1_speed", "tier2_skill", "tier3_power", "tier4_edge", "tier5_lineman"):
            (folder / f"{tier}_base.png").write_bytes(png((90, 60, 30)))
    az = season_runner.donor_plate_for("AZ", 11, donor_dir=donor_root)
    assert az is not None and az["team"] == "ARI"
    assert Path(az["path"]).parent.name == "ARI"
    for alias, canonical in (("WSH", "WAS"), ("JAC", "JAX"), ("LA", "LAR"),
                             ("OAK", "LV"), ("SD", "LAC"), ("AZ", "ARI")):
        plate = season_runner.donor_plate_for(alias, donor_dir=donor_root)
        assert plate is not None and plate["team"] == canonical, alias
    # Every club abbreviation in the fixture donor tree resolves to its own folder.
    for abbr in nfl_teams:
        plate = season_runner.donor_plate_for(abbr, donor_dir=donor_root)
        assert plate is not None and plate["team"] == abbr and Path(plate["path"]).parent.name == abbr
    for bad in ("../evilplates", "/abs/path", "A/B", "X", "ABCD", ""):
        assert season_runner.donor_plate_for(bad, donor_dir=donor_root) is None, bad
    from headshots.local import donors
    for abbr in nfl_teams:
        assert donors.normalize_team(abbr) == abbr
    assert donors.normalize_team("AZ") == "ARI"
    # A plan for an AZ player traded in uses the ARI donor folder and is not blocked.
    ari = Path(os.environ["MU_DONOR_DIR"]) / "ARI"
    ari.mkdir(parents=True, exist_ok=True)
    for tier in ("tier1_speed", "tier2_skill", "tier3_power", "tier4_edge", "tier5_lineman"):
        (ari / f"{tier}_base.png").write_bytes(png((90, 60, 30)))
    write_base("pg3100", name="Arizona Trade", pgid=3100, portrait_id=6001)
    plan = make_plan([player(3100, name="Arizona Trade", team="ARI", jersey=11,
                             base_jersey_differs=True)],
                     config=UNCHANGED_CONFIG, dry_run=True)
    record = plan["players"][0]
    assert record["blocked"] is False
    assert record["donor_plate"]["team"] == "ARI"
    assert any(p["kind"] == "jersey" for p in record["passes"])


def test_canonical_sheet_age_up_passes_sheet_reference_and_missing_sheet_blocks(
        portrait_root, tmp_path, monkeypatch):
    write_base("pg721", name="George Crawford", pgid=721, portrait_id=6001,
               base_image=png((5, 5, 5)), person_kind="canonical_cast")
    cfg = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
           "no_jewelry": True}
    players = [player(721, name="George Crawford", position="QB", age=33,
                      person_kind="canonical_cast", portrait_id=6001)]
    plan = make_plan(players, config=cfg, season=2035)
    record = plan["players"][0]
    assert record["blocked"] is False
    assert any(p["kind"] == "age_up" and p["rule"] == "AGE_UP_CANONICAL_SHEET"
               for p in record["passes"])
    calls: list = []
    report = season_runner.run_season(
        2035, generate=lambda request: calls.append(request) or png((70, 70, 70)))
    assert report["counts"]["ran"] == 1
    age_calls = [call for call in calls if call.kind == "age_up"]
    assert len(age_calls) == 1
    sheet = season_policy.CANONICAL_ANCHORS["crawford"]["aged_sheet"]
    sheet_file = Path(sheet)
    if not sheet_file.is_absolute():
        sheet_file = REPO_ROOT / sheet_file
    with Image.open(sheet_file) as img:
        buffer = io.BytesIO()
        img.convert("RGBA").save(buffer, format="PNG")
        expected = buffer.getvalue()
    assert age_calls[0].ref_images[0] == expected
    assert age_calls[0].ref_images[0] != png((5, 5, 5))
    assert "Image 1 is the approved canonical appearance sheet" in age_calls[0].prompt

    # Missing sheet file blocks the canonical row with canonical_sheet_missing before any backend.
    monkeypatch.setitem(
        season_policy.CANONICAL_ANCHORS, "crawford",
        {**season_policy.CANONICAL_ANCHORS["crawford"],
         "aged_sheet": str(tmp_path / "missing_sheet.webp")})
    write_base("pg722", name="George Crawford", pgid=722, portrait_id=6002,
               base_image=png((5, 5, 5)), person_kind="canonical_cast")
    blocked_plan = make_plan(
        [player(722, name="George Crawford", position="QB", age=33,
                person_kind="canonical_cast", portrait_id=6002)],
        config=cfg, season=2036, dry_run=True)
    blocked_record = blocked_plan["players"][0]
    assert blocked_record["blocked"] is True
    assert blocked_record["blocked_reason"] == "canonical_sheet_missing"
    assert "canonical_sheet_missing" in blocked_record["reasons"]
    assert blocked_record["passes"] == []
    blocked_report = season_runner.run_season(
        2036, plan=blocked_plan,
        generate=lambda r: (_ for _ in ()).throw(AssertionError("missing sheet must not run")))
    assert blocked_report["results"][0]["status"] == season_runner.STATUS_BLOCKED


def test_cli_player_seed_override_and_time_budget_defer(portrait_root, tmp_path, capsys):
    write_base("pg1325", name="Jalen Coker", pgid=1325, portrait_id=6001)
    snap = snapshot_file(tmp_path, [player(1325, name="Jalen Coker")])
    assert cli.main([
        "plan", "--season", "2035", "--snapshot", str(snap),
        "--config", json.dumps(FAST_HAIR_CONFIG),
        "--seed-override", "pg1325=424242",
    ]) == 0
    plan = season_store.load_plan(2035)
    rec = plan["players"][0]
    assert rec["seed"] == 424242
    assert rec["seed_source"] == "player_override" and rec["player_override"] is True
    capsys.readouterr()
    assert cli.main(["run", "--season", "2035", "--time-budget", "0"]) == 0
    out = capsys.readouterr().out
    assert "deferred 1" in out
    assert season_store.list_attempts("pg1325", 2035) == []
    assert season_store.load_backlog(2035)["entries"]["pg1325"]["status"] == "deferred"

    # CLI --player-overrides JSON pins per-player seed/style (dry-run prints the plan only).
    capsys.readouterr()
    overrides = {
        "pg1325": {
            "seed": 77,
            "style": {
                "hair": {"hair_texture": "straight", "hair_length": "short",
                         "hair_style": "a short crew cut", "hair_color": "black"},
                "facial_hair": "goatee",
                "jewelry": ["thin silver chain"],
            },
        },
    }
    assert cli.main([
        "plan", "--season", "2036", "--snapshot", str(snap),
        "--config", json.dumps(UNCHANGED_CONFIG),
        "--player-overrides", json.dumps(overrides), "--dry-run",
    ]) == 0
    out2 = capsys.readouterr().out
    override_plan = json.loads(out2[out2.index("{"):])
    override_rec = override_plan["players"][0]
    assert override_rec["seed"] == 77 and override_rec["seed_source"] == "player_override"
    assert [p["kind"] for p in override_rec["passes"]] == ["hair", "facial_hair", "jewelry"]
    assert override_rec["appearance_after"]["facial_hair"] == "goatee"
    assert override_rec["appearance_after"]["jewelry"] == ["thin silver chain"]


# --- audit-c5 M-5332 recheck fixes (F-A/F-B/F-C/F-D, NITs) --------------------------------------
def _backlog_fixture_players():
    return [
        player(3001, name="Jersey One", portrait_id=6001, status="Signed", overall=84,
               base_jersey_differs=True),
        player(3002, name="Jersey Two", portrait_id=6002, status="Signed", overall=84,
               base_jersey_differs=True),
        player(3003, name="Jersey Three", portrait_id=6003, status="Signed", overall=84,
               base_jersey_differs=True),
        player(3004, name="Style One", portrait_id=6004, status="Signed", overall=84),
        player(3005, name="Style Two", portrait_id=6005, status="Signed", overall=84),
        player(3006, name="Extra Unchanged", portrait_id=6006, status="Signed", overall=84),
        player(3009, name="Free Agent", portrait_id=6007, status="FreeAgent", overall=95,
               base_jersey_differs=True),
    ]


def _backlog_fixture_config():
    return {
        "p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
        "no_jewelry": True,
        "player_overrides": {
            "pg3004": {"jewelry": ["thin silver chain"]},
            "pg3005": {"jewelry": ["thin silver chain"]},
        },
    }


def test_repeated_limit_runs_progress_and_non_generation_rows_do_not_consume_limit(portrait_root):
    for index, pgid in enumerate((3001, 3002, 3003, 3004, 3005, 3006, 3009), start=1):
        write_base(f"pg{pgid}", name=f"Player {pgid}", pgid=pgid, portrait_id=6000 + index)
    players = _backlog_fixture_players()
    cfg = _backlog_fixture_config()
    plan = make_plan(players, season=2037, config=cfg)
    assert plan["backlog"]["tiers"] == {
        "1": ["pg3001", "pg3002", "pg3003"],
        "2": ["pg3004", "pg3005"],
        "3": ["pg3006"],
    }
    calls: list = []

    def gen(request):
        calls.append(request)
        return png((len(calls) % 250, 1, 1))

    reports = [season_runner.run_season(2037, limit=2, generate=gen) for _ in range(3)]
    statuses = [{row["key"]: row["status"] for row in rep["results"]} for rep in reports]
    # Three runs of --limit 2 process 2/2/1 backend jobs; the unchanged tier-3 row is unchanged
    # (not deferred), never consumes a slot, and final deferred is empty.
    assert reports[0]["counts"]["ran"] == 2 and reports[0]["counts"]["deferred"] == 3
    assert reports[1]["counts"]["ran"] == 2 and reports[1]["counts"]["deferred"] == 1
    assert reports[2]["counts"]["ran"] == 1 and reports[2]["counts"]["deferred"] == 0
    assert statuses[0] == {
        "pg3001": "ran", "pg3002": "ran", "pg3003": "deferred", "pg3004": "deferred",
        "pg3005": "deferred", "pg3006": "unchanged", "pg3009": "ineligible",
    }
    assert statuses[1] == {
        "pg3001": "skipped_resume", "pg3002": "skipped_resume", "pg3003": "ran",
        "pg3004": "ran", "pg3005": "deferred", "pg3006": "unchanged", "pg3009": "ineligible",
    }
    assert statuses[2] == {
        "pg3001": "skipped_resume", "pg3002": "skipped_resume", "pg3003": "skipped_resume",
        "pg3004": "skipped_resume", "pg3005": "ran", "pg3006": "unchanged", "pg3009": "ineligible",
    }
    assert len(calls) == 5
    for key in ("pg3001", "pg3002", "pg3003", "pg3004", "pg3005"):
        assert len(season_store.list_attempts(key, 2037)) == 1, key
    assert season_store.list_attempts("pg3006", 2037) == []
    backlog = season_store.load_backlog(2037)
    assert backlog["deferred"] == []
    assert backlog["entries"]["pg3006"]["status"] == "unchanged"

    # Approved rows never consume --limit: with every row approved, a limit=1 run skips them all
    # as skipped_approved and defers none.
    approved_plan = make_plan(players[:2], season=2038, config=cfg)
    assert approved_plan["players"][0]["passes"]
    assert approved_plan["players"][1]["passes"]
    for key in ("pg3001", "pg3002"):
        approve_attempt(key, 2038, png((4, 4, 4)))
    approved_report = season_runner.run_season(
        2038, limit=1,
        generate=lambda r: (_ for _ in ()).throw(AssertionError("approved rows must not call")))
    assert {row["key"]: row["status"] for row in approved_report["results"]} == {
        "pg3001": "skipped_approved", "pg3002": "skipped_approved",
    }
    assert approved_report["counts"]["deferred"] == 0
    assert season_store.load_backlog(2038)["deferred"] == []


def test_nonzero_time_budget_with_injected_clock_defers_remaining_generation_jobs(portrait_root):
    for index, pgid in enumerate((3001, 3002, 3003, 3004, 3005, 3006, 3009), start=1):
        write_base(f"pg{pgid}", name=f"Player {pgid}", pgid=pgid, portrait_id=6000 + index)
    make_plan(_backlog_fixture_players(), season=2039, config=_backlog_fixture_config())
    ticks = iter([0.0, 10.0, 20.0, 30.0, 40.0, 50.0])
    calls: list = []
    report = season_runner.run_season(
        2039, time_budget=25, clock=lambda: next(ticks),
        generate=lambda request: calls.append(request) or png((2, 3, 4)),
    )
    statuses = {row["key"]: row["status"] for row in report["results"]}
    assert statuses == {
        "pg3001": "ran", "pg3002": "ran", "pg3003": "deferred", "pg3004": "deferred",
        "pg3005": "deferred", "pg3006": "unchanged", "pg3009": "ineligible",
    }
    assert len(calls) == 2
    assert report["counts"]["deferred"] == 3
    assert season_store.load_backlog(2039)["deferred"] == ["pg3003", "pg3004", "pg3005"]
    for key in ("pg3003", "pg3004", "pg3005"):
        assert season_store.list_attempts(key, 2039) == []


def test_run_blocks_hand_edited_base_pass_kind_before_any_backend_call(portrait_root):
    write_base("pg3201", name="Jersey Swap", pgid=3201, portrait_id=6001)
    plan = make_plan([player(3201, name="Jersey Swap", portrait_id=6001,
                             base_jersey_differs=True)],
                     season=2040, config=UNCHANGED_CONFIG, dry_run=True)
    record = plan["players"][0]
    assert any(p["kind"] == "jersey" for p in record["passes"])
    tampered = copy.deepcopy(plan)
    tampered_rec = tampered["players"][0]
    for entry in tampered_rec["passes"] + tampered_rec["prompts"] + tampered_rec["rendered_prompts"]:
        entry["kind"] = "base"
    calls: list = []
    report = season_runner.run_season(
        2040, plan=tampered,
        generate=lambda request: calls.append(request) or png())
    assert calls == []
    row = report["results"][0]
    assert row["status"] == season_runner.STATUS_BLOCKED
    assert row["error"] == "invalid_pass_kind"
    assert row["reasons"] == ["invalid_pass_kind"]


def test_run_verifies_context_hash_plan_hash_and_canonical_sheet_sha(portrait_root):
    write_base("pg3301", name="Eligible Guard", pgid=3301, portrait_id=6001)
    write_base("pg3302", name="Free Agent Guard", pgid=3302, portrait_id=6002)
    eligible = player(3301, name="Eligible Guard", portrait_id=6001, base_jersey_differs=True)
    free_agent = player(3302, name="Free Agent Guard", portrait_id=6002, status="FreeAgent",
                        overall=60, base_jersey_differs=True)
    plan = make_plan([eligible, free_agent], season=2041, config=UNCHANGED_CONFIG, dry_run=True)

    # INFO-1: editing the stored context (plus flags/passes, as in the audit's n7 t2 probe) is
    # blocked by context_hash_mismatch and never reaches the backend.
    forged = copy.deepcopy(plan)
    forged_rec = forged["players"][1]
    forged_rec["ineligible"] = False
    forged_rec["eligible"] = True
    forged_rec["eligibility"]["eligible"] = True
    forged_rec["context"]["status"] = "Signed"
    forged_rec["context"]["overall"] = 90
    calls: list = []
    forged_report = season_runner.run_season(
        2041, plan=forged, only=["pg3302"],
        generate=lambda request: calls.append(request) or png())
    assert calls == []
    row = forged_report["results"][0]
    assert row["status"] == season_runner.STATUS_BLOCKED
    assert row["error"] == "context_hash_mismatch"

    # INFO-1: a tampered prompt/pass record is blocked by plan_hash_mismatch.
    prompt_tampered = copy.deepcopy(plan)
    prompt_tampered["players"][0]["rendered_prompts"][0]["prompt"] = "forged prompt text"
    prompt_report = season_runner.run_season(
        2041, plan=prompt_tampered,
        generate=lambda request: calls.append(request) or png())
    assert calls == []
    assert prompt_report["results"][0]["status"] == season_runner.STATUS_BLOCKED
    assert prompt_report["results"][0]["error"] == "plan_hash_mismatch"

    # N-2 NIT: the run checks the canonical sheet's sha against plan.json before generating.
    write_base("pg3401", name="George Crawford", pgid=3401, portrait_id=6003,
               base_image=png((5, 5, 5)), person_kind="canonical_cast")
    sheet_cfg = {"p_hair_change": 0.0, "p_facial_hair": 0.0, "p_jewelry_reroll": 0.0,
                 "no_jewelry": True}
    sheet_plan = make_plan(
        [player(3401, name="George Crawford", position="QB", age=33,
                person_kind="canonical_cast", portrait_id=6003)],
        season=2042, config=sheet_cfg, dry_run=True)
    sheet_record = sheet_plan["players"][0]
    assert sheet_record["canonical_sheet"]["sha256"]
    sheet_tampered = copy.deepcopy(sheet_plan)
    sheet_tampered["players"][0]["canonical_sheet"]["sha256"] = "0" * 64
    sheet_calls: list = []
    sheet_report = season_runner.run_season(
        2042, plan=sheet_tampered,
        generate=lambda request: sheet_calls.append(request) or png((7, 7, 7)))
    assert sheet_calls == []
    sheet_row = sheet_report["results"][0]
    assert sheet_row["status"] == season_runner.STATUS_FAILED
    assert "canonical_sheet_sha_mismatch" in (sheet_row.get("error") or "")
