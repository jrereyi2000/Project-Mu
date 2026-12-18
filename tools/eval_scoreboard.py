"""Frozen eval scoreboard (E1) for Project Mu's writing sites — offline, deterministic, no model calls.

Scores existing comparison outputs and captured weeks per site against a frozen benchmark:
fact gate (veracity/gate payloads), T-13 deterministic groundedness, structure, voice blind
read, tokens/cache and latency. It never calls a model or a database, never writes to a source
artifact, and never adds a paid dependency.

Inputs (all optional, repeat as needed):
  --articles DIR     a tools/article_model_compare.py output directory
                     (results.json or results.jsonl, prompts.json, veracity.jsonl, grounding.csv,
                     blind_read.md)
  --social FILE      a tools/social_model_compare.py capture JSON
  --press DIR        a directory of generated presser .txt transcripts
  --press-stats PATH corpus statistics JSON (default newsroom/config/press_corpus_stats.json)
  --blind-read FILE  JSON read(s) with published human blind-read scores (see README); repeatable
  --manifest FILE    benchmark split manifest (dev/heldout weeks and accounts)
  --baseline FILE    known-baseline JSON to reproduce a prior week's numbers
  --out FILE         write the scoreboard JSON
  --md FILE          write the scoreboard Markdown
  --check-baseline   exit 1 when a baseline check fails
  --strict           exit 1 when a baseline check fails or split isolation fails

Run:
  python3 -m tools.eval_scoreboard --articles verify_output/model_compare/20261112_053537 \
      --social captures/social_compare/2035_w9_20261112_125730.json \
      --press tests/fixtures/press_corpus \
      --blind-read tests/fixtures/eval_scoreboard/blind_reads.json \
      --manifest tests/fixtures/eval_scoreboard/benchmark_manifest.json \
      --baseline tests/fixtures/eval_scoreboard/known_baselines.json \
      --out verify_output/eval_scoreboard/scoreboard.json \
      --md verify_output/eval_scoreboard/scoreboard.md --check-baseline

The JSON output is byte-identical for the same input files (no timestamps or absolute paths);
Markdown is rendered from the same data. See docs/reference/EVAL_SCOREBOARD.md.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import statistics
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

SCHEMA = "mu.eval_scoreboard/v1"
VERSION = "e1-2026-12-17"
DEFAULT_PRESS_STATS = os.path.join(ROOT, "newsroom", "config", "press_corpus_stats.json")

# The newsroom writer prompt's banned clichés / buzzwords (newsroom/swarm_dispatcher.py).
BANNED_CLICHE_PATTERNS = [
    ("paper tiger", re.compile(r"\bpaper\s+tiger\b", re.I)),
    ("blueprint to/for victory", re.compile(r"\bblueprint\s+(?:to|for)\s+victory\b", re.I)),
    ("existential", re.compile(r"\bexistential\b", re.I)),
    ("litmus test / bellwether", re.compile(r"\b(?:litmus\s+test|bellwether)\b", re.I)),
    ("championship pedigree", re.compile(r"\bchampionship\s+pedigree\b", re.I)),
    ("look no further than", re.compile(r"\blook\s+no\s+further\s+than\b", re.I)),
    ("house of cards", re.compile(r"\bhouse\s+of\s+cards\b", re.I)),
    ("smoke and mirrors / fool's gold",
     re.compile(r"\b(?:smoke\s+and\s+mirrors|fool'?s\s+gold)\b", re.I)),
    ("silver lining", re.compile(r"\bsilver\s+lining\b", re.I)),
    ("flashing red", re.compile(r"\bflashing\s+red\b", re.I)),
    ("ticking time bomb / powder keg",
     re.compile(r"\b(?:ticking\s+time\s+bomb|powder\s+keg)\b", re.I)),
    ("in the crucible of", re.compile(r"\bin\s+the\s+crucible\s+of\b", re.I)),
    ("the mood inside the locker room/facility",
     re.compile(r"\bthe\s+mood\s+inside\s+the\s+(?:locker\s+room|facility)\b", re.I)),
    ("That's the list.", re.compile(r"\bthat'?s\s+the\s+list\b", re.I)),
]

# Raw internal metric symbols / LaTeX the writer prompt prohibits in published copy.
INTERNAL_SYMBOL_PATTERNS = [
    ("latex", re.compile(r"\$[^$\n]+\$")),
    ("Y_prod", re.compile(r"\bY_prod\b")),
    ("P_draft", re.compile(r"\bP_draft\b")),
    ("R_rating", re.compile(r"\bR_rating\b")),
    ("S_all-time", re.compile(r"\bS_all-time\b")),
    ("A_awards", re.compile(r"\bA_awards\b")),
    ("SpikeIndex", re.compile(r"\bSpikeIndex\b")),
    ("metric_parenthetical", re.compile(r"\(\s*\d+(?:\.\d+)?\s*(?:W|POP)\s*\)")),
]

MADDEN_PATTERN = re.compile(
    r"\bMadden\b|\bOVR\b|\b\d{2,3}\s*overall\b(?!\s+(?:pick|selection))\b|\brated\s+\d{2,3}\b")
HEADLINE_RE = re.compile(r"^#\s+(.+?)\s*$", re.M)
EXCERPT_RE = re.compile(r"^>\s*(?:\*\*)?EXCERPT:(?:\*\*)?\s*(.+?)\s*$", re.M | re.I)
HEADING_RE = re.compile(r"^\s*#{2,6}\s+\S")
HASHTAG_RE = re.compile(r"(?<!\w)#[A-Za-z0-9_]+")
EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]"
)


# -------------------------------------------------------------------------------------------- helpers

def _rel(path: str | os.PathLike) -> str:
    try:
        return os.path.relpath(os.path.abspath(os.fspath(path)), ROOT).replace(os.sep, "/")
    except Exception:
        return os.fspath(path)


def _sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _input_record(path: str | os.PathLike) -> dict:
    p = os.fspath(path)
    if os.path.isdir(p):
        entries = []
        for name in sorted(os.listdir(p)):
            fp = os.path.join(p, name)
            if os.path.isfile(fp):
                entries.append(f"{name}:{_sha256_file(fp)}")
        digest = hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()
        return {"path": _rel(p), "kind": "directory", "files": len(entries), "sha256": digest}
    return {"path": _rel(p), "kind": "file", "sha256": _sha256_file(p)}


def _read_json(path: str | os.PathLike):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _read_jsonl(path: str | os.PathLike) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _percentile(values: list, q: float):
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 4)
    pos = (len(vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return round(vals[lo], 4)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (pos - lo), 4)


def _summary(values: list, digits: int = 4) -> dict:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return {"n": 0, "total": 0.0, "mean": None, "median": None, "p50": None, "p95": None, "max": None}
    return {
        "n": len(vals),
        "total": round(sum(vals), digits),
        "mean": round(statistics.fmean(vals), digits),
        "median": round(statistics.median(vals), digits),
        "p50": _percentile(vals, 0.50),
        "p95": _percentile(vals, 0.95),
        "max": round(max(vals), digits),
    }


def _rate(num: float, den: float):
    return round(num / den, 4) if den else None


# ------------------------------------------------------------------------------------------- structure

def check_article_structure(text: str) -> dict:
    """Deterministic structure checks for one article (the writer-prompt format rules).

    Returns a dict with measured facts, a list of error dicts and `passed`. It never raises and
    never calls a model. It is a scoring view over the published text, not the write-time
    validator (structured types such as Power Rankings keep their own DB-backed parsers).
    """
    text = text or ""
    errors = []
    stripped = text.strip()
    lines = text.splitlines()
    if not stripped:
        errors.append({"code": "empty", "detail": "article is empty"})

    first_nonempty = next((ln.strip() for ln in lines if ln.strip()), "")
    m = HEADLINE_RE.search(text)
    headline = m.group(1).strip() if m else None
    starts_with_headline = bool(first_nonempty.startswith("# "))
    if not headline:
        errors.append({"code": "headline_missing", "detail": "no Markdown H1 headline"})
    elif not starts_with_headline:
        errors.append({"code": "headline_not_first", "detail": "article does not begin with its H1"})

    em = EXCERPT_RE.search(text)
    excerpt = em.group(1).strip() if em else None
    excerpt_chars = len(excerpt) if excerpt else 0
    if not excerpt:
        errors.append({"code": "excerpt_missing", "detail": "no `> **EXCERPT:**` line"})
    elif excerpt_chars > 250:
        errors.append({"code": "excerpt_too_long",
                       "detail": f"excerpt is {excerpt_chars} chars (limit 250)"})

    cliches = []
    for label, pat in BANNED_CLICHE_PATTERNS:
        if pat.search(text):
            cliches.append(label)
    if cliches:
        errors.append({"code": "banned_cliche", "detail": ", ".join(cliches)})

    symbols = []
    for label, pat in INTERNAL_SYMBOL_PATTERNS:
        if pat.search(text):
            symbols.append(label)
    if symbols:
        errors.append({"code": "internal_symbol", "detail": ", ".join(symbols)})

    madden = sorted({m.group(0) for m in MADDEN_PATTERN.finditer(text)})
    if madden:
        errors.append({"code": "madden_rating", "detail": ", ".join(madden)})

    spacing = 0
    for i, ln in enumerate(lines):
        if HEADING_RE.match(ln):
            if i + 1 < len(lines) and lines[i + 1].strip():
                spacing += 1
            if i > 0 and lines[i - 1].strip():
                spacing += 1
    if spacing:
        errors.append({"code": "heading_spacing",
                       "detail": f"{spacing} heading line(s) without blank-line separation"})

    words = len(text.split())
    return {
        "word_count": words,
        "headline": headline,
        "starts_with_headline": starts_with_headline,
        "headline_has_colon": bool(headline and ":" in headline),
        "has_excerpt": bool(excerpt),
        "excerpt_chars": excerpt_chars,
        "headings": sum(1 for ln in lines if HEADING_RE.match(ln)),
        "banned_cliches": cliches,
        "internal_symbols": symbols,
        "madden_mentions": madden,
        "heading_spacing_issues": spacing,
        "errors": errors,
        "passed": not errors,
    }


# -------------------------------------------------------------------------------------------- T-13

def score_t13_article(text: str, evidence: str) -> dict:
    """Run newsroom.groundedness.analyze offline on one article + its evidence. Fail-open."""
    empty = {"quotes_total": 0, "voiced_safe_quotes": 0, "by_provenance": {},
             "issues": 0, "issues_by_check": {}, "error": None}
    try:
        from newsroom import groundedness
        result = groundedness.analyze(text or "", evidence or "")
        summary = result.get("summary") or {}
        return {
            "quotes_total": int(summary.get("quotes_total") or 0),
            "voiced_safe_quotes": int(summary.get("voiced_safe_quotes") or 0),
            "by_provenance": dict(summary.get("by_provenance") or {}),
            "issues": int(summary.get("issues") or 0),
            "issues_by_check": dict(summary.get("issues_by_check") or {}),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - eval tooling must not fail on a groundedness error
        empty["error"] = f"{type(exc).__name__}: {exc}"
        return empty


# ------------------------------------------------------------------------------------- blind reads

def score_blind_read(read: dict) -> dict:
    """Score one published human blind read (never an LLM judge).

    `kind: "per_item"` carries `items`: one `{"item": name, "ranks": {model: rank}}` per item
    (rank 1 is best). Ties take the points of their lowest tied place — the rule that reproduces
    MODEL_ROUTING_EVALUATION §8.1 (three-way tie -> 1 each; two-way first tie -> 2 each, last 1).
    `firsts`/`lasts` count items where a model is strictly distinguished first/last (a full tie
    is neither). `kind: "aggregate"` carries published `scores`, optional `firsts`/`lasts`.
    """
    kind = read.get("kind", "per_item")
    models = list(read.get("models") or [])
    out = {
        "id": read.get("id"),
        "site": read.get("site"),
        "run": read.get("run"),
        "reader": read.get("reader"),
        "date": read.get("date"),
        "source": read.get("source"),
        "kind": kind,
    }
    if kind == "aggregate":
        scores = read.get("scores") or {}
        if models and set(models) != set(scores):
            raise ValueError("blind read models do not match aggregate scores")
        models = models or sorted(scores)
        out["models"] = {m: {
            "points": scores.get(m, 0),
            "firsts": (read.get("firsts") or {}).get(m),
            "lasts": (read.get("lasts") or {}).get(m),
            "items": read.get("items_scored"),
        } for m in sorted(models)}
        out["items"] = read.get("items_scored")
        out["ties"] = read.get("ties")
        return out
    if kind != "per_item":
        raise ValueError(f"unknown blind-read kind: {kind!r}")

    items = read.get("items") or []
    if not items:
        raise ValueError(f"blind read {read.get('id')!r} has no items")
    seen = set(models)
    for item in items:
        ranks = item.get("ranks") or {}
        if not ranks:
            raise ValueError(f"blind read item {item.get('item')!r} has no ranks")
        seen.update(ranks)
    if models:
        unknown = sorted(seen - set(models))
        if unknown:
            raise ValueError(f"blind read ranks unknown model(s): {', '.join(unknown)}")
    else:
        models = sorted(seen)
    totals = {m: {"points": 0, "firsts": 0, "lasts": 0, "items": 0} for m in models}
    tie_items = 0
    for item in items:
        ranks = {m: int(v) for m, v in (item.get("ranks") or {}).items()}
        if not ranks:
            continue
        n = len(ranks)
        for m, r in ranks.items():
            better = sum(1 for v in ranks.values() if v < r)
            group = sum(1 for v in ranks.values() if v == r)
            points = n - (better + group) + 1
            totals[m]["points"] += points
            totals[m]["items"] += 1
            if len(set(ranks.values())) > 1:
                if r == min(ranks.values()):
                    totals[m]["firsts"] += 1
                if r == max(ranks.values()):
                    totals[m]["lasts"] += 1
        if len(set(ranks.values())) < n:
            tie_items += 1
    out["models"] = {m: totals[m] for m in sorted(totals)}
    out["items"] = len(items)
    out["ties"] = tie_items
    return out


def load_blind_reads(paths: list) -> list:
    reads = []
    for path in paths or []:
        data = _read_json(path)
        if isinstance(data, dict) and "reads" in data:
            reads.extend(data["reads"])
        elif isinstance(data, list):
            reads.extend(data)
        elif isinstance(data, dict):
            reads.append(data)
        else:
            raise ValueError(f"unrecognised blind-read file shape: {path}")
    return reads


def _pick_blind_read(reads: list, site: str, run_names: list, models: list):
    if not reads:
        return None
    candidates = [r for r in reads if r.get("site") == site]
    if not candidates:
        return None
    by_run = [r for r in candidates if r.get("run") and r["run"] in run_names]
    if by_run:
        chosen = by_run
    else:
        chosen = [r for r in candidates if not r.get("run")]
        if not chosen:
            chosen = []
    if len(chosen) > 1:
        ids = ", ".join(str(r.get("id")) for r in chosen)
        raise ValueError(f"multiple blind reads match {site} ({ids}); give each a distinct run")
    if not chosen:
        return None
    scored = score_blind_read(chosen[0])
    missing = sorted(set(models) - set(scored["models"]))
    if missing:
        raise ValueError(f"blind read {scored.get('id')!r} has no scores for: {', '.join(missing)}")
    return scored


# ------------------------------------------------------------------------------------------ articles

def _load_results(run_dir: str) -> list:
    jpath = os.path.join(run_dir, "results.json")
    lpath = os.path.join(run_dir, "results.jsonl")
    if os.path.exists(jpath):
        data = _read_json(jpath)
        if isinstance(data, dict):
            data = data.get("results") or data.get("rows") or []
        return list(data)
    if os.path.exists(lpath):
        return _read_jsonl(lpath)
    raise FileNotFoundError(f"no results.json or results.jsonl in {run_dir}")


def _load_veracity(run_dir: str) -> list:
    path = os.path.join(run_dir, "veracity.jsonl")
    if os.path.exists(path):
        return _read_jsonl(path)
    return []


def _load_grounding_flags(run_dir: str) -> dict:
    path = os.path.join(run_dir, "grounding.csv")
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            model = row.get("model") or ""
            entry = out.setdefault(model, {"flags": 0, "numbers": set()})
            entry["flags"] += 1
            for num in (row.get("numbers") or "").split():
                entry["numbers"].add(num)
    return {m: {"flags": v["flags"], "distinct_numbers": len(v["numbers"])}
            for m, v in out.items()}


def _score_articles(run_dir: str) -> tuple[dict, list, list]:
    run_dir = os.path.abspath(run_dir)
    if not os.path.isdir(run_dir):
        raise FileNotFoundError(f"article run directory not found: {run_dir}")
    results = _load_results(run_dir)
    prompts_path = os.path.join(run_dir, "prompts.json")
    prompts = _read_json(prompts_path) if os.path.exists(prompts_path) else {}
    season = prompts.get("season")
    week = prompts.get("week")
    models = sorted({r.get("model") for r in results if r.get("model")})
    veracity = _load_veracity(run_dir)
    grounding = _load_grounding_flags(run_dir)

    inputs = [os.path.join(run_dir, name) for name in
              ("results.json", "results.jsonl", "prompts.json", "veracity.jsonl", "grounding.csv")
              if os.path.exists(os.path.join(run_dir, name))]

    by_model = {m: {
        "articles": 0, "failures": 0, "words_total": 0, "tool_calls_total": 0,
        "rewrites": 0, "seconds": [], "tokens": {
            "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0,
            "thinking_tokens": 0, "calls": 0},
        "costs": [],
        "structure": {
            "passed": 0, "failed": 0, "error_counts": {},
            "colon_headline_articles": 0, "headings_total": 0,
            "banned_cliche_articles": 0, "internal_symbol_articles": 0,
            "missing_headline": 0, "missing_excerpt": 0, "excerpt_too_long": 0,
            "heading_spacing_issues": 0,
        },
        "t13": {
            "articles": 0, "quotes_total": 0, "voiced_safe_quotes": 0,
            "by_provenance": {}, "issues_total": 0, "issues_by_check": {},
            "articles_with_issues": 0, "errors": 0,
        },
    } for m in models}
    cases = []

    for r in results:
        model = r.get("model")
        if model not in by_model:
            continue
        entry = by_model[model]
        text = r.get("text") or ""
        evidence = r.get("evidence") or ""
        words = r.get("words")
        if not isinstance(words, int):
            words = len(text.split())
        entry["articles"] += 1
        entry["failures"] += 1 if r.get("failure_reason") else 0
        entry["words_total"] += int(words or 0)
        entry["tool_calls_total"] += int(r.get("tool_call_count") or 0)
        entry["rewrites"] += len(r.get("rewrites") or [])
        if r.get("seconds") is not None:
            entry["seconds"].append(float(r["seconds"]))
        if r.get("usage_calls"):
            for call in r["usage_calls"]:
                for key in ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens"):
                    entry["tokens"][key] += int(call.get(key) or 0)
            entry["tokens"]["calls"] += len(r["usage_calls"])
        elif isinstance(r.get("tokens"), dict):
            for key in ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens", "calls"):
                entry["tokens"][key] += int(r["tokens"].get(key) or 0)
        if r.get("cost_usd") is not None:
            entry["costs"].append(float(r["cost_usd"]))

        structure = check_article_structure(text)
        sagg = entry["structure"]
        if structure["passed"]:
            sagg["passed"] += 1
        else:
            sagg["failed"] += 1
        for err in structure["errors"]:
            code = err["code"]
            sagg["error_counts"][code] = sagg["error_counts"].get(code, 0) + 1
        if structure["headline_has_colon"]:
            sagg["colon_headline_articles"] += 1
        sagg["headings_total"] += structure["headings"]
        if structure["banned_cliches"]:
            sagg["banned_cliche_articles"] += 1
        if structure["internal_symbols"]:
            sagg["internal_symbol_articles"] += 1
        if any(e["code"] == "headline_missing" for e in structure["errors"]):
            sagg["missing_headline"] += 1
        if any(e["code"] == "excerpt_missing" for e in structure["errors"]):
            sagg["missing_excerpt"] += 1
        if any(e["code"] == "excerpt_too_long" for e in structure["errors"]):
            sagg["excerpt_too_long"] += 1
        sagg["heading_spacing_issues"] += structure["heading_spacing_issues"]

        t13 = score_t13_article(text, evidence)
        tagg = entry["t13"]
        tagg["articles"] += 1
        tagg["quotes_total"] += t13["quotes_total"]
        tagg["voiced_safe_quotes"] += t13["voiced_safe_quotes"]
        for k, v in t13["by_provenance"].items():
            tagg["by_provenance"][k] = tagg["by_provenance"].get(k, 0) + v
        tagg["issues_total"] += t13["issues"]
        if t13["issues"] > 0:
            tagg["articles_with_issues"] += 1
        for k, v in t13["issues_by_check"].items():
            tagg["issues_by_check"][k] = tagg["issues_by_check"].get(k, 0) + v
        if t13["error"]:
            tagg["errors"] += 1

        cases.append({
            "site": "articles", "item": f"{r.get('slot')}:{model}:{r.get('repeat', 0)}",
            "week": [season, week] if season is not None and week is not None else None,
            "accounts": [r.get("handle")] if r.get("handle") else [],
        })

    # Veracity/fact-gate aggregate per model.
    fact_rows = {}
    for row in veracity:
        model = row.get("model")
        if model not in by_model:
            continue
        agg = fact_rows.setdefault(model, {
            "articles": 0, "claims_total": 0,
            "SUPPORTED": 0, "CONTRADICTED": 0, "UNSUPPORTED": 0,
        })
        counts = row.get("counts") or {}
        if not counts and row.get("claims"):
            for c in row["claims"]:
                v = str(c.get("verdict") or "").upper()
                if v in ("SUPPORTED", "CONTRADICTED", "UNSUPPORTED"):
                    counts[v] = counts.get(v, 0) + 1
        agg["articles"] += 1
        agg["claims_total"] += int(row.get("claim_total") or len(row.get("claims") or []))
        for k in ("SUPPORTED", "CONTRADICTED", "UNSUPPORTED"):
            agg[k] += int(counts.get(k) or 0)

    report_models = {}
    for model in models:
        e = by_model[model]
        n = e["articles"]
        tokens = e["tokens"]
        input_tokens = tokens["input_tokens"]
        cached = tokens["cached_tokens"]
        sec = _summary(e["seconds"])
        fg = fact_rows.get(model)
        if fg is not None:
            fg = dict(fg)
            claims = fg["claims_total"]
            fg["contradicted_pct"] = round(100.0 * fg["CONTRADICTED"] / claims, 1) if claims else None
            fg["grounded_pct"] = round(100.0 * fg["SUPPORTED"] / claims, 1) if claims else None
        s = e["structure"]
        s = dict(s)
        s["articles"] = n
        s["pass_rate"] = _rate(s["passed"], n)
        s["colon_headline_share"] = _rate(s["colon_headline_articles"], n)
        t = e["t13"]
        t = dict(t)
        t["clean_rate"] = _rate(t["articles"] - t["articles_with_issues"], t["articles"])
        report_models[model] = {
            "articles": n,
            "failures": e["failures"],
            "words_total": e["words_total"],
            "words_mean": round(e["words_total"] / n, 1) if n else None,
            "tool_calls_total": e["tool_calls_total"],
            "tool_calls_mean": round(e["tool_calls_total"] / n, 2) if n else None,
            "rewrites": e["rewrites"],
            "latency": sec,
            "seconds_total": sec["total"],
            "seconds_mean": sec["mean"],
            "tokens": tokens,
            "cache_hit_rate": _rate(cached, input_tokens),
            "output_plus_thinking": tokens["output_tokens"] + tokens["thinking_tokens"],
            "cost_usd_total": round(sum(e["costs"]), 6) if e["costs"] else None,
            "cost_usd_mean": round(sum(e["costs"]) / len(e["costs"]), 6) if e["costs"] else None,
            "grounding_flags": grounding.get(model),
            "fact_gate": fg if fg is not None else {"available": False},
            "t13": t,
            "structure": s,
        }

    report = {
        "path": _rel(run_dir),
        "season": season,
        "week": week,
        "prompts": _rel(prompts_path) if os.path.exists(prompts_path) else None,
        "models": report_models,
        "has_veracity": bool(veracity),
        "has_grounding_csv": bool(grounding),
    }
    return report, cases, inputs


# -------------------------------------------------------------------------------------------- social

def _extra_social_shape(texts: list) -> dict:
    if not texts:
        return {"hashtags_per_post_mean": None, "emoji_per_post_mean": None,
                "multi_line_share": None, "question_share": None, "mean_chars": None}
    return {
        "hashtags_per_post_mean": round(statistics.fmean(len(HASHTAG_RE.findall(t)) for t in texts), 3),
        "emoji_per_post_mean": round(statistics.fmean(len(EMOJI_RE.findall(t)) for t in texts), 3),
        "multi_line_share": round(sum(1 for t in texts if "\n" in t) / len(texts), 4),
        "question_share": round(sum(1 for t in texts if "?" in t) / len(texts), 4),
        "mean_chars": round(statistics.fmean(len(t) for t in texts), 1),
    }


def _score_social(path: str) -> tuple[dict, list, list]:
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"social capture not found: {path}")
    data = _read_json(path)
    from tools import social_quality_report as sqr
    season, week = data.get("season"), data.get("week")
    models = sorted(data.get("models") or
                    {m for p in (data.get("posts") or [])
                     for m in (p.get("by_model") or {}) if ":" not in m})
    posts = data.get("posts") or []
    cases = []
    for p in posts:
        cases.append({
            "site": "social", "item": f"post-{p.get('n')}",
            "week": [season, week] if season is not None and week is not None else None,
            "accounts": [p.get("agent_id") or p.get("handle")] if (p.get("agent_id") or p.get("handle")) else [],
        })
    out_models = {}
    for model in models:
        texts, rows, seconds, costs = [], [], [], []
        missing = errors = 0
        structured = 0
        problem_posts = problem_total = 0
        problem_examples = []
        usage = {"input": 0, "cached": 0, "output": 0, "thinking": 0, "calls": 0}
        for p in posts:
            entry = (p.get("by_model") or {}).get(model)
            if not entry:
                missing += 1
                continue
            if entry.get("error"):
                errors += 1
            text = entry.get("text") or ""
            texts.append(text)
            if entry.get("structured"):
                structured += 1
            probs = entry.get("problems") or []
            if probs:
                problem_posts += 1
                problem_total += len(probs)
                if len(problem_examples) < 5:
                    problem_examples.append({"post": p.get("n"), "problems": probs})
            u = entry.get("usage") or {}
            for k in ("input", "cached", "output", "thinking"):
                usage[k] += int(u.get(k) or 0)
            usage["calls"] += int(entry.get("calls") or 1)
            if entry.get("seconds") is not None:
                seconds.append(float(entry["seconds"]))
            if entry.get("cost_usd") is not None:
                costs.append(float(entry["cost_usd"]))
            rows.append({
                "content": text, "post_kind": p.get("kind"), "persona": p.get("archetype"),
                "agent_id": p.get("agent_id"), "season": season, "week": week,
            })
        metrics = sqr.summarize(rows) if rows else {}
        metrics.update(_extra_social_shape(texts))
        n = len(texts)
        lat = _summary(seconds)
        out_models[model] = {
            "posts": n,
            "missing": missing,
            "errors": errors,
            "structured_rate": _rate(structured, n),
            "guard_problem_posts": problem_posts,
            "guard_problems_total": problem_total,
            "guard_problem_examples": problem_examples,
            "metrics": metrics,
            "tokens": usage,
            "cache_hit_rate": _rate(usage["cached"], usage["input"]),
            "thinking_share_of_output": _rate(usage["thinking"], usage["output"] + usage["thinking"]),
            "latency": lat,
            "seconds_total": lat["total"],
            "cost_usd_total": round(sum(costs), 6) if costs else None,
        }
    report = {
        "path": _rel(path),
        "season": season,
        "week": week,
        "prompts": data.get("prompts"),
        "dry_run": bool(data.get("dry_run")),
        "created": data.get("created"),
        "models": out_models,
    }
    return report, cases, [path]


# --------------------------------------------------------------------------------------------- press

def _score_press(directory: str, stats_path: str | None = None) -> tuple[dict, list, list]:
    directory = os.path.abspath(directory)
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"press transcript directory not found: {directory}")
    from tools import press_corpus as pc
    stats_path = os.path.abspath(stats_path or DEFAULT_PRESS_STATS)
    if not os.path.isfile(stats_path):
        raise FileNotFoundError(f"press corpus stats not found: {stats_path}")
    transcripts = pc.load_transcripts(directory)
    corpus = _read_json(stats_path)
    generated = pc.aggregate(transcripts)
    report_eval = pc.eval_report(generated, corpus)
    cases = []
    for t in transcripts:
        meta = t.get("meta") or {}
        cases.append({
            "site": "press", "item": t.get("path") or meta.get("source") or "presser",
            "week": None,
            "accounts": [meta.get("team")] if meta.get("team") else [],
        })
    files = [os.path.join(directory, n) for n in sorted(os.listdir(directory))
             if n.endswith(".txt") and os.path.isfile(os.path.join(directory, n))]
    report = {
        "path": _rel(directory),
        "stats_path": _rel(stats_path),
        "corpus": report_eval["corpus"],
        "generated": {
            "pressers": generated["overall"]["pressers"],
            "questions": generated["overall"]["questions"],
            "questions_per_presser": generated["overall"]["questions_per_presser"],
            "follow_up_rate": generated["overall"]["follow_up_rate"],
            "question_length_words": generated["overall"]["question_length_words"],
            "answer_length_words": generated["overall"]["answer_length_words"],
            "formats": generated["corpus"].get("formats"),
        },
        "deltas": report_eval["deltas"],
        "type_mix": report_eval["type_mix"],
        "verdict": report_eval["verdict"],
    }
    return report, cases, files + [stats_path]


# -------------------------------------------------------------------------------------------- splits

def _week_key(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return f"{int(value[0])}-w{int(value[1])}"
    text = str(value).strip().lower()
    m = re.match(r"^(\d{4})[\s:_/\-]*w?(\d{1,2})$", text)
    if not m:
        return None
    return f"{int(m.group(1))}-w{int(m.group(2))}"


def validate_split_manifest(manifest: dict) -> dict:
    """Normalise a split manifest and refuse a week or account appearing in two splits."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("splits"), dict):
        raise ValueError("manifest must hold a `splits` object")
    seen_weeks, seen_accounts = {}, {}
    splits = {}
    for name in sorted(manifest["splits"]):
        spec = manifest["splits"][name] or {}
        weeks = []
        for w in spec.get("weeks") or []:
            key = _week_key(w)
            if not key:
                raise ValueError(f"invalid week {w!r} in split {name!r}")
            if key in seen_weeks and seen_weeks[key] != name:
                raise ValueError(f"week {key} appears in both {seen_weeks[key]!r} and {name!r}")
            seen_weeks[key] = name
            if key not in weeks:
                weeks.append(key)
        accounts = []
        for a in spec.get("accounts") or []:
            acc = str(a)
            if acc in seen_accounts and seen_accounts[acc] != name:
                raise ValueError(f"account {acc!r} appears in both {seen_accounts[acc]!r} and {name!r}")
            seen_accounts[acc] = name
            if acc not in accounts:
                accounts.append(acc)
        splits[name] = {"weeks": sorted(weeks), "accounts": sorted(accounts)}
    out = {"version": manifest.get("version"), "splits": splits}
    if manifest.get("heldout") is not None:
        out["heldout"] = sorted(manifest["heldout"])
    return out


