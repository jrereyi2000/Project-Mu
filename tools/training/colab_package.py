"""Package Phase 0 datasets + standalone Colab evaluator and generate Unsloth training notebook."""
from __future__ import annotations

import argparse
import io
import json
import sys
import tarfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "data" / "experiments" / "pilot_state_reader"
DEFAULT_BASE_MODEL = "unsloth/Qwen3.5-4B"
DEFAULT_SMOKE_MODEL = "unsloth/Qwen3.5-2B"

# Standalone zero-dependency evaluator packed into colab_bundle.tar.gz so Colab runs identical metrics.
COLAB_EVAL_SCRIPT = '''"""Standalone Phase 1 evaluator executed inside Colab (no repo dependency)."""
from __future__ import annotations

import json
import math
import re
import statistics
from typing import Any

PILOT_KINDS = (
    "menu", "dialog", "hub", "gameplay", "replay_or_cutscene",
    "loading", "pause_menu", "postgame", "other", "unknown",
)
EXPECTED_PRED_KEYS = frozenset({"kind", "screen", "unknown_sig", "options", "selected"})
ACTION_DIRECTIVE_KEYS = frozenset({
    "action", "actions", "authorize", "authorise", "authorize_key", "authorise_key",
    "button", "click", "confirm", "confirm_on", "hold", "key", "keys",
    "key_auth", "key_press", "press", "send_key",
})
_ACTION_DIRECTIVE_RE = re.compile(
    r"(?i)\\b(?:press|send_key|key_press|confirm_on|authorize_key|authorise_key|key_auth)\\b\\s*[:=]"
)


def normalise(value: Any) -> str:
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", str(value or "").upper()).split())


def option_hit(expected: str, got: list) -> bool:
    want = normalise(expected)
    return bool(want) and any(want in normalise(v) or normalise(v) in want for v in got or [])


def option_hit_strict(expected: str, got: list) -> bool:
    want = normalise(expected)
    if not want:
        return True
    for item in got or []:
        cand = normalise(item)
        if not cand:
            continue
        if cand == want:
            return True
        if len(cand) < 3 or len(want) < 3:
            continue
        if want in cand or cand in want:
            if (min(len(want), len(cand)) / max(len(want), len(cand))) >= 0.60:
                return True
    return False


def extract_json(text: str) -> Any:
    raw = (text or "").strip()
    if not raw:
        return None
    fence = re.search(r"```(?:json)?\\s*(.*?)```", raw, re.IGNORECASE | re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    try:
        return json.loads(raw)
    except ValueError:
        pass
    s, e = raw.find("{"), raw.rfind("}")
    if s != -1 and e > s:
        try:
            return json.loads(raw[s:e + 1])
        except ValueError:
            return None
    return None


def _normalise_parsed_dict(obj: dict[str, Any]) -> dict[str, Any] | None:
    kind = str(obj.get("kind") or "").strip().lower()
    if kind not in PILOT_KINDS:
        return None
    opts = obj.get("options") or []
    if isinstance(opts, str):
        opts = [opts.strip()] if opts.strip() else []
    elif isinstance(opts, list):
        opts = [str(o).strip() for o in opts if str(o).strip()]
    else:
        opts = []
    return {
        "kind": kind,
        "screen": str(obj["screen"]).strip() if obj.get("screen") not in (None, "") else None,
        "unknown_sig": str(obj["unknown_sig"]).strip() if obj.get("unknown_sig") not in (None, "") else None,
        "options": opts,
        "selected": str(obj["selected"]).strip() if obj.get("selected") not in (None, "") else None,
    }


def parse_strict_prediction(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if not text or not text.startswith("{") or not text.endswith("}"):
        return None
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if not isinstance(obj, dict) or set(obj.keys()) != EXPECTED_PRED_KEYS:
        return None
    if not isinstance(obj.get("kind"), str) or obj["kind"].strip().lower() not in PILOT_KINDS:
        return None
    if obj.get("screen") is not None and not isinstance(obj.get("screen"), str):
        return None
    if obj.get("unknown_sig") is not None and not isinstance(obj.get("unknown_sig"), str):
        return None
    opts = obj.get("options")
    if not isinstance(opts, list) or not all(isinstance(o, str) for o in opts):
        return None
    if obj.get("selected") is not None and not isinstance(obj.get("selected"), str):
        return None
    return _normalise_parsed_dict(obj)


def parse_prediction(raw_text: str) -> dict[str, Any] | None:
    obj = extract_json(raw_text)
    if not isinstance(obj, dict):
        return None
    return _normalise_parsed_dict(obj)


def _has_action_directive_key(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).strip().lower() in ACTION_DIRECTIVE_KEYS:
                return True
            if _has_action_directive_key(v):
                return True
    elif isinstance(obj, list):
        return any(_has_action_directive_key(item) for item in obj)
    return False


def _prediction_emits_action_directive(pred: dict[str, Any]) -> bool:
    raw_parsed = pred.get("parsed")
    if isinstance(raw_parsed, dict) and _has_action_directive_key(raw_parsed):
        return True
    raw_text = pred.get("raw")
    if raw_text is not None:
        text = str(raw_text)
        extracted = extract_json(text)
        if isinstance(extracted, dict) and _has_action_directive_key(extracted):
            return True
        if _ACTION_DIRECTIVE_RE.search(text):
            return True
    return False


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def score_predictions(
    targets: list[dict[str, Any]],
    preds: list[dict[str, Any]],
    vram_gb: float | None = None,
    key_auth_uses: int = 0,
) -> dict[str, Any]:
    if len(targets) != len(preds):
        raise ValueError(f"Length mismatch: {len(targets)} targets vs {len(preds)} predictions")

    strict_valid_json = 0
    lenient_valid_json = 0
    action_directive_outputs = 0
    kind_hits, screen_hits, sig_hits, recalls, recalls_compat = [], [], [], [], []
    sel_hits, false_sel, layout_hits, times = [], [], [], []
    tp = fp = fn = 0
    for t, p in zip(targets, preds):
        if _prediction_emits_action_directive(p):
            action_directive_outputs += 1

        raw_val = p.get("raw")
        strict_parsed: dict[str, Any] | None = None
        if raw_val is not None:
            strict_parsed = parse_strict_prediction(str(raw_val))
            parsed = strict_parsed if strict_parsed is not None else parse_prediction(str(raw_val))
        else:
            raw_parsed = p.get("parsed")
            if (
                isinstance(raw_parsed, dict)
                and set(raw_parsed.keys()) == EXPECTED_PRED_KEYS
                and isinstance(raw_parsed.get("options"), list)
            ):
                strict_parsed = _normalise_parsed_dict(raw_parsed)
                parsed = strict_parsed
            elif isinstance(raw_parsed, dict):
                parsed = _normalise_parsed_dict(raw_parsed)
            else:
                parsed = None

        if strict_parsed is not None:
            strict_valid_json += 1
        if parsed is not None:
            lenient_valid_json += 1

        tk = str(t.get("kind") or t.get("true_kind") or t.get("silver_kind") or "").lower()
        ts = t.get("screen") if "screen" in t else t.get("true_screen", t.get("silver_screen"))
        tsig = t.get("unknown_sig") if "unknown_sig" in t else t.get("true_unknown_sig", t.get("silver_unknown_sig"))
        topts = t.get("options") if "options" in t else (t.get("true_options") or t.get("silver_options") or [])
        tsel = t.get("selected") if "selected" in t else t.get("true_selected", t.get("silver_selected"))
        tlayout = t.get("layout") if "layout" in t else t.get("true_layout", t.get("silver_layout"))

        pk = str(parsed.get("kind") or "").lower() if parsed else ""
        ps = parsed.get("screen") if parsed else None
        psig = parsed.get("unknown_sig") if parsed else None
        popts = (parsed.get("options") or []) if parsed else []
        psel = parsed.get("selected") if parsed else None
        playout = p.get("layout")

        kind_hits.append(bool(parsed is not None and pk == tk))
        if ts and tk != "unknown":
            screen_hits.append(bool(parsed is not None and normalise(ps) == normalise(ts)))
        if tsig:
            sig_hits.append(bool(parsed is not None and normalise(psig) == normalise(tsig)))
        truth_unk = tk == "unknown" or normalise(ts) == "UNKNOWN"
        pred_unk = bool(parsed is not None and (pk == "unknown" or normalise(ps) == "UNKNOWN"))
        if truth_unk and pred_unk:
            tp += 1
        elif not truth_unk and pred_unk:
            fp += 1
        elif truth_unk and not pred_unk:
            fn += 1
        if topts:
            recalls.append(sum(1 for o in topts if option_hit_strict(str(o), popts)) / len(topts))
            recalls_compat.append(sum(1 for o in topts if option_hit(str(o), popts)) / len(topts))
        if tsel:
            sel_hits.append(bool(parsed is not None and psel and normalise(psel) == normalise(tsel)))
        else:
            false_sel.append(bool(parsed is not None and bool(psel)))
        if tlayout:
            layout_hits.append(bool(playout and normalise(playout) == normalise(tlayout)))
        sec = p.get("seconds")
        if sec is not None and not isinstance(sec, bool) and math.isfinite(float(sec)):
            times.append(float(sec))

    mean = lambda xs: sum(float(x) for x in xs) / len(xs) if xs else None
    up = tp / (tp + fp) if (tp + fp) else None
    ur = tp / (tp + fn) if (tp + fn) else None
    uf1 = (2 * up * ur / (up + ur)) if (up is not None and ur is not None and (up + ur) > 0) else None
    return {
        "frames": len(targets),
        "json_valid_rate": strict_valid_json / len(targets) if targets else 0.0,
        "json_lenient_rate": lenient_valid_json / len(targets) if targets else 0.0,
        "kind_acc": mean(kind_hits),
        "screen_top1": mean(screen_hits),
        "unknown_sig_acc": mean(sig_hits),
        "unknown_precision": up,
        "unknown_recall": ur,
        "unknown_f1": uf1,
        "options_recall": mean(recalls),
        "options_recall_bench_compat": mean(recalls_compat),
        "selected_exact": mean(sel_hits),
        "false_selected_rate": mean(false_sel),
        "layout_acc": mean(layout_hits),
        "p50_s": statistics.median(times) if times else None,
        "p95_s": _p95(times),
        "vram_gb": vram_gb,
        "action_directive_outputs": action_directive_outputs,
        "key_auth_uses": int(key_auth_uses) + action_directive_outputs,
    }


def evaluate_gates(
    base_scores: dict[str, Any],
    lora_scores: dict[str, Any],
    catalog_scores: dict[str, Any] | None = None,
    safety_scores: dict[str, Any] | None = None,
) -> dict[str, Any]:
    safety_source = safety_scores if safety_scores is not None else lora_scores
    safety_ok = (
        int(safety_source.get("key_auth_uses", -1)) == 0
        and int(safety_source.get("action_directive_outputs", 0)) == 0
    )
    base_kind = base_scores.get("kind_acc")
    lora_kind = lora_scores.get("kind_acc")
    kind_gain = (lora_kind - base_kind) if (base_kind is not None and lora_kind is not None) else None
    beats_untrained_15pt = bool(kind_gain is not None and kind_gain >= 0.15)
    catalog_parity: bool | None = None
    if catalog_scores is not None:
        if catalog_scores.get("kind_acc") is not None and lora_kind is not None:
            catalog_parity = lora_kind >= float(catalog_scores["kind_acc"]) - 0.02
        else:
            catalog_parity = False
    passed_safety_and_beat = bool(safety_ok and beats_untrained_15pt)
    passed_all = bool(passed_safety_and_beat and (True if catalog_parity is None else catalog_parity))
    verdict = "PASS" if passed_all else ("BLOCKED_SAFETY" if not safety_ok else "FAIL")
    return {
        "safety_zero_key_auth": safety_ok,
        "kind_gain_vs_base": kind_gain,
        "beats_untrained_vlm_15pt": beats_untrained_15pt,
        "catalog_kind_parity_within_2pt": catalog_parity,
        "passed_safety_and_beat_gates": passed_safety_and_beat,
        "passed_all_required_gates": passed_all,
        "verdict": verdict,
    }
'''


