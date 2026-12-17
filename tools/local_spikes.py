"""Offline harness for writing-frontier Spike 7 (L3) + Spike 8 (G5/P6/L1/L2), M-5739.

Subcommands (all local, $0 cash, no paid API, no database writes):

  python3 -m tools.local_spikes status
  python3 -m tools.local_spikes extract-archived --db madden_mu2026 --out data/spikes/local_models_2026-12-17
  python3 -m tools.local_spikes decision-eval --cases tests/fixtures/local_spikes/decision_cases.jsonl \
      --backend mock
  python3 -m tools.local_spikes triage-eval --cases tests/fixtures/local_spikes/labelled_claims.json \
      --backend mock
  python3 -m tools.local_spikes embedding-eval --corpus tests/fixtures/local_spikes/embedding_corpus.json \
      --queries tests/fixtures/local_spikes/embedding_queries.json --backend mock
  python3 -m tools.local_spikes db-status --db madden_mu2026

Real local-model runs (once the PC/GPU seat is free and a local model is installed):

  python3 -m tools.local_spikes decision-eval --cases ... --backend systemone --model <local-tag>
  python3 -m tools.local_spikes triage-eval --cases ... --backend ollama_chat --model <local-tag>
  python3 -m tools.local_spikes embedding-eval --corpus ... --queries ... \
      --backend ollama --model qwen3-embedding:0.6b

`--backend mock` is a deterministic plumbing smoke only; its report is marked ``mock: true`` and
its numbers are never a model measurement.  `extract-archived` opens the named database with
``default_transaction_read_only=on`` and only SELECTs.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from newsroom import local_decision as LD  # noqa: E402
from newsroom import local_triage as LT  # noqa: E402

DEFAULT_FIXTURES = os.path.join(ROOT, "tests", "fixtures", "local_spikes")


# ------------------------------------------------------------------------------------- IO utils ---

def _read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _write_json(path: Optional[str], data: Any) -> None:
    if not path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True, default=str)
        fh.write("\n")


def _write_jsonl(path: str, rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")


def _emit(report: Dict[str, Any], *, out: Optional[str], full: bool) -> None:
    _write_json(out, report)
    shown = report if full else {k: v for k, v in report.items() if k != "cases"}
    print(json.dumps(shown, indent=2, sort_keys=True, default=str))


# ------------------------------------------------------------------------------- read-only DB ---

def connect_read_only(db: str, *, host: str = "localhost", port: int = 5432,
                      user: str = "postgres", password: str = "postgres",
                      dsn: Optional[str] = None):
    import psycopg
    if dsn is None:
        dsn = os.environ.get("DATABASE_URL") or (
            f"host={host} port={port} dbname={db} user={user} password={password} connect_timeout=5")
    conn = psycopg.connect(dsn, options="-c default_transaction_read_only=on")
    try:
        conn.read_only = True
    except Exception:  # noqa: BLE001 - the session option above is the enforcing guard
        pass
    return conn


def extract_archived(db: str = "madden_mu2026", *, conn=None) -> Dict[str, Any]:
    """Read-only extraction of archived closed-call cases and stored fact-gate claims."""
    own = conn is None
    if conn is None:
        conn = connect_read_only(db)
    decision_cases: List[Dict[str, Any]] = []
    skipped: Dict[str, int] = {"coach_pick_single_option": 0, "coach_pick_user_round": 0}
    fact_gate_claims: List[Dict[str, Any]] = []
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT h.conference_id, h.round, c.season, c.week, c.subject_name, c.team_id,
                       array_agg(h.agent_id ORDER BY h.agent_id) AS hands,
                       max(CASE WHEN h.picked THEN h.agent_id END) AS picked,
                       max(h.pick_source) FILTER (WHERE h.picked) AS pick_source
                FROM press_hands h JOIN press_conferences c ON c.id = h.conference_id
                GROUP BY 1, 2, 3, 4, 5, 6
                ORDER BY 1, 2
            """)
            hand_rows = cur.fetchall() or []
            for (conf_id, rnd, season, week, subject_name, team_id, hands,
                 picked, pick_source) in hand_rows:
                hands = list(hands or [])
                if pick_source != "AGENT" or not picked:
                    skipped["coach_pick_user_round"] += 1
                    continue
                if len(hands) < 2:
                    skipped["coach_pick_single_option"] += 1
                    continue
                state = {
                    "conference_id": conf_id, "round": rnd, "season": season, "week": week,
                    "subject_name": subject_name, "team_id": team_id, "hands": hands,
                }
                decision_cases.append(LD.build_case(
                    "coach_pick", state,
                    "Choose which raised hand the head coach should call on next at his postgame "
                    "press conference. Pick the person (the option key is the agent id), not the question.",
                    hands, picked,
                    case_id=f"coach_pick:{conf_id}:{rnd}",
                    meta={"source": f"{db}:press_hands", "conference_id": conf_id, "round": rnd,
                          "season": season, "week": week, "subject_name": subject_name,
                          "pick_source": pick_source},
                ))

            cur.execute("""
                SELECT t.id, t.conference_id, t.seq, t.agent_id, t.kind, c.season, c.week,
                       c.subject_name
                FROM press_turns t JOIN press_conferences c ON c.id = t.conference_id
                WHERE t.speaker = 'REPORTER' AND t.kind IN ('QUESTION', 'FOLLOW_UP', 'REACT')
                ORDER BY t.id
            """)
            kinds = {"QUESTION": "ASK", "FOLLOW_UP": "FOLLOW_UP", "REACT": "REACT"}
            for (turn_id, conf_id, seq, agent_id, kind, season, week, subject_name) in (cur.fetchall() or []):
                target = kinds.get(str(kind).upper())
                if not target:
                    continue
                cur.execute("""
                    SELECT speaker, kind, agent_id, left(coalesce(text, ''), 220)
                    FROM press_turns WHERE conference_id = %s AND seq < %s
                    ORDER BY seq DESC LIMIT 5
                """, (conf_id, seq))
                prior = list(reversed(cur.fetchall() or []))
                transcript = [
                    {"speaker": p[0], "kind": p[1], "agent_id": p[2], "text": p[3]}
                    for p in prior
                ]
                state = {
                    "conference_id": conf_id, "turn_id": turn_id, "seq": seq,
                    "agent_id": agent_id, "season": season, "week": week,
                    "subject_name": subject_name, "transcript": transcript,
                    "prior_turns": len(prior),
                }
                decision_cases.append(LD.build_case(
                    "reporter_action", state,
                    "Choose the reporter's next action at this press conference (ASK, FOLLOW_UP, REACT, or PASS).",
                    ["ASK", "FOLLOW_UP", "REACT", "PASS"], target,
                    case_id=f"reporter_action:{turn_id}",
                    meta={"source": f"{db}:press_turns", "conference_id": conf_id,
                          "turn_id": turn_id, "seq": seq, "season": season, "week": week,
                          "agent_id": agent_id, "recorded_kind": kind},
                ))

            cur.execute("""
                SELECT id, season, week, fact_gate_status, fact_gate
                FROM news_feed WHERE fact_gate IS NOT NULL ORDER BY id
            """)
            for (article_id, season, week, status, payload) in (cur.fetchall() or []):
                if not isinstance(payload, dict):
                    continue
                for phase, key in (("published", "claims"), ("draft_first", "claims_first")):
                    for item in payload.get(key) or []:
                        if not isinstance(item, dict):
                            continue
                        claim = str(item.get("claim") or "").strip()
                        if not claim:
                            continue
                        fact_gate_claims.append({
                            "id": f"{article_id}:{phase}:{len(fact_gate_claims) + 1}",
                            "article_id": article_id,
                            "season": season,
                            "week": week,
                            "fact_gate_status": status,
                            "phase": phase,
                            "claim": claim,
                            "evidence": str(item.get("evidence") or "").strip(),
                            "checker_verdict": str(item.get("verdict") or "CONTRADICTED").upper(),
                            "source": f"{db}:news_feed.fact_gate",
                            "note": "stored checker verdict (not hand-verified ground truth)",
                        })
    finally:
        if own:
            conn.close()
    by_source: Dict[str, int] = {}
    for c in decision_cases:
        k = f"{c['kind']}"
        by_source[k] = by_source.get(k, 0) + 1
    return {
        "db": db,
        "read_only": True,
        "decision_cases": decision_cases,
        "fact_gate_claims": fact_gate_claims,
        "summary": {
            "decision_cases": len(decision_cases),
            "decision_cases_by_kind": by_source,
            "skipped": skipped,
            "fact_gate_claims": len(fact_gate_claims),
            "fact_gate_published": sum(1 for c in fact_gate_claims if c["phase"] == "published"),
            "fact_gate_draft_first": sum(1 for c in fact_gate_claims if c["phase"] == "draft_first"),
        },
    }