def classify_splits(manifest: dict | None, cases: list) -> dict:
    if not manifest:
        return {"manifest": None, "isolated": True, "conflicts": [], "unassigned": len(cases), "splits": {}}
    norm = validate_split_manifest(manifest)
    summaries = {name: {"items": 0, "sites": {}, "weeks": set(), "accounts": set()}
                 for name in norm["splits"]}
    unassigned = 0
    conflicts = []
    for case in cases:
        week = _week_key(case.get("week"))
        accounts = set(case.get("accounts") or [])
        matched = []
        for name, spec in norm["splits"].items():
            by_week = week is not None and week in spec["weeks"]
            by_account = bool(accounts & set(spec["accounts"]))
            if by_week or by_account:
                matched.append(name)
        if len(matched) > 1:
            conflicts.append({"item": case.get("item"), "site": case.get("site"), "splits": matched})
            continue
        if not matched:
            unassigned += 1
            continue
        name = matched[0]
        s = summaries[name]
        s["items"] += 1
        site = case.get("site") or ""
        s["sites"][site] = s["sites"].get(site, 0) + 1
        if week:
            s["weeks"].add(week)
        s["accounts"].update(accounts)
    out_splits = {}
    for name, s in summaries.items():
        out_splits[name] = {
            "items": s["items"],
            "sites": s["sites"],
            "weeks": sorted(s["weeks"]),
            "accounts": len(s["accounts"]),
        }
    return {
        "manifest": norm,
        "isolated": not conflicts,
        "conflicts": conflicts,
        "unassigned": unassigned,
        "splits": out_splits,
    }


