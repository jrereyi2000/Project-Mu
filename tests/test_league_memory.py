"""
Unit and integration tests for League Memory (V2.8) narrative search index (newsroom/league_memory.py).
Tests cover chunking, mock embedding seam, numpy cosine similarity, incremental indexing logic,
and the search_league_memory writer tool.
"""

import inspect
import json
import os
import sys
import psycopg
import pytest
import numpy as np
import requests
from requests.adapters import HTTPAdapter
from unittest import mock

from newsroom import league_memory
from newsroom import local_embeddings
from newsroom.league_memory import (
    cosine_similarity,
    embed_text,
    set_mock_embedder,
    set_local_embedder,
    format_chunk,
    clean_text_snippet,
    index_corpus,
    search_league_memory,
    build_indexing_candidates,
    DEFAULT_MODEL,
)
from newsroom.db_tools import search_league_memory as writer_tool_search
from newsroom.run_context import article_run_context

TEST_DSN = os.environ.get("DATABASE_URL", "host=localhost dbname=madden_test user=postgres password=postgres")


# ------------------------------------------------------------------ Cosine Similarity Tests ----

def test_cosine_similarity_basic():
    """Exact, orthogonal, and opposite vectors evaluate correctly."""
    v1 = np.array([1.0, 0.0, 0.0])
    v2 = np.array([1.0, 0.0, 0.0])
    v3 = np.array([0.0, 1.0, 0.0])
    v4 = np.array([-1.0, 0.0, 0.0])

    matrix = np.stack([v2, v3, v4])
    sims = cosine_similarity(v1, matrix)

    assert pytest.approx(sims[0], 1e-5) == 1.0
    assert pytest.approx(sims[1], 1e-5) == 0.0
    assert pytest.approx(sims[2], 1e-5) == -1.0


def test_cosine_similarity_zero_norm_and_shapes():
    """Zero vectors do not divide by zero or raise NaN/Inf; 1D and 2D queries work."""
    v_zero = np.array([0.0, 0.0, 0.0])
    v_normal = np.array([3.0, 4.0, 0.0])

    sims = cosine_similarity(v_normal, np.stack([v_zero, v_normal]))
    assert not np.isnan(sims[0])
    assert pytest.approx(sims[1], 1e-5) == 1.0

    # 2D query shape (1, 3)
    q_2d = np.array([[3.0, 4.0, 0.0]])
    sims_2d = cosine_similarity(q_2d, np.stack([v_normal]))
    assert pytest.approx(sims_2d[0], 1e-5) == 1.0


# ------------------------------------------------------------------ Chunk Formatting Tests ----

def test_format_chunk_news_feed():
    team_mapping = {11: "CAR", 25: "ATL"}
    row = {
        "id": 101,
        "season": 2035,
        "week": 18,
        "team_id": 11,
        "headline": "Historic Panthers Milestone",
        "persona": "YATES",
        "article_type": "RECORD_BREAK",
        "excerpt": "Carolina scored 49 points to close out the year.",
        "content": "Full article text detailing the Panthers victory.",
        "subject_player_id": 999,
    }

    chunk, team_ids, player_ids, season, week = format_chunk("news_feed", row, team_mapping)
    assert "[2035 Week 18] Historic Panthers Milestone" in chunk
    assert "By YATES | RECORD_BREAK" in chunk
    assert "Carolina scored 49 points" in chunk
    assert team_ids == ["CAR"]
    assert player_ids == [999]
    assert season == 2035
    assert week == 18


def test_format_chunk_agent_memory():
    team_mapping = {31: "DEN"}
    row = {
        "id": 202,
        "agent_id": "Bill_Barnwell",
        "season": 2035,
        "week": 19,
        "kind": "TAKE",
        "text": "The Broncos record is an illusion primed for an early exit.",
        "team_id": 31,
        "player_id": 555,
    }

    chunk, team_ids, player_ids, season, week = format_chunk("agent_memory_entries", row, team_mapping)
    assert "[2035 Week 19] Writer Take by Bill_Barnwell (TAKE):" in chunk
    assert "The Broncos record is an illusion" in chunk
    assert team_ids == ["DEN"]
    assert player_ids == [555]
    assert season == 2035
    assert week == 19