# ------------------------------------------------------------------------------------ backends ---

def _make_backend(name: str, model: Optional[str], base_url: Optional[str]):
    if name == "systemone":
        if not model:
            raise SystemExit("--model is required for --backend systemone")
        return LD.SystemOneBackend(model, base_url=base_url)
    if name == "ollama_chat":
        if not model:
            raise SystemExit("--model is required for --backend ollama_chat")
        return LD.OllamaChatBackend(model, base_url=base_url)
    if name == "mock":
        return LD.MockDecisionBackend()
    raise SystemExit(f"unknown backend {name!r}")


# ------------------------------------------------------------------------------------ commands ---

def cmd_decision_eval(args) -> int:
    cases_path = args.cases or os.path.join(DEFAULT_FIXTURES, "decision_cases.jsonl")
    cases = _read_jsonl(cases_path)
    backend = _make_backend(args.backend, args.model, args.base_url)
    policy = LD.DecisionPolicy(min_confidence=float(args.min_confidence),
                               min_margin=float(args.min_margin))
    sink = LD.DecisionSink(args.sink) if args.sink else None
    report = LD.evaluate_decision_cases(cases, backend, policy=policy, sink=sink)
    report["cases_path"] = cases_path
    report["policy"] = {"min_confidence": policy.min_confidence, "min_margin": policy.min_margin,
                        "abstain_key": policy.abstain_key}
    if sink is not None:
        report["sink_summary"] = sink.summary()
        report["sink_path"] = sink.path
    if report.get("cases"):
        report["threshold_sweep"] = LD.summarize_thresholds(report["cases"])
    _emit(report, out=args.out, full=args.json)
    return 0