# ------------------------------------------------------------------------------------------ baselines

_MISSING = object()


def _get_path(obj, path: list):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _typed_equal(actual, expected) -> bool:
    """Strict recursive JSON-type equality: bool never equals int, int never equals bool.

    Lists compare element-wise and objects compare by key with the same rule at every depth, so
    `[true, 2]` never matches `[1, 2]` and `{"k": 1}` never matches `{"k": true}` (audit-cp
    M-5898 LOW-3).
    """
    if expected is None:
        return actual is None
    if isinstance(expected, bool):
        return isinstance(actual, bool) and actual == expected
    if isinstance(expected, str):
        return isinstance(actual, str) and actual == expected
    if isinstance(expected, (int, float)):
        return (isinstance(actual, (int, float)) and not isinstance(actual, bool)
                and actual == expected)
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(_typed_equal(a, e) for a, e in zip(actual, expected)))
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and set(actual) == set(expected)
                and all(_typed_equal(actual[k], expected[k]) for k in expected))
    return type(actual) is type(expected) and actual == expected


def check_baselines(scoreboard: dict, spec: dict) -> dict:
    """Compare a scoreboard with known-baseline checks. No tolerance guess for text/bool.

    A required `expected` key must exist (a malformed check raises ValueError, which the CLI
    reports as exit 2). A missing path never matches `null`: the absent-path sentinel fails
    before any value comparison, and comparisons are typed so `1` never matches `true` (or
    `0` `false`) in either direction.
    """
    if not isinstance(spec, dict):
        raise ValueError("baseline spec must be a JSON object")
    raw_checks = spec.get("checks")
    if raw_checks is None:
        raw_checks = []
    if not isinstance(raw_checks, list):
        raise ValueError("baseline spec 'checks' must be a list")
    checks = []
    for raw in raw_checks:
        if not isinstance(raw, dict):
            raise ValueError("baseline check must be a JSON object")
        if "expected" not in raw:
            raise ValueError(f"baseline check {raw.get('name') or raw.get('path')!r} is missing required 'expected'")
        path = raw.get("path") or []
        if isinstance(path, str):
            path = path.split(".")
        if not isinstance(path, list):
            raise ValueError(f"baseline check path must be a list or dotted string, not {type(path).__name__}")
        for seg in path:
            if not isinstance(seg, (str, int)) or isinstance(seg, bool):
                raise ValueError(
                    f"baseline check path segments must be strings or integers, not {type(seg).__name__}")
        expected = raw["expected"]
        headline = _get_path(scoreboard, path)
        missing = headline is _MISSING
        actual = None if missing else headline
        passed = False
        note = ""
        if missing:
            note = "metric missing"
        elif isinstance(expected, bool) or isinstance(expected, str) or expected is None:
            passed = _typed_equal(actual, expected)
            if not passed:
                note = f"actual {actual!r}"
        elif isinstance(expected, (int, float)):
            if isinstance(actual, (int, float)) and not isinstance(actual, bool):
                tol = raw.get("tolerance")
                if tol is None:
                    tol = 0.05 if isinstance(expected, float) else 0
                if (isinstance(tol, bool) or not isinstance(tol, (int, float))
                        or not math.isfinite(float(tol)) or float(tol) < 0):
                    raise ValueError(
                        f"baseline check tolerance must be a non-negative finite number, not {tol!r}")
                diff = abs(float(actual) - float(expected))
                passed = diff <= float(tol) + 1e-9
                if not passed:
                    note = f"diff {diff:.6g} > tol {tol}"
            else:
                passed = False
                note = f"type {type(actual).__name__}"
        else:
            passed = _typed_equal(actual, expected)
            if not passed:
                note = f"type {type(actual).__name__}"
        checks.append({
            "name": raw.get("name") or ".".join(map(str, path)),
            "path": path,
            "expected": expected,
            "actual": actual,
            "passed": passed,
            "note": note,
        })
    passed = all(c["passed"] for c in checks) if checks else True
    return {"name": spec.get("name"), "source": spec.get("source"),
            "passed": passed, "checks": checks}


