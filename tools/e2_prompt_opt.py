"""E2 prompt/program optimization spike (WRITING_FRONTIER_RESEARCH_DEC2026 §5.2/§9).

Lightweight, dependency-free GEPA/DSPy-style search over composable prompt programs for the
two short-call sites the research orders first:

* ``fact-gate``: the ``newsroom.fact_gate`` rubric on a frozen, hand-labelled stored-evidence
  fixture (dev = 2036 Week 18 stored runs; held-out = the hand-verified 2026 Week 2 triage
  claims).  The deterministic findings, fail-open behaviour and production code are untouched;
  each candidate is only a candidate system prompt used for this experiment.
* ``agent-wire``: the Agent Wire post prompt on the frozen 2035 Week 9 benchmark capture, split
  by account into dev/heldout (the 2 REPLY assignments are excluded because their parent text
  depends on the model under test).  The deterministic scorer uses the existing
  ``tools.social_quality_report`` metrics plus the real-X shape targets and a cliché screen;
  no LLM judge is used.

The search is deliberately small and bounded: seed programs = the current (baseline) prompt and
one-block clarifications, then one recombination round of the best blocks, scored on the dev
split.  The selected program is evaluated once on the held-out split against the baseline.
Nothing is auto-applied: production files are never edited and the output JSON records
``no_auto_apply: true``.  The Go-only live mode enforces a call ceiling, a list-cost ceiling
(default $3) and the Go allowance window guards, and checks ``tools.go_usage`` before/after.

Run (offline validation, no model call):
  python3 -m tools.e2_prompt_opt all --offline --out verify_output/e2_prompt_opt/offline.json

Run (live, bounded OpenCode Go allowance):
  python3 -m tools.e2_prompt_opt all --live --fact-model deepseek-v4.1-flash \
      --wire-model glm-5.3-flash --max-list-usd 3.0 --max-calls 350 \
      --out verify_output/e2_prompt_opt/live.json

See docs/reference/E2_PROMPT_OPT_2026-12-17.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

SCHEMA = "mu.e2_prompt_opt/v1"
VERSION = "e2-2026-12-17"
LABEL = "e2_prompt_opt"

DEFAULT_FACT_FIXTURE = os.path.join(ROOT, "tests", "fixtures", "e2_prompt_opt", "fact_gate_cases.json")
DEFAULT_WIRE_SPLIT = os.path.join(ROOT, "tests", "fixtures", "e2_prompt_opt", "agent_wire_split.json")
DEFAULT_WIRE_CAPTURE = os.path.join(ROOT, "captures", "social_compare", "2035_w9_20261112_125730.json")
DEFAULT_E1_MANIFEST = os.path.join(ROOT, "tests", "fixtures", "eval_scoreboard", "benchmark_manifest.json")
DEFAULT_ACCOUNTS = os.path.join(ROOT, "newsroom", "config", "agent_accounts.json")
DEFAULT_OUT_DIR = os.path.join(ROOT, "verify_output", "e2_prompt_opt")

# Default live budget (JR's spike approval): <= $3 list value and <= 5% of the shared monthly Go allowance.
DEFAULT_MAX_LIST_USD = 3.0
DEFAULT_MAX_MONTHLY_DELTA_PCT = 5.0
DEFAULT_MAX_CALLS = 350
GUARD_ROLLING_PCT = 80.0
GUARD_WEEKLY_PCT = 95.0
GUARD_MONTHLY_PCT = 90.0

# A prompt-growth cap (PS-Harness: optimizers bloat prompts).  Blocks beyond this are refused.
FACT_MAX_EXTRA_CHARS = 1800
WIRE_MAX_EXTRA_CHARS = 1400

# --------------------------------------------------------------------------------- prompt programs

# Fact-gate clarifications, each derived from a hand-verified triage/evidence class.  Appended to
# fact_gate.build_rubric(); the deterministic gate and fail-open path are not touched.
FACT_GATE_MUTATIONS = {
    "record_tied": (
        "7. Records: when a record row in the evidence has result \"tied\", or its value equals "
        "previous_record/old_value, the record is TIED, not broken. Calling a tied record "
        "\"broken\", \"eclipsed\", \"new\" or \"passed\" is CONTRADICTED; quote the record row. "
        "Where a record row and the holder's recorded season line disagree, the reconciled value "
        "owns the record; judge on that value and result."
    ),
    "definition_note": (
        "8. Definitions and scale notes: a tool's note or scale_note explains what a metric or key "
        "means; it is not a recorded value. Judge a claim about a metric against the metric's own "
        "recorded value in the evidence (for example a positive trench_edge_ovr supports an "
        "advantage). Never mark a claim CONTRADICTED merely because the definition or scale note "
        "names a different scale."
    ),
    "single_game_rate": (
        "9. Single-game totals vs season rates: a claim about ONE game cannot be contradicted by a "
        "season per-game average unless the evidence shows that average is that single game (for "
        "example a 1-0 record, or a game-level figure for the stat). When the team has played more "
        "than one game and the evidence carries no game-level figure for that stat, a per-game key "
        "(a key ending in `_per_game`) leaves the claim UNSUPPORTED, never CONTRADICTED. A claim "
        "itself stated as an average, or a season total, may still be judged against per-game values."
    ),
    "invented_person": (
        "10. Known people vs invented people: before marking a person CONTRADICTED for \"not in "
        "evidence\", check the whole evidence for that person, including a head_coaches list and "
        "roster/stat lines. If the person appears on the stated team and role, mark SUPPORTED. If "
        "the person appears with a different team, role, position or name spelling, quote that line "
        "and mark CONTRADICTED. If the person appears nowhere and the article attaches a statistic, "
        "record, award, status word, team or role to them, mark CONTRADICTED with evidence \"not in "
        "evidence\"."
    ),
    "wrong_name_identity": (
        "11. Names and game results: a wrong first or last name attached to a play, stat or team is "
        "a misidentification (CONTRADICTED), even when the surname matches. Check every game result "
        "as a (winner, loser, exact score) triple; a reversed winner or score is CONTRADICTED."
    ),
}

# Agent Wire prompt clarifications derived from the Twitter Realism research gaps (authored rules,
# never raw tweets): structural variety, fresh openers/cliché stoplist, fan number budgets, and
# reporter texture.  Appended to the system instruction; no production config is edited.
AGENT_WIRE_MUTATIONS = {
    "format_variety": (
        "STYLE CALIBRATION — NATURAL FORMAT VARIETY: Do not flatten every post into one clean "
        "sentence. Vary the shape naturally across posts: many are a terse fragment of about 5-25 "
        "words; occasionally a post ends with a question; fans and meme accounts sometimes use one "
        "emoji or one team hashtag when it fits their voice; a post may use a single line break for "
        "punch. Reporters and insiders keep clean sentence case and no emoji. Never add links or "
        "markdown."
    ),
    "fresh_openers": (
        "STYLE CALIBRATION — FRESH OPENERS AND NO CLICHÉS: Start with a concrete detail from FOCUS "
        "or FACTS, a name, a number that matters, or a fresh phrase — not the same \"I/we + "
        "feeling\" boilerplate. Never use the stock phrases aura, cinema, tuddies, sick to my "
        "stomach, fraud, cooked, expeditiously, coaching malpractice, pure cardio, selling, buying "
        "or burning a jersey. Keep most posts under 25 words."
    ),
    "fan_numbers": (
        "STYLE CALIBRATION — NUMBERS AND LENGTH: Most fan reactions are short (about 5-25 words) "
        "and cite zero or one number; leave the final score and full stat line to reporters unless "
        "the number is the one thing that matters. Never cite 3 or more numbers. A five-word "
        "fragment is a complete post."
    ),
    "beat_texture": (
        "STYLE CALIBRATION — REPORTER TEXTURE: For BEAT, injury, move, trade and quarter-update "
        "posts, sound like a reporter who was there: open with one specific observed detail from "
        "FOCUS or FACTS, write a plain sentence in normal case, no emoji, and no generic summary "
        "line. Only use facts and figures present in FOCUS or FACTS."
    ),
}

# ------------------------------------------------------------------------------------ small utils

def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(path: str) -> str:
    try:
        return os.path.relpath(os.path.abspath(path), ROOT).replace(os.sep, "/")
    except Exception:
        return path


def _load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _mean(values: list):
    vals = [float(v) for v in values if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


# --------------------------------------------------------------------------------- budget / usage

class BudgetExceeded(Exception):
    """Raised when a live run would exceed its call/list-cost ceiling or Go usage guard."""


def snapshot_go_usage(runner=subprocess.run):
    """``tools.go_usage --json`` as a dict; the error shape on failure (never raises)."""
    try:
        p = runner([sys.executable, "-m", "tools.go_usage", "--json"],
                   capture_output=True, text=True, timeout=90, cwd=ROOT)
        try:
            data = json.loads(p.stdout)
        except Exception:
            return {"error": (p.stdout or "") + (p.stderr or ""), "returncode": p.returncode}
        if p.returncode not in (0, 2):
            data.setdefault("returncode", p.returncode)
        return data
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def _window_pct(usage: dict, name: str):
    try:
        return float(usage["windows"][name]["percent"])
    except Exception:
        return None


def check_usage_windows(usage: dict, rolling: float = GUARD_ROLLING_PCT,
                        weekly: float = GUARD_WEEKLY_PCT, monthly: float = GUARD_MONTHLY_PCT):
    """Return a guard reason string when a Go window is at/over its threshold, else None."""
    if not usage or "windows" not in (usage or {}):
        return None
    reasons = []
    for name, limit in (("rolling", rolling), ("weekly", weekly), ("monthly", monthly)):
        pct = _window_pct(usage, name)
        if pct is not None and pct >= limit:
            reasons.append(f"Go {name} window at {pct:.0f}% (guard {limit:.0f}%)")
    return "; ".join(reasons) if reasons else None


def _ledger_path():
    env_path = os.environ.get("MU_GO_ALLOWANCE_FILE")
    if env_path:
        return env_path
    return os.path.join(ROOT, "data", "usage", "go_allowance.jsonl")


def _ledger_line_count(path: str = None) -> int:
    path = path or _ledger_path()
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def ledger_delta(start_line: int, path: str = None, label_prefix: str = LABEL) -> dict:
    """Sum the Go ledger lines appended after ``start_line`` for this session's label."""
    path = path or _ledger_path()
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        lines = []
    for raw in lines[start_line:]:
        raw = raw.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if str(row.get("label") or "").startswith(label_prefix):
            rows.append(row)
    def total(field):
        return round(sum(float(r.get(field) or 0) for r in rows), 8)
    return {
        "calls": len(rows),
        "models": sorted({r.get("model") for r in rows if r.get("model")}),
        "input_tokens": int(total("input_tokens")),
        "cached_tokens": int(total("cached_tokens")),
        "output_tokens": int(total("output_tokens")),
        "allowance_usd": total("allowance_usd"),
        "list_cost_usd": total("list_cost_usd"),
    }


