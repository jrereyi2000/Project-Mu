"""Offline tests for local fact triage + embedding retrieval validation (Spike 8 G5/P6/L1/L2)."""
import inspect
import json
import os

import pytest
import requests
from requests.adapters import HTTPAdapter

from newsroom import local_decision as LD
from newsroom import local_triage as LT
from tools import local_spikes as SPIKES

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "local_spikes")


class CaptureBackend(LD.MockDecisionBackend):
    def __init__(self, answer=None, **kw):
        super().__init__(answer, **kw)
        self.seen = []

    def decide(self, state, instructions, options, policy=None):
        self.seen.append({"state": state, "instructions": instructions,
                          "options": [o.key for o in LD.normalize_options(options)],
                          "policy": policy})
        return super().decide(state, instructions, options, policy)


# -------------------------------------------------------------------------------------- triage ---

def test_local_triage_labels_and_prompt_include_abstain_sink():
    backend = CaptureBackend("CONTRADICTED")
    sink = LD.DecisionSink()
    triage = LT.LocalClaimTriage(backend, sink=sink)
    res = triage.triage_claim("The Bears ran for 219 yards", 'Bears "rush_yds_per_game": 113.0')
    assert res.label == "CONTRADICTED"
    assert res.source == "DECISION_MODEL"
    assert "CLAIM: The Bears ran for 219 yards" in backend.seen[0]["state"]
    assert "EVIDENCE QUOTE" in backend.seen[0]["state"]
    assert "UNSUPPORTED" in backend.seen[0]["instructions"]
    assert set(backend.seen[0]["options"]) == {"CONTRADICTED", "CLEAR"}
    assert backend.seen[0]["policy"].add_abstain_option is True
    assert backend.seen[0]["policy"].abstain_key == "__abstain__"
    assert sink.rows[0]["kind"] == "claim_triage"
    assert sink.rows[0]["label"] == "CONTRADICTED"

    clear = LT.LocalClaimTriage(CaptureBackend("CLEAR")).triage_claim("A claim", "quote")
    assert clear.label == "CLEAR" and clear.source == "DECISION_MODEL"
    abstain = LT.LocalClaimTriage(CaptureBackend("__abstain__")).triage_claim("A claim", "")
    assert abstain.label == "ABSTAIN" and abstain.source == LD.DECISION_SOURCE_ABSTAIN
    empty_quote_backend = CaptureBackend("CLEAR")
    LT.LocalClaimTriage(empty_quote_backend).triage_claim("c", "")
    assert "EVIDENCE QUOTE: not in evidence" in empty_quote_backend.seen[0]["state"]
    invalid = LT.LocalClaimTriage(CaptureBackend("nonsense")).triage_claim("c", "q")
    assert invalid.label == "ABSTAIN" and invalid.source == "INVALID"


def test_triage_sink_writes_jsonl(tmp_path):
    path = tmp_path / "triage_sink.jsonl"
    sink = LD.DecisionSink(str(path))
    LT.LocalClaimTriage(CaptureBackend("CLEAR"), sink=sink).triage_claim("Claim x", "quote y")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 1
    assert rows[0]["kind"] == "claim_triage" and rows[0]["label"] == "CLEAR"


def test_triage_claims_is_advisory_and_never_drops():
    def answer(state, opts, policy):
        if "first" in state:
            return "CONTRADICTED"
        if "second" in state:
            return "CLEAR"
        return "__abstain__"

    claims = [
        {"claim": "the first claim", "evidence": "quote 1"},
        {"claim": "the second claim", "evidence": "quote 2"},
        {"claim": "the third claim", "evidence": "quote 3"},
    ]
    triage = LT.LocalClaimTriage(CaptureBackend(answer=answer))
    out = triage.triage_claims(claims)
    assert out["advisory"] is True
    assert out["gate_authoritative"] is True
    assert out["input_count"] == 3 and out["output_count"] == 3
    assert out["dropped"] == 0
    assert out["counts"] == {"CONTRADICTED": 1, "CLEAR": 1, "ABSTAIN": 1}
    assert len(out["flagged"]) == 1 and len(out["deferred"]) == 2
    assert len(out["results"]) == 3
    assert "never filter claims" in out["note"]

    # order_for_gate only reorders; every original claim survives
    results = [LT.LocalClaimTriage(CaptureBackend(c)).triage_claim(str(i), "q")
               for i, c in enumerate(["CLEAR", "CONTRADICTED", "ABSTAIN"])]
    ordered = LT.order_for_gate(["c0", "c1", "c2"], results)
    assert ordered == ["c1", "c2", "c0"]
    assert sorted(ordered) == ["c0", "c1", "c2"]
    with pytest.raises(ValueError):
        LT.order_for_gate(["c0"], results)


