"""P5 gaps closure (T-36, docs/in_progress/P5_GAPS_CLOSURE_PLAN.md).

Offline only: migration SQL/ledger text checks, synthetic cursors, monkeypatched model callables, no Postgres, no
network, no PC, no Madden, no paid API.
"""
import hashlib
import json
import pathlib
import re

import pytest

from engines import coaching_carousel as cc
from engines import gm_llm
from engines.agent_loops import base
from engines.tuning import feature_readers_owners as RO

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "2027_03_10_staff_moves_tree_provenance.sql"
INIT_DB = ROOT / "db" / "init_db.sql"
TREE_COLUMNS = ("tree_edge", "mentor_coach", "mentor_id", "edge_kind", "tree_bonus", "tree_shadow")
SEASON = 2030


# --------------------------------------------------------------------------------------------- migration ---
def _sha256(path):
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(data).hexdigest()


def test_staff_tree_migration_is_additive_idempotent_and_linked_to_the_ledger():
    sql = MIGRATION.read_text()
    statements = [s.strip() for s in re.sub(r"--[^\n]*", "", sql).split(";") if s.strip()]
    assert statements[0].upper() == "BEGIN" and statements[-1].upper() == "COMMIT"
    for col in TREE_COLUMNS:
        assert re.search(rf"ALTER\s+TABLE\s+staff_moves\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+{col}\b",
                         sql, re.IGNORECASE), col
    assert not re.search(r"\b(DROP|UPDATE|DELETE|INSERT|TRUNCATE)\b", sql, re.IGNORECASE)
    # Fresh init_db mirror and generated ledger row match the migration file's checksum.
    init = INIT_DB.read_text()
    block = init[init.index("CREATE TABLE IF NOT EXISTS staff_moves"):init.index("CREATE INDEX IF NOT EXISTS staff_moves_season")]
    for col in TREE_COLUMNS:
        assert re.search(rf"\b{col}\b", block), col
    checksum = _sha256(MIGRATION)
    row = f"('2027_03_10_staff_moves_tree_provenance', '2027_03_10_staff_moves_tree_provenance.sql', '{checksum}', 'init_db.sql')"
    assert row in init


# ---------------------------------------------------------------------------------- coaching-tree reader ---
class TreeCursor:
    """Answers the staff_moves column probe and staff_moves row read; every statement recorded."""

    def __init__(self, *, columns=True, rows=()):
        self.columns, self.rows, self.sql, self._last = columns, list(rows), [], []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        if "information_schema.columns" in sql:
            self._last = [(c,) for c in ("tree_edge", "tree_shadow")] if self.columns else []
        elif "FROM staff_moves" in sql:
            self._last = list(self.rows)
        else:
            self._last = []

    def fetchall(self):
        return list(self._last)

    def fetchone(self):
        return self._last[0] if self._last else None


def test_staff_tree_column_probes_are_schema_qualified_and_shared(monkeypatch):
    """Both the carousel writer and the reader name a schema in the probe (M-5383 F2)."""
    cur = TreeCursor(columns=True)
    assert RO._staff_tree_columns(cur) is True
    probes = [s for s in cur.sql if "information_schema.columns" in s]
    assert probes and all("table_schema = current_schema()" in s for s in probes)
    writer_cur = TreeCursor(columns=True)
    assert cc._staff_tree_columns(writer_cur) == {"tree_edge", "tree_shadow"}
    assert all("table_schema = current_schema()" in s for s in writer_cur.sql)
    # The reader delegates to the carousel probe, so there is only one column check to keep in sync.
    monkeypatch.setattr(cc, "_staff_tree_columns", lambda c: set())
    assert RO._staff_tree_columns(object()) is False
    monkeypatch.setattr(cc, "_staff_tree_columns", lambda c: {"tree_edge", "tree_shadow"})
    assert RO._staff_tree_columns(object()) is True


def test_coaching_tree_reader_prefers_new_columns_and_reports_storage(tmp_path):
    prov = {"mentor_coach": "Ann Head", "mentor_id": "p:ann head", "edge_kind": "HC->COORD",
            "tree_bonus": 0.1, "followed_from_hc": None}
    shadow = {"evaluated": True, "flip": False}
    # The legacy inputs keys deliberately disagree so the test proves the columns win.
    legacy = {"tree_provenance": {"mentor_id": "legacy", "edge_kind": "SHARED_STAFF", "tree_bonus": 9.0},
              "tree_shadow": {"evaluated": True, "flip": True}}
    rows = [(1, "HC", "HIRED", "POACHED", "Bo Coord", json.dumps(legacy), json.dumps(prov),
             json.dumps(shadow), "Ann Head", "p:ann head", "HC->COORD", 0.1)]
    cur = TreeCursor(columns=True, rows=rows)
    section = RO.read(cur, "coaching_tree_hiring", {"season": SEASON, "mode": "active", "outputs_root": str(tmp_path)})
    metrics = {m["key"]: m for m in section["metrics"]}
    assert metrics["mentor_edges"]["value"] == {"HC->COORD": 1}
    assert metrics["tree_bonus_total"]["value"] == 0.1
    assert metrics["tree_shadow_flips"]["value"] == 0
    assert metrics["tree_storage"]["value"] == {"tree_edge_columns": 1, "tree_shadow_columns": 1, "legacy_inputs": 0}
    assert any("tree_edge/tree_shadow columns" in s for s in section["sources"])
    assert section["status"] == "REPORT_ONLY"
    assert all("SELECT" in s.upper() for s in cur.sql)


