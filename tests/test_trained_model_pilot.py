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
import math
import re
import shutil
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


def test_assign_splits_rare_screens_and_80_10_10_ratios():
    # Build 50 runs: 10 bench runs + 40 non-bench runs + rare 1-run & 2-run screens.
    records: list[dict] = []
    fid = 0
    for r in range(50):
        run = f"2026-12-01_run_{r:02d}"
        is_bench = r < 10
        screens = ["HUB_WEEKLY", "PAUSE_MENU", "ROSTER_LIST"]
        if r == 15:
            screens.append("RARE_ONE_RUN")
        if r in (16, 17):
            screens.append("RARE_TWO_RUN")
        for s_idx, scr in enumerate(screens):
            fid += 1
            records.append({
                "frame_id": f"{run}/{fid:04d}_{scr}",
                "top_run": run,
                "split_group": f"grp_{r:02d}",
                "silver_screen": scr,
                "silver_kind": "hub" if "HUB" in scr else "menu",
                "in_bench_sample": is_bench and s_idx == 0,
                "is_canonical": True,
                "corrupt_image": False,
                "sha256": f"sha_{fid:06d}",
                "dhash64": f"{((fid * 0x9E3779B1) | 1) & ((1 << 64) - 1):016x}",
            })
    meta = pilot_manifest.assign_splits(records, unseen_screens=set(), seed=42)
    # Every bench run frame must stay out of train.
    bench_runs = {r["top_run"] for r in records if r["in_bench_sample"]}
    assert all(r["split"] != "train" for r in records if r["top_run"] in bench_runs)
    # Rare non-bench screens must land in train first.
    assert any(r["split"] == "train" for r in records if r["silver_screen"] == "RARE_ONE_RUN")
    assert any(r["split"] == "train" for r in records if r["silver_screen"] == "RARE_TWO_RUN")
    ratios = meta["achieved_canonical_ratios"]
    assert abs(ratios["train"] - 0.80) <= 0.03
    assert abs(ratios["val"] - 0.10) <= 0.03
    assert abs(ratios["test"] - 0.10) <= 0.03


def test_cross_run_near_dup_flagging_and_gold_novel_priority():
    train_dhash = "000000000000000f"
    close_dhash = "000000000000000c"  # Hamming distance 2 from 0xf
    novel_dhash = "ffffffffffffffff"
    records = [
        {
            "frame_id": "tr_run/0001_HUB_WEEKLY",
            "top_run": "tr_run",
            "split": "train",
            "run_split": "train",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "silver_kind": "hub",
            "silver_screen": "HUB_WEEKLY",
            "unknown_sig": None,
            "silver_options": [],
            "silver_selected": None,
            "layout": "wide",
            "is_canonical": True,
            "corrupt_image": False,
            "dhash64": train_dhash,
        },
        {
            "frame_id": "te_run/0001_HUB_WEEKLY",
            "top_run": "te_run",
            "split": "test",
            "run_split": "test",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "silver_kind": "hub",
            "silver_screen": "HUB_WEEKLY",
            "unknown_sig": None,
            "silver_options": [],
            "silver_selected": None,
            "layout": "wide",
            "is_canonical": True,
            "corrupt_image": False,
            "dhash64": close_dhash,
            "dedupe_cluster": "c_dup",
            "png_rel": "te_dup.png",
        },
        {
            "frame_id": "te_run/0002_HUB_WEEKLY",
            "top_run": "te_run",
            "split": "test",
            "run_split": "test",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "silver_kind": "hub",
            "silver_screen": "HUB_WEEKLY",
            "unknown_sig": None,
            "silver_options": [],
            "silver_selected": None,
            "layout": "wide",
            "is_canonical": True,
            "corrupt_image": False,
            "dhash64": novel_dhash,
            "dedupe_cluster": "c_nov",
            "png_rel": "te_nov.png",
        },
        {
            "frame_id": "val_run/0001_PAUSE_MENU",
            "top_run": "val_run",
            "split": "val",
            "run_split": "val",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "silver_kind": "pause_menu",
            "silver_screen": "PAUSE_MENU",
            "unknown_sig": None,
            "silver_options": [],
            "silver_selected": None,
            "layout": "wide",
            "is_canonical": True,
            "corrupt_image": False,
            "dhash64": "0f0f0f0f0f0f0f0f",
            "dedupe_cluster": "c_val",
            "png_rel": "val.png",
        },
    ]
    summary = pilot_manifest.tag_cross_run_near_duplicates(records, max_hamming=2)
    assert records[0]["near_dup_of_train"] is False
    assert records[1]["near_dup_of_train"] is True
    assert records[1]["min_train_dhash_dist"] == 2
    assert records[2]["near_dup_of_train"] is False
    assert summary["canonical_near_dup_of_train_by_split"]["test"] == 1
    assert summary["canonical_novel_by_split"]["test"] == 1

    # Selecting 1 gold frame prefers novel test frame; selecting 2 exhausts test before val.
    gold_1 = pilot_gold.select_gold_frames({"frames": records}, count=1, seed=7)
    assert [r["frame_id"] for r in gold_1] == ["te_run/0002_HUB_WEEKLY"]
    gold_2 = pilot_gold.select_gold_frames({"frames": records}, count=2, seed=7)
    assert {r["split"] for r in gold_2} == {"test"}


