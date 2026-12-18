"""Local fact-triage advisory prefilter and embedding retrieval validation (Spike 8 / G5, P6, L1, L2; M-5739).

Two local, $0-cash checks on the fact gate and league memory:

1. **Advisory claim triage (G5/P6/L2).**  A small local decision model (``/v1/systemone`` or a
   compatible Ollama chat model, through :mod:`newsroom.local_decision`) reads one claim and its
   evidence quote and returns ``CONTRADICTED`` / ``CLEAR`` / abstain.  It is an *advisory prefilter*:
   it never drops a claim and the Go fact gate (``newsroom/fact_gate.py``) remains the authority.
   The output payload carries ``advisory: True`` and ``gate_authoritative: True``, and the helper
   ``order_for_gate`` only reorders claims (flagged first) for a focused review — all inputs are
   returned.  ``eval_triage`` reports precision, recall (on decided claims and end-to-end), and
   abstain rate against labelled claims (``tests/fixtures/local_spikes/labelled_claims.json`` is
   the eight hand-verified claims of ``docs/reference/FACT_GATE_FLAG_TRIAGE_2026-11-13.md``).

2. **Local embedding retrieval validation (L1/G5).**  The repository default is local Ollama
   ``qwen3-embedding:0.6b`` (``newsroom/local_embeddings.py``, ``newsroom/league_memory.py``).
   ``validate_retrieval`` embeds a supplied memory corpus and known-callback queries with any
   injectable embedder and reports recall@k / hit@1 / MRR, dimension consistency and embedding
   latency.  ``inspect_league_memory`` is a read-only report of the stored ``league_memory`` model
   and dimension distribution (legacy other-dimension rows stay invisible under the query-dimension
   filter until re-embedded) with no writes; ``ollama_embedder`` wires the live local backend and
   fails closed with ``LocalEmbeddingError`` when the model is not installed.

No paid API, no key, no database writes and no production flag change live here.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from newsroom.local_decision import (
    DecisionOption,
    DecisionPolicy,
    DecisionResult,
    MockDecisionBackend,
    TRIAGE_BARS,
)

LABEL_CONTRADICTED = "CONTRADICTED"
LABEL_CLEAR = "CLEAR"
LABEL_ABSTAIN = "ABSTAIN"
TRIAGE_LABELS = (LABEL_CONTRADICTED, LABEL_CLEAR)

TRIAGE_INSTRUCTIONS = (
    "Decide whether the CLAIM contradicts the EVIDENCE QUOTE the writer had. "
    "CONTRADICTED means the evidence states something different for the same thing, or the claim "
    "attaches a statistic, record, award, status word, team or role to a person or team the "
    "evidence does not mention (an invented person with a stat line, quote 'not in evidence'). "
    "CLEAR means the evidence states the claim OR simply does not mention it: absence alone "
    "(UNSUPPORTED) is never a contradiction. Choose the abstain option when the claim or quote is "
    "too ambiguous to decide."
)

_TRIAGE_OPTIONS = [
    DecisionOption(
        key=LABEL_CONTRADICTED,
        label="contradicted",
        description=(
            "The evidence positively states a different value/fact for the same subject, or the "
            "claim attaches a stat/record/award/status/team/role to a person or team the evidence "
            "does not mention."
        ),
    ),
    DecisionOption(
        key=LABEL_CLEAR,
        label="clear",
        description=(
            "The evidence states the claim, or does not mention it at all (an unsupported claim is "
            "not a contradiction)."
        ),
    ),
]


@dataclass
class TriageResult:
    """One advisory claim-triage outcome (``label`` is CONTRADICTED, CLEAR or ABSTAIN)."""

    claim: str
    label: str
    source: str
    confidence: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    latency_ms: float = 0.0
    model: str = ""
    backend: str = ""
    error: Optional[str] = None
    usage: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "claim": self.claim,
            "label": self.label,
            "source": self.source,
            "confidence": None if self.confidence is None else round(float(self.confidence), 6),
            "probabilities": {str(k): round(float(v), 6) for k, v in self.probabilities.items()},
            "latency_ms": round(float(self.latency_ms or 0.0), 3),
            "model": self.model,
            "backend": self.backend,
            "error": self.error,
            "usage": dict(self.usage or {}),
        }


class LocalClaimTriage:
    """Advisory local claim triage over a local decision backend; never a gate replacement."""

    def __init__(self, backend: Any, *, policy: Optional[DecisionPolicy] = None, sink: Any = None):
        self.backend = backend
        self.policy = policy or DecisionPolicy()
        self.sink = sink

    def triage_claim(self, claim: str, evidence_quote: str = "",
                     context: Optional[str] = None) -> TriageResult:
        claim_text = str(claim or "").strip()
        quote_text = str(evidence_quote or "").strip() or "not in evidence"
        state = f"CLAIM: {claim_text}\nEVIDENCE QUOTE: {quote_text}"
        if context:
            state += f"\nCONTEXT: {context}"
        result: DecisionResult = self.backend.decide(state, TRIAGE_INSTRUCTIONS, _TRIAGE_OPTIONS,
                                                     self.policy)
        if result.abstained:
            label = LABEL_ABSTAIN
            source = result.source
        else:
            label = result.choice if result.choice in TRIAGE_LABELS else LABEL_ABSTAIN
            source = "DECISION_MODEL" if label in TRIAGE_LABELS else "INVALID"
        out = TriageResult(
            claim=claim_text,
            label=label,
            source=source,
            confidence=result.confidence,
            probabilities=dict(result.probabilities or {}),
            latency_ms=result.latency_ms,
            model=result.model,
            backend=result.backend,
            error=result.error,
            usage=dict(result.usage or {}),
        )
        if self.sink is not None:
            row = out.as_dict()
            row["kind"] = "claim_triage"
            row["metadata"] = {"evidence_quote": quote_text[:240]}
            self._record_on_sink(row)
        return out

    def _record_on_sink(self, row: Dict[str, Any]) -> None:
        sink = self.sink
        if sink is None:
            return
        if not hasattr(sink, "rows"):
            return
        sink.rows.append(row)
        path = getattr(sink, "path", None)
        if path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
            except OSError as exc:
                print(f"[local_triage] could not append sink {path}: {exc}", flush=True)

    def triage_claims(self, claims: Iterable[Any], evidence: str = "") -> Dict[str, Any]:
        """Triage a list of claims (stored fact_gate dicts or bare strings).

        Advisory only: every input claim appears in the result (``flagged`` or ``deferred``),
        ``dropped`` is always 0 and ``gate_authoritative`` is True.
        """
        items = list(claims or [])
        results: List[TriageResult] = []
        pairs: List[Tuple[Any, TriageResult]] = []
        for item in items:
            if isinstance(item, dict):
                text = str(item.get("claim") or item.get("text") or "").strip()
                quote = str(item.get("evidence") or "").strip()
            else:
                text = str(item or "").strip()
                quote = str(evidence or "").strip()
            res = self.triage_claim(text, quote)
            results.append(res)
            pairs.append((item, res))
        counts = {
            LABEL_CONTRADICTED: sum(1 for r in results if r.label == LABEL_CONTRADICTED),
            LABEL_CLEAR: sum(1 for r in results if r.label == LABEL_CLEAR),
            LABEL_ABSTAIN: sum(1 for r in results if r.label == LABEL_ABSTAIN),
        }
        flagged = [r.as_dict() for r in results if r.label == LABEL_CONTRADICTED]
        deferred = [r.as_dict() for r in results if r.label != LABEL_CONTRADICTED]
        return {
            "advisory": True,
            "gate_authoritative": True,
            "model": getattr(self.backend, "model", ""),
            "backend": getattr(self.backend, "backend_name", type(self.backend).__name__),
            "input_count": len(items),
            "output_count": len(results),
            "dropped": 0,
            "counts": counts,
            "flagged": flagged,
            "deferred": deferred,
            "results": [r.as_dict() for r in results],
            "order": [res.label for _, res in pairs],
            "note": ("Advisory prefilter only: every claim is kept and the Go fact gate "
                     "remains the authority; never filter claims on this output."),
        }


def order_for_gate(claims: Sequence[Any], results: Sequence[TriageResult]) -> List[Any]:
    """Reorder claims so locally flagged ones are reviewed first — never drops or adds a claim."""
    rows = list(claims or [])
    if len(results) != len(rows):
        raise ValueError("results must align one-to-one with claims")
    rank = {LABEL_CONTRADICTED: 0, LABEL_ABSTAIN: 1, LABEL_CLEAR: 2}
    indexed = list(enumerate(rows))
    indexed.sort(key=lambda pair: (rank.get(results[pair[0]].label, 3), pair[0]))
    return [row for _, row in indexed]


# ------------------------------------------------------------------------------------------ eval ---

def load_labelled_claims(path: str, *, allow_checker_verdict: bool = False) -> List[Dict[str, Any]]:
    """Load labelled claims from JSON (list or {"claims"/"cases"}) or JSONL.

    Hand-verified files use ``verdict`` (or ``label``).  The archived stored-claims extract has
    ``checker_verdict`` (the checker's own verdict, not ground truth) and is mapped only when
    ``allow_checker_verdict=True`` (CLI ``--checker-agreement``).  Raises ``ValueError`` when no
    usable row remains instead of returning an empty evaluation.
    """
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    data: Any
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        rows: List[Any] = []
        for lineno, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as line_exc:
                raise ValueError(f"{path}:{lineno}: not valid JSON or JSONL: {line_exc}") from line_exc
        data = rows
    if isinstance(data, dict):
        data = data.get("claims") or data.get("cases") or []
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a JSON list/object or JSONL rows")
    out: List[Dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        raw = item.get("verdict") or item.get("label")
        label_source = "verdict"
        if not raw and allow_checker_verdict:
            raw = item.get("checker_verdict")
            label_source = "checker_verdict"
        verdict = str(raw or "").strip().upper()
        if verdict not in ("CONTRADICTED", "CLEAR", "SUPPORTED", "NOT_CONTRADICTED"):
            continue
        row = {
            **item,
            "verdict": LABEL_CONTRADICTED if verdict == "CONTRADICTED" else LABEL_CLEAR,
            "label_source": label_source,
        }
        if label_source == "checker_verdict":
            row["note"] = ("stored checker verdict agreement proxy, not hand-verified ground truth "
                           "(checker_verdict mapped via --checker-agreement)")
        out.append(row)
    if not out:
        hint = "" if allow_checker_verdict else (
            "; pass allow_checker_verdict=True / --checker-agreement to map checker_verdict rows")
        raise ValueError(f"{path}: no usable labelled claims found{hint}")
    return out


def eval_triage(cases: Iterable[Dict[str, Any]], backend: Any, *,
                policy: Optional[DecisionPolicy] = None, sink: Any = None) -> Dict[str, Any]:
    """Measure an advisory triage backend on labelled claims (verdict CONTRADICTED / CLEAR)."""
    triage = LocalClaimTriage(backend, policy=policy, sink=sink)
    rows: List[Dict[str, Any]] = []
    for index, case in enumerate(cases or []):
        claim = str(case.get("claim") or "").strip()
        quote = str(case.get("evidence") or case.get("evidence_quote") or "").strip()
        truth = str(case.get("verdict") or "").strip().upper()
        truth = LABEL_CONTRADICTED if truth == "CONTRADICTED" else LABEL_CLEAR
        res = triage.triage_claim(claim, quote)
        rows.append({
            "id": case.get("id") or f"claim-{index + 1}",
            "truth": truth,
            "label": res.label,
            "source": res.source,
            "confidence": res.confidence,
            "latency_ms": res.latency_ms,
            "error": res.error,
            "meta": {k: v for k, v in case.items() if k not in ("claim", "evidence", "evidence_quote")},
        })
    metrics = _triage_metrics(rows)
    metrics["cases"] = rows
    metrics["baselines"] = _triage_baselines(metrics)
    metrics["bars"] = _triage_bars_result(metrics)
    metrics["backend"] = getattr(backend, "backend_name", type(backend).__name__)
    metrics["model"] = getattr(backend, "model", "")
    metrics["mock"] = isinstance(backend, MockDecisionBackend)
    if metrics["mock"]:
        metrics["note"] = ("deterministic mock backend: plumbing smoke only, not a model "
                           "measurement; do not cite metrics as model quality")
    return metrics


def _triage_baselines(metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Trivial constant baselines on the same labelled set (always CONTRADICTED / always CLEAR)."""
    pos = int(metrics.get("positives") or 0)
    neg = int(metrics.get("negatives") or 0)
    n = pos + neg
    if not n:
        return {}
    return {
        "always_contradicted": {
            "n": n,
            "tp": pos,
            "fp": neg,
            "fn": 0,
            "tn": 0,
            "precision_on_flagged": round(pos / (pos + neg), 4),
            "recall_end_to_end": 1.0,
            "specificity_on_decided": 0.0,
            "passed_bars": False,
        },
        "always_clear": {
            "n": n,
            "tp": 0,
            "fp": 0,
            "fn": pos,
            "tn": neg,
            "precision_on_flagged": None,
            "recall_end_to_end": 0.0,
            "specificity_on_decided": 1.0,
            "passed_bars": False,
        },
    }


def _triage_bars_result(metrics: Dict[str, Any]) -> Dict[str, Any]:
    checks = {
        f"recall_end_to_end>={TRIAGE_BARS['min_recall_end_to_end']}":
            metrics.get("recall_end_to_end") is not None
            and float(metrics["recall_end_to_end"]) >= float(TRIAGE_BARS["min_recall_end_to_end"]),
        f"precision_on_flagged>={TRIAGE_BARS['min_precision_on_flagged']}":
            metrics.get("precision_on_flagged") is not None
            and float(metrics["precision_on_flagged"]) >= float(TRIAGE_BARS["min_precision_on_flagged"]),
        f"specificity_on_decided>={TRIAGE_BARS['min_specificity_on_decided']}":
            metrics.get("specificity_on_decided") is not None
            and float(metrics["specificity_on_decided"]) >= float(TRIAGE_BARS["min_specificity_on_decided"]),
    }
    failed = [name for name, ok in checks.items() if not ok]
    return {
        "passed": not failed,
        "checks": checks,
        "failed": failed,
        "coded": dict(TRIAGE_BARS),
        "note": ("bars require specificity so an always-CONTRADICTED backend fails even with "
                 "recall 1.0"),
    }


def _triage_metrics(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    pos = [r for r in rows if r["truth"] == LABEL_CONTRADICTED]
    neg = [r for r in rows if r["truth"] == LABEL_CLEAR]
    tp = [r for r in pos if r["label"] == LABEL_CONTRADICTED]
    fn = [r for r in pos if r["label"] == LABEL_CLEAR]
    abstain_pos = [r for r in pos if r["label"] == LABEL_ABSTAIN]
    fp = [r for r in neg if r["label"] == LABEL_CONTRADICTED]
    tn = [r for r in neg if r["label"] == LABEL_CLEAR]
    abstain_neg = [r for r in neg if r["label"] == LABEL_ABSTAIN]
    decided_pos = len(tp) + len(fn)
    total = len(rows)
    abstains = len(abstain_pos) + len(abstain_neg)
    lats = [float(r.get("latency_ms") or 0.0) for r in rows]
    return {
        "n": total,
        "positives": len(pos),
        "negatives": len(neg),
        "tp": len(tp),
        "fn": len(fn),
        "abstain_pos": len(abstain_pos),
        "fp": len(fp),
        "tn": len(tn),
        "abstain_neg": len(abstain_neg),
        "precision_on_flagged": round(len(tp) / (len(tp) + len(fp)), 4) if (tp or fp) else None,
        "recall_on_decided": round(len(tp) / decided_pos, 4) if decided_pos else None,
        "recall_end_to_end": round(len(tp) / len(pos), 4) if pos else None,
        "false_negative_rate_on_decided": round(len(fn) / decided_pos, 4) if decided_pos else None,
        "specificity_on_decided": round(len(tn) / (len(tn) + len(fp)), 4) if (tn or fp) else None,
        "coverage": round((total - abstains) / total, 4) if total else 0.0,
        "abstain_rate": round(abstains / total, 4) if total else 0.0,
        "latency_ms": _latency_stats(lats),
    }


def _latency_stats(values: Sequence[float]) -> Dict[str, Optional[float]]:
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(float(v)))
    if not vals:
        return {"mean": None, "p50": None, "p95": None, "max": None}
    def pct(p: float) -> float:
        idx = min(len(vals) - 1, max(0, int(math.ceil(p * len(vals))) - 1))
        return vals[idx]
    return {"mean": round(statistics.fmean(vals), 3), "p50": round(pct(0.5), 3),
            "p95": round(pct(0.95), 3), "max": round(vals[-1], 3)}


# ---------------------------------------------------------------------------------- embeddings ---

EmbedFn = Callable[[List[str]], List[List[float]]]


def ollama_embedder(model: str, *, base_url: Optional[str] = None,
                    timeout: Optional[float] = None) -> EmbedFn:
    """Live local Ollama embedder (``newsroom.local_embeddings.embed_texts``); keyless and $0.

    Never downloads a model; a missing model or unreachable server raises ``LocalEmbeddingError``.
    The base URL and model tag are validated loopback/local-only when the embedder is built.
    """
    from newsroom import local_embeddings

    local_embeddings._base_url(base_url)
    local_embeddings.validate_local_model(model)

    def embed(texts: List[str]) -> List[List[float]]:
        return local_embeddings.embed_texts(list(texts), model=model, base_url=base_url,
                                            timeout=timeout)

    embed.model = model  # type: ignore[attr-defined]
    return embed


def mock_embedder(dim: int = 64) -> EmbedFn:
    """Deterministic hashed bag-of-words vector for offline plumbing tests (NOT a model)."""
    import hashlib

    def embed(texts: List[str]) -> List[List[float]]:
        vectors: List[List[float]] = []
        for text in texts:
            vec = [0.0] * dim
            tokens = re.findall(r"[a-z0-9']+", str(text or "").lower())
            for token in tokens:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                bucket = int.from_bytes(digest[:4], "big") % dim
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vec[bucket] += sign
            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 0:
                vec = [v / norm for v in vec]
            vectors.append(vec)
        return vectors

    embed.model = f"mock-hash-{dim}"  # type: ignore[attr-defined]
    return embed


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def _checked_vector(raw: Any, label: str) -> List[float]:
    """Return a finite, non-zero vector as floats, or raise ValueError."""
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError(f"{label} must be a non-empty vector")
    out: List[float] = []
    for value in raw:
        if isinstance(value, bool):
            raise ValueError(f"{label} must contain finite numbers")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{label} must contain finite numbers") from exc
        if not math.isfinite(number):
            raise ValueError(f"{label} must contain finite numbers")
        out.append(number)
    if math.sqrt(sum(v * v for v in out)) <= 0:
        raise ValueError(f"{label} must have a non-zero norm")
    return out


def validate_retrieval(
    corpus: Sequence[Dict[str, Any]],
    queries: Sequence[Dict[str, Any]],
    embed_fn: EmbedFn,
    *,
    model: str = "",
    top_k: int = 5,
    mock: bool = False,
) -> Dict[str, Any]:
    """Validate local-embedding retrieval on a labelled corpus + known-callback queries.

    Each corpus row: ``{"id", "text", optional "team_ids", "seasons"}``.  Each query:
    ``{"query", "expected": [ids], optional "team_ids"/"team", "seasons", "id"}``.  Reports
    recall@k (mean share of expected ids in top k), hit@1, MRR, dimension consistency and
    embedding/ranking latency.  No database writes.  Zero/NaN vectors, duplicate expected ids,
    and expected ids missing from the corpus are rejected rather than scored.
    """
    docs = [row for row in (corpus or []) if isinstance(row, dict)]
    qs = [row for row in (queries or []) if isinstance(row, dict)]
    if not docs:
        raise ValueError("validate_retrieval needs a non-empty corpus")
    if not qs:
        raise ValueError("validate_retrieval needs at least one query")
    doc_ids = {str(d.get("id")) for d in docs}
    texts = [str(d.get("text") or "") for d in docs]
    started = time.perf_counter()
    raw_doc_vecs = embed_fn(texts)
    corpus_ms = (time.perf_counter() - started) * 1000.0
    if len(raw_doc_vecs) != len(docs):
        raise ValueError("embedder returned a different number of vectors than corpus rows")
    doc_vecs = [_checked_vector(v, f"corpus vector {i}") for i, v in enumerate(raw_doc_vecs)]
    dims = {len(v) for v in doc_vecs}
    if len(dims) != 1 or 0 in dims:
        raise ValueError(f"embedder returned inconsistent/empty dimensions: {sorted(dims)}")
    dim = dims.pop()
    rows: List[Dict[str, Any]] = []
    query_ms: List[float] = []
    rank_ms: List[float] = []
    recalls: List[float] = []
    hits1: List[float] = []
    reciprocal_ranks: List[float] = []
    for q in qs:
        qtext = str(q.get("query") or "").strip()
        if not qtext:
            raise ValueError("every query needs text")
        t0 = time.perf_counter()
        raw_qvec = embed_fn([qtext])[0]
        query_ms.append((time.perf_counter() - t0) * 1000.0)
        qvec = _checked_vector(raw_qvec, "query vector")
        if len(qvec) != dim:
            raise ValueError(f"query embedding dim {len(qvec)} != corpus dim {dim}")
        candidates = list(range(len(docs)))
        teams = q.get("team_ids")
        if isinstance(teams, str):
            teams = [teams]
        if teams:
            wanted = {str(t).upper() for t in teams}
            candidates = [i for i in candidates
                          if wanted & {str(t).upper() for t in (docs[i].get("team_ids") or [])}]
        seasons = q.get("seasons")
        if seasons:
            wanted_s = {int(s) for s in seasons}
            candidates = [i for i in candidates
                          if docs[i].get("season") in wanted_s or
                          (docs[i].get("seasons") and wanted_s & {int(s) for s in docs[i]["seasons"]})]
        t1 = time.perf_counter()
        scored = sorted(((cosine_similarity(qvec, doc_vecs[i]), i) for i in candidates),
                        key=lambda pair: (-pair[0], str(docs[pair[1]].get("id"))))
        top = scored[: max(1, int(top_k))]
        rank_ms.append((time.perf_counter() - t1) * 1000.0)
        top_ids = [str(docs[i].get("id")) for _, i in top]
        expected = list(dict.fromkeys(str(x) for x in (q.get("expected") or [])))
        if expected:
            missing = [x for x in expected if x not in doc_ids]
            if missing:
                raise ValueError(f"query expected ids not in corpus: {missing}")
        found = [x for x in expected if x in top_ids]
        recall = len(found) / len(expected) if expected else None
        hit1 = 1.0 if (expected and top_ids and top_ids[0] in expected) else 0.0 if expected else None
        rr = 0.0
        for rank, tid in enumerate(top_ids, 1):
            if tid in expected:
                rr = 1.0 / rank
                break
        if expected:
            recalls.append(recall or 0.0)
            hits1.append(hit1 or 0.0)
            reciprocal_ranks.append(rr)
        rows.append({
            "id": q.get("id") or qtext[:40],
            "query": qtext,
            "expected": expected,
            "top_k": top_ids,
            "scores": [round(score, 4) for score, _ in top],
            "recall_at_k": None if recall is None else round(recall, 4),
            "hit_at_1": hit1,
            "reciprocal_rank": round(rr, 4),
            "candidates": len(candidates),
        })
    n_labelled = len(recalls)
    return {
        "model": model or getattr(embed_fn, "model", ""),
        "mock": bool(mock or str(model or getattr(embed_fn, "model", "")).startswith("mock")),
        "dimension": dim,
        "corpus_size": len(docs),
        "top_k": int(top_k),
        "queries": len(rows),
        "labelled_queries": n_labelled,
        "recall_at_k": round(statistics.fmean(recalls), 4) if recalls else None,
        "hit_at_1": round(statistics.fmean(hits1), 4) if hits1 else None,
        "mrr": round(statistics.fmean(reciprocal_ranks), 4) if reciprocal_ranks else None,
        "embed_ms": {"corpus_batch": round(corpus_ms, 3),
                     "query_mean": round(statistics.fmean(query_ms), 3) if query_ms else None},
        "rank_ms_mean": round(statistics.fmean(rank_ms), 3) if rank_ms else None,
        "cost_usd": 0.0,
        "rows": rows,
        "note": ("deterministic mock embedder: plumbing smoke only, not retrieval quality"
                 if bool(mock or str(model or getattr(embed_fn, 'model', '')).startswith('mock'))
                 else "local Ollama embeddings; $0 cash, no paid API"),
    }


def dimension_filter_report(rows: Sequence[Dict[str, Any]], target_dim: int = 1024) -> Dict[str, Any]:
    """Classify stored league_memory rows as visible/hidden under the query-dimension filter.

    Mirrors ``league_memory.search_league_memory``: a row is visible only when its embedding
    dimension equals the query dimension (``target_dim``).  Legacy other-dimension rows stay
    invisible until re-embedded.
    """
    visible = 0
    hidden = 0
    by_model: Dict[str, int] = {}
    dims: Dict[int, int] = {}
    for row in rows or []:
        model = str(row.get("model") or "unknown")
        by_model[model] = by_model.get(model, 0) + 1
        try:
            dim = int(row.get("dim") or 0)
        except (TypeError, ValueError):
            dim = 0
        dims[dim] = dims.get(dim, 0) + 1
        if dim == int(target_dim):
            visible += 1
        else:
            hidden += 1
    return {
        "target_dim": int(target_dim),
        "total_rows": visible + hidden,
        "visible_rows": visible,
        "legacy_or_hidden_rows": hidden,
        "by_dim": {str(k): v for k, v in sorted(dims.items())},
        "by_model": dict(sorted(by_model.items())),
    }


def inspect_league_memory(cur: Any, target_dim: int = 1024) -> Dict[str, Any]:
    """Read-only report of the stored ``league_memory`` model and dimension distribution.

    ``cur`` is a psycopg cursor (or a fake with execute/fetchall).  Only SELECT queries run; no
    writes and no embedding calls.  ``target_dim`` defaults to qwen3-embedding:0.6b's 1024.
    """
    cur.execute("SELECT model, coalesce(array_length(embedding, 1), 0) AS dim, count(*) "
                "FROM league_memory GROUP BY 1, 2 ORDER BY 1, 2")
    rows = cur.fetchall() or []
    normalised: List[Dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            model, dim, count = row.get("model"), row.get("dim"), row.get("count")
        else:
            model, dim, count = row[0], row[1], row[2]
        normalised.append({"model": model, "dim": dim, "count": count, "n": count})
    report = dimension_filter_report(
        [{"model": r["model"], "dim": r["dim"]} for r in normalised
        for _ in range(int(r["count"] or 0))],
        target_dim=target_dim,
    )
    report["present"] = True
    report["read_only"] = True
    report["cost_usd"] = 0.0
    report["reindex_batches_50"] = math.ceil(report["total_rows"] / 50) if report["total_rows"] else 0
    report["note"] = ("read-only inspection; re-indexing is an explicit operator run of "
                      "`python3 -m newsroom.league_memory index --model ... --commit` on the target DB")
    return report


def reindex_plan(report: Dict[str, Any], batch_size: int = 50) -> Dict[str, Any]:
    """Sizing for a local re-index from an ``inspect_league_memory`` report (no writes)."""
    total = int(report.get("total_rows") or 0)
    legacy = int(report.get("legacy_or_hidden_rows") or 0)
    b = max(1, int(batch_size))
    return {
        "total_rows": total,
        "legacy_or_hidden_rows": legacy,
        "rows_to_reembed": total,
        "batch_size": b,
        "estimated_batches": math.ceil(total / b) if total else 0,
        "legacy_rows_to_replace": legacy,
        "cost_usd": 0.0,
        "note": "estimate only; `--dry-run` then `--commit` are separate operator steps",
    }