# ------------------------------------------------------------------------------------------- build

def build_scoreboard(args) -> tuple[dict, list]:
    """Build the scoreboard dict and the list of input file records."""
    reads = load_blind_reads(getattr(args, "blind_read", None) or [])
    inputs = []
    cases = []
    sb = {"schema": SCHEMA, "version": VERSION}

    if getattr(args, "articles", None):
        report, art_cases, art_inputs = _score_articles(args.articles)
        cases.extend(art_cases)
        inputs.extend(art_inputs)
        run_names = [os.path.basename(os.path.normpath(args.articles)),
                     os.path.basename(args.articles)]
        report["voice_blind_read"] = _pick_blind_read(
            reads, "articles", run_names, list(report["models"]))
        sb["articles"] = report

    if getattr(args, "social", None):
        report, soc_cases, soc_inputs = _score_social(args.social)
        cases.extend(soc_cases)
        inputs.extend(soc_inputs)
        run_names = [os.path.basename(args.social), os.path.splitext(os.path.basename(args.social))[0]]
        report["voice_blind_read"] = _pick_blind_read(
            reads, "social", run_names, list(report["models"]))
        sb["social"] = report

    if getattr(args, "press", None):
        report, press_cases, press_inputs = _score_press(args.press, getattr(args, "press_stats", None))
        cases.extend(press_cases)
        inputs.extend(press_inputs)
        run_names = [os.path.basename(os.path.normpath(args.press))]
        report["voice_blind_read"] = _pick_blind_read(reads, "press", run_names, [])
        sb["press"] = report

    manifest = getattr(args, "manifest", None)
    if manifest:
        manifest_data = _read_json(manifest)
        inputs.append(manifest)
    else:
        manifest_data = None
    sb["splits"] = classify_splits(manifest_data, cases)

    baseline_path = getattr(args, "baseline", None)
    if baseline_path:
        baseline_spec = _read_json(baseline_path)
        inputs.append(baseline_path)
        sb["baselines"] = check_baselines(sb, baseline_spec)

    # Also hash the blind-read files end to end, after scoring.
    for p in (getattr(args, "blind_read", None) or []):
        inputs.append(p)
    # Deduplicate by path and sort deterministically by path.
    seen, records = set(), []
    for p in inputs:
        rec = _input_record(p)
        key = rec["path"]
        if key not in seen:
            seen.add(key)
            records.append(rec)
    records.sort(key=lambda r: r["path"])
    sb["inputs"] = records
    sb["summary"] = {
        "sections": [k for k in ("articles", "social", "press") if k in sb],
        "baseline_ok": sb["baselines"]["passed"] if "baselines" in sb else None,
        "splits_isolated": sb["splits"]["isolated"],
    }
    return sb, records