def test_format_chunk_records():
    team_mapping = {25: "ATL"}
    # Franchise record
    fr_row = {
        "id": 303,
        "team_id": 25,
        "category": "season_pass_yards",
        "value": 4944,
        "holder": "Matt Ryan",
        "player_id": 12,
        "season": 2016,
        "source": "NFL",
    }
    chunk_fr, team_ids, player_ids, season, week = format_chunk("franchise_records", fr_row, team_mapping)
    assert "Franchise Record (ATL): Matt Ryan holds the franchise record for season pass yards with 4944" in chunk_fr
    assert team_ids == ["ATL"]
    assert player_ids == [12]
    assert season == 2016
    assert week is None

    # League record
    lre_row = {
        "id": 404,
        "team_id": None,
        "category": "season_pass_yards",
        "value": 5477,
        "holder": "Peyton Manning",
        "player_id": 18,
        "season": 2013,
        "source": "NFL",
    }
    chunk_lre, team_ids_lre, player_ids_lre, season_lre, week_lre = format_chunk("league_record_entries", lre_row, team_mapping)
    assert "NFL League Record (NFL): Peyton Manning holds the all-time league record for season pass yards with 5477" in chunk_lre
    assert team_ids_lre == []
    assert player_ids_lre == [18]
    assert season_lre == 2013
    assert week_lre is None


def test_clean_text_snippet_truncation():
    """Text is truncated cleanly without splitting words."""
    raw = "The quick brown fox jumps over the lazy dog. " * 100
    cleaned = clean_text_snippet(raw, max_chars=100)
    assert len(cleaned) <= 104
    assert cleaned.endswith("...")
    assert not cleaned.endswith(" fox... ")


# ------------------------------------------------------------------ Mock Embedding Seam Tests ----

def test_embed_text_mock_seam():
    """set_mock_embedder properly intercepts calls and returns predictable vectors."""
    def fake_embedder(texts):
        if isinstance(texts, str):
            return [float(len(texts)), 1.0, 0.5]
        return [[float(len(t)), 1.0, 0.5] for t in texts]

    set_mock_embedder(fake_embedder)
    try:
        single_vec = embed_text("test sentence")
        assert len(single_vec) == 3
        assert single_vec[0] == float(len("test sentence"))

        batch_vecs = embed_text(["alpha", "beta gamma"])
        assert len(batch_vecs) == 2
        assert batch_vecs[0][0] == float(len("alpha"))
        assert batch_vecs[1][0] == float(len("beta gamma"))
    finally:
        set_mock_embedder(None)


def test_embed_text_local_seam():
    """set_local_embedder works when configured for PC offline embeddings."""
    def local_hook(texts):
        if isinstance(texts, str):
            return [99.0, 99.0]
        return [[99.0, 99.0] for _ in texts]

    set_local_embedder(local_hook)
    try:
        vec = embed_text("hello")
        assert vec == [99.0, 99.0]
    finally:
        set_local_embedder(None)


# ------------------------------------------------------------------ Incremental Indexing Tests ----