class LiveRunner:
    """Bounded Go call runner shared by both tracks.

    Enforces the call ceiling per call and the list-cost ceiling between batches; a batch stops
    with BudgetExceeded if the next call would cross max_calls or the ledger already shows the
    list-cost ceiling reached.  No client is built until .client() is requested (live only).
    """

    def __init__(self, max_calls: int = DEFAULT_MAX_CALLS, max_list_usd: float = DEFAULT_MAX_LIST_USD,
                 workers: int = 4, ledger_path: str = None, label: str = LABEL):
        self.max_calls = int(max_calls)
        self.max_list_usd = float(max_list_usd)
        self.workers = max(1, int(workers))
        self.ledger_path = ledger_path or _ledger_path()
        self.label = label
        self.start_line = _ledger_line_count(self.ledger_path)
        self.calls_started = 0
        self._lock = threading.Lock()
        self._client = None
        self.track_calls = []

    def ledger(self) -> dict:
        return ledger_delta(self.start_line, self.ledger_path, label_prefix=self.label)

    def client(self):
        if self._client is None:
            from newsroom.tool_loop.go_transport import go_client
            self._client = go_client(label=self.label)
        return self._client

    def can_start_batch(self, n: int):
        with self._lock:
            if self.calls_started + n > self.max_calls:
                return f"call ceiling reached ({self.calls_started} + {n} > {self.max_calls})"
        cost = self.ledger().get("list_cost_usd", 0.0)
        if cost >= self.max_list_usd:
            return f"list-cost ceiling reached (${cost:.4f} >= ${self.max_list_usd:.2f})"
        return None

    def before_call(self):
        with self._lock:
            if self.calls_started >= self.max_calls:
                raise BudgetExceeded(f"call ceiling reached ({self.max_calls})")
            self.calls_started += 1

    def map(self, fn, items):
        """Run fn(item) over items with the bounded worker pool."""
        if not items:
            return []
        if self.workers <= 1 or len(items) == 1:
            return [fn(item) for item in items]
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            return list(ex.map(fn, items))


# ------------------------------------------------------------------------------- fact-gate track

def validate_fact_fixture(data: dict) -> dict:
    """Validate split definitions/no overlap and self-contained case fields."""
    cases = data.get("cases") or []
    if not cases:
        raise ValueError("fact-gate fixture has no cases")
    seen_ids = set()
    split_weeks = {}
    counts = {}
    for case in cases:
        cid = case.get("id")
        if not cid or cid in seen_ids:
            raise ValueError(f"duplicate/missing case id: {cid!r}")
        seen_ids.add(cid)
        split = case.get("split")
        if split not in ("dev", "heldout"):
            raise ValueError(f"{cid}: split must be dev or heldout")
        for field in ("article", "evidence", "claim", "expected"):
            if not str(case.get(field) or "").strip():
                raise ValueError(f"{cid}: missing {field}")
        if case["expected"] not in ("SUPPORTED", "CONTRADICTED", "UNSUPPORTED"):
            raise ValueError(f"{cid}: unsupported expected verdict {case['expected']!r}")
        week = case.get("week") or ""
        split_weeks.setdefault(split, set()).add(week)
        counts[split] = counts.get(split, 0) + 1
    overlap = split_weeks.get("dev", set()) & split_weeks.get("heldout", set())
    if overlap:
        raise ValueError(f"dev/heldout weeks overlap: {sorted(overlap)}")
    if not counts.get("dev") or not counts.get("heldout"):
        raise ValueError("both dev and heldout cases are required")
    return {"cases": len(cases), "counts": counts,
            "weeks": {k: sorted(v) for k, v in split_weeks.items()}}