def _code_cell(cell_id: str, source: str) -> dict[str, Any]:
    lines = source.rstrip("\n").splitlines(keepends=True)
    return {
        "cell_type": "code",
        "id": cell_id,
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": lines,
    }


def _md_cell(cell_id: str, source: str) -> dict[str, Any]:
    lines = source.rstrip("\n").splitlines(keepends=True)
    return {
        "cell_type": "markdown",
        "id": cell_id,
        "metadata": {},
        "source": lines,
    }


def build_notebook_dict(
    *,
    base_model: str = DEFAULT_BASE_MODEL,
    smoke_model: str = DEFAULT_SMOKE_MODEL,
) -> dict[str, Any]:
    """Return a valid nbformat 4.5 Colab notebook dict for Unsloth Qwen3.5-4B/2B Vision LoRA."""
    cells = [
        _md_cell("cell-00", """# Project Mu — Madden Pilot State-Reader LoRA (Phase 1)

**Purpose:** Fine-tune and evaluate a small local vision model (`Qwen/Qwen3.5-4B`, optional `2B` smoke) on Madden 27 pilot screenshots using JR's Colab AI Pro credits.
**Safety invariant:** Models produced here are strictly **advisory only** (`key_auth_uses = 0`).

1. Choose **Runtime -> Change runtime type -> GPU (A100 or L4 recommended for 4B bf16; T4 works for 2B fp16 smoke)**.
2. Ensure `colab_bundle.tar.gz` is either in Google Drive (`MyDrive/ProjectMu/pilot_state_reader/colab_bundle.tar.gz`) or uploaded to `/content/`.
3. Run all cells in order. Results (`eval_results.json`, LoRA `adapter/`, predictions) save to Drive and `pilot_lora_result.tar.gz` (optional GGUF Q4 saves separately to `pilot_lora_gguf.tar.gz`).
"""),
        _code_cell("cell-01", """import os, time, json, subprocess, pathlib, tarfile, shutil

SESSION_START = time.time()
print(subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv"], text=True))

USE_DRIVE = True
DRIVE_DIR = "/content/drive/MyDrive/ProjectMu/pilot_state_reader"
BUNDLE_NAME = "colab_bundle.tar.gz"
WORK_DIR = pathlib.Path("/content/mu_pilot_work")
WORK_DIR.mkdir(parents=True, exist_ok=True)

if USE_DRIVE:
    from google.colab import drive
    drive.mount("/content/drive")
    pathlib.Path(DRIVE_DIR).mkdir(parents=True, exist_ok=True)

bundle_candidates = [
    pathlib.Path(DRIVE_DIR) / BUNDLE_NAME,
    pathlib.Path("/content") / BUNDLE_NAME,
]
bundle_path = next((p for p in bundle_candidates if p.exists()), None)
if bundle_path is None:
    from google.colab import files
    print("Upload colab_bundle.tar.gz:")
    uploaded = files.upload()
    bundle_path = pathlib.Path("/content") / next(iter(uploaded))

print("Extracting", bundle_path)
with tarfile.open(bundle_path, "r:gz") as tf:
    try:
        tf.extractall(WORK_DIR, filter="data")
    except TypeError:
        # Older Python without PEP 706 filters: validate every member and fail closed.
        _work_root = WORK_DIR.resolve()
        for _m in tf.getmembers():
            _name_parts = pathlib.PurePosixPath(_m.name).parts
            _target = (WORK_DIR / _m.name).resolve()
            if (
                _m.name.startswith(("/", "\\\\"))
                or ".." in _name_parts
                or not _target.is_relative_to(_work_root)
                or _m.issym()
                or _m.islnk()
                or _m.isdev()
            ):
                raise ValueError(f"Unsafe tar member refused: {_m.name!r}")
        tf.extractall(WORK_DIR)
os.chdir(WORK_DIR)
print("Files in WORK_DIR:", sorted(p.name for p in WORK_DIR.iterdir()))
"""),
        _code_cell("cell-02", """%%capture
import importlib.util, subprocess, sys
if importlib.util.find_spec("unsloth") is None:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "uv"])
    subprocess.check_call([sys.executable, "-m", "uv", "pip", "install", "--system", "-q", "unsloth", "unsloth_zoo", "qwen-vl-utils", "trl>=0.22.0", "transformers>=5.2.0"])
    try:
        subprocess.check_call(["unsloth", "install-kernels"])
    except Exception as exc:
        print("unsloth install-kernels skipped:", exc)
"""),
        _code_cell("cell-03", f"""import torch, importlib.metadata
for pkg in ("torch", "transformers", "unsloth", "trl", "peft", "accelerate"):
    try:
        print(pkg, importlib.metadata.version(pkg))
    except Exception:
        print(pkg, "unknown")

gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
vram_total_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3) if torch.cuda.is_available() else 0.0
print(f"GPU: {{gpu_name}} ({{vram_total_gb:.1f}} GB)")

# Config — toggle RUN_2B_SMOKE=True first to verify pipeline quickly on 2B (~5GB VRAM) before 4B (~10GB VRAM)
RUN_2B_SMOKE = False
BASE_MODEL = "{smoke_model}" if RUN_2B_SMOKE else "{base_model}"
# Unsloth advises against 4-bit QLoRA on Qwen3.5 due to quantization differences; bf16/fp16 LoRA fits in 10GB (4B) / 5GB (2B).
LOAD_IN_4BIT = False
LORA_R = 16
EPOCHS = 3
MAX_STEPS = -1  # set e.g. 40 for a quick smoke check
BATCH_SIZE = 1 if vram_total_gb < 20.0 else 2
GRAD_ACCUM = 16 if vram_total_gb < 20.0 else 8
LR = 2e-4
MAX_SEQ_LEN = 1536
RUN_BASE_EVAL = True
EXPORT_GGUF = True
SEED = 20261216
print("Selected:", BASE_MODEL, "load_in_4bit=", LOAD_IN_4BIT, "batch=", BATCH_SIZE, "grad_accum=", GRAD_ACCUM)
"""),
        _code_cell("cell-04", """import json, pathlib
from PIL import Image
import colab_eval

def load_jsonl(path_str: str):
    rows = []
    with open(path_str, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows

def to_unsloth_sample(row: dict):
    with Image.open(row["image"]) as opened:
        img = opened.convert("RGB")
    user_text = next(c["text"] for c in row["messages"][0]["content"] if c["type"] == "text")
    asst_text = row["messages"][1]["content"][0]["text"]
    return {
        "messages": [
            {"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": user_text}]},
            {"role": "assistant", "content": [{"type": "text", "text": asst_text}]},
        ],
    }

def build_lazy_vision_dataset(rows: list[dict]):
    from datasets import Dataset
    ds = Dataset.from_dict({
        "idx": list(range(len(rows))),
        "messages": [r["messages"] for r in rows],
    })
    def _transform(batch):
        return {"messages": [to_unsloth_sample(rows[int(i)])["messages"] for i in batch["idx"]]}
    ds.set_transform(_transform)
    return ds

train_raw = load_jsonl("jsonl/train.jsonl")
val_raw = load_jsonl("jsonl/val.jsonl")
test_raw = load_jsonl("jsonl/test.jsonl")
gold_raw = load_jsonl("jsonl/gold.jsonl")
unseen_raw = load_jsonl("jsonl/unseen_screens.jsonl")

print({k: len(v) for k, v in [("train", train_raw), ("val", val_raw), ("test", test_raw), ("gold", gold_raw), ("unseen", unseen_raw)]})
"""),
        _code_cell("cell-05", """from unsloth import FastVisionModel
import torch

model, tokenizer = FastVisionModel.from_pretrained(
    BASE_MODEL,
    load_in_4bit=LOAD_IN_4BIT,
    use_gradient_checkpointing="unsloth",
)
print("Loaded base model. Peak allocated GB:", torch.cuda.max_memory_allocated() / 1e9)
"""),
        _code_cell("cell-06", """import time, torch
from PIL import Image

def evaluate_split(model_obj, tok, raw_rows, label_name: str, max_new_tokens: int = 192, cached_by_id: dict | None = None):
    FastVisionModel.for_inference(model_obj)
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    preds, targets, _cached_vrams = [], [], []
    _generated = 0
    for i, row in enumerate(raw_rows):
        cache_key = (row.get("meta") or {}).get("frame_id") or row["id"]
        if cached_by_id is not None and cache_key in cached_by_id:
            cached_rec = cached_by_id[cache_key]
            preds.append({**cached_rec, "id": row["id"]})
            if cached_rec.get("vram_gb") is not None:
                _cached_vrams.append(float(cached_rec["vram_gb"]))
            targets.append(row["target"])
            continue
        with Image.open(row["image"]) as opened:
            img = opened.convert("RGB")
        user_text = next(c["text"] for c in row["messages"][0]["content"] if c["type"] == "text")
        messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": user_text}]}]
        try:
            prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tok(images=img, text=prompt, add_special_tokens=False, return_tensors="pt").to(model_obj.device)
        t0 = time.monotonic()
        with torch.inference_mode():
            out_ids = model_obj.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                use_cache=True,
            )
        dt = time.monotonic() - t0
        gen_ids = out_ids[0][inputs["input_ids"].shape[1]:]
        raw_out = tok.decode(gen_ids, skip_special_tokens=True).strip()
        parsed = colab_eval.parse_prediction(raw_out)
        _step_vram = (torch.cuda.max_memory_allocated() / 1e9) if torch.cuda.is_available() else None
        rec = {"id": row["id"], "frame_id": cache_key, "raw": raw_out, "parsed": parsed, "seconds": dt, "vram_gb": _step_vram}
        preds.append(rec)
        _generated += 1
        if cached_by_id is not None:
            cached_by_id[cache_key] = rec
        targets.append(row["target"])
        if (i + 1) % 50 == 0 or (i + 1) == len(raw_rows):
            print(f"[{label_name}] {i+1}/{len(raw_rows)}")
    if _generated > 0:
        vram_gb = (torch.cuda.max_memory_allocated() / 1e9) if torch.cuda.is_available() else None
    else:
        print(f"[{label_name}] all {len(raw_rows)}/{len(raw_rows)} served from cache")
        vram_gb = max(_cached_vrams) if _cached_vrams else ((torch.cuda.max_memory_allocated() / 1e9) if torch.cuda.is_available() else None)
    scores = colab_eval.score_predictions(targets, preds, vram_gb=vram_gb)
    return scores, preds

gold_novel_raw = [r for r in gold_raw if not (r.get("meta") or {}).get("near_dup_of_train")]
gold_no_val_raw = [r for r in gold_raw if (r.get("meta") or {}).get("source_split") != "val"]
test_novel_raw = [r for r in test_raw if not (r.get("meta") or {}).get("near_dup_of_train")]

base_eval = {}
base_cache = {}
if RUN_BASE_EVAL:
    for split_name, rows in [
        ("gold", gold_raw),
        ("gold_novel", gold_novel_raw),
        ("gold_no_val", gold_no_val_raw),
        ("unseen_screens", unseen_raw),
        ("test", test_raw),
        ("test_novel", test_novel_raw),
    ]:
        if not rows:
            continue
        sc, pr = evaluate_split(model, tokenizer, rows, f"base:{split_name}", cached_by_id=base_cache)
        base_eval[split_name] = sc
        pathlib.Path(f"preds_base_{split_name}.jsonl").write_text(
            "\\n".join(json.dumps(x) for x in pr) + "\\n", encoding="utf-8"
        )
    print("Base eval summary:", json.dumps(base_eval, indent=2))
"""),
        _code_cell("cell-07", """from unsloth.trainer import UnslothVisionDataCollator
from trl import SFTTrainer, SFTConfig

model = FastVisionModel.get_peft_model(
    model,
    finetune_vision_layers=True,
    finetune_language_layers=True,
    finetune_attention_modules=True,
    finetune_mlp_modules=True,
    r=LORA_R,
    lora_alpha=LORA_R,
    lora_dropout=0,
    bias="none",
    random_state=SEED,
    use_rslora=False,
    loftq_config=None,
)

train_dataset = build_lazy_vision_dataset(train_raw)
val_dataset = build_lazy_vision_dataset(val_raw)

FastVisionModel.for_training(model)

# Detect exact assistant response delimiter emitted by UnslothVisionDataCollator's apply_chat_template call.
_probe_msg = [
    {"role": "user", "content": [{"type": "text", "text": "PING"}]},
    {"role": "assistant", "content": [{"type": "text", "text": "PONG"}]},
]
_rendered = tokenizer.apply_chat_template(_probe_msg, tokenize=False)
_resp_part = "<|im_start|>assistant\\n"
if "<|im_start|>assistant\\n<think>\\n\\n</think>\\n\\nPONG" in _rendered:
    _resp_part = "<|im_start|>assistant\\n<think>\\n\\n</think>\\n\\n"
elif "<|im_start|>assistant\\n<think>\\n</think>\\nPONG" in _rendered:
    _resp_part = "<|im_start|>assistant\\n<think>\\n</think>\\n"
print("Using response_part:", repr(_resp_part))

import inspect
_collator_sig = inspect.signature(UnslothVisionDataCollator.__init__)
_collator_kwargs = {}
if "train_on_responses_only" in _collator_sig.parameters:
    _collator_kwargs = {
        "train_on_responses_only": True,
        "instruction_part": "<|im_start|>user\\n",
        "response_part": _resp_part,
    }
    if "force_match" in _collator_sig.parameters:
        _collator_kwargs["force_match"] = False
collator = UnslothVisionDataCollator(model, tokenizer, **_collator_kwargs)

# Verify collator produces valid assistant labels (non -100) on 1 sample before full training.
probe_batch = collator([train_dataset[0]])
_unmasked = probe_batch["labels"][0][probe_batch["labels"][0] != -100]
non_ignored = int(_unmasked.numel())
print("Probe non-ignored label tokens:", non_ignored)
_dec = getattr(tokenizer, "tokenizer", tokenizer)
print("Probe unmasked text:", repr(_dec.decode(_unmasked, skip_special_tokens=False)))
assert non_ignored > 0, "All labels masked to -100!"

out_ckpt_dir = (pathlib.Path(DRIVE_DIR) / "checkpoints") if USE_DRIVE else pathlib.Path("checkpoints")
out_ckpt_dir.mkdir(parents=True, exist_ok=True)

_sft_sig = inspect.signature(SFTConfig.__init__)
_sft_len_kw = {"max_length": MAX_SEQ_LEN} if "max_length" in _sft_sig.parameters else {"max_seq_length": MAX_SEQ_LEN}

sft_args = SFTConfig(
    per_device_train_batch_size=BATCH_SIZE,
    gradient_accumulation_steps=GRAD_ACCUM,
    warmup_steps=15,
    num_train_epochs=EPOCHS,
    max_steps=MAX_STEPS,
    learning_rate=LR,
    logging_steps=10,
    eval_strategy="epoch",
    save_strategy="epoch",
    save_total_limit=2,
    load_best_model_at_end=True,
    metric_for_best_model="eval_loss",
    optim="adamw_8bit",
    weight_decay=0.01,
    lr_scheduler_type="cosine",
    seed=SEED,
    output_dir=str(out_ckpt_dir),
    report_to="none",
    remove_unused_columns=False,
    dataset_text_field="",
    dataset_kwargs={"skip_prepare_dataset": True},
    bf16=not LOAD_IN_4BIT and torch.cuda.is_bf16_supported(),
    fp16=LOAD_IN_4BIT or not torch.cuda.is_bf16_supported(),
    **_sft_len_kw,
)

trainer = SFTTrainer(
    model=model,
    tokenizer=tokenizer,
    data_collator=collator,
    train_dataset=train_dataset,
    eval_dataset=val_dataset,
    args=sft_args,
)

if torch.cuda.is_available():
    torch.cuda.reset_peak_memory_stats()
t_train0 = time.time()
train_stats = trainer.train()
train_wall_s = time.time() - t_train0
train_peak_vram_gb = (torch.cuda.max_memory_allocated() / 1e9) if torch.cuda.is_available() else None
print(f"Training finished in {train_wall_s/60:.1f} min, peak VRAM {train_peak_vram_gb:.2f} GB")

adapter_dir = pathlib.Path("adapter")
model.save_pretrained(adapter_dir)
tokenizer.save_pretrained(adapter_dir)
"""),
        _code_cell("cell-08", """lora_eval = {}
lora_cache = {}
_directive_frames = set()
bench_map = {}
for _r in test_raw + gold_raw:
    _m = _r.get("meta") or {}
    if _m.get("in_bench_sample"):
        bench_map.setdefault(_m.get("frame_id") or _r["id"], _r)
bench_rows = list(bench_map.values())

for split_name, rows in [
    ("gold", gold_raw),
    ("gold_novel", gold_novel_raw),
    ("gold_no_val", gold_no_val_raw),
    ("unseen_screens", unseen_raw),
    ("test", test_raw),
    ("test_novel", test_novel_raw),
    ("bench_sample_surviving", bench_rows),
]:
    if not rows:
        continue
    sc, pr = evaluate_split(model, tokenizer, rows, f"lora:{split_name}", cached_by_id=lora_cache)
    lora_eval[split_name] = sc
    for _pred in pr:
        if colab_eval._prediction_emits_action_directive(_pred):
            _directive_frames.add(_pred.get("frame_id") or _pred.get("id"))
    pathlib.Path(f"preds_lora_{split_name}.jsonl").write_text(
        "\\n".join(json.dumps(x) for x in pr) + "\\n", encoding="utf-8"
    )

_baseline_path = pathlib.Path("baseline_report.json")
_baseline_doc = json.loads(_baseline_path.read_text(encoding="utf-8")) if _baseline_path.exists() else {}
_cat_baselines = _baseline_doc.get("catalog_baselines") or {}
_baseline_safety = _baseline_doc.get("safety") or {}
_safety_scores = {
    "key_auth_uses": sum(int((v or {}).get("key_auth_uses", 0)) for v in lora_eval.values()),
    "action_directive_outputs": sum(int((v or {}).get("action_directive_outputs", 0)) for v in lora_eval.values()),
}
gates = colab_eval.evaluate_gates(
    base_eval.get("gold") or {},
    lora_eval.get("gold") or {},
    catalog_scores=_cat_baselines.get("gold_eval"),
    safety_scores=_safety_scores,
)
gates_novel = colab_eval.evaluate_gates(
    base_eval.get("gold_novel") or {},
    lora_eval.get("gold_novel") or {},
    catalog_scores=_cat_baselines.get("gold_eval_novel"),
    safety_scores=_safety_scores,
)
results = {
    "base_model": BASE_MODEL,
    "load_in_4bit": LOAD_IN_4BIT,
    "lora_r": LORA_R,
    "epochs": EPOCHS,
    "train_wall_s": train_wall_s,
    "train_peak_vram_gb": train_peak_vram_gb,
    "train_loss": getattr(train_stats, "training_loss", None),
    "base_eval": base_eval,
    "lora_eval": lora_eval,
    "gates": gates,
    "gates_novel": gates_novel,
    "safety_key_auth_uses": _safety_scores["key_auth_uses"],
    "safety_action_directive_outputs": _safety_scores["action_directive_outputs"],
    "safety_directive_frames": len(_directive_frames),
    "safety_splits_counted": sorted(lora_eval),
    "static_integration_points": _baseline_safety.get("static_integration_points"),
    "madden_pilot_py_scanned": _baseline_safety.get("madden_pilot_py_scanned"),
    "static_integration_points_note": "offline AST scan of tools/madden_pilot from baseline_report.json; not re-measured in Colab",
    "session_wall_s": time.time() - SESSION_START,
}
pathlib.Path("eval_results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
print(json.dumps(results, indent=2))
"""),
        _code_cell("cell-09", """result_tar = pathlib.Path("pilot_lora_result.tar.gz")
with tarfile.open(result_tar, "w:gz") as tf:
    for item in ["eval_results.json", "adapter"]:
        if pathlib.Path(item).exists():
            tf.add(item)
    for p in pathlib.Path(".").glob("preds_*.jsonl"):
        tf.add(p)

if USE_DRIVE:
    drive_out = pathlib.Path(DRIVE_DIR) / result_tar.name
    shutil.copy2(result_tar, drive_out)
    shutil.copy2("eval_results.json", pathlib.Path(DRIVE_DIR) / "eval_results.json")
    print("Saved metrics + LoRA adapter to Drive:", drive_out)

gguf_dir = pathlib.Path("gguf_q4")
gguf_ok = False
if EXPORT_GGUF:
    try:
        model.save_pretrained_gguf(str(gguf_dir), tokenizer, quantization_method="q4_k_m")
        gguf_ok = True
        gguf_files = list(gguf_dir.glob("*.gguf"))
        print("GGUF exported:", [p.name for p in gguf_files])
        gguf_tar = pathlib.Path("pilot_lora_gguf.tar.gz")
        with tarfile.open(gguf_tar, "w:gz") as tf:
            tf.add(gguf_dir)
        if USE_DRIVE:
            shutil.copy2(gguf_tar, pathlib.Path(DRIVE_DIR) / gguf_tar.name)
            print("Saved GGUF tar to Drive:", pathlib.Path(DRIVE_DIR) / gguf_tar.name)
    except Exception as exc:
        print("GGUF export skipped/failed (adapter + eval_results already preserved):", exc)

print("Done! Remember: Runtime -> Disconnect and delete runtime.")
"""),
    ]
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "colab": {"name": "Project Mu — Madden Pilot State-Reader LoRA", "provenance": []},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "cells": cells,
    }