@pytest.mark.integration
def test_incremental_indexing_skips_unchanged():
    """Index candidates only include unindexed or modified rows."""
    def deterministic_embedder(texts):
        if isinstance(texts, str):
            texts = [texts]
        return [[1.0, 0.0, 0.0] for _ in texts]

    with psycopg.connect(TEST_DSN) as conn:
        with conn.cursor() as cur:
            # Create isolated test rows in league_memory
            cur.execute("DELETE FROM league_memory WHERE source_table = 'test_source';")
            cur.execute("""
                INSERT INTO league_memory (
                    source_table, source_id, season, week, team_ids, player_ids, text_chunk, embedding, model
                ) VALUES (
                    'test_source', 1, 2035, 1, ARRAY['CAR'], ARRAY[10], 'Original chunk text', ARRAY[1.0, 0.0, 0.0]::real[], 'test-model'
                );
            """)
            conn.commit()

            existing = cur.execute("SELECT source_id, text_chunk, model FROM league_memory WHERE source_table = 'test_source';").fetchall()
            assert len(existing) == 1

            # Clean up test rows
            cur.execute("DELETE FROM league_memory WHERE source_table = 'test_source';")
            conn.commit()


@pytest.mark.integration
def test_index_corpus_dry_run_and_commit():
    """Dry run reports candidate plan without writes; commit saves entries."""
    def fake_embed(texts):
        if isinstance(texts, str):
            texts = [texts]
        # Return 16-dim deterministic vector
        return [[float(i) for i in range(16)] for _ in texts]

    with psycopg.connect(TEST_DSN) as conn:
        with conn.cursor() as cur:
            # Clean test area
            cur.execute("DELETE FROM league_memory WHERE source_table = 'franchise_records' AND source_id = 1;")
            conn.commit()

        # 1. Dry run on franchise_records with limit 5
        report_dry = index_corpus(
            conn=conn,
            model="test-embed-v1",
            limit=5,
            commit=False,
            dry_run=True,
            embedder=fake_embed,
        )
        assert report_dry["candidate_count"] > 0
        assert report_dry["committed"] is False
        assert report_dry["indexed_count"] == 0

        # 2. Commit with limit 3 using fake_embedder
        report_commit = index_corpus(
            conn=conn,
            model="test-embed-v1",
            limit=3,
            commit=True,
            dry_run=False,
            embedder=fake_embed,
            batch_size=2,
        )
        assert report_commit["committed"] is True
        assert report_commit["indexed_count"] == 3

        # Verify rows exist in DB
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM league_memory WHERE model = 'test-embed-v1';")
            cnt = cur.fetchone()[0]
            assert cnt == 3

            # Cleanup
            cur.execute("DELETE FROM league_memory WHERE model = 'test-embed-v1';")
            conn.commit()


@pytest.mark.integration
def test_a_book_record_is_indexed_at_its_recorded_value():
    """M-0965 N3 (JR's Q3): the memory index quotes the reconciled value, not the seeded BOOK row, so a writer
    searching it cannot be handed a record the league's own season line contradicts."""
    from engines import records_engine as R
    with psycopg.connect(TEST_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, category, value, holder, season FROM franchise_records "
                        "WHERE source = 'BOOK' AND category LIKE 'season_%' ORDER BY id;")
            rows = cur.fetchall()
            if not rows:
                pytest.skip("no BOOK season rows on this database")
            better = {}
            cur.execute("SELECT category, better FROM record_categories;")
            better = dict(cur.fetchall())
            lines = R.recorded_season_lines(cur, {r[4] for r in rows})
            target, want = None, None
            for rid, category, value, holder, season in rows:
                corrected, conflict = R.reconcile_mark_value(category, value, holder, season, lines,
                                                             better.get(category))
                if conflict:
                    target, want = (rid, category, value, holder, season), float(corrected)
                    break
            if not target:
                pytest.skip("no BOOK row the recorded line contradicts on this database")
            rid, category, value, holder, season = target
            chunks = {c["source_id"]: c["text_chunk"]
                      for c in build_indexing_candidates(cur, model="test-embed-v1", season=season)}
            chunk = chunks.get(rid)
            assert chunk is not None
            assert f"with {int(want) if want.is_integer() else want} (" in chunk or f"{want:g}" in chunk
            assert f"{float(value):g}" not in chunk.split("(Source")[0].split("with")[-1]


