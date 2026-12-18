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
from newsroom import local_http as LH  # noqa: E402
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

def _conn_conninfo(db: str, *, host: str, port: int, user: str, password: str,
                   dsn: Optional[str] = None) -> str:
    """Build the connection string: an explicit db name always wins over DATABASE_URL.

    DATABASE_URL (or an explicit dsn) supplies host/credentials, but ``dbname`` is always
    overridden with ``db`` so the report cannot name a database it did not open.
    """
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    base = dsn if dsn is not None else os.environ.get("DATABASE_URL")
    if base:
        params = conninfo_to_dict(base)
        params["dbname"] = db
        return make_conninfo(**params)
    return (f"host={host} port={port} dbname={db} user={user} password={password} "
            f"connect_timeout=5")


def _actual_database(conn: Any) -> Optional[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        row = cur.fetchone()
    if row is None:
        return None
    return str(row[0])


def connect_read_only(db: str, *, host: str = "localhost", port: int = 5432,
                      user: str = "postgres", password: str = "postgres",
                      dsn: Optional[str] = None):
    import psycopg

    conninfo = _conn_conninfo(db, host=host, port=port, user=user, password=password, dsn=dsn)
    conn = psycopg.connect(conninfo, options="-c default_transaction_read_only=on")
    try:
        conn.read_only = True
    except Exception:  # noqa: BLE001 - the session option above is the enforcing guard
        pass
    try:
        actual = _actual_database(conn)
    except Exception:
        conn.close()
        raise
    if actual is not None and actual != db:
        conn.close()
        raise RuntimeError(f"connected database {actual!r} did not match requested {db!r}")
    return conn


def _is_picked(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("t", "true", "1", "yes")
    return bool(value)


def _follow_ups_in_a_row(transcript: List[Dict[str, Any]]) -> int:
    """Consecutive FOLLOW_UP reporter turns ending at the question the last answer replied to."""
    answer = None
    for turn in reversed(transcript):
        if turn.get("speaker") == "SUBJECT" and str(turn.get("kind") or "").upper() in (
                "ANSWER", "NO_COMMENT"):
            answer = turn
            break
    if answer is None:
        return 0
    reply_to = answer.get("reply_to")
    question_index = None
    for idx, turn in enumerate(transcript):
        if turn.get("id") == reply_to or turn.get("turn_id") == reply_to:
            question_index = idx
            break
    if question_index is None:
        return 0
    count = 0
    for turn in reversed(transcript[:question_index + 1]):
        if turn.get("speaker") != "REPORTER":
            continue
        if str(turn.get("kind") or "").upper() == "FOLLOW_UP":
            count += 1
        else:
            break
    return count


def extract_archived(db: str = "madden_mu2026", *, conn=None) -> Dict[str, Any]:
    """Read-only extraction of archived closed-call cases and stored fact-gate claims.

    Closed-call cases are built through the adapters' own state and option builders from stored
    attendee/hand data.  Off-record turns (``on_record = FALSE``) and non-AGENT reporter turns
    are excluded from targets and prior transcripts; only CLOSED conferences are read.  The
    database actually connected is verified against ``db`` and recorded in the output.
    """
    own = conn is None
    if conn is None:
        conn = connect_read_only(db)
    decision_cases: List[Dict[str, Any]] = []
    skipped: Dict[str, int] = {"coach_pick_single_option": 0, "coach_pick_user_round": 0}
    fact_gate_claims: List[Dict[str, Any]] = []
    try:
        actual_db = _actual_database(conn)
        if actual_db is not None and actual_db != db:
            raise RuntimeError(f"connected database {actual_db!r} did not match requested {db!r}")
        db_name = actual_db or db
        with conn.cursor() as cur:
            cur.execute("""
                SELECT h.conference_id, h.round, h.agent_id, h.picked, h.pick_source,
                       c.season, c.week, c.subject_name, c.team_id, c.subject_id,
                       pa.person_key, pa.role, pa.pool_tier,
                       COALESCE(am.display_name, pa.agent_id, h.agent_id) AS display_name,
                       COALESCE(am.handle, '@' || COALESCE(pa.agent_id, h.agent_id)) AS handle
                FROM press_hands h
                JOIN press_conferences c ON c.id = h.conference_id
                LEFT JOIN press_attendees pa
                       ON pa.conference_id = h.conference_id AND pa.agent_id = h.agent_id
                LEFT JOIN agent_memories am ON am.agent_id = h.agent_id
                WHERE c.status = 'CLOSED'
                ORDER BY h.conference_id, h.round, h.agent_id
            """)
            hand_rows = cur.fetchall() or []
            grouped: Dict[Any, Dict[int, List[Any]]] = {}
            conf_meta: Dict[Any, Dict[str, Any]] = {}
            for row in hand_rows:
                (conf_id, rnd, agent_id, picked, pick_source, season, week, subject_name,
                 team_id, subject_id, person_key, role, pool_tier, display_name, handle) = row
                grouped.setdefault(conf_id, {}).setdefault(int(rnd), []).append(row)
                conf_meta[conf_id] = {
                    "season": season, "week": week, "subject_name": subject_name,
                    "team_id": team_id, "subject_id": subject_id,
                }
            for conf_id in sorted(grouped, key=lambda x: str(x)):
                meta = conf_meta[conf_id]
                picks: Dict[str, int] = {}
                hand_counts: Dict[str, int] = {}
                for rnd in sorted(grouped[conf_id]):
                    rows = grouped[conf_id][rnd]
                    hands: List[Dict[str, Any]] = []
                    picked_agent = None
                    pick_source = None
                    for (row_conf, row_rnd, agent_id, picked, source, season, week,
                         subject_name, team_id, subject_id, person_key, role, pool_tier,
                         display_name, handle) in rows:
                        hands.append({
                            "agent_id": agent_id,
                            "person_key": person_key or agent_id,
                            "role": role or "NATIONAL",
                            "pool_tier": pool_tier,
                            "display_name": display_name or agent_id,
                            "handle": handle or "",
                            "follow_up": False,
                            "picked_so_far": int(picks.get(agent_id, 0)),
                        })
                        if _is_picked(picked):
                            picked_agent = agent_id
                            pick_source = source
                    if pick_source != "AGENT" or not picked_agent:
                        skipped["coach_pick_user_round"] += 1
                    elif len(hands) < 2:
                        skipped["coach_pick_single_option"] += 1
                    else:
                        subject = {
                            "id": meta["subject_id"],
                            "name": meta["subject_name"],
                            "team_id": meta["team_id"],
                        }
                        state = {
                            "conference_id": conf_id, "round": rnd,
                            "season": meta["season"], "week": meta["week"],
                            "subject": subject, "sheet": {}, "hands": hands,
                            "picks": dict(picks), "hand_counts": dict(hand_counts),
                            "last_answer": None, "last_asker": None,
                            "questions_asked": 0, "follow_ups_in_a_row": 0,
                            "passes_in_a_row": {}, "done": [], "skip_history": {},
                            "controller": "AGENT",
                        }
                        opts = LD._handout_options(hands)
                        state_text = LD.coach_pick_state(subject, hands, state)
                        decision_cases.append(LD.build_case(
                            "coach_pick", state_text, LD.COACH_PICK_INSTRUCTIONS, opts,
                            picked_agent,
                            case_id=f"coach_pick:{conf_id}:{rnd}",
                            meta={"source": f"{db_name}:press_hands", "conference_id": conf_id,
                                  "round": rnd, "season": meta["season"],
                                  "week": meta["week"], "subject_name": meta["subject_name"],
                                  "pick_source": pick_source},
                        ))
                    for agent_id in (h["agent_id"] for h in hands):
                        hand_counts[agent_id] = hand_counts.get(agent_id, 0) + 1
                    if picked_agent:
                        picks[picked_agent] = picks.get(picked_agent, 0) + 1

            cur.execute("""
                SELECT t.id, t.conference_id, t.seq, t.agent_id, t.kind, t.reply_to,
                       c.season, c.week, c.subject_name, c.team_id, c.subject_id,
                       pa.person_key, pa.role, pa.pool_tier,
                       COALESCE(am.display_name, pa.agent_id, t.agent_id) AS display_name,
                       COALESCE(am.handle, '@' || COALESCE(pa.agent_id, t.agent_id)) AS handle
                FROM press_turns t
                JOIN press_conferences c ON c.id = t.conference_id
                LEFT JOIN press_attendees pa
                       ON pa.conference_id = t.conference_id AND pa.agent_id = t.agent_id
                LEFT JOIN agent_memories am ON am.agent_id = t.agent_id
                WHERE t.speaker = 'REPORTER'
                  AND t.kind IN ('QUESTION', 'FOLLOW_UP', 'REACT')
                  AND t.on_record = TRUE
                  AND t.source = 'AGENT'
                  AND c.status = 'CLOSED'
                ORDER BY t.id
            """)
            kinds = {"QUESTION": "ASK", "FOLLOW_UP": "FOLLOW_UP", "REACT": "REACT"}
            for (turn_id, conf_id, seq, agent_id, kind, reply_to, season, week, subject_name,
                 team_id, subject_id, person_key, role, pool_tier, display_name, handle) in (
                    cur.fetchall() or []):
                target = kinds.get(str(kind).upper())
                if not target:
                    continue
                cur.execute("""
                    SELECT id, speaker, kind, agent_id, reply_to, left(coalesce(text, ''), 220), source
                    FROM press_turns
                    WHERE conference_id = %s AND seq < %s AND on_record = TRUE
                    ORDER BY seq DESC LIMIT 5
                """, (conf_id, seq))
                prior = list(reversed(cur.fetchall() or []))
                transcript = [
                    {"id": p[0], "turn_id": p[0], "speaker": p[1], "kind": p[2],
                     "agent_id": p[3], "reply_to": p[4], "text": p[5], "source": p[6]}
                    for p in prior
                ]
                attendee = {
                    "agent_id": agent_id, "person_key": person_key or agent_id,
                    "role": role or "NATIONAL", "pool_tier": pool_tier,
                    "display_name": display_name or agent_id, "handle": handle or "",
                }
                subject = {"id": subject_id, "name": subject_name, "team_id": team_id}
                state = {
                    "conference_id": conf_id, "turn_id": turn_id, "seq": seq,
                    "agent_id": agent_id, "season": season, "week": week,
                    "subject": subject, "sheet": {}, "transcript": transcript,
                    "turns": transcript, "hands": [], "picks": {}, "hand_counts": {},
                    "last_answer": None, "last_asker": None,
                    "questions_asked": sum(1 for t in transcript
                                           if t.get("speaker") == "REPORTER"),
                    "follow_ups_in_a_row": _follow_ups_in_a_row(transcript),
                    "passes_in_a_row": {}, "done": [], "skip_history": {},
                    "controller": "AGENT",
                }
                actions = LD.reporter_allowed_actions(attendee, state)
                if target not in actions:
                    continue
                opts = [LD.DecisionOption(key=a, label=a,
                                          description=LD.REPORTER_ACTION_DESCRIPTIONS.get(a, ""))
                        for a in actions]
                state_text = LD.reporter_action_state(attendee, state)
                decision_cases.append(LD.build_case(
                    "reporter_action", state_text, LD.REPORTER_ACTION_INSTRUCTIONS, opts,
                    target,
                    case_id=f"reporter_action:{turn_id}",
                    meta={"source": f"{db_name}:press_turns", "conference_id": conf_id,
                          "turn_id": turn_id, "seq": seq, "season": season, "week": week,
                          "agent_id": agent_id, "recorded_kind": kind,
                          "display_name": attendee["display_name"],
                          "follow_up_allowed": "FOLLOW_UP" in actions},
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
                            "source": f"{db_name}:news_feed.fact_gate",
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
        "db": db_name,
        "current_database": db_name,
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
    cases = LT.load_labelled_claims(cases_path,
                                    allow_checker_verdict=bool(getattr(args, "checker_agreement", False)))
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
    from engines.llm_provider import get_ollama_base_url
    out: Dict[str, Any] = {"ollama_base_url": None, "model_downloads": False,
                           "paid_api": False, "pc_leases": _pc_lease_status()}
    try:
        base = LH.validate_local_base_url(get_ollama_base_url())
        out["ollama_base_url"] = base
        ver = LH.local_get(f"{base}/api/version", timeout=3)
        out["ollama_version"] = (ver.json().get("version")
                                 if 200 <= int(getattr(ver, "status_code", 500)) < 300 else None)
        tags = LH.local_get(f"{base}/api/tags", timeout=3)
        data = tags.json() if 200 <= int(getattr(tags, "status_code", 500)) < 300 else {}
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
        if name == "triage-eval":
            p.add_argument("--checker-agreement", action="store_true",
                           help="map stored checker_verdict as a checker-agreement proxy "
                                "(not hand-verified ground truth)")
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