# -------------------------------------------------------------------------------------------- markdown

def _num(v, digits: int = 3) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if abs(v - round(v)) < 1e-9 and abs(v) >= 100:
            return f"{v:,.0f}"
        return f"{v:.{digits}f}"
    return str(v)


def _pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def _table(headers: list, rows: list) -> list:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |")
    return out


def render_markdown(sb: dict) -> str:
    lines = [f"# Frozen eval scoreboard — E1", "",
             f"**Schema:** `{sb['schema']}` · **Version:** `{sb['version']}`", ""]
    summary = sb.get("summary") or {}
    lines.append("**Sections:** " + (", ".join(summary.get("sections") or []) or "none")
                 + f" · **Baseline:** " + ("n/a" if summary.get("baseline_ok") is None
                                            else ("PASS" if summary["baseline_ok"] else "FAIL"))
                 + f" · **Splits isolated:** {'yes' if summary.get('splits_isolated') else 'NO'}")
    lines.append("")

    art = sb.get("articles")
    if art:
        lines += [f"## Articles — `{art['path']}`"
                  + (f" (season {art['season']}, week {art['week']})" if art.get("season") is not None else ""),
                  ""]
        fg_rows = []
        t13_rows = []
        struct_rows = []
        tok_rows = []
        gate_any = False
        check_keys = set()
        for model, m in sorted(art["models"].items()):
            fg = m.get("fact_gate") or {}
            if fg.get("available", True) and not fg.get("available") is False:
                gate_any = True
                fg_rows.append([model, fg.get("articles"), fg.get("claims_total"),
                                fg.get("SUPPORTED"), fg.get("CONTRADICTED"), fg.get("UNSUPPORTED"),
                                f"{fg.get('contradicted_pct'):.1f}%" if fg.get("contradicted_pct") is not None else "—",
                                f"{fg.get('grounded_pct'):.1f}%" if fg.get("grounded_pct") is not None else "—"])
            t = m["t13"]
            check_keys.update(t.get("issues_by_check") or {})
            t13_rows.append([model, t["articles"], t["quotes_total"], t["voiced_safe_quotes"],
                             t["issues_total"], t["articles_with_issues"], _pct(t.get("clean_rate"))])
            s = m["structure"]
            ec = s.get("error_counts") or {}
            struct_rows.append([model, s["articles"], s["passed"], s["failed"], _pct(s.get("pass_rate")),
                                ec.get("banned_cliche", 0), ec.get("internal_symbol", 0),
                                ec.get("headline_missing", 0) + ec.get("headline_not_first", 0),
                                ec.get("excerpt_missing", 0), ec.get("excerpt_too_long", 0),
                                s.get("heading_spacing_issues", 0)])
            tk = m["tokens"]
            tok_rows.append([model, m["articles"], _num(m["words_total"]), _num(m["tool_calls_total"]),
                             _num(m["seconds_total"], 1), _num(m.get("seconds_mean"), 1),
                             _num(tk.get("input_tokens")), _num(tk.get("cached_tokens")),
                             _pct(m.get("cache_hit_rate")), _num(m.get("output_plus_thinking")),
                             _num(m.get("cost_usd_total"), 4)])
        if gate_any:
            lines += ["### Fact gate (veracity.jsonl)", ""]
            lines += _table(["model", "articles", "claims", "supported", "contradicted", "unsupported",
                             "contradicted %", "grounded %"], fg_rows)
            lines += [""]
        else:
            lines += ["### Fact gate", "", "_No veracity.jsonl in this run._", ""]
        lines += ["### T-13 deterministic groundedness", ""]
        headers = ["model", "articles", "quotes", "voiced safe", "issues", "articles w/ issues", "clean %"]
        for key in sorted(check_keys):
            headers.append(key)
        rows = []
        for row, (model, m) in zip(t13_rows, sorted(art["models"].items())):
            ibc = m["t13"].get("issues_by_check") or {}
            rows.append(row + [ibc.get(k, 0) for k in sorted(check_keys)])
        lines += _table(headers, rows) + [""]
        lines += ["### Structure", "",
                  "_Deterministic writer-format checks: H1 first, `> **EXCERPT:**` under 250 chars, "
                  "banned clichés, internal metric symbols, Madden ratings, blank-line heading spacing._", ""]
        lines += _table(["model", "articles", "passed", "failed", "pass rate", "cliché", "internal",
                         "headline", "no excerpt", "excerpt>250", "heading spacing"], struct_rows) + [""]
        br = art.get("voice_blind_read")
        if br:
            lines += [f"### Voice blind read — {br.get('reader') or 'reader'} "
                      f"({br.get('date') or 'undated'}; {br.get('source') or 'no source'})", ""]
            lines += _table(["model", "points", "firsts", "lasts", "items", "ties"],
                            [[m, v.get("points"), v.get("firsts"), v.get("lasts"),
                              v.get("items"), br.get("ties")] for m, v in sorted(br["models"].items())])
            lines += [""]
        lines += ["### Tokens, cache and latency", ""]
        lines += _table(["model", "articles", "words", "tool calls", "seconds", "s/model",
                         "uncached+cached in", "cached in", "cache %", "out+think", "$ list"], tok_rows)
        lines += [""]

    soc = sb.get("social")
    if soc:
        lines += [f"## Agent Wire / social — `{soc['path']}`"
                  + (f" (season {soc['season']}, week {soc['week']}, prompts `{soc.get('prompts')}`)"
                     if soc.get("season") is not None else ""), ""]
        if soc.get("dry_run"):
            lines += ["_This capture is a dry run with no readings._", ""]
        else:
            s_rows, q_rows, tok_rows = [], [], []
            for model, m in sorted(soc["models"].items()):
                mt = m["metrics"]
                s_rows.append([model, m["posts"], _pct(m.get("structured_rate")),
                               m["guard_problem_posts"], m["guard_problems_total"],
                               _pct(mt.get("opener_ratio")), _pct(mt.get("forward_share")),
                               _pct(mt.get("share_3plus_numbers")),
                               _num(mt.get("words_per_post_median"), 1),
                               _pct(mt.get("no_closing_punctuation_share")),
                               _num(mt.get("hashtags_per_post_mean"), 2),
                               _num(mt.get("multi_line_share"), 3)])
                tk = m["tokens"]
                tok_rows.append([model, m["posts"], _num(tk.get("input")), _num(tk.get("cached")),
                                 _pct(m.get("cache_hit_rate")), _num(tk.get("output")),
                                 _num(tk.get("thinking")), _num(m["seconds_total"], 1),
                                 _num(m.get("seconds_total") / m["posts"] if m["posts"] else None, 2),
                                 _num(m.get("cost_usd_total"), 4)])
            lines += ["### Structure and guards", ""]
            lines += _table(["model", "posts", "structured", "guard posts", "guards",
                             "opener ratio", "forward", "3+ numbers", "median words",
                             "no end punct", "hashtags/post", "multi-line"], s_rows) + [""]
            br = soc.get("voice_blind_read")
            if br:
                lines += [f"### Voice blind read — {br.get('reader') or 'reader'} "
                          f"({br.get('date') or 'undated'}; {br.get('source') or 'no source'})", ""]
                lines += _table(["model", "points", "firsts", "lasts", "items"],
                                [[m, v.get("points"), v.get("firsts"), v.get("lasts"), v.get("items")]
                                 for m, v in sorted(br["models"].items())]) + [""]
            lines += ["### Tokens, cache and latency", ""]
            lines += _table(["model", "posts", "input", "cached", "cache %", "output", "thinking",
                             "seconds total", "s/post", "$ list"], tok_rows) + [""]

    press = sb.get("press")
    if press:
        g, c, d = press["generated"], press["corpus"], press["deltas"]
        lines += [f"## Press conferences — `{press['path']}`", ""]
        lines += _table(
            ["metric", "generated", "corpus", "delta"],
            [["pressers", g["pressers"], c["pressers"], "—"],
             ["questions", g["questions"], c["questions"], "—"],
             ["questions/presser (mean)", _num(g["questions_per_presser"].get("mean")),
              _num(c["questions_per_presser_mean"]), _num(d.get("questions_per_presser_mean"))],
             ["follow-up rate", _num(g.get("follow_up_rate"), 4), _num(c.get("follow_up_rate"), 4),
              _num(d.get("follow_up_rate"), 4)],
             ["question length (words)", _num(g["question_length_words"].get("mean")),
              _num(c.get("question_length_words_mean")), _num(d.get("question_length_words_mean"))],
             ["answer length (words)", _num(g["answer_length_words"].get("mean")),
              _num(c.get("answer_length_words_mean")), _num(d.get("answer_length_words_mean"))],
             ["question-type TVD", "—", "—", _num(d.get("question_type_tvd"), 4)]])
        lines += ["", "Verdict: " + ", ".join(f"{k}={v}" for k, v in (press.get("verdict") or {}).items()),
                  ""]
        br = press.get("voice_blind_read")
        if br:
            lines += [f"Voice blind read — {br.get('reader')} ({br.get('source')}): "
                      + ", ".join(f"{m} {v.get('points')}" for m, v in sorted(br["models"].items())), ""]

    splits = sb.get("splits") or {}
    if splits.get("manifest"):
        lines += ["## Frozen splits (held-out discipline)", ""]
        rows = []
        for name, s in sorted((splits.get("splits") or {}).items()):
            rows.append([name, s["items"], ", ".join(f"{k}:{v}" for k, v in sorted(s["sites"].items())),
                         ", ".join(s["weeks"]), s["accounts"]])
        rows.append(["unassigned", splits.get("unassigned", 0), "—", "—", "—"])
        lines += _table(["split", "items", "sites", "weeks", "accounts"], rows)
        lines += ["", f"Split definitions isolated: **{'yes' if splits.get('isolated') else 'NO'}**"
                  + (f" · conflicts: {len(splits.get('conflicts') or [])}" if splits.get("conflicts") else ""),
                  ""]

    base = sb.get("baselines")
    if base:
        lines += [f"## Baseline reproduction — {base.get('name') or ''}", ""]
        rows = []
        for c in base["checks"]:
            rows.append([c["name"], " / ".join(map(str, c["path"])), c["expected"],
                         c["actual"], "PASS" if c["passed"] else f"FAIL{' (' + c['note'] + ')' if c.get('note') else ''}"])
        lines += _table(["check", "path", "expected", "actual", "result"], rows)
        lines += ["", f"Baseline: **{'PASS' if base['passed'] else 'FAIL'}**", ""]

    if sb.get("inputs"):
        lines += ["## Inputs", ""]
        lines += _table(["path", "kind", "sha256"],
                        [[i["path"], i["kind"] + (f" ({i['files']} files)" if i.get("files") else ""),
                          i["sha256"][:16]] for i in sb["inputs"]])
        lines += [""]

    return "\n".join(lines).rstrip() + "\n"


