"""Offline synthetic unit tests for tools/training/ (Phase 0 & Phase 1 pipeline).

Covers label map completeness and vision_bench parity, recursive manifest export with
dry-run exclusion, SHA-256 + dHash deduplication, run-grouped splitting with zero leakage,
gold stratified selection and JR review CSV/JSON round-trip, 960x540 aspect-preserving
letterbox + JSONL formatting, baseline/eval scoring + gates, Colab packaging, and the
invariant that ``tools.madden_pilot.win`` is never imported (0 key-auth uses).
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from PIL import Image

from tools.madden_pilot import vision_bench
from tools.madden_pilot.screens import load_catalog
from tools.training import (
    colab_package,
    label_map,
    pilot_baseline,
    pilot_dataset,
    pilot_eval,
    pilot_gold,
    pilot_manifest,
)


def _write_png(path: Path, size: tuple[int, int], color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    img.save(path, format="PNG")


def _write_step(
    run_dir: Path,
    step_name: str,
    *,
    size: tuple[int, int] = (1280, 720),
    color: tuple[int, int, int] = (10, 20, 30),
    words: list[dict] | None = None,
    lines: list[str] | None = None,
    write_json: bool = True,
    subdir: str = "",
) -> Path:
    steps = run_dir / subdir / "steps" if subdir else run_dir / "steps"
    png_path = steps / f"{step_name}.png"
    _write_png(png_path, size, color)
    if write_json:
        payload = {
            "step": 1,
            "screen": step_name.split("_", 1)[1],
            "png": str(png_path),
            "words": words or [],
            "lines": lines if lines is not None else [],
            "loaded_franchise": None,
        }
        png_path.with_suffix(".json").write_text(json.dumps(payload), encoding="utf-8")
    return png_path


def test_label_map_complete_and_matches_vision_bench():
    catalog = load_catalog()
    mapping = label_map.validate_label_map(catalog)
    assert len(mapping) == len(catalog["screens"]) == 65
    for screen, kind in vision_bench.KIND_BY_SCREEN.items():
        assert mapping[screen] == kind
    assert label_map.screen_to_kind("UNKNOWN") == "unknown"
    assert label_map.screen_to_kind("ROSTER_LIST") == "menu"
    assert label_map.screen_to_kind("PAUSE_MENU") == "pause_menu"
    assert label_map.screen_to_kind("QUIT_GAME_CONFIRM") == "dialog"


def test_manifest_excludes_dry_runs_nested_and_missing_json(tmp_path: Path):
    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "out"

    # Real depth-2 run with a HUB_WEEKLY frame (matches catalog via lines).
    r1 = runs_dir / "2026-12-01_run1"
    _write_step(
        r1,
        "0001_HUB_WEEKLY",
        color=(15, 25, 35),
        lines=["WEEKLY HUB", "ADVANCE WEEK", "MANAGE ROSTER"],
    )
    # Missing-JSON look frame in same run.
    _write_step(r1, "0002_look", color=(45, 55, 65), write_json=False)

    # Nested multi-phase run.
    r2 = runs_dir / "2026-12-02_nested"
    _write_step(
        r2,
        "0001_TITLE_SCREEN",
        color=(75, 85, 95),
        lines=["MADDEN 27", "PRESS ANY BUTTON"],
        subdir="boot",
    )

    # Dry-run directory must be skipped.
    dry = runs_dir / "2026-12-03_watch-game_dry-run"
    _write_step(dry, "0001_UNKNOWN", color=(99, 99, 99), lines=[])

    # Corrupt/truncated PNG must not crash manifest export and gets marked corrupt_excluded.
    bad_png = r1 / "steps" / "0003_UNKNOWN.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\nbadtruncatedbytes")

    # Standalone presentation frame.
    pres_png = tmp_path / "pres" / "quickplay_snf.png"
    _write_png(pres_png, (1920, 1080), (20, 80, 20))
    sa_manifest = tmp_path / "sa_manifest.json"
    sa_manifest.write_text(
        json.dumps([{"frame": str(pres_png), "source": "presentation", "kind": "gameplay", "layout": "sn"}]),
        encoding="utf-8",
    )

    doc = pilot_manifest.build_manifest(
        pilot_runs_dir=runs_dir,
        bench_sample_path=None,
        sa_manifest_path=sa_manifest,
        out_dir=out_dir,
        workers=2,
    )
    meta = doc["meta"]
    assert meta["dry_run_dirs_skipped"] == 1
    assert meta["step_records"] == 4
    assert meta["corrupt_images_excluded"] == 1
    assert meta["presentation_records"] == 1
    assert meta["missing_json_steps"] == 2
    assert any(r["split"] == "corrupt_excluded" for r in doc["frames"])
    assert (out_dir / "manifest.json").exists()
    assert (out_dir / "manifest_summary.md").exists()


def test_dedupe_and_run_grouped_split_zero_leakage(tmp_path: Path):
    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "out"

    # Build 10 distinct runs; two runs share an exact identical PNG byte hash to test purge.
    shared_color = (12, 34, 56)
    bench_png = None
    for idx in range(10):
        run = runs_dir / f"2026-12-{idx + 10:02d}_run{idx}"
        # Two near-identical frames inside same run -> should collapse to 1 canonical cluster.
        _write_step(
            run,
            "0001_HUB_WEEKLY",
            color=(20 + idx * 15, 40, 60),
            lines=["WEEKLY HUB", "ADVANCE WEEK"],
        )
        p_dup = _write_step(
            run,
            "0002_HUB_WEEKLY",
            color=(20 + idx * 15, 40, 60),
            lines=["WEEKLY HUB", "ADVANCE WEEK"],
        )
        if idx == 0:
            bench_png = p_dup
        # Add unseen_screens target in a few runs.
        if idx in (1, 4, 8):
            _write_step(
                run,
                "0003_GAME_PLAY_CALL",
                color=(100 + idx * 10, 10, 10),
                lines=["COACH SUGGESTIONS", "CONCEPT", "PLAY TYPE"],
            )
        # Identical byte-for-byte frame in run 0 (bench -> test) and run 9.
        if idx in (0, 9):
            _write_step(
                run,
                "0004_UNKNOWN",
                color=shared_color,
                lines=[],
            )

    bench_path = tmp_path / "bench.json"
    bench_path.write_text(json.dumps([{"png": str(bench_png), "source": "catalog"}]), encoding="utf-8")

    doc = pilot_manifest.build_manifest(
        pilot_runs_dir=runs_dir,
        bench_sample_path=bench_path,
        sa_manifest_path=None,
        out_dir=out_dir,
        workers=2,
        unseen_screens=("GAME_PLAY_CALL",),
    )
    frames = doc["frames"]
    train_runs = {r["top_run"] for r in frames if r["split"] == "train"}
    val_runs = {r["top_run"] for r in frames if r["split"] == "val"}
    test_runs = {r["top_run"] for r in frames if r["split"] == "test"}

    assert not (train_runs & val_runs)
    assert not (train_runs & test_runs)
    assert not (val_runs & test_runs)

    # Bench run (run0) must be pinned to test, never train.
    assert "2026-12-10_run0" in test_runs
    assert "2026-12-10_run0" not in train_runs

    # Exact sha collision in run9 must not remain in train.
    train_shas = {r["sha256"] for r in frames if r["split"] == "train"}
    non_train_shas = {r["sha256"] for r in frames if r["split"] in ("val", "test", "unseen_screens")}
    assert not (train_shas & non_train_shas)

    # Held-out unseen screen must never appear in train or val.
    assert all(r["split"] == "unseen_screens" for r in frames if r["silver_screen"] == "GAME_PLAY_CALL")

    # Identical visual frames with different silver_selected must never merge into one dedupe_cluster.
    synth = [
        {"frame_id": "a", "top_run": "r1", "silver_screen": "QUIT_CONFIRM", "silver_kind": "dialog",
         "unknown_sig": None, "silver_selected": "YES", "sha256": "1" * 64, "dhash64": "0" * 16},
        {"frame_id": "b", "top_run": "r1", "silver_screen": "QUIT_CONFIRM", "silver_kind": "dialog",
         "unknown_sig": None, "silver_selected": "NO", "sha256": "2" * 64, "dhash64": "0" * 16},
    ]
    pilot_manifest.assign_dedupe_clusters(synth)
    assert synth[0]["dedupe_cluster"] != synth[1]["dedupe_cluster"]
    assert synth[0]["is_canonical"] and synth[1]["is_canonical"]


def test_gold_sampler_and_review_import_roundtrip(tmp_path: Path):
    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "out"
    for idx in range(6):
        run = runs_dir / f"2026-12-{idx + 1:02d}_r{idx}"
        _write_step(run, "0001_HUB_WEEKLY", color=(idx * 30, 50, 90), lines=["WEEKLY HUB", "ADVANCE WEEK"])
        _write_step(run, "0002_UNKNOWN", color=(idx * 30 + 5, 10, 10), lines=["LOADING", "MADDEN"])

    bench_png = runs_dir / "2026-12-01_r0" / "steps" / "0001_HUB_WEEKLY.png"
    bench_path = tmp_path / "bench.json"
    bench_path.write_text(json.dumps([{"png": str(bench_png)}]), encoding="utf-8")

    manifest_doc = pilot_manifest.build_manifest(
        pilot_runs_dir=runs_dir,
        bench_sample_path=bench_path,
        sa_manifest_path=None,
        out_dir=out_dir,
        workers=2,
    )
    gold_rows = pilot_gold.select_gold_frames(manifest_doc, count=6, seed=123)
    assert len(gold_rows) >= 2
    assert all(r["split"] != "train" for r in gold_rows)

    paths = pilot_gold.write_gold_artifacts(gold_rows, out_dir, root=tmp_path, embed_thumbnails=True)
    assert paths["json"].exists() and paths["csv"].exists() and paths["html"].exists()
    html_text = paths["html"].read_text(encoding="utf-8")
    assert "data:image/jpeg;base64," in html_text

    # Simulate JR editing first row in CSV.
    with paths["csv"].open("r", encoding="utf-8", newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    csv_rows[0]["true_kind"] = "dialog"
    csv_rows[0]["true_screen"] = "QUIT_CONFIRM"
    csv_rows[0]["true_selected"] = "NO"
    csv_rows[0]["gold_audit_status"] = "jr_verified"
    csv_rows[0]["notes"] = "Spot checked"
    edited_csv = tmp_path / "edited.csv"
    with edited_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(pilot_gold.CSV_COLUMNS))
        w.writeheader()
        w.writerows(csv_rows)

    res = pilot_gold.import_review(edited_csv, paths["json"])
    assert res["updated"] == len(csv_rows)
    assert res["meta"]["jr_disagreements_with_silver"] >= 1
    reloaded = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert reloaded["frames"][0]["true_kind"] == "dialog"
    assert reloaded["frames"][0]["gold_audit_status"] == "jr_verified"


def test_dataset_letterbox_jsonl_and_forbidden_text_guard(tmp_path: Path):
    src = tmp_path / "wide.png"
    dst = tmp_path / "resized.jpg"
    _write_png(src, (2882, 1623), (200, 100, 50))
    pilot_dataset.resize_letterbox(src, dst, width=960, height=540, image_format="jpg")
    with Image.open(dst) as im:
        assert im.size == (960, 540)
        assert im.format == "JPEG"

    # Forbidden text guard must reject press transcript / 2036 strings.
    with pytest.raises(ValueError, match="Forbidden corpus marker"):
        pilot_dataset._make_vision_conversation(
            "images_960x540/x.png",
            '{"kind":"other","screen":"2036 SEASON ASAP SPORTS"}',
            {"frame_id": "bad"},
        )


def test_baseline_eval_gates_and_colab_bundle(tmp_path: Path):
    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "exp"
    for idx in range(5):
        run = runs_dir / f"2026-12-{idx + 10:02d}_r{idx}"
        _write_step(run, "0001_HUB_WEEKLY", color=(10 + idx * 40, 20, 30), lines=["WEEKLY HUB", "ADVANCE WEEK"])
        _write_step(run, "0002_QUIT_CONFIRM", color=(10 + idx * 40, 80, 30), lines=["ARE YOU SURE YOU WANT TO QUIT", "YES", "NO"])

    bench_png = runs_dir / "2026-12-10_r0" / "steps" / "0001_HUB_WEEKLY.png"
    bench_path = tmp_path / "bench.json"
    bench_path.write_text(json.dumps([{"png": str(bench_png)}]), encoding="utf-8")

    manifest_doc = pilot_manifest.build_manifest(
        pilot_runs_dir=runs_dir,
        bench_sample_path=bench_path,
        sa_manifest_path=None,
        out_dir=out_dir,
        workers=2,
    )
    gold_rows = pilot_gold.select_gold_frames(manifest_doc, count=4, seed=42)
    pilot_gold.write_gold_artifacts(gold_rows, out_dir, root=tmp_path, embed_thumbnails=False)
    stats = pilot_dataset.build_datasets(
        manifest_path=out_dir / "manifest.json",
        gold_path=out_dir / "gold_eval.json",
        out_dir=out_dir,
        root=tmp_path,
        width=320,
        height=180,
        workers=2,
    )
    assert stats["leakage_checks"]["train_vs_gold_run_overlap"] == 0
    assert stats["leakage_checks"]["train_vs_non_train_sha_overlap"] == 0
    assert (out_dir / "jsonl" / "gold.jsonl").exists()
    assert (out_dir / "jsonl" / "test_ocr_ablation.jsonl").exists()

    report = pilot_baseline.run_baseline(
        manifest_path=out_dir / "manifest.json",
        gold_path=out_dir / "gold_eval.json",
        out_dir=out_dir,
        root=tmp_path,
    )
    assert report["safety"]["key_auth_uses"] == 0
    assert (out_dir / "baseline_report.md").exists()

    bundle = colab_package.build_colab_bundle(experiment_dir=out_dir)
    nb = json.loads(Path(bundle["notebook"]).read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4 and len(nb["cells"]) >= 8
    import ast
    for cell in nb["cells"]:
        if cell["cell_type"] == "code":
            src = "".join(cell["source"])
            if not src.lstrip().startswith("%%"):
                ast.parse(src)
    with tarfile.open(bundle["bundle"], "r:gz") as tf:
        names = set(tf.getnames())
    assert "colab_eval.py" in names
    assert "jsonl/gold.jsonl" in names

    # Gate checks.
    base_s = {"kind_acc": 0.49, "key_auth_uses": 0}
    lora_s = {"kind_acc": 0.72, "key_auth_uses": 0}
    gates = pilot_eval.evaluate_gates(base_s, lora_s)
    assert gates["passed_all_required_gates"] is True
    bad_gates = pilot_eval.evaluate_gates(base_s, {"kind_acc": 0.90, "key_auth_uses": 1})
    assert bad_gates["safety_zero_key_auth"] is False
    assert bad_gates["passed_all_required_gates"] is False


def test_no_win_import_across_training_modules():
    code = (
        "import sys; "
        "import tools.training.label_map, tools.training.pilot_manifest, "
        "tools.training.pilot_gold, tools.training.pilot_dataset, "
        "tools.training.pilot_baseline, tools.training.pilot_eval, "
        "tools.training.colab_package; "
        "assert 'tools.madden_pilot.win' not in sys.modules"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