def build_fact_program(base_rubric: str, block_ids: list, max_extra_chars: int = FACT_MAX_EXTRA_CHARS) -> dict:
    """Append the selected clarifications to the base rubric, enforcing a prompt-growth cap."""
    blocks = list(block_ids or [])
    for bid in blocks:
        if bid not in FACT_GATE_MUTATIONS:
            raise ValueError(f"unknown fact-gate block: {bid!r}")
    extra = "\n\n".join(FACT_GATE_MUTATIONS[bid] for bid in blocks)
    if len(extra) > max_extra_chars:
        raise ValueError(f"fact-gate prompt grew by {len(extra)} chars (cap {max_extra_chars})")
    rubric = base_rubric + (("\n\n" + extra) if extra else "")
    pid = "baseline" if not blocks else "+".join(blocks)
    return {"id": pid, "blocks": blocks, "rubric": rubric, "chars": len(rubric),
            "extra_chars": len(extra), "sha256": _sha256_text(rubric)}


def _norm_tokens(text: str) -> list:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def claim_similarity(target: str, claim: str) -> float:
    """Token overlap in [0,1] (containment against the target, which is the shorter sentence usually)."""
    t = set(_norm_tokens(target))
    c = set(_norm_tokens(claim))
    if not t or not c:
        return 0.0
    inter = len(t & c)
    return max(inter / len(t), inter / len(c))


def match_claim(claims: list, target: str, min_similarity: float = 0.45):
    best, best_sim = None, 0.0
    for claim in claims or []:
        sim = claim_similarity(target, str(claim.get("claim") or ""))
        if sim > best_sim:
            best, best_sim = claim, sim
    return (best, round(best_sim, 4)) if best is not None and best_sim >= min_similarity else (None, round(best_sim, 4))


def score_fact_answer(case: dict, answer: dict | None, parse_ok: bool) -> dict:
    """One case's score: the target claim's returned verdict must equal the expected verdict."""
    expected = str(case.get("expected") or "").upper()
    if not parse_ok or not isinstance(answer, dict):
        return {"case_id": case.get("id"), "score": 0.0, "expected": expected, "verdict": None,
                "matched_claim": None, "similarity": 0.0, "parse_ok": False, "claims": 0,
                "evidence_quote": ""}
    from newsroom.fact_gate import normalize_claims, MAX_CLAIMS
    claims = normalize_claims(answer, MAX_CLAIMS)
    matched, sim = match_claim(claims, case.get("claim") or "")
    verdict = str(matched.get("verdict") or "").upper() if matched else None
    return {
        "case_id": case.get("id"),
        "score": 1.0 if verdict == expected else 0.0,
        "expected": expected,
        "verdict": verdict,
        "matched_claim": (matched or {}).get("claim", "")[:240],
        "similarity": sim,
        "parse_ok": True,
        "claims": len(claims),
        "evidence_quote": (matched or {}).get("evidence", "")[:240],
    }


def ask_fact_candidate(client, model: str, rubric: str, case: dict) -> dict:
    """One live fact-gate checker call with a candidate rubric (no retry, no production change)."""
    from google.genai import types
    from newsroom import fact_gate
    prompt, detail = fact_gate.render_prompt_detail(case["article"], case["evidence"])
    config = types.GenerateContentConfig(
        system_instruction=rubric,
        temperature=0.0,
        max_output_tokens=fact_gate.MAX_OUTPUT_TOKENS,
    )
    try:
        config.thinking_config = types.ThinkingConfig(thinking_level=fact_gate.THINKING_LEVEL)
    except Exception:
        pass
    resp = client.models.generate_content(model=model, contents=prompt, config=config)
    text = fact_gate.answer_text(resp)
    answer = fact_gate.parse_answer(text)
    result = score_fact_answer(case, answer, answer is not None)
    result["evidence_truncated"] = bool(detail.get("truncated"))
    result["raw_chars"] = len(text or "")
    return result


def _summarize_case_results(rows: list) -> dict:
    n = len(rows or [])
    return {
        "cases": n,
        "accuracy": _mean([r.get("score") for r in rows]),
        "correct": sum(1 for r in rows if r.get("score") == 1.0),
        "parse_rate": _mean([1.0 if r.get("parse_ok") else 0.0 for r in rows]),
        "quote_rate": _mean([1.0 if r.get("evidence_quote") else 0.0 for r in rows]),
        "by_expected": {
            verdict: {
                "n": sum(1 for r in rows if r.get("expected") == verdict),
                "correct": sum(1 for r in rows if r.get("expected") == verdict and r.get("score") == 1.0),
            }
            for verdict in ("SUPPORTED", "CONTRADICTED", "UNSUPPORTED")
            if any(r.get("expected") == verdict for r in rows)
        },
        "errors": [{"case_id": r.get("case_id"), "expected": r.get("expected"), "verdict": r.get("verdict"),
                    "similarity": r.get("similarity")}
                   for r in rows if r.get("score") != 1.0][:20],
    }


def _fact_case_runner(runner: LiveRunner, client, model: str, rubric: str, case: dict) -> dict:
    runner.before_call()
    try:
        return ask_fact_candidate(client, model, rubric, case)
    except Exception as exc:
        return {"case_id": case.get("id"), "score": 0.0, "expected": case.get("expected"),
                "verdict": None, "matched_claim": None, "similarity": 0.0, "parse_ok": False,
                "claims": 0, "evidence_quote": "", "error": f"{type(exc).__name__}: {exc}"}