# ------------------------------------------------------------------------------------------------ CLI

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python3 -m tools.eval_scoreboard",
        description="Deterministic offline eval scoreboard for Mu's writing sites (E1).")
    ap.add_argument("--articles", metavar="DIR", help="article_model_compare output directory")
    ap.add_argument("--social", metavar="JSON", help="social_model_compare capture JSON")
    ap.add_argument("--press", metavar="DIR", help="directory of generated presser .txt transcripts")
    ap.add_argument("--press-stats", metavar="PATH", default=None,
                    help="press corpus statistics JSON (default newsroom/config/press_corpus_stats.json)")
    ap.add_argument("--blind-read", action="append", metavar="JSON", default=[],
                    help="published human blind-read JSON (repeatable)")
    ap.add_argument("--manifest", metavar="JSON", help="benchmark split manifest (dev/heldout weeks/accounts)")
    ap.add_argument("--baseline", metavar="JSON", help="known-baseline checks JSON")
    ap.add_argument("--out", metavar="JSON", help="write the scoreboard JSON here")
    ap.add_argument("--md", metavar="MD", help="write the scoreboard Markdown here")
    ap.add_argument("--check-baseline", action="store_true",
                    help="exit 1 when any baseline check fails")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 when baseline fails or split isolation fails")
    ap.add_argument("--quiet", action="store_true", help="do not print the Markdown to stdout")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not any((args.articles, args.social, args.press)):
        print("error: give at least one of --articles, --social, --press", file=sys.stderr)
        return 2
    try:
        sb, _ = build_scoreboard(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.check_baseline and not ((sb.get("baselines") or {}).get("checks") or []):
        print("error: --check-baseline needs a --baseline with at least one check",
              file=sys.stderr)
        return 2
    md = render_markdown(sb)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(sb, f, indent=2, sort_keys=True, ensure_ascii=False)
            f.write("\n")
    if args.md:
        os.makedirs(os.path.dirname(os.path.abspath(args.md)), exist_ok=True)
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md)
    if not args.quiet:
        sys.stdout.write(md)
    if args.check_baseline and (sb.get("baselines") or {}).get("passed") is False:
        return 1
    if args.strict and ((sb.get("baselines") or {}).get("passed") is False
                        or not sb["splits"].get("isolated", True)):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
