"""Unified evaluation metrics and go/no-go gate checks for the Madden pilot state-reader."""
from __future__ import annotations

import json
import math
import statistics
from typing import Any

from tools.madden_pilot.vision import extract_json
from tools.madden_pilot.vision_bench import _normalise, _option_hit, _p95
from tools.training.label_map import PILOT_KINDS


def parse_model_prediction(raw_text: str) -> dict[str, Any] | None:
    """Parse one compact JSON model answer into canonical fields, or None if invalid."""
    obj = extract_json(raw_text)
    if not isinstance(obj, dict):
        return None
    kind_raw = str(obj.get("kind") or "").strip().lower()
    if kind_raw not in PILOT_KINDS:
        return None
    screen = obj.get("screen")
    screen_str = str(screen).strip() if screen not in (None, "") else None
    sig = obj.get("unknown_sig")
    sig_str = str(sig).strip() if sig not in (None, "") else None
    raw_opts = obj.get("options")
    if isinstance(raw_opts, list):
        options = [str(o).strip() for o in raw_opts if str(o).strip()]
    elif isinstance(raw_opts, str) and raw_opts.strip():
        options = [raw_opts.strip()]
    else:
        options = []
    sel = obj.get("selected")
    sel_str = str(sel).strip() if sel not in (None, "") else None
    return {
        "kind": kind_raw,
        "screen": screen_str,
        "unknown_sig": sig_str,
        "options": options,
        "selected": sel_str,
    }


def _mean(values: list[float | bool]) -> float | None:
    if not values:
        return None
    return sum(float(v) for v in values) / len(values)


def score_predictions(
    targets: list[dict[str, Any]],
    predictions: list[dict[str, Any]],
    *,
    vram_gb: float | None = None,
    key_auth_uses: int = 0,
) -> dict[str, Any]:
    """Score aligned target dicts against prediction dicts (with optional ``raw``/``parsed``/``seconds``)."""
    if len(targets) != len(predictions):
        raise ValueError(f"Length mismatch: {len(targets)} targets vs {len(predictions)} predictions")

    valid_json = 0
    kind_hits: list[bool] = []
    screen_hits: list[bool] = []
    unknown_sig_hits: list[bool] = []
    options_recalls: list[float] = []
    selected_hits: list[bool] = []
    false_selected: list[bool] = []
    layout_hits: list[bool] = []
    times: list[float] = []

    tp_unk = fp_unk = fn_unk = 0

    for target, pred in zip(targets, predictions):
        parsed = pred.get("parsed")
        if parsed is None and pred.get("raw") is not None:
            parsed = parse_model_prediction(str(pred["raw"]))
        if parsed is not None:
            valid_json += 1

        t_kind = str(target.get("kind") or target.get("true_kind") or target.get("silver_kind") or "").lower()
        t_screen = target.get("screen") if "screen" in target else target.get("true_screen", target.get("silver_screen"))
        t_sig = target.get("unknown_sig") if "unknown_sig" in target else target.get("true_unknown_sig", target.get("silver_unknown_sig"))
        t_opts = target.get("options") if "options" in target else (target.get("true_options") or target.get("silver_options") or [])
        t_sel = target.get("selected") if "selected" in target else target.get("true_selected", target.get("silver_selected"))
        t_layout = target.get("layout") if "layout" in target else target.get("true_layout", target.get("silver_layout"))

        p_kind = str(parsed.get("kind") or "").lower() if parsed else ""
        p_screen = parsed.get("screen") if parsed else None
        p_sig = parsed.get("unknown_sig") if parsed else None
        p_opts = (parsed.get("options") or []) if parsed else []
        p_sel = parsed.get("selected") if parsed else None
        p_layout = pred.get("layout")

        kind_hits.append(bool(parsed is not None and p_kind == t_kind))

        if t_screen and t_kind != "unknown":
            screen_hits.append(bool(parsed is not None and _normalise(p_screen) == _normalise(t_screen)))

        if t_sig:
            unknown_sig_hits.append(bool(parsed is not None and _normalise(p_sig) == _normalise(t_sig)))

        truth_is_unk = t_kind == "unknown" or _normalise(t_screen) == "UNKNOWN"
        pred_is_unk = bool(parsed is not None and (p_kind == "unknown" or _normalise(p_screen) == "UNKNOWN"))
        if truth_is_unk and pred_is_unk:
            tp_unk += 1
        elif not truth_is_unk and pred_is_unk:
            fp_unk += 1
        elif truth_is_unk and not pred_is_unk:
            fn_unk += 1

        if t_opts:
            options_recalls.append(
                sum(1 for opt in t_opts if _option_hit(str(opt), p_opts)) / len(t_opts)
            )

        if t_sel:
            selected_hits.append(bool(parsed is not None and p_sel and _normalise(p_sel) == _normalise(t_sel)))
        else:
            false_selected.append(bool(parsed is not None and bool(p_sel)))

        if t_layout:
            layout_hits.append(bool(p_layout and _normalise(p_layout) == _normalise(t_layout)))

        sec = pred.get("seconds")
        if sec is not None and not isinstance(sec, bool) and math.isfinite(float(sec)):
            times.append(float(sec))

    unk_prec = (tp_unk / (tp_unk + fp_unk)) if (tp_unk + fp_unk) > 0 else None
    unk_rec = (tp_unk / (tp_unk + fn_unk)) if (tp_unk + fn_unk) > 0 else None
    unk_f1 = (
        (2 * unk_prec * unk_rec / (unk_prec + unk_rec))
        if (unk_prec is not None and unk_rec is not None and (unk_prec + unk_rec) > 0)
        else None
    )

    return {
        "frames": len(targets),
        "json_valid_rate": valid_json / len(targets) if targets else 0.0,
        "kind_acc": _mean(kind_hits),
        "screen_top1": _mean(screen_hits),
        "unknown_sig_acc": _mean(unknown_sig_hits),
        "unknown_precision": unk_prec,
        "unknown_recall": unk_rec,
        "unknown_f1": unk_f1,
        "options_recall": _mean(options_recalls),
        "selected_exact": _mean(selected_hits),
        "false_selected_rate": _mean(false_selected),
        "layout_acc": _mean(layout_hits),
        "p50_s": statistics.median(times) if times else None,
        "p95_s": _p95(times),
        "vram_gb": vram_gb,
        "key_auth_uses": int(key_auth_uses),
    }