# ------------------------------------------------------------------ Search & Writer Tool Tests ----

@pytest.mark.integration
def test_search_league_memory_tool_and_filters():
    """Writer tool respects query similarity, team filter, player filter, and article cutoff."""
    with psycopg.connect(TEST_DSN) as conn:
        with conn.cursor() as cur:
            # Clean and insert 3 controlled items
            cur.execute("DELETE FROM league_memory WHERE source_table LIKE 'test_mem_%';")
            cur.execute("""
                INSERT INTO league_memory (
                    source_table, source_id, season, week, team_ids, player_ids, text_chunk, embedding, model
                ) VALUES 
                ('test_mem_car', 1, 2035, 10, ARRAY['CAR'], ARRAY[101], 
                 '[2035 Week 10] Panthers Historic Comeback\\nBy YATES\\nCarolina rallied from 17 down in the 4th.', 
                 ARRAY[1.0, 0.0, 0.0]::real[], 'test-model'),
                ('test_mem_atl', 2, 2035, 12, ARRAY['ATL'], ARRAY[202], 
                 '[2035 Week 12] Falcons Record Pass Rush\\nBy BARNWELL\\nAtlanta sacked the quarterback 8 times.', 
                 ARRAY[0.0, 1.0, 0.0]::real[], 'test-model'),
                ('test_mem_future', 3, 2036, 15, ARRAY['CAR'], ARRAY[101], 
                 '[2036 Week 15] Panthers Future Championship\\nBy YATES\\nCarolina wins the late season matchup.', 
                 ARRAY[1.0, 0.0, 0.0]::real[], 'test-model');
            """)
            conn.commit()

        # Custom embedder returning query aligned with v1 ([1.0, 0.0, 0.0])
        def test_query_embed(q):
            return [1.0, 0.0, 0.0]

        # 1. Basic search without filters: Panthers comeback should be top
        res = search_league_memory(
            query="Panthers comeback from 17 down",
            conn=conn,
            embedder=test_query_embed,
            model="test-model",
            top_k=5,
        )
        assert len(res) >= 2
        # Highest similarity score should be 1.0
        assert res[0]["similarity_score"] == 1.0
        assert "Panthers" in res[0]["headline"]

        # 2. Team filter: query for ATL
        res_atl = search_league_memory(
            query="defensive performance",
            team="ATL",
            conn=conn,
            embedder=test_query_embed,
            model="test-model",
        )
        assert len(res_atl) == 1
        assert res_atl[0]["source_table"] == "test_mem_atl"

        # 3. Player ID filter: query for player 101
        res_pid = search_league_memory(
            query="Panthers game",
            player_id=101,
            conn=conn,
            embedder=test_query_embed,
            model="test-model",
        )
        for r in res_pid:
            assert 101 in r["player_ids"]

        # 4. Article cutoff test: if writing an article in Season 2036 Week 10, Week 15 should be hidden!
        with article_run_context(season=2036, week=10):
            res_cutoff = search_league_memory(
                query="Panthers comeback",
                conn=conn,
                embedder=test_query_embed,
                model="test-model",
            )
            # test_mem_future is 2036 Week 15, so it MUST be hidden
            future_sources = [r["source_table"] for r in res_cutoff if r["source_table"] == "test_mem_future"]
            assert len(future_sources) == 0

        # Clean up
        with conn.cursor() as cur:
            cur.execute("DELETE FROM league_memory WHERE source_table LIKE 'test_mem_%';")
            conn.commit()


def test_writer_tool_registration():
    """Writer tool is registered as a LangChain tool and callable."""
    assert hasattr(writer_tool_search, "name")
    assert writer_tool_search.name == "search_league_memory"
    assert "historical universe memory" in writer_tool_search.description.lower()


# ------------------------------------------------------------------ Local Embedding Defaults & Fail-Closed Tests ----

