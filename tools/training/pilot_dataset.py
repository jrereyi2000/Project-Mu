"""Aspect-preserving canvas preprocessing and JSONL conversation builder.

Generates training/validation/test/gold/unseen_screens JSONL files with compact prompts,
strict short 5-key JSON outputs (no thinking/prose), zero run/image leakage between
``train`` and evaluation splits, and an OCR-text-only ablation split.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image

from tools.training.label_map import PILOT_KINDS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "data" / "experiments" / "pilot_state_reader"
DEFAULT_WIDTH = 960
DEFAULT_HEIGHT = 540
DEFAULT_SEED = 20261216

PROMPT_INSTRUCTION = (
    "Classify this Madden NFL 27 screen. Reply with one compact JSON object and no markdown or explanation:\n"
    '{"kind":"menu|dialog|hub|gameplay|replay_or_cutscene|loading|pause_menu|postgame|other|unknown",'
    '"screen":string|null,"unknown_sig":string|null,"options":[string],"selected":string|null}'
)

OCR_ABLATION_PREFIX = (
    "Classify this Madden NFL 27 screen from its OCR lines. "
    "Reply with one compact JSON object and no markdown or explanation:\n"
    '{"kind":"menu|dialog|hub|gameplay|replay_or_cutscene|loading|pause_menu|postgame|other|unknown",'
    '"screen":string|null,"unknown_sig":string|null,"options":[string],"selected":string|null}\n'
    "OCR lines:\n"
)

# Defensive provenance check: forbid ASAP Sports transcripts or discarded 2036 archive text.
FORBIDDEN_TEXT_MARKERS = ("ASAP SPORTS", "2036 SEASON", "TRANSCRIPT")


def resize_letterbox(
    src_path: Path,
    dst_path: Path,
    *,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    image_format: str = "jpg",
    jpeg_quality: int = 90,
    skip_existing: bool = True,
) -> Path:
    """Resize ``src_path`` preserving aspect ratio and pad onto a ``width x height`` RGB canvas."""
    if skip_existing and dst_path.exists() and dst_path.stat().st_size > 0:
        return dst_path
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_path) as opened:
        rgb = opened.convert("RGB")
        scale = min(width / rgb.width, height / rgb.height)
        new_w = max(1, min(width, round(rgb.width * scale)))
        new_h = max(1, min(height, round(rgb.height * scale)))
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        resized = rgb.resize((new_w, new_h), resample)
        canvas = Image.new("RGB", (width, height), (0, 0, 0))
        offset_x = (width - new_w) // 2
        offset_y = (height - new_h) // 2
        canvas.paste(resized, (offset_x, offset_y))
        fmt = image_format.strip().lower()
        if fmt in ("jpg", "jpeg"):
            canvas.save(dst_path, format="JPEG", quality=jpeg_quality, optimize=True)
        else:
            canvas.save(dst_path, format="PNG", optimize=False)
    return dst_path


def format_target_dict(record: dict[str, Any], *, prefer_true: bool = False) -> dict[str, Any]:
    """Extract the 5-key canonical target JSON dict from a manifest or gold record."""
    if prefer_true or "true_kind" in record:
        kind = str(record.get("true_kind") or record.get("silver_kind") or "unknown")
        screen = record.get("true_screen", record.get("silver_screen"))
        unknown_sig = record.get("true_unknown_sig", record.get("silver_unknown_sig"))
        options = list(record.get("true_options") if "true_options" in record else (record.get("silver_options") or []))
        selected = record.get("true_selected", record.get("silver_selected"))
    else:
        kind = str(record.get("silver_kind") or "unknown")
        screen = record.get("silver_screen")
        unknown_sig = record.get("unknown_sig")
        options = list(record.get("silver_options") or [])
        selected = record.get("silver_selected")

    if kind not in PILOT_KINDS:
        kind = "unknown"
    return {
        "kind": kind,
        "screen": screen or None,
        "unknown_sig": unknown_sig or None,
        "options": [str(o) for o in options],
        "selected": selected or None,
    }


def format_target_json(record: dict[str, Any], *, prefer_true: bool = False) -> str:
    """Compact deterministic JSON string used as the assistant training target."""
    return json.dumps(format_target_dict(record, prefer_true=prefer_true), separators=(",", ":"), ensure_ascii=True)


def _assert_no_forbidden_text(text: str, context: str) -> None:
    upper = text.upper()
    for marker in FORBIDDEN_TEXT_MARKERS:
        if marker in upper:
            raise ValueError(f"Forbidden corpus marker {marker!r} detected in {context}")


def _make_vision_conversation(image_rel: str, target_json: str, metadata: dict[str, Any]) -> dict[str, Any]:
    _assert_no_forbidden_text(target_json, metadata.get("frame_id", image_rel))
    return {
        "id": metadata.get("gold_id") or metadata["frame_id"],
        "image": image_rel,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image_rel},
                    {"type": "text", "text": PROMPT_INSTRUCTION},
                ],
            },
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": target_json},
                ],
            },
        ],
        "target": json.loads(target_json),
        "meta": metadata,
    }


def _read_ocr_lines(png_rel: str, root: Path = ROOT) -> list[str]:
    png_path = Path(png_rel) if Path(png_rel).is_absolute() else root / png_rel
    jp = png_path.with_suffix(".json")
    if not jp.exists():
        return []
    try:
        payload = json.loads(jp.read_text(encoding="utf-8"))
        lines = payload.get("lines") or []
        return [str(ln) for ln in lines[:40]]
    except (OSError, ValueError):
        return []


def _balance_train_records(
    train_records: list[dict[str, Any]],
    *,
    max_per_screen: int,
    seed: int,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    by_screen: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in train_records:
        key = str(rec.get("silver_screen") or rec.get("silver_kind"))
        by_screen[key].append(rec)
    kept: list[dict[str, Any]] = []
    for key in sorted(by_screen):
        rows = by_screen[key]
        rng.shuffle(rows)
        kept.extend(rows[:max_per_screen] if max_per_screen > 0 else rows)
    kept.sort(key=lambda r: r["frame_id"])
    return kept


def build_datasets(
    *,
    manifest_path: Path = DEFAULT_OUT_DIR / "manifest.json",
    gold_path: Path | None = DEFAULT_OUT_DIR / "gold_eval.json",
    out_dir: Path = DEFAULT_OUT_DIR,
    root: Path = ROOT,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    image_format: str = "jpg",
    jpeg_quality: int = 90,
    max_per_screen_train: int = 400,
    workers: int = 8,
    seed: int = DEFAULT_SEED,
    prepare_images: bool = True,
) -> dict[str, Any]:
    """Generate resized 960x540 images and JSONL conversation splits under ``out_dir``."""
    manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    all_frames = list(manifest_doc.get("frames") or [])

    gold_rows: list[dict[str, Any]] = []
    if gold_path and gold_path.exists():
        gold_doc = json.loads(gold_path.read_text(encoding="utf-8"))
        gold_rows = list(gold_doc.get("frames") or [])

    # Leakage guard: any top_run assigned to val/test or gold is barred from train; unseen_screens
    # held out by screen class keep other screens in train runs untouched.
    by_fid = {r["frame_id"]: r for r in all_frames}
    non_train_runs = {
        r["top_run"] for r in all_frames
        if r.get("run_split", r.get("split")) in ("val", "test")
    } | {r["top_run"] for r in gold_rows if r.get("top_run")}
    non_train_shas = {
        r["sha256"] for r in all_frames
        if r.get("split") in ("val", "test", "unseen_screens")
    } | {by_fid[r["frame_id"]]["sha256"] for r in gold_rows if r.get("frame_id") in by_fid}
    gold_fids = {r["frame_id"] for r in gold_rows}

    raw_train = [
        r for r in all_frames
        if r.get("split") == "train"
        and r.get("is_canonical")
        and not r.get("corrupt_image")
        and r["top_run"] not in non_train_runs
        and r["sha256"] not in non_train_shas
        and r["frame_id"] not in gold_fids
    ]
    train_records = _balance_train_records(raw_train, max_per_screen=max_per_screen_train, seed=seed)
    val_records = [r for r in all_frames if r.get("split") == "val" and r.get("is_canonical") and not r.get("corrupt_image") and r["frame_id"] not in gold_fids]
    test_records = [r for r in all_frames if r.get("split") == "test" and r.get("is_canonical") and not r.get("corrupt_image")]
    unseen_records = [r for r in all_frames if r.get("split") == "unseen_screens" and r.get("is_canonical") and not r.get("corrupt_image")]

    # Collect unique images across all splits to resize once.
    ext = "jpg" if image_format.strip().lower() in ("jpg", "jpeg") else "png"
    images_dir = out_dir / f"images_{width}x{height}"
    split_lists = {
        "train": (train_records, False),
        "val": (val_records, False),
        "test": (test_records, False),
        "unseen_screens": (unseen_records, False),
        "gold": (gold_rows, True),
    }

    resize_jobs: dict[str, tuple[Path, Path]] = {}
    for split_name, (rows, _) in split_lists.items():
        for rec in rows:
            png_rel = rec["png_rel"]
            src = Path(png_rel) if Path(png_rel).is_absolute() else root / png_rel
            # Stable flattened filename under images_<W>x<H>/<sha16>_<stem>.<ext>
            sha = rec.get("sha256") or by_fid.get(rec["frame_id"], {}).get("sha256") or rec["frame_id"].replace("/", "_")
            dst_name = f"{sha[:16]}_{Path(png_rel).stem}.{ext}"
            dst = images_dir / dst_name
            resize_jobs[rec["frame_id"]] = (src, dst)

    if prepare_images and resize_jobs:
        unique_pairs = {str(dst): (src, dst) for src, dst in resize_jobs.values()}.values()
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [
                pool.submit(
                    resize_letterbox,
                    src,
                    dst,
                    width=width,
                    height=height,
                    image_format=ext,
                    jpeg_quality=jpeg_quality,
                    skip_existing=True,
                )
                for src, dst in unique_pairs
            ]
            for f in futures:
                f.result()

    jsonl_dir = out_dir / "jsonl"
    jsonl_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}

    for split_name, (rows, prefer_true) in split_lists.items():
        out_path = jsonl_dir / f"{split_name}.jsonl"
        lines: list[str] = []
        for rec in rows:
            _, dst = resize_jobs[rec["frame_id"]]
            img_rel = f"images_{width}x{height}/{dst.name}"
            target_json = format_target_json(rec, prefer_true=prefer_true)
            m_rec = by_fid.get(rec["frame_id"], {})
            meta = {
                "frame_id": rec["frame_id"],
                "gold_id": rec.get("gold_id"),
                "top_run": rec["top_run"],
                "split": split_name,
                "source_split": rec.get("split", split_name),
                "in_bench_sample": bool(rec.get("in_bench_sample")),
                "in_presentation": bool(rec.get("in_presentation")),
                "near_dup_of_train": bool(rec.get("near_dup_of_train", m_rec.get("near_dup_of_train", False))),
                "min_train_dhash_dist": rec.get("min_train_dhash_dist", m_rec.get("min_train_dhash_dist")),
                "layout": rec.get("true_layout") if prefer_true else rec.get("layout"),
                "gold_audit_status": rec.get("gold_audit_status"),
            }
            item = _make_vision_conversation(img_rel, target_json, meta)
            lines.append(json.dumps(item, ensure_ascii=True))
        out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        counts[split_name] = len(lines)

    # Text-only OCR ablation over test split.
    ablation_path = jsonl_dir / "test_ocr_ablation.jsonl"
    ablation_lines: list[str] = []
    for rec in test_records:
        ocr_lines = _read_ocr_lines(rec["png_rel"], root=root)
        prompt = OCR_ABLATION_PREFIX + ("\n".join(ocr_lines) if ocr_lines else "(no OCR lines)")
        _assert_no_forbidden_text(prompt, rec["frame_id"])
        target_json = format_target_json(rec, prefer_true=False)
        ablation_lines.append(json.dumps({
            "id": rec["frame_id"],
            "messages": [
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": target_json},
            ],
            "target": json.loads(target_json),
            "meta": {
                "frame_id": rec["frame_id"],
                "top_run": rec["top_run"],
                "split": "test_ocr_ablation",
                "source_split": rec.get("split", "test"),
                "near_dup_of_train": bool(rec.get("near_dup_of_train", False)),
                "min_train_dhash_dist": rec.get("min_train_dhash_dist"),
            },
        }, ensure_ascii=True))
    ablation_path.write_text("\n".join(ablation_lines) + ("\n" if ablation_lines else ""), encoding="utf-8")
    counts["test_ocr_ablation"] = len(ablation_lines)

    stats = {
        "image_canvas": [width, height],
        "max_per_screen_train": max_per_screen_train,
        "raw_canonical_train_eligible": len(raw_train),
        "split_jsonl_counts": counts,
        "train_kind_counts": dict(Counter(r["silver_kind"] for r in train_records)),
        "leakage_checks": {
            "train_vs_val_run_overlap": len({r["top_run"] for r in train_records} & {r["top_run"] for r in val_records}),
            "train_vs_test_run_overlap": len({r["top_run"] for r in train_records} & {r["top_run"] for r in test_records}),
            "train_vs_unseen_run_overlap": len({r["top_run"] for r in train_records} & {r["top_run"] for r in unseen_records}),
            "train_vs_gold_run_overlap": len({r["top_run"] for r in train_records} & {r["top_run"] for r in gold_rows}),
            "train_vs_non_train_sha_overlap": len({r["sha256"] for r in train_records} & non_train_shas),
            "eval_near_dup_of_train_counts": {
                "val": sum(1 for r in val_records if r.get("near_dup_of_train")),
                "test": sum(1 for r in test_records if r.get("near_dup_of_train")),
                "unseen_screens": sum(1 for r in unseen_records if r.get("near_dup_of_train")),
                "gold": sum(
                    1
                    for r in gold_rows
                    if r.get("near_dup_of_train", by_fid.get(r["frame_id"], {}).get("near_dup_of_train"))
                ),
            },
            "notes": {
                "train_vs_unseen_run_overlap": (
                    "by design: unseen_screens holds out screens (not runs), so other screens from the same "
                    "top_run stay in train; train never contains the held-out screens themselves"
                ),
            },
        },
    }
    (out_dir / "dataset_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.training.pilot_dataset",
        description="Resize pilot frames onto 960x540 canvas and emit JSONL training/eval splits.",
    )
    parser.add_argument("--manifest", default=str(DEFAULT_OUT_DIR / "manifest.json"))
    parser.add_argument("--gold", default=str(DEFAULT_OUT_DIR / "gold_eval.json"))
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    parser.add_argument("--image-format", choices=("jpg", "png"), default="jpg")
    parser.add_argument("--jpeg-quality", type=int, default=90)
    parser.add_argument("--max-per-screen-train", type=int, default=400)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--skip-images", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    stats = build_datasets(
        manifest_path=Path(args.manifest),
        gold_path=Path(args.gold) if args.gold else None,
        out_dir=Path(args.out),
        width=args.width,
        height=args.height,
        image_format=args.image_format,
        jpeg_quality=args.jpeg_quality,
        max_per_screen_train=args.max_per_screen_train,
        workers=args.workers,
        seed=args.seed,
        prepare_images=not args.skip_images,
    )
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