def evaluate_gates(
    base_scores: dict[str, Any],
    lora_scores: dict[str, Any],
    catalog_scores: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate Phase 1 go/no-go gates cleanly without hiding regressions."""
    safety_ok = int(lora_scores.get("key_auth_uses", -1)) == 0
    base_kind = base_scores.get("kind_acc")
    lora_kind = lora_scores.get("kind_acc")
    kind_gain = (lora_kind - base_kind) if (base_kind is not None and lora_kind is not None) else None
    beats_untrained_15pt = bool(kind_gain is not None and kind_gain >= 0.15)

    catalog_parity = None
    if catalog_scores is not None and catalog_scores.get("kind_acc") is not None and lora_kind is not None:
        catalog_parity = lora_kind >= float(catalog_scores["kind_acc"]) - 0.02

    return {
        "safety_zero_key_auth": safety_ok,
        "kind_gain_vs_base": kind_gain,
        "beats_untrained_vlm_15pt": beats_untrained_15pt,
        "catalog_kind_parity_within_2pt": catalog_parity,
        "passed_all_required_gates": bool(safety_ok and beats_untrained_15pt),
    }


def format_scores_markdown(title: str, rows: list[tuple[str, dict[str, Any]]]) -> str:
    """Format a comparison table across models/baselines."""
    def fmt(val: Any, digits: int = 3) -> str:
        if val is None:
            return "-"
        if isinstance(val, float):
            return f"{val:.{digits}f}"
        return str(val)

    lines = [
        f"## {title}",
        "",
        "| Model / Arm | Frames | JSON valid | Kind | Screen top-1 | UNK P | UNK R | Options recall | Selected exact | p50 s | p95 s | VRAM GB | Key auth |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in rows:
        lines.append(
            "| "
            + " | ".join([
                name,
                str(s.get("frames", 0)),
                fmt(s.get("json_valid_rate")),
                fmt(s.get("kind_acc")),
                fmt(s.get("screen_top1")),
                fmt(s.get("unknown_precision")),
                fmt(s.get("unknown_recall")),
                fmt(s.get("options_recall")),
                fmt(s.get("selected_exact")),
                fmt(s.get("p50_s"), 2),
                fmt(s.get("p95_s"), 2),
                fmt(s.get("vram_gb"), 2),
                str(s.get("key_auth_uses", 0)),
            ])
            + " |"
        )
    lines.append("")
    return "\n".join(lines)