def run_fact_gate_track(fixture_path: str = DEFAULT_FACT_FIXTURE, live: bool = False,
                        runner: LiveRunner = None, model: str = "deepseek-v4.1-flash",
                        e1_manifest_path: str = DEFAULT_E1_MANIFEST) -> dict:
    data = _load_json(fixture_path)
    validation = validate_fact_fixture(data)
    from newsroom import fact_gate
    base_rubric = fact_gate.build_rubric()
    base_program = build_fact_program(base_rubric, [])
    candidates = [base_program] + [build_fact_program(base_rubric, [bid]) for bid in FACT_GATE_MUTATIONS]
    program_map = {c["id"]: c for c in candidates}
    out = {
        "schema": SCHEMA,
        "track": "fact-gate",
        "version": VERSION,
        "live": bool(live),
        "no_auto_apply": True,
        "model": model if live else None,
        "fixture": {"path": _rel(fixture_path), "sha256": _sha256_file(fixture_path), **validation},
        "base_rubric_chars": len(base_rubric),
        "prompt_growth_cap_chars": FACT_MAX_EXTRA_CHARS,
        "candidate_programs": [
            {"id": c["id"], "blocks": c["blocks"], "chars": c["chars"], "extra_chars": c["extra_chars"],
             "sha256": c["sha256"]} for c in candidates
        ],
    }
    if e1_manifest_path and os.path.exists(e1_manifest_path):
        manifest = _load_json(e1_manifest_path)
        out["e1_manifest"] = {"path": _rel(e1_manifest_path), "sha256": _sha256_file(e1_manifest_path),
                              "version": manifest.get("version"), "splits": manifest.get("splits")}
    if not live:
        out["status"] = "offline-validation-only"
        out["note"] = "No model call was made; pass --live to run the bounded Go metric calls."
        return out

    if runner is None:
        runner = LiveRunner()
    client = runner.client()
    dev_cases = [c for c in data["cases"] if c["split"] == "dev"]
    heldout_cases = [c for c in data["cases"] if c["split"] == "heldout"]
    dev_results, heldout_results = {}, {}
    stopped = None

    def evaluate(program, cases):
        rows = runner.map(lambda c: _fact_case_runner(runner, client, model, program["rubric"], c), cases)
        summary = _summarize_case_results(rows)
        summary["program_id"] = program["id"]
        summary["program_chars"] = program["chars"]
        summary["program_blocks"] = list(program.get("blocks") or [])
        summary["cases_detail"] = rows
        return summary

    # Generation 1: baseline + each single clarification on the dev split.
    for program in candidates:
        reason = runner.can_start_batch(len(dev_cases))
        if reason:
            stopped = reason
            break
        dev_results[program["id"]] = evaluate(program, dev_cases)
        if runner.ledger().get("list_cost_usd", 0.0) >= runner.max_list_usd:
            stopped = "list-cost ceiling reached after " + program["id"]
            break

    # Generation 2: one recombination of the best blocks, when the budget and cap allow.
    if not stopped and dev_results:
        ranked = sorted(dev_results.values(), key=lambda r: (-(r["accuracy"] if r["accuracy"] is not None else -1),
                                                               r["program_chars"], r["program_id"]))
        best_blocks = list(next(c["blocks"] for c in candidates if c["id"] == ranked[0]["program_id"]))
        singles = sorted(
            [(r, next(c["blocks"] for c in candidates if c["id"] == r["program_id"]))
             for r in dev_results.values() if len(next(c["blocks"] for c in candidates if c["id"] == r["program_id"])) == 1],
            key=lambda pair: (-(pair[0]["accuracy"] if pair[0]["accuracy"] is not None else -1), pair[1][0]))
        extra = [b[0] for _, b in singles if b[0] not in best_blocks]
        if extra and len(best_blocks) < 2:
            combo_blocks = best_blocks + [extra[0]]
            combo = build_fact_program(base_rubric, combo_blocks)
            if combo["id"] not in dev_results:
                reason = runner.can_start_batch(len(dev_cases))
                if reason:
                    stopped = reason
                else:
                    program_map[combo["id"]] = combo
                    candidates.append(combo)
                    dev_results[combo["id"]] = evaluate(combo, dev_cases)

    out["dev"] = {pid: {k: v for k, v in res.items() if k != "cases_detail"}
                  for pid, res in dev_results.items()}
    out["dev"]["_details"] = {pid: res["cases_detail"] for pid, res in dev_results.items()}
    if not dev_results:
        out["status"] = "stopped-before-dev"
        out["stopped_reason"] = stopped
        out["ledger_delta"] = runner.ledger()
        return out

    ranked = sorted(dev_results.values(), key=lambda r: (-(r["accuracy"] if r["accuracy"] is not None else -1),
                                                           r["program_chars"], r["program_id"]))
    best_id = ranked[0]["program_id"]
    best_program = program_map.get(best_id, base_program)
    out["evaluated_programs"] = [
        {"id": pid, "blocks": res.get("program_blocks"), "chars": res.get("program_chars")}
        for pid, res in dev_results.items()
    ]
    out["selected_dev_program"] = {"id": best_id, "blocks": best_program["blocks"],
                                   "chars": best_program["chars"], "dev_accuracy": ranked[0]["accuracy"]}

    # Held-out evaluation: once for the baseline, once for the selected program (unless identical).
    heldout_targets = [base_program]
    if best_id != base_program["id"]:
        heldout_targets.append(best_program)
    for program in heldout_targets:
        reason = runner.can_start_batch(len(heldout_cases))
        if reason:
            stopped = reason
            break
        heldout_results[program["id"]] = evaluate(program, heldout_cases)
    out["heldout"] = {pid: {k: v for k, v in res.items() if k != "cases_detail"}
                      for pid, res in heldout_results.items()}
    out["heldout"]["_details"] = {pid: res["cases_detail"] for pid, res in heldout_results.items()}
    if heldout_results:
        base_res = heldout_results.get("baseline")
        best_res = heldout_results.get(best_id, base_res)
        out["heldout_result"] = {
            "baseline_accuracy": base_res.get("accuracy") if base_res else None,
            "selected_id": best_id,
            "selected_accuracy": best_res.get("accuracy") if best_res else None,
            "delta_accuracy": (round((best_res.get("accuracy") or 0.0) - (base_res.get("accuracy") or 0.0), 4)
                               if base_res and best_res else None),
            "winner": ("selected" if best_id != "baseline" and base_res and best_res
                       and (best_res.get("accuracy") or 0.0) > (base_res.get("accuracy") or 0.0)
                       else "baseline" if best_id != "baseline" else "baseline-unchanged"),
        }
    out["stopped_reason"] = stopped
    out["ledger_delta"] = runner.ledger()
    out["status"] = "ok" if heldout_results else "partial-no-heldout"
    return out


# ------------------------------------------------------------------------------ Agent Wire track

HASHTAG_RE = re.compile(r"(?<!\w)#[A-Za-z0-9_]+")
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
STOCK_PHRASES = (
    "aura", "cinema", "tuddies", "sick to my stomach", "fraud", "cooked",
    "expeditiously", "coaching malpractice", "pure cardio", "selling",
    "burning a jersey", "buying a jersey", "clutch gene", "not even close",
    "on another planet", "different sport", "all that noise", "hand me the",
)
STOCK_RE = re.compile(r"\b(?:" + "|".join(re.escape(p) for p in STOCK_PHRASES) + r")\b", re.IGNORECASE)


def validate_wire_split(capture: dict, split: dict) -> dict:
    posts = {p.get("n"): p for p in capture.get("posts") or []}
    dev = list(split.get("dev") or [])
    heldout = list(split.get("heldout") or [])
    if not dev or not heldout:
        raise ValueError("agent-wire split needs dev and heldout lists")
    overlap = set(dev) & set(heldout)
    if overlap:
        raise ValueError(f"agent-wire split overlap: {sorted(overlap)}")
    for n in dev + heldout:
        if n not in posts:
            raise ValueError(f"assignment {n} not in capture")
        if posts[n].get("reply_to") is not None:
            raise ValueError(f"assignment {n} is a REPLY; reply assignments are excluded")
    dev_accounts = {posts[n]["agent_id"] for n in dev}
    heldout_accounts = {posts[n]["agent_id"] for n in heldout}
    account_overlap = dev_accounts & heldout_accounts
    if account_overlap:
        raise ValueError(f"dev/heldout account overlap: {sorted(account_overlap)}")
    return {"dev": len(dev), "heldout": len(heldout),
            "dev_assignments": sorted(dev), "heldout_assignments": sorted(heldout),
            "dev_accounts": len(dev_accounts), "heldout_accounts": len(heldout_accounts),
            "account_disjoint": True}


def _load_wire_configs(accounts_path: str = DEFAULT_ACCOUNTS):
    from newsroom.personas import load_personas_json
    accounts_doc = _load_json(accounts_path)
    accounts = accounts_doc.get("accounts", accounts_doc) if isinstance(accounts_doc, dict) else accounts_doc
    by_id = {a.get("agent_id"): a for a in accounts if isinstance(a, dict)}
    personas = load_personas_json()
    return by_id, personas


def infer_subject_type(post: dict) -> str:
    kind = post.get("kind")
    if kind in ("PERFORMANCE", "PLAYER", "BAD_GAME"):
        return "player"
    if kind in ("BEAT", "STANDINDS", "STANDINGS"):
        return "team"
    if kind == "PREVIEW" and isinstance(post.get("facts"), dict) and "topic" in post["facts"]:
        return "topic"
    if kind == "REPLY":
        return "post"
    return "game"


def wire_assignment(post: dict, capture: dict) -> dict:
    facts = dict(post.get("facts") or {})
    return {
        "kind": post.get("kind"),
        "agent_id": post.get("agent_id"),
        "handle": post.get("handle"),
        "archetype": post.get("archetype"),
        "subject": {"type": infer_subject_type(post), "label": post.get("subject") or ""},
        "facts": facts,
        "week": facts.get("week") or capture.get("week"),
    }


