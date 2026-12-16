"""Offline manifest exporter, perceptual/exact deduper, and run-grouped splitter.

Scans ``data/pilot_runs/**/steps/*.png`` (excluding ``*_dry-run``), pairs OCR sidecars,
extracts silver labels via ``tools.madden_pilot.screens`` (``classify``,
``unknown_signature``, ``border_highlight``, ``dialog_button_highlight``,
``landing_card_highlight``), clusters exact SHA-256 and per-run perceptual dHash
near-duplicates, and assigns ``train`` / ``val`` / ``test`` / ``unseen_screens`` strictly
grouped by top-level run directory (zero run or image leakage).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

from PIL import Image

from tools.madden_pilot.screens import (
    UNKNOWN,
    Frame,
    border_highlight,
    classify,
    dialog_button_highlight,
    landing_card_highlight,
    load_catalog,
    unknown_signature,
)
from tools.training.label_map import PILOT_KINDS, screen_to_kind, validate_label_map

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PILOT_RUNS = ROOT / "data" / "pilot_runs"
DEFAULT_BENCH_SAMPLE = ROOT / "data" / "spikes" / "bench_labels_sample.json"
DEFAULT_SA_MANIFEST = ROOT / "data" / "spikes" / "sa_spike" / "manifest.json"
DEFAULT_OUT_DIR = ROOT / "data" / "experiments" / "pilot_state_reader"
DEFAULT_UNSEEN_SCREENS = ("GAME_PLAY_CALL", "QUIT_GAME_CONFIRM", "USER_TEAM_ACTIONS")
DEFAULT_SEED = 20261216

_STEP_RE = re.compile(r"^(\d+)_(.+)\.png$", re.IGNORECASE)


def _rel_path(path: Path, root: Path = ROOT) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def compute_sha256_and_dhash(png_path: Path) -> tuple[str, str, int, int, bool]:
    """Read PNG once to return (sha256_hex, dhash64_hex, width, height, corrupt_image)."""
    raw = png_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    try:
        with Image.open(png_path) as opened:
            width, height = opened.size
            resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR")
            gray = opened.convert("L").resize((9, 8), resample)
            getter = getattr(gray, "get_flattened_data", gray.getdata)
            pixels = list(getter())
    except (OSError, ValueError):
        return sha, "0" * 16, 0, 0, True
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits = (bits << 1) | int(pixels[offset + col] > pixels[offset + col + 1])
    return sha, f"{bits:016x}", int(width), int(height), False


def dhash_hamming(a_hex: str, b_hex: str) -> int:
    """Bitwise Hamming distance between two 64-bit hex dHashes."""
    return (int(a_hex, 16) ^ int(b_hex, 16)).bit_count()


def read_catalog_selection(frame: Frame, screen: str, spec: dict[str, Any]) -> tuple[str | None, str]:
    """Mirror ``navigate.Pilot`` selection order without touching navigation state."""
    mode = spec.get("highlight")
    options = [str(opt) for opt in (spec.get("options") or [])]
    if mode not in ("border", "ocr_order"):
        return None, "none"
    if options:
        try:
            read = border_highlight(
                frame,
                options,
                reach=spec.get("border_reach", 0.06),
                aliases=spec.get("aliases"),
                fuzzy=bool(spec.get("fuzzy_options")),
            )
        except (OSError, ValueError):
            read = None
        if read is not None:
            return str(read), "border"
    if spec.get("dialog_buttons"):
        try:
            read = dialog_button_highlight(frame, spec["dialog_buttons"])
        except (OSError, ValueError):
            read = None
        if read is not None:
            return str(read), "dialog_buttons"
    if spec.get("landing_cards"):
        try:
            read = landing_card_highlight(frame)
        except (OSError, ValueError):
            read = None
        if read is not None:
            return str(read), "landing_cards"
    return None, "none"


def _load_bench_set(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and (row.get("png") or row.get("frame")):
            p = Path(str(row.get("png") or row.get("frame")))
            if not p.is_absolute():
                p = ROOT / p
            if p.exists():
                out.add(_rel_path(p))
    return out


def _load_presentation_entries(path: Path | None) -> list[dict[str, Any]]:
    if not path or not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("source") != "presentation":
            continue
        raw_png = row.get("frame") or row.get("png")
        if not raw_png:
            continue
        p = Path(str(raw_png))
        if not p.is_absolute():
            p = ROOT / p
        if not p.exists():
            continue
        out.append({
            "png_path": p.resolve(),
            "png_rel": _rel_path(p),
            "kind": str(row.get("kind") or "gameplay"),
            "layout": row.get("layout"),
        })
    return out


def discover_step_pngs(pilot_runs_dir: Path) -> tuple[list[Path], int]:
    """Return sorted real step PNGs under ``steps/`` and skipped dry-run directory count."""
    if not pilot_runs_dir.exists():
        return [], 0
    dry_dirs = sum(
        1 for item in pilot_runs_dir.iterdir()
        if item.is_dir() and item.name.endswith("_dry-run")
    )
    pngs: list[Path] = []
    for candidate in sorted(pilot_runs_dir.rglob("*.png")):
        if candidate.parent.name != "steps":
            continue
        rel_parts = candidate.relative_to(pilot_runs_dir).parts
        if rel_parts and rel_parts[0].endswith("_dry-run"):
            continue
        pngs.append(candidate)
    return pngs, dry_dirs


def _process_step_png(
    png_path: Path,
    pilot_runs_dir: Path,
    catalog: dict[str, Any],
    bench_rels: set[str],
) -> dict[str, Any]:
    rel_to_runs = png_path.relative_to(pilot_runs_dir)
    top_run = rel_to_runs.parts[0]
    sub_run = str(Path(*rel_to_runs.parts[1:-2])) if len(rel_to_runs.parts) > 3 else ""
    match = _STEP_RE.match(png_path.name)
    step_num = int(match.group(1)) if match else None
    filename_stem = match.group(2) if match else png_path.stem

    sha, dhash, width, height, corrupt_image = compute_sha256_and_dhash(png_path)
    png_rel = _rel_path(png_path)
    json_path = png_path.with_suffix(".json")
    has_json = json_path.exists()
    payload: dict[str, Any] = {}
    if has_json:
        try:
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                payload = loaded
            else:
                has_json = False
        except (OSError, ValueError):
            has_json = False

    words = payload.get("words") or []
    lines = payload.get("lines")
    ocr_backend = payload.get("ocr_backend")
    lines_count = len(lines) if isinstance(lines, list) else 0
    words_count = len(words) if isinstance(words, list) else 0

    screens_map = catalog.get("screens") or {}
    unknowns_map = catalog.get("unknowns") or {}

    if has_json and not corrupt_image:
        frame = Frame(str(png_path), words=words, lines=lines, size=(width, height))
        classified = classify(frame, catalog)
        silver_screen = classified
        if silver_screen == UNKNOWN:
            sig, _ = unknown_signature(frame, catalog)
            unknown_sig = sig
        else:
            unknown_sig = None
        spec = screens_map.get(silver_screen) or {}
        silver_options = [str(o) for o in (spec.get("options") or [])]
        silver_selected, selection_source = (
            read_catalog_selection(frame, silver_screen, spec)
            if silver_screen != UNKNOWN else (None, "none")
        )
    else:
        classified = None
        silver_screen = filename_stem if filename_stem in screens_map else UNKNOWN
        unknown_sig = filename_stem if filename_stem in unknowns_map else None
        spec = screens_map.get(silver_screen) or {}
        silver_options = [str(o) for o in (spec.get("options") or [])]
        silver_selected, selection_source = None, "none"

    silver_kind = screen_to_kind(silver_screen, default="unknown")
    if silver_kind not in PILOT_KINDS:
        silver_kind = "unknown"

    return {
        "frame_id": f"{top_run}/{rel_to_runs.as_posix()}",
        "source": "pilot_step",
        "png_rel": png_rel,
        "top_run": top_run,
        "sub_run": sub_run,
        "step": step_num,
        "filename_stem": filename_stem,
        "has_json": has_json,
        "ocr_backend": ocr_backend,
        "ocr_lines_count": lines_count,
        "ocr_words_count": words_count,
        "width": width,
        "height": height,
        "corrupt_image": corrupt_image,
        "sha256": sha,
        "dhash64": dhash,
        "catalog_reclassified": classified,
        "reclassified_differs": bool(has_json and classified is not None and classified != filename_stem),
        "silver_screen": silver_screen,
        "silver_kind": silver_kind,
        "unknown_sig": unknown_sig,
        "silver_options": silver_options,
        "silver_selected": silver_selected,
        "selection_source": selection_source,
        "in_bench_sample": png_rel in bench_rels,
        "in_presentation": False,
        "layout": None,
    }


def _process_presentation_entry(entry: dict[str, Any]) -> dict[str, Any]:
    p = entry["png_path"]
    sha, dhash, width, height, corrupt_image = compute_sha256_and_dhash(p)
    png_rel = entry["png_rel"]
    return {
        "frame_id": f"presentation/{p.name}",
        "source": "presentation",
        "png_rel": png_rel,
        "top_run": f"presentation::{p.parent.name}",
        "sub_run": "",
        "step": None,
        "filename_stem": p.stem,
        "has_json": False,
        "ocr_backend": None,
        "ocr_lines_count": 0,
        "ocr_words_count": 0,
        "width": width,
        "height": height,
        "corrupt_image": corrupt_image,
        "sha256": sha,
        "dhash64": dhash,
        "catalog_reclassified": None,
        "reclassified_differs": False,
        "silver_screen": None,
        "silver_kind": entry["kind"],
        "unknown_sig": None,
        "silver_options": [],
        "silver_selected": None,
        "selection_source": "none",
        "in_bench_sample": False,
        "in_presentation": True,
        "layout": entry.get("layout"),
    }


def assign_dedupe_clusters(records: list[dict[str, Any]], *, max_hamming: int = 2) -> None:
    """Cluster exact SHA-256 duplicates globally and dHash near-duplicates per (run, screen, unknown_sig, selected)."""
    sha_to_cluster: dict[str, str] = {}
    for rec in records:
        sha = rec["sha256"]
        if sha not in sha_to_cluster:
            sha_to_cluster[sha] = f"sha:{sha[:12]}"
        rec["exact_cluster"] = sha_to_cluster[sha]

    by_bucket: dict[tuple[str, str, str, str], list[tuple[str, str]]] = defaultdict(list)
    seen_clusters: set[str] = set()
    cluster_seq = 0
    for rec in sorted(records, key=lambda r: (r["top_run"], r["frame_id"])):
        bucket_key = (
            rec["top_run"],
            str(rec.get("silver_screen") or rec["silver_kind"]),
            str(rec.get("unknown_sig")),
            str(rec.get("silver_selected")),
        )
        dhash = rec["dhash64"]
        cluster_id = None
        for rep_hash, rep_cluster in by_bucket[bucket_key]:
            if dhash_hamming(dhash, rep_hash) <= max_hamming:
                cluster_id = rep_cluster
                break
        if cluster_id is None:
            cluster_id = f"dh:{rec['top_run'][:20]}:{cluster_seq:05d}"
            cluster_seq += 1
            by_bucket[bucket_key].append((dhash, cluster_id))
        rec["dedupe_cluster"] = cluster_id
        is_canon = cluster_id not in seen_clusters
        seen_clusters.add(cluster_id)
        rec["is_canonical"] = is_canon


def tag_cross_run_near_duplicates(
    records: list[dict[str, Any]],
    *,
    max_hamming: int = 2,
) -> dict[str, Any]:
    """Flag non-train frames whose dHash lies within ``max_hamming`` of any canonical train frame."""
    train_ints: list[int] = []
    seen_hashes: set[int] = set()
    for rec in records:
        if rec.get("split") == "train" and rec.get("is_canonical") and not rec.get("corrupt_image"):
            dh = rec.get("dhash64") or ""
            if dh and dh != "0" * 16:
                val = int(dh, 16)
                if val not in seen_hashes:
                    seen_hashes.add(val)
                    train_ints.append(val)

    by_split_counts: Counter = Counter()
    by_split_total: Counter = Counter()
    for rec in records:
        sp = str(rec.get("split") or "")
        if rec.get("corrupt_image") or sp in ("train", "duplicate_excluded", "corrupt_excluded"):
            rec["near_dup_of_train"] = False
            rec["min_train_dhash_dist"] = 0 if sp == "train" else None
            continue
        dh = rec.get("dhash64") or ""
        if not train_ints or not dh or dh == "0" * 16:
            rec["near_dup_of_train"] = False
            rec["min_train_dhash_dist"] = None
        else:
            x = int(dh, 16)
            min_dist = min((x ^ y).bit_count() for y in train_ints)
            rec["min_train_dhash_dist"] = min_dist
            rec["near_dup_of_train"] = bool(min_dist <= max_hamming)
        if rec.get("is_canonical"):
            by_split_total[sp] += 1
            if rec["near_dup_of_train"]:
                by_split_counts[sp] += 1

    return {
        "near_dup_max_hamming": max_hamming,
        "unique_train_dhashes": len(train_ints),
        "canonical_near_dup_of_train_by_split": dict(by_split_counts),
        "canonical_novel_by_split": {
            sp: by_split_total[sp] - by_split_counts[sp] for sp in by_split_total
        },
    }


def assign_splits(
    records: list[dict[str, Any]],
    *,
    unseen_screens: Iterable[str] = DEFAULT_UNSEEN_SCREENS,
    val_ratio: float = 0.10,
    test_ratio: float = 0.10,
    max_hamming: int = 2,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Assign ``split`` strictly grouped by ``top_run``, stratifying rare screens into train first."""
    unseen_set = {s for s in unseen_screens if s}
    rng = random.Random(seed)
    train_ratio = max(0.0, 1.0 - val_ratio - test_ratio)

    # 1. Group non-presentation pilot runs (excluding corrupt images).
    run_records: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        if rec.get("corrupt_image"):
            rec["split"] = "corrupt_excluded"
            continue
        if rec.get("in_presentation"):
            rec["split"] = "test"
            continue
        run_records[rec["top_run"]].append(rec)

    all_runs = sorted(run_records)
    bench_runs = {
        run for run, rows in run_records.items()
        if any(r.get("in_bench_sample") for r in rows)
    }

    canon_counts = {
        run: sum(1 for r in rows if r["is_canonical"] and r.get("silver_screen") not in unseen_set)
        for run, rows in run_records.items()
    }
    total_canon = max(1, sum(canon_counts.values()))
    target_val = total_canon * val_ratio
    target_test = total_canon * test_ratio
    target_train = total_canon * train_ratio

    run_split: dict[str, str] = {}
    split_totals: Counter = Counter()

    # Pin all bench_sample runs out of train: pack highest bench-density / smallest runs into test
    # up to test budget, and overflow excess bench runs into val so test stays near target_test.
    bench_sorted = sorted(
        bench_runs,
        key=lambda u: (
            -sum(1 for r in run_records[u] if r.get("in_bench_sample")) / max(1, canon_counts[u]),
            canon_counts[u],
            u,
        ),
    )
    test_bench_cap = target_test * 0.88 if total_canon >= 200 else target_test
    for run in bench_sorted:
        c = canon_counts[run]
        if split_totals["test"] == 0 or (split_totals["test"] + c) <= max(test_bench_cap, target_test):
            chosen = "test"
        else:
            chosen = "val"
        run_split[run] = chosen
        split_totals[chosen] += c

    remaining_runs = [r for r in all_runs if r not in run_split]
    rng.shuffle(remaining_runs)

    # Stratified rare-screen allocation: process screens rarest -> most common so every non-held-out
    # screen available in remaining runs reaches train (ceil(train_ratio * k) runs to train).
    runs_by_screen: dict[str, set[str]] = defaultdict(set)
    for run, rows in run_records.items():
        for rec in rows:
            scr = rec.get("silver_screen")
            if rec.get("is_canonical") and scr and scr != UNKNOWN and scr not in unseen_set:
                runs_by_screen[str(scr)].add(run)

    for scr, scr_runs in sorted(runs_by_screen.items(), key=lambda kv: (len(kv[1]), kv[0])):
        k = len(scr_runs)
        already_train = sum(1 for u in scr_runs if run_split.get(u) == "train")
        want_train = 1 if k == 1 else max(1, round(train_ratio * k))
        avail = [u for u in remaining_runs if u in scr_runs]
        avail.sort(key=lambda u: (canon_counts[u], u))
        for u in avail:
            if already_train >= want_train:
                break
            run_split[u] = "train"
            split_totals["train"] += canon_counts[u]
            already_train += 1
        remaining_runs = [u for u in remaining_runs if u not in run_split]

    # Ensure test also receives unmatched UNKNOWN frames within target_test headroom.
    unmatched_unk_in_test = sum(
        1 for run in run_split if run_split[run] == "test"
        for r in run_records[run]
        if r["is_canonical"] and r["silver_kind"] == "unknown" and not r.get("unknown_sig")
    )
    unmatched_target = min(35, max(0, int(target_test * 0.25)))
    if unmatched_unk_in_test < unmatched_target and split_totals["test"] < target_test:
        unk_candidates = [
            run for run in remaining_runs
            if any(
                r["is_canonical"] and r["silver_kind"] == "unknown" and not r.get("unknown_sig")
                for r in run_records[run]
            )
        ]
        unk_candidates.sort(key=lambda run: (
            -sum(
                1 for r in run_records[run]
                if r["is_canonical"] and r["silver_kind"] == "unknown" and not r.get("unknown_sig")
            ),
            canon_counts[run],
            run,
        ))
        for run in unk_candidates:
            if unmatched_unk_in_test >= unmatched_target or split_totals["test"] >= target_test:
                break
            if split_totals["test"] > 0 and (split_totals["test"] + canon_counts[run]) > target_test * 1.15:
                continue
            add_unk = sum(
                1 for r in run_records[run]
                if r["is_canonical"] and r["silver_kind"] == "unknown" and not r.get("unknown_sig")
            )
            run_split[run] = "test"
            split_totals["test"] += canon_counts[run]
            unmatched_unk_in_test += add_unk
        remaining_runs = [u for u in remaining_runs if u not in run_split]

    # Fill all remaining runs by largest relative deficit toward (train_ratio, val_ratio, test_ratio).
    targets = {"train": target_train, "val": target_val, "test": target_test}
    for run in remaining_runs:
        c = canon_counts[run]
        best_split = max(
            ("train", "val", "test"),
            key=lambda sp: (
                (targets[sp] - split_totals[sp]) / max(1.0, targets[sp]),
                sp == "train",
            ),
        )
        run_split[run] = best_split
        split_totals[best_split] += c

    # Assign initial splits and hold out unseen_screens completely from train/val.
    non_train_shas: set[str] = set()
    for rec in records:
        if rec.get("corrupt_image"):
            rec["run_split"] = "corrupt_excluded"
            continue
        if rec.get("in_presentation"):
            rec["run_split"] = "test"
            rec["split"] = "test"
            non_train_shas.add(rec["sha256"])
            continue
        sp = run_split[rec["top_run"]]
        rec["run_split"] = sp
        if rec.get("silver_screen") in unseen_set:
            rec["split"] = "unseen_screens"
            non_train_shas.add(rec["sha256"])
        else:
            rec["split"] = sp
            if sp != "train":
                non_train_shas.add(rec["sha256"])

    # Purge any exact SHA-256 collision from train so zero identical PNG bytes cross splits.
    exact_purged = 0
    for rec in records:
        if rec["split"] == "train" and rec["sha256"] in non_train_shas:
            rec["split"] = "duplicate_excluded"
            exact_purged += 1

    near_dup_stats = tag_cross_run_near_duplicates(records, max_hamming=max_hamming)

    split_counts = Counter(r["split"] for r in records)
    canon_split_counts = Counter(r["split"] for r in records if r["is_canonical"])
    denom_main = sum(canon_split_counts.get(sp, 0) for sp in ("train", "val", "test")) or 1
    achieved_ratios = {
        sp: round(canon_split_counts.get(sp, 0) / denom_main, 4)
        for sp in ("train", "val", "test")
    }
    return {
        "total_runs": len(all_runs),
        "bench_runs_pinned_to_eval": len(bench_runs),
        "bench_runs_pinned_to_test": sum(1 for u in bench_runs if run_split.get(u) == "test"),
        "target_ratios": {"train": round(train_ratio, 4), "val": val_ratio, "test": test_ratio},
        "achieved_canonical_ratios": achieved_ratios,
        "unseen_screens": sorted(unseen_set),
        "exact_sha_purged_from_train": exact_purged,
        **near_dup_stats,
        "split_counts": dict(split_counts),
        "canonical_split_counts": dict(canon_split_counts),
    }


