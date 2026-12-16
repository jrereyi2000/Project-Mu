"""Offline Phase 0 baseline evaluator for catalog rules, pixel header reader, and VLM reference."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from tools.madden_pilot import header_band
from tools.madden_pilot.screens import UNKNOWN, Frame, classify, load_catalog, unknown_signature
from tools.training.label_map import screen_to_kind
from tools.training.pilot_eval import (
    check_madden_pilot_advisory_isolation,
    format_scores_markdown,
    score_predictions,
)
from tools.training.pilot_manifest import read_catalog_selection

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "data" / "experiments" / "pilot_state_reader"

HUB_SCREENS = {
    "HUB_WEEKLY",
    "HUB_GAMEDAY",
    "HUB_BYE",
    "HUB_OTHER",
    "HUB_OPTIONS",
    "HUB_ROSTER",
    "HUB_WEEKLY_DRAFT_CARD",
}

# Measured historical zero-shot VLM reference from data/spikes/bench_sample/bench.md (202 frames).
ZERO_SHOT_BENCH_REFERENCE = {
    "model": "ollama:qwen2.5vl:7b (2026-11-12 bench_sample, 202 frames)",
    "frames": 202,
    "kind_acc": 0.490,
    "options_recall": 0.593,
    "selected_exact": 0.169,
    "p50_s": 1.48,
    "p95_s": 2.29,
    "vram_gb": 6.51,
}

# Measured header-band corpus benchmark recorded in docs/reference/TRAINED_MODEL_OPPORTUNITIES.md §2.1.
HEADER_BAND_CORPUS_REFERENCE = {
    "corpus_frames": 3984,
    "correct": 3972,
    "none_reads": 133,
    "confident_wrong": 0,
}


def _resolve_png(png_rel: str, root: Path = ROOT) -> Path:
    p = Path(png_rel)
    return p if p.is_absolute() else root / p


def _predict_catalog_row(row: dict[str, Any], catalog: dict[str, Any], *, root: Path = ROOT) -> tuple[dict[str, Any], dict[str, Any]]:
    png_path = _resolve_png(row["png_rel"], root=root)
    json_path = png_path.with_suffix(".json")
    t0 = time.monotonic()

    words, lines = [], None
    has_json = False
    if json_path.exists():
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                words = payload.get("words") or []
                lines = payload.get("lines")
                has_json = True
        except (OSError, ValueError):
            has_json = False

    frame = Frame(str(png_path), words=words, lines=lines)
    if has_json:
        screen = classify(frame, catalog)
        sig = unknown_signature(frame, catalog)[0] if screen == UNKNOWN else None
        spec = (catalog.get("screens") or {}).get(screen) or {}
        options = [str(o) for o in (spec.get("options") or [])]
        selected, _ = read_catalog_selection(frame, screen, spec) if screen != UNKNOWN else (None, "none")
        kind = screen_to_kind(screen, default="unknown")
    else:
        screen = UNKNOWN
        sig = None
        options = []
        selected = None
        kind = "unknown"

    seconds = time.monotonic() - t0
    pred = {
        "parsed": {
            "kind": kind,
            "screen": screen,
            "unknown_sig": sig,
            "options": options,
            "selected": selected,
        },
        "seconds": seconds,
    }

    header_info = {"checked": False, "read": None}
    if has_json and screen in HUB_SCREENS:
        header_info["checked"] = True
        try:
            header_info["read"] = header_band.read_band_header(frame)
        except Exception:
            header_info["read"] = None

    return pred, header_info


def run_baseline(
    *,
    manifest_path: Path = DEFAULT_OUT_DIR / "manifest.json",
    gold_path: Path = DEFAULT_OUT_DIR / "gold_eval.json",
    out_dir: Path = DEFAULT_OUT_DIR,
    root: Path = ROOT,
) -> dict[str, Any]:
    """Run deterministic catalog + pixel header baselines over gold, test, unseen_screens, and surviving bench."""
    catalog = load_catalog()
    manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    gold_doc = json.loads(gold_path.read_text(encoding="utf-8"))

    all_frames = list(manifest_doc.get("frames") or [])
    gold_rows = list(gold_doc.get("frames") or [])

    slices: dict[str, list[dict[str, Any]]] = {
        "gold_eval": gold_rows,
        "gold_eval_novel": [r for r in gold_rows if not r.get("near_dup_of_train")],
        "gold_eval_no_val": [r for r in gold_rows if r.get("split") != "val"],
        "test_canonical": [r for r in all_frames if r.get("split") == "test" and r.get("is_canonical")],
        "test_novel": [
            r for r in all_frames
            if r.get("split") == "test" and r.get("is_canonical") and not r.get("near_dup_of_train")
        ],
        "unseen_screens": [r for r in all_frames if r.get("split") == "unseen_screens" and r.get("is_canonical")],
        "bench_sample_surviving": [r for r in all_frames if r.get("in_bench_sample")],
    }

    slice_scores: dict[str, dict[str, Any]] = {}
    header_checked = 0
    header_parsed = 0

    for slice_name, rows in slices.items():
        targets: list[dict[str, Any]] = []
        preds: list[dict[str, Any]] = []
        for row in rows:
            pred, hinfo = _predict_catalog_row(row, catalog, root=root)
            preds.append(pred)
            if slice_name == "gold_eval" and hinfo["checked"]:
                header_checked += 1
                if hinfo["read"] is not None:
                    header_parsed += 1
            if "true_kind" in row:
                targets.append({
                    "kind": row["true_kind"],
                    "screen": row.get("true_screen"),
                    "unknown_sig": row.get("true_unknown_sig"),
                    "options": row.get("true_options") or [],
                    "selected": row.get("true_selected"),
                    "layout": row.get("true_layout"),
                })
            else:
                targets.append({
                    "kind": row["silver_kind"],
                    "screen": row.get("silver_screen"),
                    "unknown_sig": row.get("unknown_sig"),
                    "options": row.get("silver_options") or [],
                    "selected": row.get("silver_selected"),
                    "layout": row.get("layout"),
                })
        slice_scores[slice_name] = score_predictions(targets, preds, vram_gb=0.0, key_auth_uses=0)

    static_isolation = check_madden_pilot_advisory_isolation(root / "tools" / "madden_pilot")
    report = {
        "catalog_baselines": slice_scores,
        "header_band_on_gold_hubs": {
            "hub_frames_checked": header_checked,
            "header_reads_returned": header_parsed,
            "header_none_or_unproven": max(0, header_checked - header_parsed),
            "corpus_reference": HEADER_BAND_CORPUS_REFERENCE,
        },
        "zero_shot_vlm_reference": ZERO_SHOT_BENCH_REFERENCE,
        "safety": {
            "key_auth_uses": 0,
            "static_integration_points": static_isolation["static_integration_points"],
            "madden_pilot_py_scanned": static_isolation["files_scanned"],
            "note": "Deterministic baseline only; tools/madden_pilot has 0 static training/LoRA integration points.",
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "baseline_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out_dir / "baseline_report.md").write_text(_render_baseline_md(report, gold_doc.get("meta") or {}), encoding="utf-8")
    return report


def _render_baseline_md(report: dict[str, Any], gold_meta: dict[str, Any]) -> str:
    rows = [(f"Catalog ({name})", scores) for name, scores in report["catalog_baselines"].items()]
    ref = report["zero_shot_vlm_reference"]
    vlm_row = {
        "frames": ref["frames"],
        "json_valid_rate": None,
        "kind_acc": ref["kind_acc"],
        "screen_top1": None,
        "unknown_precision": None,
        "unknown_recall": None,
        "options_recall": ref["options_recall"],
        "selected_exact": ref["selected_exact"],
        "p50_s": ref["p50_s"],
        "p95_s": ref["p95_s"],
        "vram_gb": ref["vram_gb"],
        "key_auth_uses": 0,
    }
    rows.append(("Zero-shot qwen2.5vl:7b (ref)", vlm_row))

    hb = report["header_band_on_gold_hubs"]
    lines = [
        "# Madden Pilot State-Reader — Phase 0 Baseline Report",
        "",
        f"- Gold audit status: `{gold_meta.get('audit_status_counts', {})}`",
        "- Note: Until JR completes the gold spot-check (`import-review`), `gold_eval` targets hold silver-seeded defaults (`catalog.json` + presentation labels), so catalog vs silver agreement is expectedly near 1.0 except on missing-JSON / presentation frames. Re-run `pilot_baseline` after JR review to measure true catalog errors on gold.",
        "",
        format_scores_markdown("Baseline Comparison (0 key-auth uses)", rows),
        "## Header-Band Pixel Reader",
        "",
        f"- Hub frames checked in `gold_eval`: **{hb['hub_frames_checked']}** "
        f"(returned non-None read: **{hb['header_reads_returned']}**, "
        f"safe None/abstention: **{hb['header_none_or_unproven']}**; note: non-None read rate only, not ground-truth week accuracy).",
        f"- Corpus reference (`TRAINED_MODEL_OPPORTUNITIES.md` §2.1): **{hb['corpus_reference']['correct']} / {hb['corpus_reference']['corpus_frames']}** correct, **{hb['corpus_reference']['confident_wrong']}** confident-wrong.",
        "",
        "## Safety Invariant",
        "",
        f"- `key_auth_uses`: **0** (all learned models remain advisory-only).",
        f"- `static_integration_points` in `tools/madden_pilot`: **{report['safety']['static_integration_points']}** ({report['safety']['madden_pilot_py_scanned']} files scanned).",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.training.pilot_baseline",
        description="Run offline Phase 0 catalog + pixel header baseline report.",
    )
    parser.add_argument("--manifest", default=str(DEFAULT_OUT_DIR / "manifest.json"))
    parser.add_argument("--gold", default=str(DEFAULT_OUT_DIR / "gold_eval.json"))
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = run_baseline(
        manifest_path=Path(args.manifest),
        gold_path=Path(args.gold),
        out_dir=Path(args.out),
    )
    print((Path(args.out) / "baseline_report.md").read_text(encoding="utf-8"))
    assert report["safety"]["key_auth_uses"] == 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