def test_coaching_tree_reader_reads_scalar_columns_when_jsonb_is_null(tmp_path):
    rows = [(1, "OC", "HIRED", "REHIRED", "Protege", None, None, json.dumps({"evaluated": True, "flip": True}),
             "Ann Head", "p:ann head", "HC->COORD", 0.3)]
    section = RO.read(TreeCursor(columns=True, rows=rows), "coaching_tree_hiring",
                      {"season": SEASON, "mode": "active", "outputs_root": str(tmp_path)})
    metrics = {m["key"]: m for m in section["metrics"]}
    assert metrics["mentor_edges"]["value"] == {"HC->COORD": 1}
    assert metrics["tree_bonus_total"]["value"] == 0.3
    assert metrics["tree_shadow_flips"]["value"] == 1
    assert metrics["tree_storage"]["value"] == {"tree_edge_columns": 1, "tree_shadow_columns": 1, "legacy_inputs": 0}


def test_coaching_tree_reader_falls_back_to_legacy_inputs_without_the_columns(tmp_path):
    legacy = {"tree_provenance": {"mentor_id": "p:old", "edge_kind": "HC->COORD", "tree_bonus": 0.2},
              "tree_shadow": {"evaluated": True, "flip": True}}
    rows = [(1, "HC", "HIRED", "POACHED", "Old", json.dumps(legacy), None, None, None, None, None, None)]
    section = RO.read(TreeCursor(columns=False, rows=rows), "coaching_tree_hiring",
                      {"season": SEASON, "mode": "active", "outputs_root": str(tmp_path)})
    metrics = {m["key"]: m for m in section["metrics"]}
    assert metrics["mentor_edges"]["value"] == {"HC->COORD": 1}
    assert metrics["tree_shadow_flips"]["value"] == 1
    assert metrics["tree_storage"]["value"] == {"tree_edge_columns": 0, "tree_shadow_columns": 0, "legacy_inputs": 2}


# ------------------------------------------------------------------------------- MU_NO_LLM enforcement ---
def test_agent_loop_refuses_a_supplied_callable_when_mu_no_llm_is_on(monkeypatch):
    monkeypatch.setenv("MU_NO_LLM", "1")
    calls = []

    def boom(prompt):
        calls.append(prompt)
        raise AssertionError("model must not be called under MU_NO_LLM=1")

    store = base.MemoryStore()
    row = base.decide(
        None, league_id=1, season=SEASON, tick=1, kind="CHART", subject="team:1:chart",
        options=[base.Option("NEUTRAL", "KEEP", {}, "keep"), base.Option("SWAP", "SWAP", {}, "swap")],
        persona={"traits": []}, weights={"NEUTRAL": 1.0, "SWAP": 0.0}, facts={}, seen=True, llm=boom,
        store=store,
    )
    assert calls == []
    assert row["choice_source"] == "POLICY" and row["text"] is None
    assert gm_llm.call(boom, "prompt") is None and calls == []
    assert base.make_loop_llm() is None


def test_agent_loop_uses_grounded_model_answer_when_mu_no_llm_is_off(monkeypatch):
    monkeypatch.delenv("MU_NO_LLM", raising=False)
    calls = []

    def fake(prompt):
        calls.append(prompt)
        return json.dumps({"choice": "SWAP", "message": "We need a change."})

    store = base.MemoryStore()
    row = base.decide(
        None, league_id=1, season=SEASON, tick=1, kind="CHART", subject="team:1:chart",
        options=[base.Option("NEUTRAL", "KEEP", {}, "keep"), base.Option("SWAP", "SWAP", {}, "swap")],
        persona={"traits": []}, weights={"NEUTRAL": 1.0, "SWAP": 0.0}, facts={}, seen=True, llm=fake,
        store=store,
    )
    assert len(calls) == 1
    assert row["choice_source"] == "MODEL" and row["chosen_key"] == "SWAP"