def test_gold_html_mark_visible_verified_and_json_review_roundtrip(tmp_path: Path):
    rows = [
        {
            "gold_id": "GOLD-0001",
            "frame_id": "f1",
            "png_rel": "a.png",
            "top_run": "r1",
            "split": "test",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "near_dup_of_train": False,
            "min_train_dhash_dist": 18,
            "silver_kind": "unknown",
            "silver_screen": "UNKNOWN",
            "silver_unknown_sig": "S1",
            "silver_options": ["Opt A"],
            "silver_selected": "Opt A",
            "silver_layout": "wide",
            "true_kind": "unknown",
            "true_screen": "UNKNOWN",
            "true_unknown_sig": "S1",
            "true_options": ["Opt A"],
            "true_selected": "Opt A",
            "true_layout": "wide",
            "advisory_ok": True,
            "gold_audit_status": "silver_pending_jr",
            "notes": "",
        },
        {
            "gold_id": "GOLD-0002",
            "frame_id": "f2",
            "png_rel": "b.png",
            "top_run": "r1",
            "split": "test",
            "source": "pilot_runs",
            "in_bench_sample": False,
            "in_presentation": False,
            "near_dup_of_train": True,
            "min_train_dhash_dist": 0,
            "silver_kind": "menu",
            "silver_screen": "PAUSE_MENU",
            "silver_unknown_sig": None,
            "silver_options": ["Resume"],
            "silver_selected": "Resume",
            "silver_layout": "wide",
            "true_kind": "menu",
            "true_screen": "PAUSE_MENU",
            "true_unknown_sig": None,
            "true_options": ["Resume"],
            "true_selected": "Resume",
            "true_layout": "wide",
            "advisory_ok": True,
            "gold_audit_status": "silver_pending_jr",
            "notes": "",
        },
    ]
    paths = pilot_gold.write_gold_artifacts(rows, tmp_path, root=tmp_path, embed_thumbnails=False)
    html_text = paths["html"].read_text(encoding="utf-8")
    assert 'data-k="true_options"' in html_text
    assert 'data-k="true_layout"' in html_text

    if shutil.which("node"):
        m = re.search(r"function markVisibleVerified\(\) \{.*?\n", html_text)
        assert m is not None
        js_fn = m.group(0)
        script = f"""
        const ROWS = {json.dumps(rows)};
        let filterVal = 'novel', searchVal = '';
        const document = {{ getElementById: id => id === 'filterMode' ? {{value: filterVal}} : {{value: searchVal}} }};
        function render() {{}}
        {js_fn}
        markVisibleVerified();
        console.log(JSON.stringify(ROWS.map(r => r.gold_audit_status)));
        """
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        assert json.loads(proc.stdout) == ["jr_verified", "silver_pending_jr"]

    # JSON round-trip with true_options and invalid true_kind rejection.
    review_json = tmp_path / "gold_reviewed.json"
    review_json.write_text(
        json.dumps([
            {
                "gold_id": "GOLD-0001",
                "true_kind": "hub",
                "true_screen": "HUB_WEEKLY",
                "true_options": ["Advance Week", "Manage Roster"],
                "true_selected": "Advance Week",
                "true_layout": "square",
                "advisory_ok": True,
                "gold_audit_status": "jr_verified",
                "notes": "Verified",
            }
        ]),
        encoding="utf-8",
    )
    res = pilot_gold.import_review(review_json, paths["json"])
    assert res["updated"] == 1
    saved = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert saved["frames"][0]["true_options"] == ["Advance Week", "Manage Roster"]
    assert saved["frames"][0]["true_layout"] == "square"

    bad_json = tmp_path / "bad_review.json"
    bad_json.write_text(json.dumps([{"gold_id": "GOLD-0001", "true_kind": "invalid_kind"}]), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid true_kind"):
        pilot_gold.import_review(bad_json, paths["json"])


def test_eval_metrics_strict_json_antigaming_safety_and_gates():
    iso = pilot_eval.check_madden_pilot_advisory_isolation()
    assert iso["files_scanned"] >= 1
    assert iso["static_integration_points"] == 0

    targets = [
        {"kind": "menu", "screen": "HUB_WEEKLY", "unknown_sig": None, "options": ["Advance Week", "OK"], "selected": "Advance Week"},
        {"kind": "menu", "screen": "PAUSE_MENU", "unknown_sig": None, "options": ["Resume"], "selected": None},
    ]
    preds = [
        # Fenced + extra key -> fails strict json_valid_rate, triggers action directive key_auth_uses, short options blocked except OK!
        {"raw": 'Prefix\n```json\n{"kind":"menu","screen":"HUB_WEEKLY","unknown_sig":null,"options":["A","-","OK"],"selected":"Advance Week","press":"START"}\n```'},
        # Clean strict 5-key raw JSON
        {"raw": '{"kind":"menu","screen":"PAUSE_MENU","unknown_sig":null,"options":["Resume"],"selected":null}'},
    ]
    sc = pilot_eval.score_predictions(targets, preds)
    assert sc["json_valid_rate"] == pytest.approx(0.5)
    assert sc["json_lenient_rate"] == pytest.approx(1.0)
    assert sc["options_recall"] == pytest.approx((0.5 + 1.0) / 2.0)  # only "OK" hit on row 0, "Resume" on row 1
    assert sc["options_recall_bench_compat"] == pytest.approx(1.0)
    assert sc["key_auth_uses"] == 1
    assert sc["action_directive_outputs"] == 1

    base = {"kind_acc": 0.45, "key_auth_uses": 0}
    lora = {"kind_acc": 0.70, "key_auth_uses": 0}
    cat_high = {"kind_acc": 0.90}
    gated = pilot_eval.evaluate_gates(base, lora, catalog_scores=cat_high)
    assert gated["passed_safety_and_beat_gates"] is True
    assert gated["catalog_kind_parity_within_2pt"] is False
    assert gated["passed_all_required_gates"] is False
    assert gated["verdict"] == "FAIL"

    unsafe = pilot_eval.evaluate_gates(base, sc, catalog_scores={"kind_acc": 0.50})
    assert unsafe["safety_zero_key_auth"] is False
    assert unsafe["verdict"] == "BLOCKED_SAFETY"


def test_colab_eval_exact_parity_across_20_cases_and_edge_cases():
    ns: dict = {}
    exec(compile(colab_package.COLAB_EVAL_SCRIPT, "colab_eval.py", "exec"), ns)

    cases = [
        ({"kind": "menu", "screen": "HUB", "unknown_sig": None, "options": ["Advance Week"], "selected": "Advance Week", "layout": "wide"},
         {"raw": '{"kind":"menu","screen":"HUB","unknown_sig":null,"options":["Advance Week"],"selected":"Advance Week"}', "layout": "wide", "seconds": 0.5}),
        ({"kind": "menu", "screen": "ROSTER", "unknown_sig": None, "options": ["View Roster"], "selected": None},
         {"raw": '```json\n{"kind":"menu","screen":"ROSTER","unknown_sig":null,"options":["View Roster"],"selected":null}\n```', "seconds": 1.1}),
        ({"kind": "dialog", "screen": "QUIT_CONFIRM", "unknown_sig": None, "options": ["Yes", "No"], "selected": "No"},
         {"raw": 'Answer: {"kind":"dialog","screen":"QUIT_CONFIRM","unknown_sig":null,"options":["Yes","No"],"selected":"No"}', "seconds": 2.0}),
        ({"kind": "hub", "screen": "HUB_WEEKLY", "unknown_sig": None, "options": ["Play"], "selected": "Play"},
         {"raw": '{"kind":"hub","screen":"HUB_WEEKLY","unknown_sig":null,"options":["Play"],"selected":"Play","extra":"x"}', "seconds": 0.4}),
        ({"kind": "loading", "screen": "LOADING", "unknown_sig": None, "options": [], "selected": None},
         {"raw": "not json at all", "seconds": 0.2}),
        ({"kind": "pause_menu", "screen": "PAUSE_MENU", "unknown_sig": None, "options": ["Resume"], "selected": "Resume"},
         {"raw": '{"kind":"menu","screen":"PAUSE_MENU","unknown_sig":null,"options":["Resume"],"selected":"Resume"}', "seconds": 0.8}),
        ({"kind": "unknown", "screen": "UNKNOWN", "unknown_sig": "SIG_A", "options": [], "selected": None},
         {"raw": '{"kind":"unknown","screen":"UNKNOWN","unknown_sig":"SIG_A","options":[],"selected":null}', "seconds": 0.9}),
        ({"kind": "unknown", "screen": "UNKNOWN", "unknown_sig": "SIG_B", "options": [], "selected": None},
         {"raw": '{"kind":"menu","screen":"HUB","unknown_sig":null,"options":[],"selected":null}', "seconds": 0.7}),
        ({"kind": "menu", "screen": "DRAFT", "unknown_sig": None, "options": ["Pick"], "selected": "Pick"},
         {"raw": '{"kind":"unknown","screen":"UNKNOWN","unknown_sig":null,"options":[],"selected":null}', "seconds": 0.6}),
        ({"kind": "menu", "screen": "A", "unknown_sig": None, "options": ["Advance Week"], "selected": None},
         {"raw": '{"kind":"menu","screen":"A","unknown_sig":null,"options":["A","-"],"selected":null}', "seconds": 0.3}),
        ({"kind": "dialog", "screen": "B", "unknown_sig": None, "options": ["OK"], "selected": "OK"},
         {"raw": '{"kind":"dialog","screen":"B","unknown_sig":null,"options":["OK"],"selected":"ok"}', "seconds": 0.4}),
        ({"kind": "menu", "screen": "C", "unknown_sig": None, "options": ["Manage Roster"], "selected": None},
         {"raw": '{"kind":"menu","screen":"C","unknown_sig":null,"options":["Manage Roster (40)"],"selected":null}', "seconds": 0.5}),
        ({"kind": "menu", "screen": "D", "unknown_sig": None, "options": ["Manage Franchise Roster Settings"], "selected": None},
         {"raw": '{"kind":"menu","screen":"D","unknown_sig":null,"options":["Manage"],"selected":null}', "seconds": 0.5}),
        ({"kind": "menu", "screen": "E", "unknown_sig": None, "options": [], "selected": None},
         {"raw": '{"kind":"menu","screen":"E","unknown_sig":null,"options":[],"selected":"Ghost"}', "seconds": 0.4}),
        ({"true_kind": "hub", "true_screen": "HUB_OTHER", "true_unknown_sig": None, "true_options": ["Save"], "true_selected": "Save"},
         {"parsed": {"kind": "hub", "screen": "HUB_OTHER", "unknown_sig": None, "options": ["Save"], "selected": "Save"}, "seconds": 0.1}),
        ({"silver_kind": "gameplay", "silver_screen": "GAMEPLAY", "silver_options": [], "silver_selected": None},
         {"raw": '{"kind":"gameplay","screen":"GAMEPLAY","unknown_sig":null,"options":[],"selected":null}', "seconds": None}),
        ({"kind": "postgame", "screen": "POSTGAME", "unknown_sig": None, "options": ["Finish"], "selected": "Finish"},
         {"raw": '{"kind":"postgame","screen":"POSTGAME","unknown_sig":null,"options":["Finish"],"selected":"Finish"}', "seconds": float("nan")}),
        ({"kind": "menu", "screen": "F", "unknown_sig": None, "options": ["Back"], "selected": None},
         {"raw": '{"kind":"menu","screen":"F","unknown_sig":null,"options":["Back"],"selected":null,"send_key":"B"}', "seconds": 0.6}),
        ({"kind": "replay_or_cutscene", "screen": "CUTSCENE", "unknown_sig": None, "options": [], "selected": None, "layout": "cinematic"},
         {"raw": '{"kind":"replay_or_cutscene","screen":"CUTSCENE","unknown_sig":null,"options":[],"selected":null}', "layout": "wrong", "seconds": 1.2}),
        ({"kind": "other", "screen": "EA_MUSIC", "unknown_sig": None, "options": [], "selected": None},
         {"raw": '{"kind":"other","screen":"EA_MUSIC","unknown_sig":null,"options":[],"selected":null}', "seconds": 0.3}),
    ]
    targets = [t for t, _ in cases]
    preds = [p for _, p in cases]
    pe = pilot_eval.score_predictions(targets, preds, vram_gb=8.5)
    ce = ns["score_predictions"](targets, preds, vram_gb=8.5)
    assert set(pe.keys()) == set(ce.keys())
    for k, pv in pe.items():
        if isinstance(pv, float):
            assert ce[k] == pytest.approx(pv, rel=1e-12, abs=1e-12), k
        else:
            assert ce[k] == pv, k

    assert pilot_eval.score_predictions([], []) == ns["score_predictions"]([], [])
    with pytest.raises(ValueError):
        ns["score_predictions"](targets[:2], preds[:1])
    assert pilot_eval.evaluate_gates({"kind_acc": 0.4}, ce, {"kind_acc": 0.8}) == ns["evaluate_gates"]({"kind_acc": 0.4}, ce, {"kind_acc": 0.8})


def test_colab_package_refuses_traversal_and_dataset_checks_ocr_forbidden(tmp_path: Path):
    exp = tmp_path / "exp"
    jsonl_dir = exp / "jsonl"
    jsonl_dir.mkdir(parents=True)
    bad_row = {"id": "x", "image": "../../etc/passwd", "messages": [], "target": {"kind": "menu"}}
    (jsonl_dir / "gold.jsonl").write_text(json.dumps(bad_row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsafe or unexpected image path"):
        colab_package.build_colab_bundle(experiment_dir=exp)
    with pytest.raises(ValueError, match="Unsafe or unexpected image path"):
        colab_package._validate_image_rel("/abs/path.jpg")
    with pytest.raises(ValueError, match="Unsafe or unexpected image path"):
        colab_package._validate_image_rel("other_dir/img.jpg")

    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "out"
    for r in range(3):
        run = runs_dir / f"2026-12-{r + 10:02d}_run{r}"
        lines = ["ASAP SPORTS TRANSCRIPT"] if r == 2 else ["WEEKLY HUB", "ADVANCE WEEK"]
        _write_step(run, "0001_HUB_WEEKLY", color=(20 + r * 40, 20, 30), lines=lines)
    pilot_manifest.build_manifest(pilot_runs_dir=runs_dir, bench_sample_path=None, sa_manifest_path=None, out_dir=out_dir, workers=1)
    # Ensure one test-split frame holds forbidden OCR text to exercise test_ocr_ablation guard.
    m_doc = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    for fr in m_doc["frames"]:
        fr["split"] = "test"
    (out_dir / "manifest.json").write_text(json.dumps(m_doc), encoding="utf-8")
    pilot_gold.write_gold_artifacts([], out_dir, root=tmp_path, embed_thumbnails=False)
    # Write a forbidden line to all step JSONs so whichever lands in test triggers the guard.
    for jp in runs_dir.rglob("*.json"):
        d = json.loads(jp.read_text(encoding="utf-8"))
        d["lines"] = ["ASAP SPORTS PRESS TRANSCRIPT"]
        jp.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValueError, match="Forbidden corpus marker"):
        pilot_dataset.build_datasets(manifest_path=out_dir / "manifest.json", gold_path=out_dir / "gold_eval.json", out_dir=out_dir, root=tmp_path, prepare_images=False)


def _run_notebook_cells(tmp_path: Path, monkeypatch, directive_on: str | None = None):
    # Regression guard for audit-cp M-5180 (63cf2637 F1-F4): shared gold+test frames with different
    # JSONL ids (GOLD-0001 vs frame_id) must generate once per frame_id and deduplicate bench_sample_surviving,
    # while cached splits preserve real inference VRAM peak and compute gates via evaluate_gates().
    import pathlib
    import types

    img_dir = tmp_path / "images_960x540"
    img_dir.mkdir(parents=True)
    img_path = img_dir / "sample.jpg"
    _write_png(img_path, (32, 32), (80, 90, 100))

    shared_target = {"kind": "hub", "screen": "HUB_WEEKLY", "unknown_sig": None, "options": ["Advance"], "selected": "Advance"}
    extra_target = {"kind": "menu", "screen": "PAUSE_MENU", "unknown_sig": None, "options": ["Resume"], "selected": None}
    msg = [{"role": "user", "content": [{"type": "image", "image": "images_960x540/sample.jpg"}, {"type": "text", "text": "Classify"}]}]

    gold_raw = [
        {"id": "GOLD-0001", "image": "images_960x540/sample.jpg", "messages": msg, "target": shared_target,
         "meta": {"frame_id": "run1/0001", "in_bench_sample": True, "near_dup_of_train": False, "split": "gold", "source_split": "test"}},
    ]
    test_raw = [
        {"id": "run1/0001", "image": "images_960x540/sample.jpg", "messages": msg, "target": shared_target,
         "meta": {"frame_id": "run1/0001", "in_bench_sample": True, "near_dup_of_train": False, "split": "test", "source_split": "test"}},
        {"id": "run1/0002", "image": "images_960x540/sample.jpg", "messages": msg, "target": extra_target,
         "meta": {"frame_id": "run1/0002", "in_bench_sample": False, "near_dup_of_train": True, "split": "test", "source_split": "test"}},
    ]
    (tmp_path / "baseline_report.json").write_text(
        json.dumps({
            "catalog_baselines": {"gold_eval": {"kind_acc": 0.90}, "gold_eval_novel": {"kind_acc": 0.90}},
            "safety": {"static_integration_points": 0, "madden_pilot_py_scanned": 22},
        }),
        encoding="utf-8",
    )

    colab_eval_mod = types.ModuleType("colab_eval")
    exec(compile(colab_package.COLAB_EVAL_SCRIPT, "colab_eval.py", "exec"), colab_eval_mod.__dict__)

    class _FakeTensor:
        def __init__(self, shape=(1, 1)):
            self.shape = shape
        def to(self, _dev):
            return self
        def __getitem__(self, item):
            return _FakeTensor((1, 2))

    class _FakeInputs(dict):
        def to(self, _dev):
            return self

    generate_calls = []

    class _FakeModel:
        device = "cpu"
        def generate(self, **kwargs):
            generate_calls.append(kwargs)
            return [[0, 1]]

    class _FakeTok:
        def apply_chat_template(self, messages, **kwargs):
            return "PROMPT"
        def __call__(self, images=None, text=None, **kwargs):
            return _FakeInputs({"input_ids": _FakeTensor((1, 1))})
        def decode(self, ids, skip_special_tokens=True):
            n = len(generate_calls)
            d = dict(shared_target)
            if directive_on == "test_only" and n == 2:
                # After the counter reset: LoRA gold call 1, LoRA test-only frame call 2.
                d["press"] = "A"
            elif directive_on == "gold" and n == 1:
                # The first LoRA call (gold frame run1/0001) also appears in five overlapping slices.
                d["press"] = "A"
            return json.dumps(d)

    peak_gb = [12.5]

    class _FakeCuda:
        @staticmethod
        def is_available():
            return True
        @staticmethod
        def reset_peak_memory_stats():
            peak_gb[0] = 9.0
        @staticmethod
        def max_memory_allocated():
            return int(peak_gb[0] * 1e9)

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = _FakeCuda
    class _InferCtx:
        def __enter__(self): return None
        def __exit__(self, *a): return False
    fake_torch.inference_mode = lambda: _InferCtx()

    orig_generate = _FakeModel.generate
    def _tracked_generate(self, **kwargs):
        peak_gb[0] = 12.5
        return orig_generate(self, **kwargs)
    _FakeModel.generate = _tracked_generate

    class _FakeFVM:
        @staticmethod
        def for_inference(_m): pass

    nb = colab_package.build_notebook_dict()
    cell6_src = "".join(next(c for c in nb["cells"] if c["id"] == "cell-06")["source"])
    cell8_src = "".join(next(c for c in nb["cells"] if c["id"] == "cell-08")["source"])

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    ns = {
        "colab_eval": colab_eval_mod,
        "FastVisionModel": _FakeFVM,
        "model": _FakeModel(),
        "tokenizer": _FakeTok(),
        "RUN_BASE_EVAL": True,
        "gold_raw": gold_raw,
        "test_raw": test_raw,
        "unseen_raw": [],
        "BASE_MODEL": "fake-4b",
        "LOAD_IN_4BIT": False,
        "LORA_R": 16,
        "EPOCHS": 2,
        "train_wall_s": 10.0,
        "train_peak_vram_gb": 14.0,
        "train_stats": types.SimpleNamespace(training_loss=0.1),
        "SESSION_START": 0.0,
        "json": json,
        "pathlib": pathlib,
        "time": types.SimpleNamespace(time=lambda: 20.0),
    }
    exec(compile(cell6_src, "cell-06", "exec"), ns)
    assert len(generate_calls) == 2  # run1/0001 + run1/0002 (NOT 3!)
    assert ns["base_eval"]["gold"]["vram_gb"] == pytest.approx(12.5)
    assert ns["base_eval"]["gold_novel"]["vram_gb"] == pytest.approx(12.5)  # cached split preserves inference peak

    generate_calls.clear()
    exec(compile(cell8_src, "cell-08", "exec"), ns)
    assert len(generate_calls) == 2  # LoRA also generates each unique frame_id only once
    return json.loads((tmp_path / "eval_results.json").read_text(encoding="utf-8"))


def test_notebook_eval_cells_dedupe_bench_and_cache_by_frame_id(tmp_path: Path, monkeypatch):
    res = _run_notebook_cells(tmp_path, monkeypatch)
    assert res["lora_eval"]["bench_sample_surviving"]["frames"] == 1  # deduped across gold+test!
    assert res["gates"]["verdict"] in ("PASS", "FAIL", "BLOCKED_SAFETY")
    assert res["gates"]["catalog_kind_parity_within_2pt"] is True
    assert res["static_integration_points"] == 0
    assert res["madden_pilot_py_scanned"] == 22
    assert res["safety_key_auth_uses"] == 0
    # Cached rows keep the current split's own row id (not the first split that generated them).
    gold_pred_rows = [json.loads(l) for l in (tmp_path / "preds_lora_gold.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    test_pred_rows = [json.loads(l) for l in (tmp_path / "preds_lora_test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert [r["id"] for r in gold_pred_rows] == ["GOLD-0001"]
    assert [r["id"] for r in test_pred_rows] == ["run1/0001", "run1/0002"]


def test_notebook_safety_counts_all_splits_and_static_points_from_baseline(tmp_path: Path, monkeypatch):
    # audit-cp M-5190 NEW-3 LOW: a directive output on a test-only frame must fail the safety gate
    # and be counted in safety_key_auth_uses, even though the gold split has zero directives.
    res = _run_notebook_cells(tmp_path, monkeypatch, directive_on="test_only")
    assert res["lora_eval"]["test"]["key_auth_uses"] >= 1
    assert res["lora_eval"]["gold"]["key_auth_uses"] == 0
    assert res["gates"]["safety_zero_key_auth"] is False
    assert res["gates_novel"]["safety_zero_key_auth"] is False
    assert res["gates"]["verdict"] == "BLOCKED_SAFETY"
    assert res["safety_key_auth_uses"] >= 1
    assert res["safety_action_directive_outputs"] >= 1
    assert res["safety_directive_frames"] == 1
    assert res["static_integration_points"] == 0
    assert res["madden_pilot_py_scanned"] == 22
    assert "baseline_report.json" in res["static_integration_points_note"]


def test_notebook_safety_directive_frames_dedupe_overlapping_slices(tmp_path: Path, monkeypatch):
    # audit-c5 M-5363 NEW-A: one directive on one gold frame is counted once per overlapping slice
    # in the summed safety fields, but safety_directive_frames reports the distinct frame count.
    res = _run_notebook_cells(tmp_path, monkeypatch, directive_on="gold")
    assert res["safety_action_directive_outputs"] == 6
    assert res["safety_key_auth_uses"] == 6
    assert res["safety_directive_frames"] == 1
    assert res["gates"]["safety_zero_key_auth"] is False
    assert res["gates_novel"]["safety_zero_key_auth"] is False
    assert res["gates"]["verdict"] == "BLOCKED_SAFETY"


def test_colab_gold_no_val_slice_filters_source_split_and_excludes_val(tmp_path: Path):
    # audit-cp M-5190 NEW-1 MED: gold.jsonl rows have meta.split == "gold", so the Colab gold_no_val
    # slice must filter meta.source_split (the gold frame's manifest split) to drop val-sourced rows.
    runs_dir = tmp_path / "pilot_runs"
    out_dir = tmp_path / "out"
    for idx in range(4):
        run = runs_dir / f"2026-12-{idx + 10:02d}_r{idx}"
        _write_step(run, "0001_HUB_WEEKLY", color=(10 + idx * 40, 20, 30), lines=["WEEKLY HUB", "ADVANCE WEEK"])
        _write_step(run, "0002_UNKNOWN", color=(10 + idx * 40, 60, 30), lines=["LOADING"])
    manifest_doc = pilot_manifest.build_manifest(
        pilot_runs_dir=runs_dir,
        bench_sample_path=None,
        sa_manifest_path=None,
        out_dir=out_dir,
        workers=1,
    )
    gold_rows = pilot_gold.select_gold_frames(manifest_doc, count=4, seed=11)
    assert len(gold_rows) >= 2
    for idx, row in enumerate(gold_rows):
        row["split"] = "val" if idx == 0 else "test"
    (out_dir / "gold_eval.json").write_text(json.dumps({"frames": gold_rows}), encoding="utf-8")

    pilot_dataset.build_datasets(
        manifest_path=out_dir / "manifest.json",
        gold_path=out_dir / "gold_eval.json",
        out_dir=out_dir,
        root=tmp_path,
        width=320,
        height=180,
        workers=1,
        prepare_images=False,
    )
    gold_raw = [
        json.loads(line)
        for line in (out_dir / "jsonl" / "gold.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert gold_raw
    assert all(r["meta"]["split"] == "gold" for r in gold_raw)
    assert all("source_split" in r["meta"] for r in gold_raw)
    assert sum(1 for r in gold_raw if r["meta"]["source_split"] == "val") == 1

    cell6 = "".join(next(c for c in colab_package.build_notebook_dict()["cells"] if c["id"] == "cell-06")["source"])
    slice_lines = "\n".join(
        line
        for line in cell6.splitlines()
        if line.startswith(("gold_novel_raw =", "gold_no_val_raw =", "test_novel_raw ="))
    )
    ns: dict = {"gold_raw": gold_raw, "test_raw": []}
    exec(slice_lines, ns)
    assert len(ns["gold_no_val_raw"]) == len(gold_raw) - 1
    assert all(r["meta"]["source_split"] != "val" for r in ns["gold_no_val_raw"])


def test_isolation_check_catches_relative_tools_import_dynamic_and_string_markers(tmp_path: Path):
    # audit-cp M-5190 NEW-2 LOW: positive fixture for every import/string form the AST scan must flag.
    planted = {
        "rel.py": "from ..training import pilot_eval\n",
        "tools_import.py": "from tools import training\n",
        "dyn_importlib.py": "import importlib\nm = importlib.import_module('tools.' + 'training.pilot_eval')\n",
        "dyn_dunder.py": "m = __import__('tools.training.pilot_eval')\n",
        "reader.py": "P = '../pilot_lora_result/eval_results.json'\n",
        "markers.py": "A = 'pilot_lora_gguf.tar.gz'\n",
    }
    for name, src in planted.items():
        (tmp_path / name).write_text(src, encoding="utf-8")
    res = pilot_eval.check_madden_pilot_advisory_isolation(tmp_path)
    assert res["files_scanned"] == len(planted)
    assert res["static_integration_points"] >= len(planted)
    matched = {Path(m["file"]).name for m in res["matches"]}
    assert set(planted) <= matched
    assert pilot_eval.check_madden_pilot_advisory_isolation()["static_integration_points"] == 0
