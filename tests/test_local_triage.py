"""Offline tests for local fact triage + embedding retrieval validation (Spike 8 G5/P6/L1/L2)."""
import inspect
import json
import os

import pytest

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

    class Resp:
        status_code = 200

        def json(self):
            return {"embeddings": [[1.0, 0.0] for _ in calls[-1]["input"]]}

        def raise_for_status(self):
            pass

    def fake_post(url, json=None, timeout=None, **kwargs):
        calls.append({"url": url, "input": json["input"], "model": json["model"]})
        return Resp()

    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    from unittest import mock
    with mock.patch("newsroom.local_embeddings.requests.post", side_effect=fake_post):
        fn = LT.ollama_embedder("qwen3-embedding:0.6b")
        vecs = fn(["hello", "world"])
    assert vecs == [[1.0, 0.0], [1.0, 0.0]]
    assert calls[0]["url"] == "http://localhost:11434/api/embed"
    assert calls[0]["model"] == "qwen3-embedding:0.6b"


# ----------------------------------------------------------------------------- extraction + CLI ---

class ExtractCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __init__(self):
        self._last = None
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append(sql)
        if "FROM press_hands" in sql:
            self._last = "hands"
        elif "WHERE t.speaker = 'REPORTER'" in sql:
            self._last = "reporters"
        elif "FROM press_turns WHERE conference_id" in sql:
            self._last = "prior"
        elif "FROM news_feed WHERE fact_gate" in sql:
            self._last = "fg"
        else:
            self._last = "unknown"

    def fetchall(self):
        if self._last == "hands":
            return [
                (127, 1, 2026, 3, "Ben Johnson", 6, ["Bears_Beat_1", "Bears_Beat_2"], "Bears_Beat_1", "AGENT"),
                (128, 1, 2026, 3, "Nick Sirianni", 26, ["Eagles_Beat_1"], "Eagles_Beat_1", "AGENT"),
                (47, 1, 2026, 1, "Dave Canales", 5, ["Beat_1", "Beat_2"], "Beat_1", "USER"),
            ]
        if self._last == "reporters":
            return [(55, 127, 4, "Bears_Beat_2", "FOLLOW_UP", 2026, 3, "Ben Johnson"),
                    (56, 127, 5, "ESPN", "QUESTION", 2026, 3, "Ben Johnson"),
                    (57, 127, 6, "ESPN", "REACT", 2026, 3, "Ben Johnson")]
        if self._last == "prior":
            return [("SUBJECT", "ANSWER", None, "A prior answer"),
                    ("REPORTER", "QUESTION", "Bears_Beat_1", "A prior question")]
        if self._last == "fg":
            return [
                (2, 2026, 2, "flagged", {"claims": [
                    {"claim": "The Bears ran for 219 yards against Carolina",
                     "evidence": 'Bears "rush_yds_per_game": 113.0'}], "claims_first": [
                    {"claim": "Draft claim", "evidence": "draft quote"}]}),
            ]
        return []

    def fetchone(self):
        return None


def test_extract_archived_is_read_only_and_maps_cases():
    cur = ExtractCursor()
    # call the extraction path with a fake connection
    class FakeConn:
        def __init__(self):
            self.closed = False

        def cursor(self):
            return cur

        def close(self):
            self.closed = True

    conn = FakeConn()
    # connect_read_only is not used when conn is injected; extract_archived accepts conn kwarg
    data = SPIKES.extract_archived("madden_mu2026", conn=conn)
    assert data["read_only"] is True
    assert data["summary"]["decision_cases"] == 4
    assert data["summary"]["decision_cases_by_kind"] == {"coach_pick": 1, "reporter_action": 3}
    assert data["summary"]["skipped"] == {"coach_pick_single_option": 1, "coach_pick_user_round": 1}
    assert data["summary"]["fact_gate_claims"] == 2
    assert data["summary"]["fact_gate_published"] == 1 and data["summary"]["fact_gate_draft_first"] == 1
    by_id = {c["id"]: c for c in data["decision_cases"]}
    assert by_id["coach_pick:127:1"]["target"] == "Bears_Beat_1"
    assert by_id["reporter_action:55"]["target"] == "FOLLOW_UP"
    assert by_id["reporter_action:56"]["target"] == "ASK"
    assert by_id["reporter_action:57"]["target"] == "REACT"
    assert by_id["reporter_action:55"]["state"]["transcript"][-1]["text"] == "A prior answer"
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

    assert SPIKES.main(["triage-eval", "--backend", "mock"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mock"] is True and out["n"] == 8
    assert out["tp"] == 6 and out["fp"] == 2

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