def build_wire_prompt(post: dict, capture: dict, accounts_by_id: dict, personas: dict) -> dict:
    """Rebuild the production Agent Wire prompt from the frozen capture + committed configs.

    No database and no memory block (the frozen capture predates the memory read path in this
    offline harness); the same builder is used for baseline and every candidate so the comparison
    is like-for-like.  A missing account (Former_Cam_Newton is not in agent_accounts.json) gets
    the identity fields the capture carries.
    """
    from newsroom import social_writer
    account = accounts_by_id.get(post.get("agent_id"))
    if not account:
        account = {"agent_id": post.get("agent_id"), "archetype": post.get("archetype"),
                   "handle": post.get("handle"), "display_name": post.get("display_name"),
                   "persistent_memory": "", "team": None}
    else:
        account = dict(account)
        account.setdefault("archetype", post.get("archetype"))
        account.setdefault("handle", post.get("handle"))
        account.setdefault("display_name", post.get("display_name"))
    assignment = wire_assignment(post, capture)
    facts = assignment["facts"]
    team_name = facts.get("your_team") or facts.get("team") or None
    if not isinstance(team_name, str):
        team_name = None
    shape = social_writer.pick_shape(account, post.get("kind") or "", (),
                                     seed=f"{capture.get('season')}:{capture.get('week')}:{post.get('n')}")
    persona = personas.get(account.get("archetype")) or {}
    system, user = social_writer.build_post_prompt(
        assignment, account, persona, team_name=team_name, memory_block="", parent=None,
        shape=shape,
    )
    return {"n": post.get("n"), "kind": post.get("kind"), "archetype": account.get("archetype"),
            "agent_id": post.get("agent_id"), "handle": post.get("handle"),
            "subject": post.get("subject"), "assignment": assignment,
            "system": system, "user": user, "shape": shape}


def build_wire_program(base_system: str, block_ids: list, max_extra_chars: int = WIRE_MAX_EXTRA_CHARS) -> dict:
    blocks = list(block_ids or [])
    for bid in blocks:
        if bid not in AGENT_WIRE_MUTATIONS:
            raise ValueError(f"unknown agent-wire block: {bid!r}")
    extra = "\n\n".join(AGENT_WIRE_MUTATIONS[bid] for bid in blocks)
    if len(extra) > max_extra_chars:
        raise ValueError(f"agent-wire prompt grew by {len(extra)} chars (cap {max_extra_chars})")
    system = base_system + (("\n\n" + extra) if extra else "")
    pid = "baseline" if not blocks else "+".join(blocks)
    return {"id": pid, "blocks": blocks, "extra_chars": len(extra),
            "system": system, "sha256_extra": _sha256_text(extra)}


def _cliche_hits(text: str) -> list:
    return [m.group(0).lower() for m in STOCK_RE.finditer(text or "")]


def score_wire_posts(posts: list) -> dict:
    """Deterministic structural score for one candidate on one split (no LLM judge).

    Components are readable in the report; the scalar is a weighted mean of structured/guard
    pass rates, cliché avoidance, opener diversity, median-word closeness to the real-X 22-word
    norm, the <=15% 3+ numbers gate, and closeness of hashtag/multiline/question/no-end shares
    to the real-X audit (30% / 51% / 7% / 75%).  A post with no text scores zero in every
    component that needs text.
    """
    from tools import social_quality_report
    rows = [{"text": p.get("text") or "", "kind": p.get("kind") or ""} for p in posts]
    m = social_quality_report.metrics(rows)
    n = len(rows)
    texts = [r["text"] for r in rows]
    structured = [1.0 if p.get("structured") else 0.0 for p in posts]
    guard_clean = [1.0 if not p.get("problems") else 0.0 for p in posts]
    cliche_posts = sum(1 for t in texts if _cliche_hits(t))
    hashtags = sum(1 for t in texts if HASHTAG_RE.search(t))
    multiline = sum(1 for t in texts if "\n" in t.strip())
    questions = sum(1 for t in texts if "?" in t)
    emoji = sum(1 for t in texts if EMOJI_RE.search(t))
    shares = {
        "hashtag_share": round(hashtags / n, 4) if n else 0.0,
        "multiline_share": round(multiline / n, 4) if n else 0.0,
        "question_share": round(questions / n, 4) if n else 0.0,
        "emoji_share": round(emoji / n, 4) if n else 0.0,
        "cliche_post_share": round(cliche_posts / n, 4) if n else 0.0,
    }

    def closeness(value, target, span):
        return max(0.0, 1.0 - abs(float(value) - target) / span)

    median_words = float(m.get("words_per_post_median") or 0.0)
    share3 = float(m.get("share_3plus_numbers") or 0.0)
    components = {
        "structured_rate": _mean(structured),
        "guard_clean_rate": _mean(guard_clean),
        "opener_ratio": m.get("opener_ratio", 0.0),
        "median_words_score": round(closeness(median_words, 22.0, 30.0), 4),
        "number_score": round(1.0 if share3 <= 0.15 else max(0.0, 1.0 - (share3 - 0.15) / 0.5), 4),
        "cliche_score": round(max(0.0, 1.0 - shares["cliche_post_share"] / 0.4), 4),
        "hashtag_score": round(closeness(shares["hashtag_share"], 0.30, 0.45), 4),
        "multiline_score": round(closeness(shares["multiline_share"], 0.51, 0.65), 4),
        "question_score": round(closeness(shares["question_share"], 0.07, 0.25), 4),
        "no_end_score": round(closeness(m.get("no_closing_punctuation_share", 0.0), 0.75, 0.5), 4),
    }
    weights = {
        "structured_rate": 0.15, "guard_clean_rate": 0.15, "opener_ratio": 0.10,
        "median_words_score": 0.10, "number_score": 0.10, "cliche_score": 0.10,
        "hashtag_score": 0.05, "multiline_score": 0.10, "question_score": 0.05, "no_end_score": 0.10,
    }
    score = round(sum(weights[k] * components[k] for k in weights), 4)
    return {
        "metric": "mu.e2.agent_wire_structural/v1",
        "posts": n,
        "score": score,
        "components": components,
        "raw_metrics": {k: m.get(k) for k in (
            "opener_ratio", "distinct_openers", "words_per_post_median", "share_3plus_numbers",
            "numbers_per_post_mean", "no_closing_punctuation_share", "forward_share")},
        "shares": shares,
        "problems_total": sum(len(p.get("problems") or []) for p in posts),
    }


def summarize_wire_run(posts: list) -> dict:
    return {
        "posts": [{k: p.get(k) for k in ("n", "kind", "archetype", "text", "structured", "problems",
                                         "calls")} for p in posts],
        **score_wire_posts(posts),
    }