def test_load_labelled_claims_fixture_and_eval_metrics():
    cases = LT.load_labelled_claims(os.path.join(FIXTURES, "labelled_claims.json"))
    assert len(cases) == 8
    assert sum(1 for c in cases if c["verdict"] == "CONTRADICTED") == 6
    assert sum(1 for c in cases if c["verdict"] == "CLEAR") == 2

    # The CLI mock backend picks the first offered option (CONTRADICTED) for every claim:
    # it flags 6 real contradictions and both false positives.
    mock_report = LT.eval_triage(cases, LD.MockDecisionBackend())
    assert mock_report["mock"] is True and "plumbing smoke" in mock_report["note"]
    assert mock_report["n"] == 8 and mock_report["positives"] == 6 and mock_report["negatives"] == 2
    assert mock_report["tp"] == 6 and mock_report["fp"] == 2 and mock_report["fn"] == 0
    assert mock_report["precision_on_flagged"] == 0.75
    assert mock_report["recall_end_to_end"] == 1.0
    # always-CONTRADICTED clears precision/recall but fails the specificity bar
    assert mock_report["bars"]["passed"] is False
    assert "specificity_on_decided>=0.5" in mock_report["bars"]["failed"]
    assert mock_report["baselines"]["always_contradicted"]["specificity_on_decided"] == 0.0

    by_claim = {c["claim"]: c["verdict"] for c in cases}

    def truth_answer(state, opts, policy):
        for claim, verdict in by_claim.items():
            if f"CLAIM: {claim}" in state:
                return verdict
        return "__abstain__"

    perfect = LT.eval_triage(cases, CaptureBackend(answer=truth_answer))
    assert perfect["bars"]["passed"] is True and perfect["bars"]["failed"] == []
    assert perfect["specificity_on_decided"] == 1.0

    # A scripted backend exercising tp/fn/fp/tn on four controlled claims.
    controlled = [
        {"claim": "c1", "evidence": "e", "verdict": "CONTRADICTED"},
        {"claim": "c2", "evidence": "e", "verdict": "CONTRADICTED"},
        {"claim": "c3", "evidence": "e", "verdict": "CLEAR"},
        {"claim": "c4", "evidence": "e", "verdict": "CLEAR"},
    ]
    labels = {"c1": "CONTRADICTED", "c2": "CLEAR", "c3": "CONTRADICTED", "c4": "CLEAR"}

    def scripted(state, opts, policy):
        for claim, label in labels.items():
            if f"CLAIM: {claim}" in state:
                return label
        return "__abstain__"

    report = LT.eval_triage(controlled, CaptureBackend(answer=scripted))
    assert report["tp"] == 1 and report["fn"] == 1 and report["fp"] == 1 and report["tn"] == 1
    assert report["precision_on_flagged"] == 0.5
    assert report["recall_on_decided"] == 0.5
    assert report["recall_end_to_end"] == 0.5
    assert report["false_negative_rate_on_decided"] == 0.5
    assert report["specificity_on_decided"] == 0.5
    assert report["coverage"] == 1.0 and report["abstain_rate"] == 0.0

    abstaining = LD.MockDecisionBackend(answer="__abstain__")
    rep2 = LT.eval_triage(controlled, abstaining)
    assert rep2["abstain_rate"] == 1.0 and rep2["abstain_pos"] == 2 and rep2["abstain_neg"] == 2
    assert rep2["tp"] == 0 and rep2["recall_end_to_end"] == 0.0
    assert rep2["precision_on_flagged"] is None


# ---------------------------------------------------------------------------------- embeddings ---