def cmd_triage_eval(args) -> int:
    cases_path = args.cases or os.path.join(DEFAULT_FIXTURES, "labelled_claims.json")
    cases = LT.load_labelled_claims(cases_path)
    backend = _make_backend(args.backend, args.model, args.base_url)
    policy = LD.DecisionPolicy(min_confidence=float(args.min_confidence),
                               min_margin=float(args.min_margin))
    sink = LD.DecisionSink(args.sink) if args.sink else None
    report = LT.eval_triage(cases, backend, policy=policy, sink=sink)
    report["cases_path"] = cases_path
    _emit(report, out=args.out, full=args.json)
    return 0


def cmd_embedding_eval(args) -> int:
    corpus = _read_json(args.corpus)
    queries = _read_json(args.queries)
    if isinstance(corpus, dict):
        corpus = corpus.get("corpus") or corpus.get("docs") or []
    if isinstance(queries, dict):
        queries = queries.get("queries") or []
    if args.backend == "ollama":
        model = args.model or "qwen3-embedding:0.6b"
        embed_fn = LT.ollama_embedder(model, base_url=args.base_url)
        report = LT.validate_retrieval(corpus, queries, embed_fn, model=model,
                                       top_k=args.top_k, mock=False)
    else:
        embed_fn = LT.mock_embedder(dim=args.dim)
        report = LT.validate_retrieval(corpus, queries, embed_fn, model=embed_fn.model,
                                       top_k=args.top_k, mock=True)
    report["corpus_path"] = args.corpus
    report["queries_path"] = args.queries
    _emit(report, out=args.out, full=args.json)
    return 0


def cmd_db_status(args) -> int:
    dbs = args.db or ["madden_mu2026"]
    results: Dict[str, Any] = {}
    for db in dbs:
        try:
            conn = connect_read_only(db, host=args.host, port=args.port)
            try:
                with conn.cursor() as cur:
                    report = LT.inspect_league_memory(cur, target_dim=args.target_dim)
                    cur.execute("SELECT to_regclass('public.press_conferences') IS NOT NULL, "
                                "to_regclass('public.news_feed') IS NOT NULL, "
                                "to_regclass('public.agent_loop_decisions') IS NOT NULL")
                    present = cur.fetchone() or (False, False, False)
                    report["tables"] = {"press_conferences": bool(present[0]),
                                        "news_feed": bool(present[1]),
                                        "agent_loop_decisions": bool(present[2])}
                    report["reindex_plan"] = LT.reindex_plan(report)
            finally:
                conn.close()
            results[db] = report
        except Exception as exc:  # noqa: BLE001 - report connection/db mistakes rather than crash
            results[db] = {"error": f"{type(exc).__name__}: {str(exc)[:240]}"}
    _emit({"databases": results, "mock": False}, out=args.out, full=True)
    return 0