def build_manifest(
    *,
    pilot_runs_dir: Path = DEFAULT_PILOT_RUNS,
    bench_sample_path: Path | None = DEFAULT_BENCH_SAMPLE,
    sa_manifest_path: Path | None = DEFAULT_SA_MANIFEST,
    out_dir: Path = DEFAULT_OUT_DIR,
    workers: int = 8,
    unseen_screens: Iterable[str] = DEFAULT_UNSEEN_SCREENS,
    max_hamming: int = 2,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Build manifest.json and manifest_summary.md in ``out_dir``."""
    catalog = load_catalog()
    validate_label_map(catalog)
    bench_rels = _load_bench_set(bench_sample_path)
    pres_entries = _load_presentation_entries(sa_manifest_path)

    step_pngs, dry_dirs = discover_step_pngs(pilot_runs_dir)
    records: list[dict[str, Any]] = []
    if step_pngs:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [
                pool.submit(_process_step_png, p, pilot_runs_dir, catalog, bench_rels)
                for p in step_pngs
            ]
            records.extend(f.result() for f in futures)

    for entry in pres_entries:
        records.append(_process_presentation_entry(entry))

    records.sort(key=lambda r: r["frame_id"])
    assign_dedupe_clusters(records, max_hamming=max_hamming)
    split_info = assign_splits(records, unseen_screens=unseen_screens, max_hamming=max_hamming, seed=seed)

    meta = {
        "pilot_runs_dir": _rel_path(pilot_runs_dir),
        "dry_run_dirs_skipped": dry_dirs,
        "total_records": len(records),
        "step_records": sum(1 for r in records if r["source"] == "pilot_step"),
        "presentation_records": sum(1 for r in records if r["source"] == "presentation"),
        "missing_json_steps": sum(1 for r in records if r["source"] == "pilot_step" and not r["has_json"]),
        "corrupt_images_excluded": sum(1 for r in records if r.get("corrupt_image")),
        "reclassified_differs": sum(1 for r in records if r.get("reclassified_differs")),
        "canonical_records": sum(1 for r in records if r["is_canonical"]),
        "kind_counts": dict(Counter(r["silver_kind"] for r in records)),
        "screen_counts": dict(Counter(str(r["silver_screen"]) for r in records)),
        "unknown_sig_counts": dict(Counter(str(r["unknown_sig"]) for r in records if r["silver_kind"] == "unknown")),
        **split_info,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_doc = {"meta": meta, "frames": records}
    (out_dir / "manifest.json").write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")
    (out_dir / "manifest_summary.md").write_text(_render_summary(meta), encoding="utf-8")
    return manifest_doc


def _render_summary(meta: dict[str, Any]) -> str:
    lines = [
        "# Madden Pilot State-Reader — Phase 0 Manifest Summary",
        "",
        f"- Total frames: **{meta['total_records']}** "
        f"({meta['step_records']} pilot steps, {meta['presentation_records']} presentation captures)",
        f"- Dry-run dirs skipped: **{meta['dry_run_dirs_skipped']}**",
        f"- Step PNGs missing JSON sidecar: **{meta['missing_json_steps']}**",
        f"- Corrupt/truncated PNGs excluded: **{meta['corrupt_images_excluded']}**",
        f"- Reclassified (`catalog.json` differs from saved filename stem): **{meta['reclassified_differs']}**",
        f"- Canonical frames after SHA-256 + per-run dHash dedupe: **{meta['canonical_records']}**",
        f"- Top-level runs: **{meta['total_runs']}** (`{meta.get('bench_runs_pinned_to_eval', meta.get('bench_runs_pinned_to_test', 0))}` bench_sample runs out of `train`; `{meta['bench_runs_pinned_to_test']}` in `test`)",
        f"- Canonical ratios (train/val/test): `{meta.get('achieved_canonical_ratios', {})}` (target `{meta.get('target_ratios', {})}`)",
        f"- Exact SHA collisions purged from train: **{meta['exact_sha_purged_from_train']}**",
        f"- Cross-run near-duplicates (dHash <= {meta.get('near_dup_max_hamming', 2)} of train): `{meta.get('canonical_near_dup_of_train_by_split', {})}` (novel: `{meta.get('canonical_novel_by_split', {})}`)",
        f"- Unseen-screen holdout: `{', '.join(meta['unseen_screens'])}`",
        "",
        "## Splits",
        "",
        "| Split | All frames | Canonical frames |",
        "|---|---:|---:|",
    ]
    for sp in ("train", "val", "test", "unseen_screens", "duplicate_excluded", "corrupt_excluded"):
        total = meta["split_counts"].get(sp, 0)
        canon = meta["canonical_split_counts"].get(sp, 0)
        lines.append(f"| `{sp}` | {total} | {canon} |")
    lines += ["", "## Silver Kinds", "", "| Kind | Count |", "|---|---:|"]
    for kind, cnt in sorted(meta["kind_counts"].items(), key=lambda kv: -kv[1]):
        lines.append(f"| `{kind}` | {cnt} |")
    lines += ["", "## Top 20 Screens / Unknowns", "", "| Screen | Count |", "|---|---:|"]
    for scr, cnt in sorted(meta["screen_counts"].items(), key=lambda kv: -kv[1])[:20]:
        lines.append(f"| `{scr}` | {cnt} |")
    return "\n".join(lines) + "\n"


def recluster_manifest(
    manifest_path: Path,
    *,
    out_dir: Path | None = None,
    unseen_screens: Iterable[str] = DEFAULT_UNSEEN_SCREENS,
    seed: int = DEFAULT_SEED,
    max_hamming: int = 2,
) -> dict[str, Any]:
    """Re-run deduplication and run-grouped splitting on an existing manifest.json."""
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = list(doc.get("frames") or [])
    assign_dedupe_clusters(records, max_hamming=max_hamming)
    split_info = assign_splits(records, unseen_screens=unseen_screens, max_hamming=max_hamming, seed=seed)
    meta = dict(doc.get("meta") or {})
    meta.update({
        "canonical_records": sum(1 for r in records if r["is_canonical"]),
        **split_info,
    })
    target_dir = out_dir or manifest_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    out_doc = {"meta": meta, "frames": records}
    (target_dir / "manifest.json").write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    (target_dir / "manifest_summary.md").write_text(_render_summary(meta), encoding="utf-8")
    return out_doc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.training.pilot_manifest",
        description="Export offline Phase 0 manifest, dedupe clusters, and run-grouped splits.",
    )
    parser.add_argument("--runs", default=str(DEFAULT_PILOT_RUNS))
    parser.add_argument("--bench", default=str(DEFAULT_BENCH_SAMPLE))
    parser.add_argument("--sa-manifest", default=str(DEFAULT_SA_MANIFEST))
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--recluster", action="store_true", help="re-cluster existing out/manifest.json without rescanning PNGs")
    parser.add_argument(
        "--unseen-screens",
        default=",".join(DEFAULT_UNSEEN_SCREENS),
        help="comma-separated catalog screens held out of train/val",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    unseen = tuple(s.strip() for s in args.unseen_screens.split(",") if s.strip())
    if args.recluster:
        doc = recluster_manifest(
            Path(args.out) / "manifest.json",
            out_dir=Path(args.out),
            unseen_screens=unseen,
            seed=args.seed,
        )
    else:
        doc = build_manifest(
            pilot_runs_dir=Path(args.runs),
            bench_sample_path=Path(args.bench) if args.bench else None,
            sa_manifest_path=Path(args.sa_manifest) if args.sa_manifest else None,
            out_dir=Path(args.out),
            workers=args.workers,
            unseen_screens=unseen,
            seed=args.seed,
        )
    print(_render_summary(doc["meta"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