def write_wire_blind_packet(out_dir: str, heldout_prompts: list, baseline_posts: list,
                            candidate_posts: list, candidate_id: str, seed: int = 203509) -> dict:
    """Write an anonymous A/B blind-read packet + answer key for JR (git-ignored output dir)."""
    os.makedirs(out_dir, exist_ok=True)
    base_by_n = {p["n"]: p for p in baseline_posts}
    cand_by_n = {p["n"]: p for p in candidate_posts}
    rng = random.Random(seed)
    lines = ["# Agent Wire E2 held-out blind read (2035 Week 9, heldout accounts)", "",
             "Each assignment has two readings in random order (A/B). Score voice, structure, "
             "freshness/cliché, and factual soundness; write the winner per assignment in the "
             "scoring sheet. Model names and metrics are deliberately absent from this packet.", ""]
    key = {"seed": seed, "week": "2035-w9", "candidate_id": candidate_id, "pairs": {}}
    sheet = ["assignment,winner_A_or_B_or_tie,notes"]
    for prompt in heldout_prompts:
        n = prompt["n"]
        a_post, b_post = base_by_n.get(n) or {}, cand_by_n.get(n) or {}
        texts = [(a_post.get("text") or "", "baseline"), (b_post.get("text") or "", "candidate")]
        rng.shuffle(texts)
        (text_a, label_a), (text_b, label_b) = texts
        lines += [f"## Assignment {n} — {prompt['kind']} ({prompt.get('handle') or ''})".rstrip(),
                  f"- subject: {prompt.get('subject') or ''}".rstrip(),
                  "", "**A:**", text_a or "(empty)", "", "**B:**", text_b or "(empty)", ""]
        key["pairs"][str(n)] = {"A": label_a, "B": label_b,
                                "baseline_text": a_post.get("text") or "",
                                "candidate_text": b_post.get("text") or ""}
        sheet.append(f"{n},,")
    packet_path = os.path.join(out_dir, "agent_wire_heldout_blind.md")
    key_path = os.path.join(out_dir, "agent_wire_heldout_key.json")
    sheet_path = os.path.join(out_dir, "agent_wire_heldout_sheet.csv")
    with open(packet_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(key_path, "w", encoding="utf-8") as f:
        json.dump(key, f, indent=1, ensure_ascii=False)
    with open(sheet_path, "w", encoding="utf-8") as f:
        f.write("\n".join(sheet) + "\n")
    return {"packet": _rel(packet_path), "key": _rel(key_path), "sheet": _rel(sheet_path)}


def _wire_post_runner(runner: LiveRunner, client, model: str, program: dict, prompt: dict, post: dict) -> dict:
    runner.before_call()
    from newsroom import social_writer
    try:
        out = social_writer.write_post(
            client, model, program["system"], prompt["user"], temperature=0.9,
            assignment=prompt["assignment"], corpus=[], same_kind=[],
        )
        return {
            "n": prompt["n"], "kind": prompt["kind"], "archetype": prompt["archetype"],
            "text": out.get("text") or "", "structured": bool(out.get("structured")),
            "problems": list(out.get("problems") or []), "calls": int(out.get("calls") or 1),
            "usage": out.get("usage") or {},
        }
    except Exception as exc:
        return {"n": prompt["n"], "kind": prompt["kind"], "archetype": prompt["archetype"],
                "text": "", "structured": False, "problems": ["call failed"],
                "calls": 0, "error": f"{type(exc).__name__}: {exc}"}


def run_agent_wire_track(capture_path: str = DEFAULT_WIRE_CAPTURE, split_path: str = DEFAULT_WIRE_SPLIT,
                         accounts_path: str = DEFAULT_ACCOUNTS, live: bool = False,
                         runner: LiveRunner = None, model: str = "glm-5.3-flash",
                         e1_manifest_path: str = DEFAULT_E1_MANIFEST, out_dir: str = None,
                         write_blind: bool = True) -> dict:
    capture = _load_json(capture_path)
    split = _load_json(split_path)
    validation = validate_wire_split(capture, split)
    accounts_by_id, personas = _load_wire_configs(accounts_path)
    posts_by_n = {p["n"]: p for p in capture["posts"]}
    dev_posts = [posts_by_n[n] for n in split["dev"]]
    heldout_posts = [posts_by_n[n] for n in split["heldout"]]
    dev_prompts = [build_wire_prompt(p, capture, accounts_by_id, personas) for p in dev_posts]
    heldout_prompts = [build_wire_prompt(p, capture, accounts_by_id, personas) for p in heldout_posts]
    base_system = dev_prompts[0]["system"]
    # Every prompt keeps its own rendered baseline system (persona blocks vary by account); a
    # candidate program appends its selected block(s) to whichever prompt is being written.
    programs = [build_wire_program(base_system, [])] + [
        build_wire_program(base_system, [bid]) for bid in AGENT_WIRE_MUTATIONS
    ]
    out = {
        "schema": SCHEMA,
        "track": "agent-wire",
        "version": VERSION,
        "live": bool(live),
        "no_auto_apply": True,
        "model": model if live else None,
        "benchmark": {"path": _rel(capture_path), "sha256": _sha256_file(capture_path),
                      "season": capture.get("season"), "week": capture.get("week"),
                      "posts": len(capture.get("posts") or []),
                      "split_path": _rel(split_path), "split_sha256": _sha256_file(split_path),
                      **validation},
        "accounts_config": {"path": _rel(accounts_path), "sha256": _sha256_file(accounts_path)},
        "prompt_context": "rebuilt from the frozen capture + committed personas/accounts config; "
                          "no DB and no memory block; REPLY assignments excluded",
        "base_system_chars": len(base_system),
        "prompt_growth_cap_chars": WIRE_MAX_EXTRA_CHARS,
        "candidate_programs": [
            {"id": c["id"], "blocks": c["blocks"], "extra_chars": c["extra_chars"],
             "extra_sha256": c["sha256_extra"]} for c in programs
        ],
        "scoring": "deterministic structural score (mu.e2.agent_wire_structural/v1): structured/guard/"
                   "opener/word-count/numbers/cliche/real-X format shares; no LLM judge",
        "dev_prompt_hashes": [_sha256_text(p["system"] + "\n\n" + p["user"]) for p in dev_prompts],
        "heldout_prompt_hashes": [_sha256_text(p["system"] + "\n\n" + p["user"]) for p in heldout_prompts],
    }
    if e1_manifest_path and os.path.exists(e1_manifest_path):
        manifest = _load_json(e1_manifest_path)
        expected = str(split.get("week") or "")
        manifest_heldout = [str(w) for w in (manifest.get("splits", {}).get("heldout", {}).get("weeks") or [])]
        out["e1_manifest"] = {"path": _rel(e1_manifest_path), "sha256": _sha256_file(e1_manifest_path),
                              "version": manifest.get("version"),
                              "week_is_heldout": expected in manifest_heldout,
                              "heldout_weeks": manifest_heldout}
    if not live:
        # Offline validation: score the captured baseline outputs with the same metric if present.
        captured = {}
        if capture.get("posts"):
            for key in capture.get("models") or []:
                rows = []
                for p in dev_posts + heldout_posts:
                    entry = (p.get("by_model") or {}).get(key)
                    if entry:
                        rows.append({"n": p["n"], "kind": p["kind"], "archetype": p.get("archetype"),
                                     "text": entry.get("text") or "", "structured": bool(entry.get("structured")),
                                     "problems": list(entry.get("problems") or []), "calls": entry.get("calls")})
                if rows:
                    captured[key] = {**score_wire_posts(rows), "scored_posts": len(rows)}
        out["captured_baselines"] = captured
        out["status"] = "offline-validation-only"
        out["note"] = "No model call was made; pass --live to run the bounded Go metric calls."
        return out

    if runner is None:
        runner = LiveRunner()
    client = runner.client()
    dev_results, heldout_results = {}, {}
    dev_post_results, heldout_post_results = {}, {}
    stopped = None

    def candidate_system(program, prompt):
        base = prompt["system"]
        extra = program["system"][len(base_system):] if base_system and program["system"].startswith(base_system) else program["system"]
        if program["blocks"]:
            extra = "\n\n" + "\n\n".join(AGENT_WIRE_MUTATIONS[b] for b in program["blocks"])
        else:
            extra = ""
        return base + extra

    def evaluate(program, prompts, post_bucket):
        # candidate system text is derived from each prompt's own baseline system
        results = runner.map(
            lambda pr: _wire_post_runner(runner, client, model,
                                         {"id": program["id"], "blocks": program["blocks"],
                                          "system": candidate_system(program, pr)},
                                         pr, posts_by_n[pr["n"]]),
            prompts,
        )
        post_bucket[program["id"]] = results
        summary = {**score_wire_posts(results), "program_id": program["id"]}
        return summary

    # Generation 1 on the dev split.
    for program in programs:
        reason = runner.can_start_batch(len(dev_prompts))
        if reason:
            stopped = reason
            break
        dev_results[program["id"]] = evaluate(program, dev_prompts, dev_post_results)
        if runner.ledger().get("list_cost_usd", 0.0) >= runner.max_list_usd:
            stopped = "list-cost ceiling reached after " + program["id"]
            break

    # Generation 2: one recombination of the best single block with the best program.
    if not stopped and dev_results:
        ranked = sorted(dev_results.values(), key=lambda r: (-(r.get("score") or 0.0), r["program_id"]))
        best_id_dev = ranked[0]["program_id"]
        best_blocks = next(c["blocks"] for c in programs if c["id"] == best_id_dev)
        singles = sorted(
            [(r["score"] or 0.0, next(c["blocks"] for c in programs if c["id"] == r["program_id"]))
             for r in dev_results.values()
             if len(next(c["blocks"] for c in programs if c["id"] == r["program_id"])) == 1],
            key=lambda pair: (-pair[0], pair[1][0]))
        extra = [b[0] for _, b in singles if b[0] not in best_blocks]
        if extra and len(best_blocks) < 2:
            combo = build_wire_program(base_system, best_blocks + [extra[0]])
            if combo["id"] not in dev_results:
                reason = runner.can_start_batch(len(dev_prompts))
                if reason:
                    stopped = reason
                else:
                    dev_results[combo["id"]] = evaluate(combo, dev_prompts, dev_post_results)
                    programs.append(combo)
                    out["candidate_programs"].append(
                        {"id": combo["id"], "blocks": combo["blocks"], "extra_chars": combo["extra_chars"],
                         "extra_sha256": combo["sha256_extra"]})

    out["dev"] = {pid: res for pid, res in dev_results.items()}
    out["dev_posts"] = {pid: [{k: p.get(k) for k in ("n", "kind", "text", "structured", "problems", "calls")}
                              for p in posts] for pid, posts in dev_post_results.items()}
    if not dev_results:
        out["status"] = "stopped-before-dev"
        out["stopped_reason"] = stopped
        out["ledger_delta"] = runner.ledger()
        return out

    ranked = sorted(dev_results.values(), key=lambda r: (-(r.get("score") or 0.0), r["program_id"]))
    best_id = ranked[0]["program_id"]
    best_program = next((c for c in programs if c["id"] == best_id), programs[0])
    out["selected_dev_program"] = {"id": best_id, "blocks": best_program["blocks"],
                                   "dev_score": ranked[0].get("score")}

    # Held-out evaluation (baseline + selected unless identical).
    heldout_targets = [programs[0]]
    if best_id != "baseline":
        heldout_targets.append(best_program)
    for program in heldout_targets:
        reason = runner.can_start_batch(len(heldout_prompts))
        if reason:
            stopped = reason
            break
        heldout_results[program["id"]] = evaluate(program, heldout_prompts, heldout_post_results)
    out["heldout"] = {pid: res for pid, res in heldout_results.items()}
    out["heldout_posts"] = {pid: [{k: p.get(k) for k in ("n", "kind", "text", "structured", "problems", "calls")}
                                   for p in posts] for pid, posts in heldout_post_results.items()}
    if heldout_results:
        base_res = heldout_results.get("baseline")
        best_res = heldout_results.get(best_id, base_res)
        out["heldout_result"] = {
            "baseline_score": base_res.get("score") if base_res else None,
            "selected_id": best_id,
            "selected_score": best_res.get("score") if best_res else None,
            "delta_score": (round((best_res.get("score") or 0.0) - (base_res.get("score") or 0.0), 4)
                            if base_res and best_res else None),
            "winner": ("selected" if best_id != "baseline" and base_res and best_res
                       and (best_res.get("score") or 0.0) > (base_res.get("score") or 0.0)
                       else "baseline" if best_id != "baseline" else "baseline-unchanged"),
            "note": "automated structural score only; JR's held-out blind read is still required",
        }
        if write_blind and base_res and best_res and best_id != "baseline":
            try:
                out["blind_read"] = write_wire_blind_packet(
                    out_dir or DEFAULT_OUT_DIR, heldout_prompts,
                    heldout_post_results.get("baseline") or [],
                    heldout_post_results.get(best_id) or [], best_id)
            except Exception as exc:
                out["blind_read_error"] = f"{type(exc).__name__}: {exc}"
    out["stopped_reason"] = stopped
    out["ledger_delta"] = runner.ledger()
    out["status"] = "ok" if heldout_results else "partial-no-heldout"
    return out


# ------------------------------------------------------------------------------------- top-level

def run_offline(fact_fixture: str = DEFAULT_FACT_FIXTURE, wire_capture: str = DEFAULT_WIRE_CAPTURE,
                wire_split: str = DEFAULT_WIRE_SPLIT, accounts_path: str = DEFAULT_ACCOUNTS,
                e1_manifest_path: str = DEFAULT_E1_MANIFEST) -> dict:
    """Run both tracks in offline validation mode (no network, no DB, no model call)."""
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "mode": "offline",
        "created": _now(),
        "no_auto_apply": True,
        "fact_gate": run_fact_gate_track(fact_fixture, live=False, e1_manifest_path=e1_manifest_path),
        "agent_wire": run_agent_wire_track(wire_capture, wire_split, accounts_path,
                                           live=False, e1_manifest_path=e1_manifest_path),
    }