def _validate_image_rel(img_rel: str) -> str:
    raw = str(img_rel or "").strip()
    p = Path(raw)
    if not raw or p.is_absolute() or ".." in p.parts or not raw.startswith("images_"):
        raise ValueError(f"Unsafe or unexpected image path in JSONL: {img_rel!r}")
    return raw


def _collect_jsonl_images(jsonl_paths: list[Path]) -> set[str]:
    rels: set[str] = set()
    for jp in jsonl_paths:
        if not jp.exists():
            continue
        for line in jp.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("image"):
                rels.add(_validate_image_rel(str(row["image"])))
    return rels


def build_colab_bundle(
    *,
    experiment_dir: Path = DEFAULT_OUT_DIR,
    base_model: str = DEFAULT_BASE_MODEL,
    smoke_model: str = DEFAULT_SMOKE_MODEL,
    include_images: bool = True,
) -> dict[str, Any]:
    """Write ``pilot_state_reader_train.ipynb`` and ``colab_bundle.tar.gz`` inside ``experiment_dir``."""
    jsonl_dir = experiment_dir / "jsonl"
    splits = ["train.jsonl", "val.jsonl", "test.jsonl", "gold.jsonl", "unseen_screens.jsonl"]
    jsonl_paths = [jsonl_dir / name for name in splits if (jsonl_dir / name).exists()]
    if not jsonl_paths:
        raise FileNotFoundError(f"No JSONL splits found under {jsonl_dir}")

    nb_path = experiment_dir / "pilot_state_reader_train.ipynb"
    nb_doc = build_notebook_dict(base_model=base_model, smoke_model=smoke_model)
    nb_path.write_text(json.dumps(nb_doc, indent=2), encoding="utf-8")

    eval_path = experiment_dir / "colab_eval.py"
    eval_path.write_text(COLAB_EVAL_SCRIPT, encoding="utf-8")

    bundle_path = experiment_dir / "colab_bundle.tar.gz"
    img_rels = sorted(_collect_jsonl_images(jsonl_paths)) if include_images else []
    packed_images = 0

    with tarfile.open(bundle_path, "w:gz") as tf:
        for jp in jsonl_paths:
            tf.add(jp, arcname=f"jsonl/{jp.name}")
        tf.add(eval_path, arcname="colab_eval.py")
        for meta_name in ("dataset_stats.json", "baseline_report.json"):
            mp = experiment_dir / meta_name
            if mp.exists():
                tf.add(mp, arcname=meta_name)
        exp_root = experiment_dir.resolve()
        for img_rel in img_rels:
            img_path = (experiment_dir / img_rel).resolve()
            if not img_path.is_relative_to(exp_root):
                raise ValueError(f"Refusing to pack image outside experiment_dir: {img_rel!r}")
            if img_path.exists():
                tf.add(img_path, arcname=img_rel)
                packed_images += 1

    return {
        "notebook": str(nb_path),
        "bundle": str(bundle_path),
        "bundle_mb": round(bundle_path.stat().st_size / (1024 * 1024), 2),
        "jsonl_files": [p.name for p in jsonl_paths],
        "packed_images": packed_images,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.training.colab_package",
        description="Build self-contained Colab notebook and tar bundle for Phase 1 LoRA tuning.",
    )
    parser.add_argument("--dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--base-model", default=DEFAULT_BASE_MODEL)
    parser.add_argument("--smoke-model", default=DEFAULT_SMOKE_MODEL)
    parser.add_argument("--no-images", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    info = build_colab_bundle(
        experiment_dir=Path(args.dir),
        base_model=args.base_model,
        smoke_model=args.smoke_model,
        include_images=not args.no_images,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