def test_validate_retrieval_with_mock_embedder_and_filters():
    corpus = json.load(open(os.path.join(FIXTURES, "embedding_corpus.json")))["corpus"]
    queries = json.load(open(os.path.join(FIXTURES, "embedding_queries.json")))["queries"]
    embed_fn = LT.mock_embedder(dim=64)
    report = LT.validate_retrieval(corpus, queries, embed_fn, model=embed_fn.model, top_k=3)
    assert report["mock"] is True
    assert report["cost_usd"] == 0.0
    assert report["corpus_size"] == 8 and report["queries"] == 7
    assert report["dimension"] == 64
    assert report["recall_at_k"] >= 0.85
    assert report["mrr"] >= 0.85
    rows = {row["id"]: row for row in report["rows"]}
    assert rows["q-comeback"]["top_k"][0] == "mem-1"
    assert rows["q-sacks"]["top_k"][0] == "mem-2"
    assert rows["q-sacks"]["candidates"] == 1  # team filter restricted to ATL
    assert all(r["candidates"] <= len(corpus) for r in report["rows"])

    with pytest.raises(ValueError):
        LT.validate_retrieval([], queries, embed_fn)
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, [], embed_fn)
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, queries,
                              lambda texts: [[1.0] * ((i % 2) + 1) for i, _ in enumerate(texts)],
                              model="bad")


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append(sql)

    def fetchall(self):
        return list(self.rows)


def test_dimension_filter_report_and_inspect_league_memory_read_only():
    report = LT.inspect_league_memory(
        FakeCursor([("qwen3-embedding:0.6b", 1024, 5),
                    ("gemini-embedding-001", 3072, 2),
                    ("qwen3-embedding:0.6b", 1024, 3)]),
        target_dim=1024,
    )
    assert report["total_rows"] == 10
    assert report["visible_rows"] == 8
    assert report["legacy_or_hidden_rows"] == 2
    assert report["by_dim"] == {"1024": 8, "3072": 2}
    assert report["by_model"] == {"gemini-embedding-001": 2, "qwen3-embedding:0.6b": 8}
    assert report["read_only"] is True and report["cost_usd"] == 0.0
    assert report["reindex_batches_50"] == 1
    plan = LT.reindex_plan(report, batch_size=4)
    assert plan["estimated_batches"] == 3 and plan["rows_to_reembed"] == 10
    assert plan["legacy_rows_to_replace"] == 2 and plan["cost_usd"] == 0.0

    cur = FakeCursor([])
    LT.inspect_league_memory(cur)
    sql = " ".join(cur.executed).upper()
    assert "SELECT" in sql
    for write in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE"):
        assert write not in sql


def test_ollama_embedder_wires_local_backend_only(monkeypatch):
    calls = []
    from newsroom import local_embeddings

    def fake_embed_texts(texts, model=None, base_url=None, timeout=None):
        calls.append({"texts": list(texts), "model": model, "base_url": base_url,
                      "timeout": timeout})
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(local_embeddings, "embed_texts", fake_embed_texts)
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    fn = LT.ollama_embedder("qwen3-embedding:0.6b")
    vecs = fn(["hello", "world"])
    assert vecs == [[1.0, 0.0], [1.0, 0.0]]
    assert calls == [{"texts": ["hello", "world"], "model": "qwen3-embedding:0.6b",
                      "base_url": None, "timeout": None}]
    with pytest.raises(local_embeddings.LocalEmbeddingError):
        LT.ollama_embedder("qwen3-embedding:0.6b", base_url="http://evil.example:11434")
    with pytest.raises(local_embeddings.LocalEmbeddingError):
        LT.ollama_embedder("x:cloud", base_url="http://localhost:11434")


# ----------------------------------------------------------------------------- extraction + CLI ---

class ExtractCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __init__(self):
        self._last = None
        self._prior = []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append(" ".join(sql.split()))
        low = " ".join(sql.split())
        if "current_database()" in low:
            self._last = "db"
        elif "FROM press_hands h" in low:
            self._last = "hands"
        elif "FROM press_turns t" in low:
            self._last = "reporters"
        elif "FROM press_turns WHERE conference_id" in low:
            self._last = "prior"
            conf, seq = str(params[0]), int(params[1])
            if conf == "127" and seq == 4:
                # ORDER BY seq DESC as the real query returns; extractor reverses to ascending
                self._prior = [
                    (54, "SUBJECT", "ANSWER", None, 53, "A prior answer", "AGENT"),
                    (53, "REPORTER", "QUESTION", "Bears_Beat_2", None, "A prior question", "AGENT"),
                ]
            elif conf == "127" and seq == 5:
                self._prior = [
                    (54, "SUBJECT", "ANSWER", None, 53, "A prior answer", "AGENT"),
                    (53, "REPORTER", "QUESTION", "Bears_Beat_2", None, "A prior question", "AGENT"),
                ]
            else:
                self._prior = [
                    (54, "SUBJECT", "ANSWER", None, 53, "A prior answer", "AGENT"),
                    (53, "REPORTER", "QUESTION", "Bears_Beat_2", None, "A prior question", "AGENT"),
                ]
        elif "FROM news_feed WHERE fact_gate" in low:
            self._last = "fg"
        else:
            self._last = "unknown"

    def fetchall(self):
        if self._last == "db":
            return [("madden_mu2026",)]
        if self._last == "hands":
            return [
                (127, 1, "Bears_Beat_1", True, "AGENT", 2026, 3, "Ben Johnson", 6, 25,
                 "Bears_Beat_1", "BEAT", None, "Tom Davis", "@TDavisCHI"),
                (127, 1, "Bears_Beat_2", False, None, 2026, 3, "Ben Johnson", 6, 25,
                 "Bears_Beat_2", "BEAT", None, "Chris Smith", "@ChrisSmithNFL"),
                (128, 1, "Eagles_Beat_1", True, "AGENT", 2026, 3, "Nick Sirianni", 26, 13,
                 "Eagles_Beat_1", "BEAT", None, "Lauren Mercer", "@LaurenMercerPHI"),
                (47, 1, "Beat_1", True, "USER", 2026, 1, "Dave Canales", 5, 10,
                 "Beat_1", "BEAT", None, "Beat One", "@BeatOne"),
                (47, 1, "Beat_2", False, None, 2026, 1, "Dave Canales", 5, 10,
                 "Beat_2", "BEAT", None, "Beat Two", "@BeatTwo"),
            ]
        if self._last == "reporters":
            return [
                (55, 127, 4, "Bears_Beat_2", "FOLLOW_UP", 53, 2026, 3, "Ben Johnson", 6, 25,
                 "Bears_Beat_2", "BEAT", None, "Chris Smith", "@ChrisSmithNFL"),
                (56, 127, 5, "ESPN", "QUESTION", None, 2026, 3, "Ben Johnson", 6, 25,
                 "ESPN", "NATIONAL", "NATIONAL", "Nina", "@ESPN"),
                (57, 127, 6, "ESPN", "REACT", None, 2026, 3, "Ben Johnson", 6, 25,
                 "ESPN", "NATIONAL", "NATIONAL", "Nina", "@ESPN"),
            ]
        if self._last == "prior":
            return list(self._prior)
        if self._last == "fg":
            return [
                (2, 2026, 2, "flagged", {"claims": [
                    {"claim": "The Bears ran for 219 yards against Carolina",
                     "evidence": 'Bears "rush_yds_per_game": 113.0'}], "claims_first": [
                    {"claim": "Draft claim", "evidence": "draft quote"}]}),
            ]
        return []

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None


def test_extract_archived_is_read_only_and_maps_cases():
    cur = ExtractCursor()

    class FakeConn:
        def __init__(self):
            self.closed = False

        def cursor(self):
            return cur

        def close(self):
            self.closed = True

    conn = FakeConn()
    data = SPIKES.extract_archived("madden_mu2026", conn=conn)
    assert data["read_only"] is True
    assert data["db"] == "madden_mu2026" and data["current_database"] == "madden_mu2026"
    assert data["summary"]["decision_cases"] == 4
    assert data["summary"]["decision_cases_by_kind"] == {"coach_pick": 1, "reporter_action": 3}
    assert data["summary"]["skipped"] == {"coach_pick_single_option": 1, "coach_pick_user_round": 1}
    assert data["summary"]["fact_gate_claims"] == 2
    assert data["summary"]["fact_gate_published"] == 1 and data["summary"]["fact_gate_draft_first"] == 1
    by_id = {c["id"]: c for c in data["decision_cases"]}
    coach = by_id["coach_pick:127:1"]
    assert coach["target"] == "Bears_Beat_1"
    assert "THE RAISED HANDS" in coach["state"] and "Tom Davis" in coach["state"]
    assert all(o["label"] and o["description"] for o in coach["options"])
    assert by_id["reporter_action:55"]["target"] == "FOLLOW_UP"
    assert by_id["reporter_action:55"]["state"].startswith("Reporter Chris Smith")
    assert "RECENT TRANSCRIPT" in by_id["reporter_action:55"]["state"]
    assert [o["key"] for o in by_id["reporter_action:55"]["options"]] == [
        "ASK", "FOLLOW_UP", "REACT", "PASS"]
    assert by_id["reporter_action:56"]["target"] == "ASK"
    assert "FOLLOW_UP" not in [o["key"] for o in by_id["reporter_action:56"]["options"]]
    assert by_id["reporter_action:57"]["target"] == "REACT"
    reporter_sql = [q for q in cur.executed if "FROM press_turns t" in q]
    prior_sql = [q for q in cur.executed if "FROM press_turns WHERE conference_id" in q]
    hands_sql = [q for q in cur.executed if "FROM press_hands h" in q]
    assert reporter_sql and "t.on_record = TRUE" in reporter_sql[0]
    assert "t.source = 'AGENT'" in reporter_sql[0] and "c.status = 'CLOSED'" in reporter_sql[0]
    assert prior_sql and all("on_record = TRUE" in q for q in prior_sql)
    assert hands_sql and "c.status = 'CLOSED'" in hands_sql[0]
    for sql in cur.executed:
        upper = sql.upper()
        for write in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "TRUNCATE "):
            assert write not in upper
    assert conn.closed is False  # injected conn is owned by the caller