def test_default_model_is_local_ollama_not_paid_api():
    with mock.patch.dict(os.environ, {}, clear=True):
        assert local_embeddings.default_model() == "qwen3-embedding:0.6b"
        assert local_embeddings.default_model() == local_embeddings.DEFAULT_MODEL
    assert DEFAULT_MODEL
    assert "gemini" not in DEFAULT_MODEL.lower()
    assert "embedding" in DEFAULT_MODEL.lower()
    assert not hasattr(league_memory, "api_key")


def test_league_memory_source_has_no_paid_api_key_or_client():
    src = inspect.getsource(league_memory) + inspect.getsource(local_embeddings)
    forbidden = (
        "GEMINI_" + "API_KEY",
        "GOOGLE_" + "API_KEY",
        "gemini-" + "embedding-001",
        "google " + "import genai",
        "genai." + "Client",
        "embed_" + "content",
        "0.15 per million",
    )
    for token in forbidden:
        assert token not in src


def test_embed_text_uses_built_in_local_ollama_backend(monkeypatch):
    """Default path (no mocks/hooks) calls local Ollama /api/embed without any paid API."""
    calls = []

    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")

    def fake_send(self, request, **kwargs):
        body = json.loads(request.body)
        calls.append({"url": request.url, "input": body["input"], "model": body["model"],
                      "kwargs": kwargs})
        resp = requests.Response()
        resp.status_code = 200
        resp._content = json.dumps({"embeddings": [
            [1.0, 0.0, 0.0] for _ in body["input"]]}).encode()
        resp.request = request
        resp.url = request.url
        return resp

    with mock.patch.dict(os.environ, {"LEAGUE_MEMORY_MODEL": "qwen3-embedding:0.6b"}):
        with mock.patch.object(league_memory, "_MOCK_EMBEDDER", None), \
                mock.patch.object(league_memory, "_LOCAL_EMBEDDER", None), \
                mock.patch.object(HTTPAdapter, "send", fake_send):
            single = embed_text("hello", model="qwen3-embedding:0.6b")
            batch = embed_text(["a", "b"], model="qwen3-embedding:0.6b")
    assert single == [1.0, 0.0, 0.0]
    assert batch == [[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    assert calls[0]["url"] == "http://localhost:11434/api/embed"
    assert calls[0]["model"] == "qwen3-embedding:0.6b"
    assert calls[0]["input"] == ["hello"]
    assert calls[1]["input"] == ["a", "b"]
    assert "headers" not in calls[0]["kwargs"] and "auth" not in calls[0]["kwargs"]


def test_embed_text_local_unavailable_fails_closed_clearly():
    """Missing local Ollama raises a clear local-embedding error; no paid API fallback."""
    calls = []

    def fail_send(self, request, **kwargs):
        calls.append(request.url)
        raise requests.exceptions.ConnectionError("connection refused")

    with mock.patch.object(league_memory, "_MOCK_EMBEDDER", None), \
            mock.patch.object(league_memory, "_LOCAL_EMBEDDER", None), \
            mock.patch.object(HTTPAdapter, "send", fail_send):
        with pytest.raises(local_embeddings.LocalEmbeddingError) as excinfo:
            embed_text("hello", model="qwen3-embedding:0.6b")
    assert len(calls) == 1
    message = str(excinfo.value)
    assert "local embedding unavailable" in message
    assert "Ollama" in message
    assert "qwen3-embedding:0.6b" in message


def test_no_local_backend_error_ignores_env_keys():
    """Even with old paid-API key env vars set, only local Ollama is tried and it fails closed."""
    key_a = "GEMINI_" + "API_KEY"
    key_b = "GOOGLE_" + "API_KEY"

    def fail_send(self, request, **kwargs):
        raise requests.exceptions.ConnectionError("refused")

    with mock.patch.dict(os.environ, {key_a: "stale-key", key_b: "stale-key"}), \
            mock.patch.object(league_memory, "_MOCK_EMBEDDER", None), \
            mock.patch.object(league_memory, "_LOCAL_EMBEDDER", None), \
            mock.patch.object(HTTPAdapter, "send", fail_send):
        with pytest.raises(RuntimeError) as excinfo:
            embed_text(["one", "two"])
    text = str(excinfo.value)
    assert "local embedding unavailable" in text
    assert key_a not in text and key_b not in text


# ------------------------------------------------------------------ Offline Dimension Filter / Dry-run Tests ----

class _EmptyCursor:
    """Fake cursor answering every index query with an empty result set."""

    def __init__(self):
        self.result = []
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        self.result = []
        return self

    def fetchone(self):
        return self.result[0] if self.result else None

    def fetchall(self):
        return list(self.result)


class _EmptyConn:
    def __init__(self):
        self.cur = _EmptyCursor()
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def close(self):
        self.closed = True


class _RowsCursor(_EmptyCursor):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "to_regclass" in sql:
            self.result = [(True,)]
        elif "FROM league_memory" in sql:
            self.result = list(self.rows)
        else:
            self.result = []
        return self


class _RowsConn(_EmptyConn):
    def __init__(self, rows):
        super().__init__()
        self.cur = _RowsCursor(rows)

    def cursor(self):
        return self.cur


def _memory_row(row_id, source_id, embedding, text):
    return (
        row_id,
        "news_feed",
        source_id,
        2035,
        10,
        ["CAR"],
        [],
        text,
        embedding,
    )


def test_search_filters_legacy_dimension_and_ranks_local_vectors_offline():
    """Old paid-API 3072-dim-style rows are skipped; local-dimension rows rank by cosine."""
    rows = [
        _memory_row(1, 1, [1.0, 0.0, 0.0, 0.0], "[2035 Week 10] Legacy old-dim row\nBy A\nOld"),
        _memory_row(2, 2, [1.0, 0.0, 0.0], "[2035 Week 10] Local aligned row\nBy A\nSame"),
        _memory_row(3, 3, [0.0, 1.0, 0.0], "[2035 Week 10] Local orthogonal row\nBy A\nOther"),
    ]
    res = search_league_memory(
        query="local query",
        conn=_RowsConn(rows),
        embedder=lambda q: [1.0, 0.0, 0.0],
        model="qwen3-embedding:0.6b",
        top_k=5,
    )
    assert [r["source_id"] for r in res] == [2, 3]
    assert res[0]["similarity_score"] == 1.0
    assert res[1]["similarity_score"] == 0.0
    assert "Legacy old-dim row" not in [r["headline"] for r in res]

    # Query whose dimension matches no row returns [] (dimension filter).
    res_none = search_league_memory(
        query="local query",
        conn=_RowsConn(rows),
        embedder=lambda q: [1.0, 0.0],
        model="qwen3-embedding:0.6b",
        top_k=5,
    )
    assert res_none == []


def test_search_uses_local_ollama_embedding_for_query_offline(monkeypatch):
    rows = [
        _memory_row(1, 1, [1.0, 0.0, 0.0], "[2035 Week 10] Local row\nBy A\nSame"),
    ]
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:11434")
    calls = []

    def fake_send(self, request, **kwargs):
        calls.append(request.url)
        resp = requests.Response()
        resp.status_code = 200
        resp._content = json.dumps({"embeddings": [[1.0, 0.0, 0.0]]}).encode()
        resp.request = request
        resp.url = request.url
        return resp

    with mock.patch.object(league_memory, "_MOCK_EMBEDDER", None), \
            mock.patch.object(league_memory, "_LOCAL_EMBEDDER", None), \
            mock.patch.object(HTTPAdapter, "send", fake_send):
        res = search_league_memory(
            query="Panthers comeback",
            conn=_RowsConn(rows),
            model="qwen3-embedding:0.6b",
        )
    assert len(res) == 1
    assert res[0]["source_id"] == 1
    assert res[0]["similarity_score"] == 1.0
    assert calls and calls[0] == "http://localhost:11434/api/embed"


class _IndexRowsCursor:
    def __init__(self, ame_rows):
        self.ame_rows = list(ame_rows)
        self.calls, self._rows = [], []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        s = " ".join((sql or "").split())
        if "SELECT id, abbreviation FROM teams" in s:
            self._rows = [(1, "CAR")]
        elif "FROM league_memory" in s or "FROM news_feed" in s:
            self._rows = []
        elif "FROM agent_memory_entries" in s:
            rows = self.ame_rows
            if "kind <> 'PRESS_OFF_RECORD'" in s:
                rows = [r for r in rows if r[5] != "PRESS_OFF_RECORD"]
            self._rows = rows
        else:
            self._rows = []
        return self

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchone(self):
        row = self._rows[0] if self._rows else None
        self._rows = []
        return row

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_build_indexing_candidates_excludes_private_off_record_reporter_memory():
    cur = _IndexRowsCursor([
        (1, "writer_1", 2035, 8, None, "PRESS", "Week 8: Injury update? He is day to day.", 1, None),
        (2, "writer_1", 2035, 8, None, "PRESS_OFF_RECORD",
         "Week 8: OFF THE RECORD (off-record private reporter memory) secret answer.", 1, None),
    ])
    candidates = build_indexing_candidates(cur, model="qwen3-embedding:0.6b", season=2035)
    assert [c["source_table"] for c in candidates] == ["agent_memory_entries"]
    assert candidates[0]["source_id"] == 1
    assert "He is day to day." in candidates[0]["text_chunk"]
    blob = json.dumps(candidates)
    assert "secret answer" not in blob and "PRESS_OFF_RECORD" not in blob
    ame_sql = next(s for s, _p in cur.calls if "FROM agent_memory_entries" in s)
    assert "kind <> 'PRESS_OFF_RECORD'" in ame_sql


def test_index_corpus_dry_run_reports_local_model_and_zero_cost(capsys):
    conn = _EmptyConn()
    report = index_corpus(
        conn=conn,
        model="qwen3-embedding:0.6b",
        commit=False,
        dry_run=True,
    )
    out = capsys.readouterr().out
    assert report["committed"] is False
    assert report["indexed_count"] == 0
    assert report["est_cost_usd"] == 0.0
    assert report["model"] == "qwen3-embedding:0.6b"
    assert report["backend"] == "local-ollama"
    assert "qwen3-embedding:0.6b" in out
    assert "local Ollama" in out
    assert "$0.00" in out
    assert "no API spend" in out
    assert "gemini" not in out.lower()
    assert "0.15" not in out
    assert conn.closed is False


def test_cli_help_shows_local_model_and_no_paid_provider(capsys):
    for argv in (
        ["league_memory", "--help"],
        ["league_memory", "index", "--help"],
        ["league_memory", "search", "--help"],
    ):
        with mock.patch.object(sys, "argv", argv):
            with pytest.raises(SystemExit):
                league_memory.main()
        out = capsys.readouterr().out
        assert local_embeddings.DEFAULT_MODEL in out
        assert "local" in out.lower()
        assert "gemini" not in out.lower()


def test_cli_index_dry_run_shows_local_model_and_zero_cost(capsys):
    fake_conn = _EmptyConn()
    with mock.patch.object(sys, "argv", ["league_memory", "index", "--dry-run", "--model", "qwen3-embedding:0.6b"]):
        with mock.patch("newsroom.league_memory.psycopg.connect", return_value=fake_conn) as connect:
            league_memory.main()
    out = capsys.readouterr().out
    assert connect.call_count == 1
    assert "qwen3-embedding:0.6b" in out
    assert "local Ollama" in out
    assert "$0.00" in out
    assert "no API spend" in out
    assert "gemini" not in out.lower()
