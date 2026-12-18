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
# Committed small fixture extracted from the git-ignored 2035-w9 capture (so a clean checkout passes
# tests and offline validation); pass --wire-benchmark to score the full capture.
DEFAULT_WIRE_CAPTURE = os.path.join(ROOT, "tests", "fixtures", "e2_prompt_opt", "agent_wire_capture_fixture.json")
FULL_WIRE_CAPTURE = os.path.join(ROOT, "captures", "social_compare", "2035_w9_20261112_125730.json")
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

# Fact-gate clarification blocks, authored from general fact-checking classes (not written from the
# held-out cases; the earlier examples that echoed held-out keys were removed after audit M-5797 F4).
# Appended to fact_gate.build_rubric(); the deterministic gate and fail-open path are not touched.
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
        "recorded value in the evidence (for example a positive differential supports an advantage "
        "when the evidence records one). Never mark a claim CONTRADICTED merely because the "
        "definition or scale note names a different scale."
    ),
    "single_game_rate": (
        "9. Single-game totals vs season rates: a claim about ONE game cannot be contradicted by a "
        "season per-game average unless the evidence shows that average is that single game (for "
        "example the team has played only one game, or a game-level figure exists for the stat). "
        "When the team has played more than one game and the evidence carries no game-level figure "
        "for that stat, a per-game key (a key ending in `_per_game`) leaves the claim UNSUPPORTED, "
        "never CONTRADICTED. A claim itself stated as an average, or a season total, may still be "
        "judged against per-game values."
    ),
    "invented_person": (
        "10. Known people vs invented people: before marking a person CONTRADICTED for \"not in "
        "evidence\", check the whole evidence for that person, including team coach and roster "
        "lists and stat lines. If the person appears on the stated team and role, mark SUPPORTED. If "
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

# Which structural-score components each block explicitly instructs (audit M-5797 F3): a block's gain
# on its instructed components is compliance with its own instruction, not an independent quality win.
WIRE_BLOCK_COMPONENTS = {
    "format_variety": ["opener_ratio", "hashtag_score", "multiline_score", "question_score"],
    "fresh_openers": ["opener_ratio", "cliche_score", "median_words_score"],
    "fan_numbers": ["median_words_score", "number_score", "guard_clean_rate"],
    "beat_texture": ["cliche_score"],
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
    """Return a guard reason string when the Go usage snapshot is not safe to start or continue.

    Fails closed (audit M-5797 F2): an error/empty/None snapshot, a non-zero go_usage status, stale
    data, a missing window or a missing/non-numeric percent all refuse; only a fresh snapshot with
    numeric percents for all three windows under every guard returns None.
    """
    if not isinstance(usage, dict) or not usage:
        return "Go usage unavailable (empty or missing snapshot)"
    if usage.get("error"):
        return f"Go usage unavailable ({str(usage.get('error'))[:160]})"
    status = usage.get("status")
    if status not in (0, None):
        return f"Go usage status {status} (not a fresh under-threshold snapshot)"
    if usage.get("stale"):
        return "Go usage snapshot is stale"
    windows = usage.get("windows")
    if not isinstance(windows, dict):
        return "Go usage snapshot has no windows"
    reasons = []
    for name, limit in (("rolling", rolling), ("weekly", weekly), ("monthly", monthly)):
        window = windows.get(name)
        if not isinstance(window, dict):
            reasons.append(f"Go {name} window missing from usage")
            continue
        pct = _window_pct(usage, name)
        if pct is None:
            reasons.append(f"Go {name} window percent missing/unknown")
            continue
        if pct >= limit:
            reasons.append(f"Go {name} window at {pct:.0f}% (guard {limit:.0f}%)")
        elif window.get("over") is True:
            reasons.append(f"Go {name} window marked over threshold")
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
    """Sum the Go ledger lines appended after ``start_line`` for this session's label.

    A missing/None cost is unknown spend, never $0 (audit M-5797 F2): if any matching row lacks a
    numeric list cost, ``list_cost_usd`` is None with ``list_cost_unknown`` true.
    """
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
        known, unknown = 0.0, 0
        for row in rows:
            value = row.get(field)
            if value is None or value == "":
                unknown += 1
                continue
            try:
                known += float(value)
            except (TypeError, ValueError):
                unknown += 1
        return round(known, 8), unknown

    list_cost, list_unknown = total("list_cost_usd")
    allowance, allowance_unknown = total("allowance_usd")
    call_costs = []
    for row in rows:
        value = row.get("list_cost_usd")
        if value is None or value == "":
            continue
        try:
            call_costs.append(float(value))
        except (TypeError, ValueError):
            continue
    return {
        "calls": len(rows),
        "models": sorted({r.get("model") for r in rows if r.get("model")}),
        "input_tokens": int(total("input_tokens")[0]),
        "cached_tokens": int(total("cached_tokens")[0]),
        "output_tokens": int(total("output_tokens")[0]),
        "allowance_usd": None if allowance_unknown else allowance,
        "list_cost_usd": None if list_unknown else list_cost,
        "list_cost_unknown": bool(list_unknown),
        "allowance_unknown": bool(allowance_unknown),
        "unknown_cost_rows": list_unknown,
        "max_list_cost_usd": max(call_costs) if call_costs else None,
    }


class LiveUsageGuard:
    """Go allowance guard shared by both live tracks (before, between every batch, and after).

    Refuses unless all three windows have a fresh numeric percent; re-checks the windows and the
    max-monthly-delta cap between batches so a mid-run crossing stops before the next batch.
    """

    def __init__(self, max_monthly_delta_pct: float = DEFAULT_MAX_MONTHLY_DELTA_PCT,
                 snapshot_fn=None):
        self.max_monthly_delta_pct = float(max_monthly_delta_pct)
        self.snapshot_fn = snapshot_fn
        self.before = None
        self.monthly_before = None

    def snapshot(self) -> dict:
        fn = self.snapshot_fn or snapshot_go_usage
        return fn()

    def start(self) -> dict:
        before = self.snapshot()
        reason = check_usage_windows(before)
        if reason:
            raise BudgetExceeded(f"refusing live run: {reason}")
        self.before = before
        self.monthly_before = _window_pct(before, "monthly")
        if self.monthly_before is None:
            raise BudgetExceeded("refusing live run: Go monthly percent missing/unknown")
        return before

    def check(self):
        usage = self.snapshot()
        reason = check_usage_windows(usage)
        if reason:
            return reason
        pct = _window_pct(usage, "monthly")
        if pct is None:
            return "Go monthly percent missing/unknown"
        if self.monthly_before is not None:
            delta = round(pct - self.monthly_before, 2)
            if delta > self.max_monthly_delta_pct:
                return (f"Go monthly delta {delta:.2f} pp exceeds cap "
                        f"{self.max_monthly_delta_pct:.2f} pp")
        return None

    def finish(self) -> dict:
        after = self.snapshot()
        monthly_after = _window_pct(after, "monthly")
        delta = (round(monthly_after - self.monthly_before, 2)
                 if monthly_after is not None and self.monthly_before is not None else None)
        after_reason = check_usage_windows(after)
        return {
            "after": after,
            "monthly_after": monthly_after,
            "delta_pct": delta,
            "delta_ok": bool(delta is not None and delta <= self.max_monthly_delta_pct),
            "after_guard_reason": after_reason,
        }


class _CountedModels:
    """Proxy for ``client.models`` that counts every generate_content call (including rewrites)."""

    def __init__(self, models, runner):
        self._models = models
        self._runner = runner

    def __getattr__(self, name):
        return getattr(self._models, name)

    def generate_content(self, *args, **kwargs):
        self._runner.before_call()
        return self._models.generate_content(*args, **kwargs)


class _CountedClient:
    """Proxy around the Go client so retries/rewrites are counted at generate_content."""

    def __init__(self, client, runner):
        self._client = client
        self._runner = runner
        self._models = None

    def __getattr__(self, name):
        return getattr(self._client, name)

    @property
    def models(self):
        if self._models is None:
            self._models = _CountedModels(self._client.models, self._runner)
        return self._models


class LiveRunner:
    """Bounded Go call runner shared by both tracks.

    Counts actual generate_content calls at the client proxy (so a rewrite or retry counts too),
    enforces the call ceiling per call, and checks the list-cost ceiling (with a worst-case batch
    reserve) and the usage guard between batches.  A None/missing ledger cost is unknown spend and
    stops the run.  No client is built until .client() is requested (live only).
    """

    def __init__(self, max_calls: int = DEFAULT_MAX_CALLS, max_list_usd: float = DEFAULT_MAX_LIST_USD,
                 workers: int = 4, ledger_path: str = None, label: str = LABEL,
                 usage_guard: LiveUsageGuard = None, reserve_usd_per_call: float = 0.005):
        self.max_calls = int(max_calls)
        self.max_list_usd = float(max_list_usd)
        self.workers = max(1, int(workers))
        self.ledger_path = ledger_path or _ledger_path()
        self.label = label
        self.start_line = _ledger_line_count(self.ledger_path)
        self.calls_started = 0
        self._lock = threading.Lock()
        self._client = None
        self.usage_guard = usage_guard
        self.reserve_usd_per_call = float(reserve_usd_per_call)
        self.track_calls = []

    def ledger(self) -> dict:
        return ledger_delta(self.start_line, self.ledger_path, label_prefix=self.label)

    def client(self):
        if self._client is None:
            from newsroom.tool_loop.go_transport import go_client
            raw = go_client(label=self.label)
            self._client = _CountedClient(raw, self) if raw is not None else None
        return self._client

    def can_start_batch(self, n: int, calls_per_item: int = 1):
        n = int(n)
        with self._lock:
            if self.calls_started + n > self.max_calls:
                return f"call ceiling reached ({self.calls_started} + {n} > {self.max_calls})"
        if self.usage_guard is not None:
            reason = self.usage_guard.check()
            if reason:
                return f"Go usage guard: {reason}"
        ledger = self.ledger()
        cost = ledger.get("list_cost_usd")
        if cost is None:
            return "list-cost unknown (missing/None cost in ledger; refusing)"
        per_call = ledger.get("max_list_cost_usd")
        if per_call is None:
            per_call = self.reserve_usd_per_call
        reserve_calls = max(1, int(calls_per_item)) * n
        reserve = round(max(float(per_call), 0.0) * reserve_calls, 8)
        if cost + reserve >= self.max_list_usd:
            return (f"list-cost ceiling would be crossed (${cost:.4f} + reserve ${reserve:.4f} "
                    f">= ${self.max_list_usd:.2f})")
        return None

    def before_call(self):
        with self._lock:
            if self.calls_started >= self.max_calls:
                raise BudgetExceeded(f"call ceiling reached ({self.max_calls})")
        cost = self.ledger().get("list_cost_usd")
        if cost is None:
            raise BudgetExceeded("list-cost unknown (missing/None cost in ledger; refusing)")
        if cost >= self.max_list_usd:
            raise BudgetExceeded(f"list-cost ceiling reached (${cost:.4f} >= ${self.max_list_usd:.2f})")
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
        key_tokens = case.get("key_tokens")
        if (not isinstance(key_tokens, list) or not key_tokens
                or not all(isinstance(t, str) and t.strip() for t in key_tokens)):
            raise ValueError(f"{cid}: key_tokens must be a non-empty list of strings")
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
    """Token overlap in [0,1] (containment; used only to find fragments of the target sentence)."""
    t = set(_norm_tokens(target))
    c = set(_norm_tokens(claim))
    if not t or not c:
        return 0.0
    inter = len(t & c)
    return max(inter / len(t), inter / len(c))


def match_claim(claims: list, target: str, min_similarity: float = 0.45):
    """Best single claim by similarity (kept for callers/tests; scoring is case-level, not this)."""
    best, best_sim = None, 0.0
    for claim in claims or []:
        sim = claim_similarity(target, str(claim.get("claim") or ""))
        if sim > best_sim:
            best, best_sim = claim, sim
    return (best, round(best_sim, 4)) if best is not None and best_sim >= min_similarity else (None, round(best_sim, 4))


def _covers_tokens(text: str, key_tokens) -> bool:
    """True when every normalised key token appears in the claim text (the false part is covered)."""
    tokens = set(_norm_tokens(text))
    keys = []
    if isinstance(key_tokens, (list, tuple)):
        for item in key_tokens:
            keys.extend(_norm_tokens(str(item)))
    else:
        keys.extend(_norm_tokens(str(key_tokens or "")))
    return bool(keys) and all(tok in tokens for tok in keys)


def _verdict(claim: dict) -> str:
    return str((claim or {}).get("verdict") or "").upper()


def score_fact_answer(case: dict, answer: dict | None, parse_ok: bool) -> dict:
    """Score one case at sentence level, independent of claim order (audit M-5797 F1).

    The checker may split a sentence into fragments; the old scorer picked one fragment by maximum
    containment similarity, so a true fragment could hide a contradicted one and the result depended
    on claim order.  Here all normalised claims are kept and scored together:
      * CONTRADICTED passes when a claim covering the case's ``key_tokens`` (the false part) is
        CONTRADICTED;
      * SUPPORTED passes only when at least one relevant claim exists and every relevant claim is
        SUPPORTED;
      * UNSUPPORTED needs a relevant UNSUPPORTED claim and no relevant CONTRADICTED claim.
    """
    expected = str(case.get("expected") or "").upper()
    key_tokens = case.get("key_tokens") or []
    base = {"case_id": case.get("id"), "expected": expected, "key_tokens": key_tokens}
    if not parse_ok or not isinstance(answer, dict):
        return {**base, "score": 0.0, "verdict": None, "matched_claim": None, "similarity": 0.0,
                "parse_ok": False, "claims": 0, "normalized_claims": [], "key_covered": False,
                "evidence_quote": ""}
    from newsroom.fact_gate import normalize_claims, MAX_CLAIMS
    claims = normalize_claims(answer, MAX_CLAIMS)
    target = case.get("claim") or ""
    relevant = []
    for claim in claims:
        sim = claim_similarity(target, str(claim.get("claim") or ""))
        if sim >= 0.45:
            relevant.append((claim, sim))
    best_sim = max((sim for _, sim in relevant), default=0.0)

    decisive, key_covered, passed = None, False, False
    if expected == "CONTRADICTED":
        contradicted = [c for c, _ in relevant if _verdict(c) == "CONTRADICTED"]
        if key_tokens:
            covering = [c for c in contradicted if _covers_tokens(str(c.get("claim") or ""), key_tokens)]
            key_covered = bool(covering)
            passed = bool(covering)
            decisive = covering[0] if covering else (contradicted[0] if contradicted else None)
        else:
            covering = [c for c in contradicted
                        if len(set(_norm_tokens(target)) & set(_norm_tokens(str(c.get("claim") or ""))))
                        >= 0.75 * max(1, len(set(_norm_tokens(target))))]
            key_covered = bool(covering)
            passed = bool(covering)
            decisive = covering[0] if covering else (contradicted[0] if contradicted else None)
    elif expected == "SUPPORTED":
        passed = bool(relevant) and all(_verdict(c) == "SUPPORTED" for c, _ in relevant)
        covering = [c for c, _ in relevant if _covers_tokens(str(c.get("claim") or ""), key_tokens)]
        key_covered = bool(covering)
        decisive = covering[0] if covering else (relevant[0][0] if relevant else None)
    elif expected == "UNSUPPORTED":
        verdicts = [_verdict(c) for c, _ in relevant]
        passed = bool(relevant) and any(v == "UNSUPPORTED" for v in verdicts) and not any(
            v == "CONTRADICTED" for v in verdicts)
        covering = [c for c, _ in relevant if _covers_tokens(str(c.get("claim") or ""), key_tokens)]
        key_covered = bool(covering)
        decisive = next((c for c, _ in relevant if _verdict(c) == "UNSUPPORTED"),
                        relevant[0][0] if relevant else None)
    if decisive is None and relevant:
        decisive = relevant[0][0]
    verdict = _verdict(decisive) if decisive else None
    return {
        **base,
        "score": 1.0 if passed else 0.0,
        "verdict": verdict,
        "matched_claim": (decisive or {}).get("claim", "")[:240],
        "similarity": round(best_sim, 4),
        "parse_ok": True,
        "claims": len(claims),
        "normalized_claims": [
            {"claim": str(c.get("claim") or "")[:240], "verdict": _verdict(c),
             "evidence": str(c.get("evidence") or "")[:240]}
            for c in claims
        ],
        "key_covered": key_covered,
        "evidence_quote": (decisive or {}).get("evidence", "")[:240],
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
    failed_calls = [r for r in (rows or []) if r.get("error")]
    return {
        "cases": n,
        "accuracy": _mean([r.get("score") for r in rows]),
        "correct": sum(1 for r in rows if r.get("score") == 1.0),
        "valid": bool(n) and not failed_calls,
        "error_count": len(failed_calls),
        "case_errors": [{"case_id": r.get("case_id"), "error": r.get("error")}
                        for r in failed_calls][:20],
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
    try:
        return ask_fact_candidate(client, model, rubric, case)
    except BudgetExceeded:
        raise
    except Exception as exc:
        return {"case_id": case.get("id"), "score": 0.0, "expected": case.get("expected"),
                "verdict": None, "matched_claim": None, "similarity": 0.0, "parse_ok": False,
                "claims": 0, "normalized_claims": [], "evidence_quote": "",
                "error": f"{type(exc).__name__}: {exc}"}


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
        "checker_fidelity": {
            "is_full_production_check": False,
            "differences": [
                "ask_fact_candidate calls generate_content directly without fact_gate.judge's one retry",
                "no per_game_keys rubric argument (production rubric differs for bears-219 and dallas-run-first)",
                "no apply_per_game_guard post-processing",
                "no deterministic groundedness merge (which alone contradicts dev-vikings-49ers-winner)",
            ],
        },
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

    def valid_results(results):
        return [r for r in results.values() if r.get("valid")]

    # Generation 1: baseline + each single clarification on the dev split.
    for program in candidates:
        reason = runner.can_start_batch(len(dev_cases))
        if reason:
            stopped = reason
            break
        try:
            dev_results[program["id"]] = evaluate(program, dev_cases)
        except BudgetExceeded as exc:
            stopped = str(exc)
            break
        if runner.ledger().get("list_cost_usd", 0.0) is None:
            stopped = "list-cost unknown (missing/None cost in ledger; refusing)"
            break
        cost = runner.ledger().get("list_cost_usd", 0.0)
        if cost is not None and cost >= runner.max_list_usd:
            stopped = "list-cost ceiling reached after " + program["id"]
            break

    # Generation 2: one recombination of the best blocks, when the budget and cap allow.
    if not stopped and valid_results(dev_results):
        ranked = sorted(valid_results(dev_results),
                        key=lambda r: (-(r["accuracy"] if r["accuracy"] is not None else -1),
                                       r["program_chars"], r["program_id"]))
        best_blocks = list(next(c["blocks"] for c in candidates if c["id"] == ranked[0]["program_id"]))
        singles = sorted(
            [(r, next(c["blocks"] for c in candidates if c["id"] == r["program_id"]))
             for r in valid_results(dev_results)
             if len(next(c["blocks"] for c in candidates if c["id"] == r["program_id"])) == 1],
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
                    try:
                        dev_results[combo["id"]] = evaluate(combo, dev_cases)
                    except BudgetExceeded as exc:
                        stopped = str(exc)

    out["dev"] = {pid: {k: v for k, v in res.items() if k != "cases_detail"}
                  for pid, res in dev_results.items()}
    out["dev"]["_details"] = {pid: res["cases_detail"] for pid, res in dev_results.items()}
    if not dev_results:
        out["status"] = "stopped-before-dev"
        out["stopped_reason"] = stopped
        out["ledger_delta"] = runner.ledger()
        return out
    if not valid_results(dev_results):
        out["status"] = "invalid-no-valid-programs"
        out["stopped_reason"] = stopped or "every dev program had case call errors"
        out["ledger_delta"] = runner.ledger()
        return out

    ranked = sorted(valid_results(dev_results),
                    key=lambda r: (-(r["accuracy"] if r["accuracy"] is not None else -1),
                                   r["program_chars"], r["program_id"]))
    best_id = ranked[0]["program_id"]
    best_program = program_map.get(best_id, base_program)
    out["evaluated_programs"] = [
        {"id": pid, "blocks": res.get("program_blocks"), "chars": res.get("program_chars"), "valid": res.get("valid")}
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
        try:
            heldout_results[program["id"]] = evaluate(program, heldout_cases)
        except BudgetExceeded as exc:
            stopped = str(exc)
            break
    out["heldout"] = {pid: {k: v for k, v in res.items() if k != "cases_detail"}
                      for pid, res in heldout_results.items()}
    out["heldout"]["_details"] = {pid: res["cases_detail"] for pid, res in heldout_results.items()}
    if heldout_results:
        base_res = heldout_results.get("baseline")
        best_res = heldout_results.get(best_id, base_res)
        both_valid = bool(base_res and best_res and base_res.get("valid") and best_res.get("valid"))
        out["heldout_result"] = {
            "baseline_accuracy": base_res.get("accuracy") if base_res else None,
            "selected_id": best_id,
            "selected_accuracy": best_res.get("accuracy") if best_res else None,
            "delta_accuracy": (round((best_res.get("accuracy") or 0.0) - (base_res.get("accuracy") or 0.0), 4)
                               if both_valid else None),
            "winner": ("invalid" if not both_valid else
                       "selected" if best_id != "baseline" and base_res and best_res
                       and (best_res.get("accuracy") or 0.0) > (base_res.get("accuracy") or 0.0)
                       else "baseline" if best_id != "baseline" else "baseline-unchanged"),
        }
    out["stopped_reason"] = stopped
    out["ledger_delta"] = runner.ledger()
    if heldout_results and out.get("heldout_result", {}).get("winner") == "invalid" \
            and not any(r.get("valid") for r in heldout_results.values()):
        out["status"] = "invalid-no-valid-programs"
    else:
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
    def subject_of(n):
        return str(posts[n].get("subject") or "").strip()
    dev_subjects = {subject_of(n) for n in dev if subject_of(n)}
    heldout_subjects = {subject_of(n) for n in heldout if subject_of(n)}
    shared_subjects = sorted(dev_subjects & heldout_subjects)
    shared_set = set(shared_subjects)
    return {"dev": len(dev), "heldout": len(heldout),
            "dev_assignments": sorted(dev), "heldout_assignments": sorted(heldout),
            "dev_accounts": len(dev_accounts), "heldout_accounts": len(heldout_accounts),
            "account_disjoint": True,
            "shared_subjects": shared_subjects,
            "shared_dev_assignments": sorted(n for n in dev if subject_of(n) in shared_set),
            "shared_heldout_assignments": sorted(n for n in heldout if subject_of(n) in shared_set)}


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


def wire_instructed_components(block_ids) -> list:
    """Ordered score components explicitly instructed by the given prompt blocks."""
    out = []
    for bid in block_ids or []:
        for comp in WIRE_BLOCK_COMPONENTS.get(bid, []):
            if comp not in out:
                out.append(comp)
    return out


def score_wire_posts(posts: list, block_ids=None, blocks=None) -> dict:
    """Deterministic structural score for one candidate on one split (no LLM judge).

    Components are readable in the report; the scalar is a weighted mean of structured/guard
    pass rates, cliché avoidance, opener diversity, median-word closeness to the real-X 22-word
    norm, the <=15% 3+ numbers gate, and closeness of hashtag/multiline/question/no-end shares
    to the real-X audit (30% / 51% / 7% / 75%).  A post with no text scores zero in every
    component that needs text.

    Because several components directly reward a block's own instruction (audit M-5797 F3), the
    result also reports which components the blocks instruct and the weighted score over the
    remaining uninstructed components (weights renormalised); a gain only on instructed components
    is instruction-following, not an independent quality win.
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
    if block_ids is None:
        block_ids = blocks
    instructed = wire_instructed_components(block_ids)
    uninstructed = [k for k in weights if k not in instructed]
    if not instructed:
        uninstructed_score = score
    elif uninstructed:
        total_w = sum(weights[k] for k in uninstructed)
        uninstructed_score = round(
            sum(weights[k] * components[k] for k in uninstructed) / total_w, 4) if total_w else None
    else:
        uninstructed_score = None
    return {
        "metric": "mu.e2.agent_wire_structural/v1",
        "posts": n,
        "score": score,
        "blocks": list(block_ids or []),
        "instructed_components": instructed,
        "uninstructed_score": uninstructed_score,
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
                            candidate_posts: list, candidate_id: str, seed: int = None,
                            key_dir: str = None) -> dict:
    """Write an anonymous A/B blind-read packet + separate answer key for JR (git-ignored output).

    The packet includes each assignment's facts so JR can judge factual soundness (audit M-5797 F9);
    the key lives in its own directory outside the packet dir by default, and the shuffle seed is
    random unless explicitly passed (so the committed code carries no fixed seed).
    """
    os.makedirs(out_dir, exist_ok=True)
    key_dir = key_dir or (out_dir.rstrip("/\\") + "_key")
    os.makedirs(key_dir, exist_ok=True)
    if seed is None:
        seed = random.SystemRandom().randrange(1 << 31)
    base_by_n = {p["n"]: p for p in baseline_posts}
    cand_by_n = {p["n"]: p for p in candidate_posts}
    rng = random.Random(seed)
    lines = ["# Agent Wire E2 held-out blind read (2035 Week 9, heldout accounts)", "",
             "Each assignment has two readings in random order (A/B) and the assignment's facts. "
             "Score voice, structure, freshness/cliché, and factual soundness; write the winner per "
             "assignment in the scoring sheet. Model names and metrics are deliberately absent from "
             "this packet.", ""]
    key = {"seed": seed, "week": "2035-w9", "candidate_id": candidate_id, "pairs": {}}
    sheet = ["assignment,winner_A_or_B_or_tie,notes"]
    for prompt in heldout_prompts:
        n = prompt["n"]
        a_post, b_post = base_by_n.get(n) or {}, cand_by_n.get(n) or {}
        texts = [(a_post.get("text") or "", "baseline"), (b_post.get("text") or "", "candidate")]
        rng.shuffle(texts)
        (text_a, label_a), (text_b, label_b) = texts
        facts = ((prompt.get("assignment") or {}).get("facts") or {})
        lines += [f"## Assignment {n} — {prompt['kind']} ({prompt.get('handle') or ''})".rstrip(),
                  f"- subject: {prompt.get('subject') or ''}".rstrip(),
                  "- facts:", "```json", json.dumps(facts, indent=1, ensure_ascii=False, sort_keys=True),
                  "```", "", "**A:**", text_a or "(empty)", "", "**B:**", text_b or "(empty)", ""]
        key["pairs"][str(n)] = {"A": label_a, "B": label_b,
                                "baseline_text": a_post.get("text") or "",
                                "candidate_text": b_post.get("text") or ""}
        sheet.append(f"{n},,")
    packet_path = os.path.join(out_dir, "agent_wire_heldout_blind.md")
    key_path = os.path.join(key_dir, "agent_wire_heldout_key.json")
    sheet_path = os.path.join(out_dir, "agent_wire_heldout_sheet.csv")
    with open(packet_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(key_path, "w", encoding="utf-8") as f:
        json.dump(key, f, indent=1, ensure_ascii=False)
    with open(sheet_path, "w", encoding="utf-8") as f:
        f.write("\n".join(sheet) + "\n")
    return {"packet": _rel(packet_path), "key": _rel(key_path), "sheet": _rel(sheet_path),
            "key_dir": _rel(key_dir)}


def _wire_post_runner(runner: LiveRunner, client, model: str, program: dict, prompt: dict, post: dict) -> dict:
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
    except BudgetExceeded:
        raise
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
                   "opener/word-count/numbers/cliche/real-X format shares; no LLM judge; "
                   "instructed_components lists what each block itself instructs, and "
                   "uninstructed_score removes those components (audit M-5797 F3)",
        "block_instructed_components": {
            bid: list(WIRE_BLOCK_COMPONENTS.get(bid, [])) for bid in AGENT_WIRE_MUTATIONS
        },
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

    def start_batch(n):
        try:
            return runner.can_start_batch(n, calls_per_item=2)
        except TypeError:
            return runner.can_start_batch(n)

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
        summary = {**score_wire_posts(results, program["blocks"]), "program_id": program["id"]}
        failed = [r for r in results if r.get("error")]
        summary["valid"] = bool(results) and not failed
        summary["error_count"] = len(failed)
        summary["case_errors"] = [{"n": r.get("n"), "error": r.get("error")} for r in failed][:20]
        return summary

    def valid_results(results):
        return [r for r in results.values() if r.get("valid")]

    # Generation 1 on the dev split.
    for program in programs:
        reason = start_batch(len(dev_prompts))
        if reason:
            stopped = reason
            break
        try:
            dev_results[program["id"]] = evaluate(program, dev_prompts, dev_post_results)
        except BudgetExceeded as exc:
            stopped = str(exc)
            break
        cost = runner.ledger().get("list_cost_usd", 0.0)
        if cost is None:
            stopped = "list-cost unknown (missing/None cost in ledger; refusing)"
            break
        if cost >= runner.max_list_usd:
            stopped = "list-cost ceiling reached after " + program["id"]
            break

    # Generation 2: one recombination of the best single block with the best program.
    if not stopped and valid_results(dev_results):
        ranked = sorted(valid_results(dev_results),
                        key=lambda r: (-(r.get("score") or 0.0), r["program_id"]))
        best_id_dev = ranked[0]["program_id"]
        best_blocks = next(c["blocks"] for c in programs if c["id"] == best_id_dev)
        singles = sorted(
            [(r["score"] or 0.0, next(c["blocks"] for c in programs if c["id"] == r["program_id"]))
             for r in valid_results(dev_results)
             if len(next(c["blocks"] for c in programs if c["id"] == r["program_id"])) == 1],
            key=lambda pair: (-pair[0], pair[1][0]))
        extra = [b[0] for _, b in singles if b[0] not in best_blocks]
        if extra and len(best_blocks) < 2:
            combo = build_wire_program(base_system, best_blocks + [extra[0]])
            if combo["id"] not in dev_results:
                reason = start_batch(len(dev_prompts))
                if reason:
                    stopped = reason
                else:
                    try:
                        dev_results[combo["id"]] = evaluate(combo, dev_prompts, dev_post_results)
                        programs.append(combo)
                        out["candidate_programs"].append(
                            {"id": combo["id"], "blocks": combo["blocks"], "extra_chars": combo["extra_chars"],
                             "extra_sha256": combo["sha256_extra"]})
                    except BudgetExceeded as exc:
                        stopped = str(exc)

    out["dev"] = {pid: res for pid, res in dev_results.items()}
    out["dev_posts"] = {pid: [{k: p.get(k) for k in ("n", "kind", "text", "structured", "problems", "calls")}
                              for p in posts] for pid, posts in dev_post_results.items()}
    if not dev_results:
        out["status"] = "stopped-before-dev"
        out["stopped_reason"] = stopped
        out["ledger_delta"] = runner.ledger()
        return out
    if not valid_results(dev_results):
        out["status"] = "invalid-no-valid-programs"
        out["stopped_reason"] = stopped or "every dev program had post call errors"
        out["ledger_delta"] = runner.ledger()
        return out

    ranked = sorted(valid_results(dev_results),
                    key=lambda r: (-(r.get("score") or 0.0), r["program_id"]))
    best_id = ranked[0]["program_id"]
    best_program = next((c for c in programs if c["id"] == best_id), programs[0])
    out["selected_dev_program"] = {"id": best_id, "blocks": best_program["blocks"],
                                   "dev_score": ranked[0].get("score")}

    # Held-out evaluation (baseline + selected unless identical).
    heldout_targets = [programs[0]]
    if best_id != "baseline":
        heldout_targets.append(best_program)
    for program in heldout_targets:
        reason = start_batch(len(heldout_prompts))
        if reason:
            stopped = reason
            break
        try:
            heldout_results[program["id"]] = evaluate(program, heldout_prompts, heldout_post_results)
        except BudgetExceeded as exc:
            stopped = str(exc)
            break
    out["heldout"] = {pid: res for pid, res in heldout_results.items()}
    out["heldout_posts"] = {pid: [{k: p.get(k) for k in ("n", "kind", "text", "structured", "problems", "calls")}
                                   for p in posts] for pid, posts in heldout_post_results.items()}
    if heldout_results:
        base_res = heldout_results.get("baseline")
        best_res = heldout_results.get(best_id, base_res)
        both_valid = bool(base_res and best_res and base_res.get("valid") and best_res.get("valid"))
        out["heldout_result"] = {
            "baseline_score": base_res.get("score") if base_res else None,
            "selected_id": best_id,
            "selected_score": best_res.get("score") if best_res else None,
            "delta_score": (round((best_res.get("score") or 0.0) - (base_res.get("score") or 0.0), 4)
                            if both_valid else None),
            "winner": ("invalid" if not both_valid else
                       "selected" if best_id != "baseline" and base_res and best_res
                       and (best_res.get("score") or 0.0) > (base_res.get("score") or 0.0)
                       else "baseline" if best_id != "baseline" else "baseline-unchanged"),
            "note": "automated structural score only; JR's held-out blind read is still required",
        }
        if write_blind and base_res and best_res and best_id != "baseline" and both_valid:
            try:
                out["blind_read"] = write_wire_blind_packet(
                    out_dir or DEFAULT_OUT_DIR, heldout_prompts,
                    heldout_post_results.get("baseline") or [],
                    heldout_post_results.get(best_id) or [], best_id)
            except Exception as exc:
                out["blind_read_error"] = f"{type(exc).__name__}: {exc}"
    out["stopped_reason"] = stopped
    out["ledger_delta"] = runner.ledger()
    if heldout_results and out.get("heldout_result", {}).get("winner") == "invalid" \
            and not any(r.get("valid") for r in heldout_results.values()):
        out["status"] = "invalid-no-valid-programs"
    else:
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


def _finalize_live_result(result: dict, runner: LiveRunner, guard: LiveUsageGuard,
                          max_list_usd: float, max_monthly_delta_pct: float) -> dict:
    """Shared after-run bookkeeping for run_live and the single-track live path."""
    fin = guard.finish()
    after = fin["after"]
    delta_pct = fin["delta_pct"]
    ledger = runner.ledger()
    list_cost = ledger.get("list_cost_usd")
    list_cost_ok = bool(list_cost is not None and list_cost <= max_list_usd)
    monthly_delta_ok = bool(delta_pct is not None and delta_pct <= max_monthly_delta_pct)
    result.setdefault("guard", {}).update({
        "go_usage_after": after,
        "monthly_delta_pct": delta_pct,
        "monthly_delta_ok": monthly_delta_ok,
        "after_guard_reason": fin.get("after_guard_reason"),
        "ledger_delta": ledger,
        "list_cost_ok": list_cost_ok,
        "calls_started": runner.calls_started,
        "ok": bool(list_cost_ok and monthly_delta_ok and not fin.get("after_guard_reason")),
    })
    result["budget"] = {
        "calls_started": runner.calls_started,
        "ledger": ledger,
        "list_cost_usd": list_cost,
        "allowance_usd": ledger.get("allowance_usd"),
        "max_list_usd": max_list_usd,
        "monthly_delta_pct": delta_pct,
        "max_monthly_delta_pct": max_monthly_delta_pct,
    }
    return result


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
    guard = LiveUsageGuard(max_monthly_delta_pct=max_monthly_delta_pct)
    before = guard.start()
    runner = LiveRunner(max_calls=max_calls, max_list_usd=max_list_usd, workers=workers,
                        usage_guard=guard)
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
    _finalize_live_result(result, runner, guard, max_list_usd, max_monthly_delta_pct)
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
            usage_guard = LiveUsageGuard(max_monthly_delta_pct=args.max_monthly_delta_pct)
            before = usage_guard.start()
            runner = LiveRunner(max_calls=args.max_calls, max_list_usd=args.max_list_usd,
                                workers=args.workers, usage_guard=usage_guard)
            if args.track == "fact-gate":
                result = run_fact_gate_track(args.fact_fixture, live=True, runner=runner,
                                             model=model, e1_manifest_path=args.e1_manifest)
            else:
                result = run_agent_wire_track(args.wire_benchmark, args.wire_split, args.accounts,
                                              live=True, runner=runner, model=model,
                                              e1_manifest_path=args.e1_manifest, out_dir=args.out_dir)
            result["mode"] = "live"
            result["created"] = _now()
            result["guard"] = {"go_usage_before": before,
                               "max_list_usd": args.max_list_usd,
                               "max_monthly_delta_pct": args.max_monthly_delta_pct}
            _finalize_live_result(result, runner, usage_guard, args.max_list_usd,
                                  args.max_monthly_delta_pct)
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