def test_cli_mock_smoke_marks_reports_mock(capsys):
    assert SPIKES.main(["decision-eval", "--backend", "mock"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mock"] is True and out["n"] == 36
    assert out["by_kind"]["coach_pick"]["n"] == 15
    assert out["by_kind"]["reporter_action"]["n"] == 21
    assert out["bars"]["passed"] is False

    assert SPIKES.main(["triage-eval", "--backend", "mock"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mock"] is True and out["n"] == 8
    assert out["tp"] == 6 and out["fp"] == 2
    assert out["bars"]["passed"] is False

    assert SPIKES.main(["embedding-eval", "--backend", "mock"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mock"] is True and out["corpus_size"] == 8
    assert out["recall_at_k"] >= 0.85


def test_no_paid_api_or_db_writes_in_triage_module():
    source = inspect.getsource(LT) + inspect.getsource(SPIKES)
    forbidden = (
        "OPENCODE_GO_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
        "google.genai", "api.openai.com",
    )
    for token in forbidden:
        assert token not in source


# ------------------------------------------------------------------------------------ M-5796 fixes ---

def _response(status=200, payload=None, headers=None):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(payload or {}).encode("utf-8")
    resp.headers.update(headers or {})
    return resp


def _patch_send(monkeypatch, sent, responder):
    def fake_send(self, request, **kwargs):
        sent.append({"url": request.url, "proxies": dict(kwargs.get("proxies") or {}),
                     "body": request.body})
        response = responder(request)
        response.request = request
        response.url = request.url
        return response

    monkeypatch.setattr(HTTPAdapter, "send", fake_send)


def test_embedder_local_only_rejects_remote_odd_endpoints_userinfo_cloud_and_no_llm(monkeypatch):
    from newsroom import local_embeddings

    sent = []
    _patch_send(monkeypatch, sent, lambda request: _response(
        200, {"embeddings": [[1.0, 0.0]]}))
    for bad in ("http://evil.example:80", "http://134744072:11434",
                "http://0x8080808:11434", "http://8.8.2056:11434",
                "http://user:key@localhost:11434", "ftp://localhost:11434"):
        with pytest.raises(local_embeddings.LocalEmbeddingError):
            LT.ollama_embedder("qwen3-embedding:0.6b", base_url=bad)
    monkeypatch.setenv("OLLAMA_HOST", "http://evil.example:11434")
    with pytest.raises(local_embeddings.LocalEmbeddingError):
        LT.ollama_embedder("qwen3-embedding:0.6b")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    for cloud in ("gpt-oss:120b-cloud", "x:cloud"):
        with pytest.raises(local_embeddings.LocalEmbeddingError):
            LT.ollama_embedder(cloud, base_url="http://localhost:11434")
    assert sent == []

    for base in ("http://localhost:11434", "http://127.0.0.1:11434", "http://[::1]:11434"):
        sent.clear()
        fn = LT.ollama_embedder("qwen3-embedding:0.6b", base_url=base)
        assert fn(["x"]) == [[1.0, 0.0]]
        assert len(sent) == 1 and sent[0]["proxies"] == {}

    sent.clear()
    redirect = _response(307, {}, {"Location": "http://redirect.example/api/embed"})
    _patch_send(monkeypatch, sent, lambda request: redirect)
    with pytest.raises(local_embeddings.LocalEmbeddingError):
        LT.ollama_embedder("qwen3-embedding:0.6b", base_url="http://localhost:11434")(["SECRET"])
    assert len(sent) == 1

    sent.clear()
    _patch_send(monkeypatch, sent, lambda request: _response(
        200, {"embeddings": [[1.0, 0.0]]}))
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    assert LT.ollama_embedder("qwen3-embedding:0.6b", base_url="http://localhost:11434")(["x"]) \
        == [[1.0, 0.0]]
    assert len(sent) == 1 and sent[0]["proxies"] == {}
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)

    sent.clear()
    monkeypatch.setenv("MU_NO_LLM", "1")
    with pytest.raises(local_embeddings.LocalEmbeddingError):
        LT.ollama_embedder("qwen3-embedding:0.6b", base_url="http://localhost:11434")(["SECRET"])
    assert sent == []
    monkeypatch.delenv("MU_NO_LLM", raising=False)


def test_load_labelled_claims_accepts_jsonl_and_checker_flag_only_when_asked(tmp_path, capsys):
    jsonl = tmp_path / "claims.jsonl"
    jsonl.write_text(
        json.dumps({"id": "a", "claim": "c1", "evidence": "e", "verdict": "CONTRADICTED"}) + "\n" +
        json.dumps({"id": "b", "claim": "c2", "evidence": "e", "label": "CLEAR"}) + "\n",
        encoding="utf-8",
    )
    loaded = LT.load_labelled_claims(str(jsonl))
    assert [r["verdict"] for r in loaded] == ["CONTRADICTED", "CLEAR"]

    checker = tmp_path / "stored.jsonl"
    rows = [
        {"id": "s1", "claim": "c1", "evidence": "e", "checker_verdict": "CONTRADICTED"},
        {"id": "s2", "claim": "c2", "evidence": "e", "checker_verdict": "CLEAR"},
    ]
    checker.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        LT.load_labelled_claims(str(checker))
    mapped = LT.load_labelled_claims(str(checker), allow_checker_verdict=True)
    assert len(mapped) == 2
    assert mapped[0]["label_source"] == "checker_verdict"
    assert mapped[0]["verdict"] == "CONTRADICTED" and mapped[1]["verdict"] == "CLEAR"
    assert "checker verdict agreement proxy" in mapped[0]["note"]

    as_list = tmp_path / "stored.json"
    as_list.write_text(json.dumps([
        {"id": "s1", "claim": "c1", "evidence": "e", "checker_verdict": "CONTRADICTED"}]), encoding="utf-8")
    with pytest.raises(ValueError):
        LT.load_labelled_claims(str(as_list))
    assert len(LT.load_labelled_claims(str(as_list), allow_checker_verdict=True)) == 1

    bad = tmp_path / "bad.jsonl"
    bad.write_text("{bad json\n", encoding="utf-8")
    with pytest.raises(ValueError):
        LT.load_labelled_claims(str(bad))
    assert SPIKES.main(["triage-eval", "--cases", str(checker), "--backend", "mock",
                        "--checker-agreement"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["n"] == 2 and out["mock"] is True


def test_validate_retrieval_rejects_bad_vectors_duplicates_missing_and_query_dim():
    vectors = {"d1": [1.0, 0.0], "d2": [0.9, 0.1], "d3": [0.0, 1.0],
               "q": [1.0, 0.0], "z": [0.0, 0.0], "n": [float("nan"), 0.0],
               "q3": [1.0, 0.0, 0.0]}

    def embed(texts):
        return [vectors[t] for t in texts]

    corpus = [{"id": i, "text": i} for i in ("d1", "d2", "d3")]
    duplicate = LT.validate_retrieval(
        corpus, [{"query": "q", "expected": ["d2", "d2", "d3"]}], embed, top_k=2)
    assert duplicate["rows"][0]["expected"] == ["d2", "d3"]
    assert duplicate["recall_at_k"] == 0.5
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, [{"query": "z", "expected": ["d1"]}], embed, top_k=1)
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, [{"query": "n", "expected": ["d1"]}], embed, top_k=1)
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, [{"query": "q", "expected": ["typo"]}], embed)
    with pytest.raises(ValueError):
        LT.validate_retrieval(corpus, [{"query": "q3", "expected": ["d1"]}], embed)
    with pytest.raises(ValueError):
        LT.validate_retrieval(
            [{"id": "z1", "text": "z1"}], [{"query": "z1", "expected": ["z1"]}],
            lambda texts: [[0.0, 0.0] for _ in texts])


def test_extract_archived_fails_when_current_database_differs():
    class MismatchCursor(ExtractCursor):
        def fetchall(self):
            if self._last == "db":
                return [("other_db",)]
            return super().fetchall()

    class FakeConn:
        def cursor(self):
            return MismatchCursor()

        def close(self):
            pass

    with pytest.raises(RuntimeError):
        SPIKES.extract_archived("madden_mu2026", conn=FakeConn())