def run_live(fact_fixture: str = DEFAULT_FACT_FIXTURE, wire_capture: str = DEFAULT_WIRE_CAPTURE,
             wire_split: str = DEFAULT_WIRE_SPLIT, accounts_path: str = DEFAULT_ACCOUNTS,
             e1_manifest_path: str = DEFAULT_E1_MANIFEST,
             advice_fact_model: str = "deepseek-v4.1-flash",
             wire_model: str = "glm-5.3-flash",
             max_calls: int = DEFAULT_MAX_CALLS, max_list_usd: float = DEFAULT_MAX_LIST_USD,
             max_monthly_delta_pct: float = DEFAULT_MAX_MONTHLY_DELTA_PCT,
             workers: int = 4, out_dir: str = DEFAULT_OUT_DIR) -> dict:
    """Run both live tracks with the shared budget/usage guard around them."""
    from newsroom.tool_loop.go_transport import is_go_model
    for model in (advice_fact_model, wire_model):
        if not is_go_model(model):
            raise ValueError(f"not an OpenCode Go model: {model!r}")
    before = snapshot_go_usage()
    guard = check_usage_windows(before)
    if guard:
        raise BudgetExceeded(f"refusing live run: {guard}")
    monthly_before = _window_pct(before, "monthly")
    runner = LiveRunner(max_calls=max_calls, max_list_usd=max_list_usd, workers=workers)
    result = {
        "schema": SCHEMA, "version": VERSION, "mode": "live", "created": _now(),
        "no_auto_apply": True,
        "guard": {
            "max_calls": max_calls, "max_list_usd": max_list_usd,
            "max_monthly_delta_pct": max_monthly_delta_pct,
            "go_usage_before": before,
        },
        "fact_gate": run_fact_gate_track(fact_fixture, live=True, runner=runner,
                                         model=advice_fact_model, e1_manifest_path=e1_manifest_path),
    }
    # The same runner/call counter and ledger delta span both tracks.
    result["agent_wire"] = run_agent_wire_track(
        wire_capture, wire_split, accounts_path, live=True, runner=runner,
        model=wire_model, e1_manifest_path=e1_manifest_path, out_dir=out_dir)
    after = snapshot_go_usage()
    monthly_after = _window_pct(after, "monthly")
    delta_pct = (round(monthly_after - monthly_before, 2)
                 if monthly_after is not None and monthly_before is not None else None)
    ledger = runner.ledger()
    result["guard"].update({
        "go_usage_after": after,
        "monthly_delta_pct": delta_pct,
        "monthly_delta_ok": (delta_pct is None or delta_pct <= max_monthly_delta_pct),
        "ledger_delta": ledger,
        "list_cost_ok": ledger.get("list_cost_usd", 0.0) <= max_list_usd,
        "calls_started": runner.calls_started,
    })
    result["budget"] = {
        "calls_started": runner.calls_started,
        "ledger": ledger,
        "list_cost_usd": ledger.get("list_cost_usd", 0.0),
        "allowance_usd": ledger.get("allowance_usd", 0.0),
        "max_list_usd": max_list_usd,
        "monthly_delta_pct": delta_pct,
        "max_monthly_delta_pct": max_monthly_delta_pct,
    }
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="E2 prompt/program optimization spike (fact-gate + Agent Wire).")
    ap.add_argument("track", nargs="?", choices=("fact-gate", "agent-wire", "all"), default="all")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="offline validation only (default; no model call)")
    mode.add_argument("--live", action="store_true", help="run bounded OpenCode Go metric calls")
    ap.add_argument("--fact-fixture", default=DEFAULT_FACT_FIXTURE)
    ap.add_argument("--wire-benchmark", default=DEFAULT_WIRE_CAPTURE)
    ap.add_argument("--wire-split", default=DEFAULT_WIRE_SPLIT)
    ap.add_argument("--accounts", default=DEFAULT_ACCOUNTS)
    ap.add_argument("--e1-manifest", default=DEFAULT_E1_MANIFEST)
    ap.add_argument("--fact-model", default="deepseek-v4.1-flash")
    ap.add_argument("--wire-model", default="glm-5.3-flash")
    ap.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)
    ap.add_argument("--max-list-usd", type=float, default=DEFAULT_MAX_LIST_USD)
    ap.add_argument("--max-monthly-delta-pct", type=float, default=DEFAULT_MAX_MONTHLY_DELTA_PCT)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    ap.add_argument("--out", help="write the result JSON here")
    ap.add_argument("--no-write", action="store_true", help="do not write the JSON (tests/dry checks)")
    args = ap.parse_args(argv)
    live = bool(args.live)

    try:
        if args.track in ("fact-gate", "agent-wire") and live:
            from newsroom.tool_loop.go_transport import is_go_model
            model = args.fact_model if args.track == "fact-gate" else args.wire_model
            if not is_go_model(model):
                raise ValueError(f"not an OpenCode Go model: {model!r}")
            before = snapshot_go_usage()
            guard = check_usage_windows(before)
            if guard:
                raise BudgetExceeded(f"refusing live run: {guard}")
            monthly_before = _window_pct(before, "monthly")
            runner = LiveRunner(max_calls=args.max_calls, max_list_usd=args.max_list_usd,
                                workers=args.workers)
            if args.track == "fact-gate":
                result = run_fact_gate_track(args.fact_fixture, live=True, runner=runner,
                                             model=model, e1_manifest_path=args.e1_manifest)
            else:
                result = run_agent_wire_track(args.wire_benchmark, args.wire_split, args.accounts,
                                              live=True, runner=runner, model=model,
                                              e1_manifest_path=args.e1_manifest, out_dir=args.out_dir)
            after = snapshot_go_usage()
            monthly_after = _window_pct(after, "monthly")
            delta_pct = (round(monthly_after - monthly_before, 2)
                         if monthly_after is not None and monthly_before is not None else None)
            ledger = runner.ledger()
            result["mode"] = "live"
            result["created"] = _now()
            result["guard"] = {"go_usage_before": before, "go_usage_after": after,
                               "monthly_delta_pct": delta_pct,
                               "max_list_usd": args.max_list_usd,
                               "max_monthly_delta_pct": args.max_monthly_delta_pct,
                               "list_cost_ok": ledger.get("list_cost_usd", 0.0) <= args.max_list_usd,
                               "monthly_delta_ok": (delta_pct is None or
                                                    delta_pct <= args.max_monthly_delta_pct)}
            result["budget"] = {"calls_started": runner.calls_started, "ledger": ledger,
                                "list_cost_usd": ledger.get("list_cost_usd", 0.0),
                                "allowance_usd": ledger.get("allowance_usd", 0.0),
                                "max_list_usd": args.max_list_usd,
                                "monthly_delta_pct": delta_pct,
                                "max_monthly_delta_pct": args.max_monthly_delta_pct}
        elif args.track == "fact-gate":
            result = run_fact_gate_track(args.fact_fixture, live=False,
                                         e1_manifest_path=args.e1_manifest)
            result["mode"] = "offline"
            result["created"] = _now()
        elif args.track == "agent-wire":
            result = run_agent_wire_track(args.wire_benchmark, args.wire_split, args.accounts,
                                          live=False, e1_manifest_path=args.e1_manifest,
                                          out_dir=args.out_dir)
            result["mode"] = "offline"
            result["created"] = _now()
        elif live:
            result = run_live(args.fact_fixture, args.wire_benchmark, args.wire_split, args.accounts,
                              args.e1_manifest, args.fact_model, args.wire_model, args.max_calls,
                              args.max_list_usd, args.max_monthly_delta_pct, args.workers, args.out_dir)
        else:
            result = run_offline(args.fact_fixture, args.wire_benchmark, args.wire_split,
                                 args.accounts, args.e1_manifest)
    except BudgetExceeded as exc:
        print(f"budget guard: {exc}", file=sys.stderr)
        return 2

    out_path = args.out
    if out_path and not args.no_write:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, ensure_ascii=False, sort_keys=False)
        print(f"Saved: {_rel(out_path)}")
    # concise stdout summary
    if result.get("mode") == "offline":
        fg = result.get("fact_gate", result)
        aw = result.get("agent_wire", {})
        print(f"E2 offline: fact cases {fg.get('fixture', {}).get('counts')} candidates "
              f"{len(fg.get('candidate_programs') or [])}; wire split {aw.get('benchmark', {}).get('dev')} dev / "
              f"{aw.get('benchmark', {}).get('heldout')} heldout; no model call")
    else:
        if "fact_gate" in result:
            fg = result["fact_gate"]
            print(f"fact-gate: dev {fg.get('dev', {}) and 'done'}, heldout {fg.get('heldout_result')}")
        if "agent_wire" in result:
            aw = result["agent_wire"]
            print(f"agent-wire: heldout {aw.get('heldout_result')}")
        if "budget" in result:
            print(f"budget: {result['budget']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
