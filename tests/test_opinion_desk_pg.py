"""Opt-in scratch-PostgreSQL proof for the opinion desk migration and store path (PROJECT_SPEC §7.7b, D53).

Skipped unless ``MU_OPINION_DESK_TEST_DSN`` names a **scratch** PostgreSQL database (``mu_scratch_*``), never a
canonical database. Builds the full schema from ``db/init_db.sql`` when missing, applies
``2027_03_11_opinion_desk.sql`` twice (idempotent additive migration), stores one zero-FK validated card through
``newsroom.opinion_desk.store_card`` and rolls the store transaction back.
"""
import os
import pathlib

import pytest

from newsroom import opinion_desk as od

ROOT = pathlib.Path(__file__).resolve().parents[1]
DSN = os.environ.get("MU_OPINION_DESK_TEST_DSN", "")
MIGRATION = ROOT / "db/migrations/2027_03_11_opinion_desk.sql"

pytestmark = pytest.mark.skipif(
    not DSN or "mu_scratch_" not in DSN,
    reason="set MU_OPINION_DESK_TEST_DSN to a mu_scratch_* scratch database built from db/init_db.sql",
)


def test_migration_is_idempotent_and_store_card_round_trips_on_scratch_pg():
    import psycopg
    assert "mu_scratch_" in DSN
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.agent_memory_entries') IS NOT NULL")
        if not cur.fetchone()[0]:
            cur.execute((ROOT / "db/init_db.sql").read_text())
        cur.execute(MIGRATION.read_text())
        cur.execute(MIGRATION.read_text())          # replay is a no-op
        cur.execute("SELECT to_regclass('public.opinion_desk_cards'), to_regclass('public.opinion_desk_takes')")
        assert cur.fetchone() == ("opinion_desk_cards", "opinion_desk_takes")
        cur.execute("DELETE FROM opinion_desk_cards WHERE agent_id = 'pg_test_account'")
        cur.execute("DELETE FROM agent_memory_entries WHERE agent_id = 'pg_test_account'")
        cur.execute("DELETE FROM agent_season_calls WHERE agent_id = 'pg_test_account'")
        cur.execute("DELETE FROM persona_relationships WHERE persona_type = 'writer' AND persona_id = 'pg_test_person'")
    record = {
        "agent_id": "pg_test_account", "person_key": "pg_test_person", "season": 2035, "week": 9,
        "model": "glm-5.3-flash", "prompt_version": od.PROMPT_VERSION,
        "facts_packet_hash": "a" * 64, "validation_status": "validated", "voiced_safe": True,
        "card": {
            "agent_id": "pg_test_account", "person_key": "pg_test_person", "season": 2035, "week": 9,
            "takes": [{"ordinal": 1, "text": "The City1 Team1 look real to me.", "subject_type": "league",
                       "subject_id": None, "subject_name": "league", "lean": 1, "confidence": "medium",
                       "source_fact_ids": [], "voiced_safe": True, "supersedes_id": None, "change_note": None,
                       "team_id": None, "player_id": None}],
            "pick": None,
            "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": "best"}],
            "about": [{"type": "team", "id": 1, "lean": 1}],
        },
        "validation": {"issues": [], "attempts": 1, "takes": 1, "pick": False, "calls": 1, "about": 1},
    }
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        counts = od.store_card(cur, record)
        assert counts["card_id"] and counts["takes"] == 1 and counts["calls"] == 1 and counts["about"] == 1
        cur.execute("""SELECT facts_packet_hash, validation_status, voiced_safe, prompt_version, model
                       FROM opinion_desk_cards WHERE id = %s""", (counts["card_id"],))
        assert cur.fetchone() == ("a" * 64, "validated", True, od.PROMPT_VERSION, "glm-5.3-flash")
        cur.execute("""SELECT t.source, t.validation_status, t.voiced_safe, m.kind, m.text
                       FROM opinion_desk_takes t JOIN agent_memory_entries m ON m.id = t.memory_entry_id
                       WHERE t.card_id = %s""", (counts["card_id"],))
        assert cur.fetchone() == ("FACTS_PACKET", "validated", True, "TAKE", "The City1 Team1 look real to me.")
        cur.execute("SELECT call_type, made_week, article_id, result FROM agent_season_calls WHERE agent_id = %s",
                    ("pg_test_account",))
        assert cur.fetchone() == ("MVP", 9, None, "PENDING")
        cur.execute("SELECT trust FROM persona_relationships WHERE persona_type = 'writer' AND persona_id = %s "
                    "AND target_type = 'team' AND target_id = '1'", ("pg_test_person",))
        assert float(cur.fetchone()[0]) == pytest.approx(0.04)
        # replay of the same account-week is a no-op
        again = od.store_card(cur, {**record, "facts_packet_hash": "b" * 64})
        assert again["card_id"] is None and again["takes"] == 0
        conn.rollback()