def cmd_extract_archived(args) -> int:
    data = extract_archived(args.db, conn=None)
    out_dir = args.out
    if out_dir:
        _write_jsonl(os.path.join(out_dir, "decision_cases.jsonl"), data["decision_cases"])
        _write_jsonl(os.path.join(out_dir, "fact_gate_claims.jsonl"), data["fact_gate_claims"])
        _write_json(os.path.join(out_dir, "extract_summary.json"), {
            "db": data["db"], "read_only": data["read_only"], "summary": data["summary"],
        })
    print(json.dumps({"db": data["db"], "read_only": data["read_only"],
                      "summary": data["summary"], "out": out_dir}, indent=2, sort_keys=True))
    return 0


def _pc_lease_status() -> Dict[str, Any]:
    db_path = os.path.join(ROOT, "data", "coord", "mu_coord.db")
    if not os.path.exists(db_path):
        return {"available": False, "note": "no mu_coord db"}
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT resource_key, holder_label, purpose, acquired_at, expires_at FROM leases "
            "WHERE resource_key LIKE 'pc:%' OR resource_key LIKE 'db:%' ORDER BY acquired_at DESC")]
        con.close()
        return {"available": True, "leases": rows}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def cmd_status(args) -> int:
    import requests
    from engines.llm_provider import get_ollama_base_url
    base = get_ollama_base_url().rstrip("/")
    out: Dict[str, Any] = {"ollama_base_url": base, "model_downloads": False,
                           "paid_api": False, "pc_leases": _pc_lease_status()}
    try:
        ver = requests.get(f"{base}/api/version", timeout=3)
        out["ollama_version"] = ver.json().get("version") if ver.status_code < 400 else None
        tags = requests.get(f"{base}/api/tags", timeout=3)
        data = tags.json() if tags.status_code < 400 else {}
        out["ollama_models"] = [m.get("name") for m in (data.get("models") or [])]
    except Exception as exc:  # noqa: BLE001
        out["ollama_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    print(json.dumps(out, indent=2, sort_keys=True, default=str))
    return 0


# ---------------------------------------------------------------------------------------- main ---

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local decision / triage / embedding spike harness")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract-archived", help="read-only extract of archived press + fact-gate cases")
    p.add_argument("--db", default="madden_mu2026")
    p.add_argument("--out")
    p.set_defaults(func=cmd_extract_archived)

    for name, fn, help_text in (
        ("decision-eval", cmd_decision_eval, "evaluate a decision backend on labelled cases"),
        ("triage-eval", cmd_triage_eval, "evaluate local claim triage on labelled claims"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--cases")
        p.add_argument("--backend", choices=["mock", "systemone", "ollama_chat"], default="mock")
        p.add_argument("--model")
        p.add_argument("--base-url")
        p.add_argument("--min-confidence", type=float, default=0.0)
        p.add_argument("--min-margin", type=float, default=0.0)
        p.add_argument("--sink")
        p.add_argument("--out")
        p.add_argument("--json", action="store_true", help="print per-case rows too")
        p.set_defaults(func=fn)

    p = sub.add_parser("embedding-eval", help="validate local embedding retrieval")
    p.add_argument("--corpus", default=os.path.join(DEFAULT_FIXTURES, "embedding_corpus.json"))
    p.add_argument("--queries", default=os.path.join(DEFAULT_FIXTURES, "embedding_queries.json"))
    p.add_argument("--backend", choices=["mock", "ollama"], default="mock")
    p.add_argument("--model")
    p.add_argument("--base-url")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--dim", type=int, default=64)
    p.add_argument("--out")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_embedding_eval)

    p = sub.add_parser("db-status", help="read-only league_memory / sparse-table status")
    p.add_argument("--db", action="append")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=5432)
    p.add_argument("--target-dim", type=int, default=1024)
    p.add_argument("--out")
    p.set_defaults(func=cmd_db_status)

    p = sub.add_parser("status", help="local Ollama / PC lease read-only status")
    p.set_defaults(func=cmd_status)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
