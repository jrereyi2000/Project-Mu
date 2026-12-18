"""Opt-in scratch-PostgreSQL proof for the opinion desk migration and store path (PROJECT_SPEC §7.7b, D53).

Skipped unless ``MU_OPINION_DESK_TEST_DSN`` names a **scratch** PostgreSQL database (``mu_scratch_*``), never a
canonical database. Builds the full schema from ``db/init_db.sql`` when missing, applies
``2027_03_11_opinion_desk.sql`` twice (idempotent additive migration), stores one zero-FK validated card through
``newsroom.opinion_desk.store_card`` and rolls the store transaction back.
"""
import json
import os
import pathlib

import pytest

from newsroom import opinion_desk as od

ROOT = pathlib.Path(__file__).resolve().parents[1]
DSN = os.environ.get("MU_OPINION_DESK_TEST_DSN", "")
MIGRATION = ROOT / "db/migrations/2027_03_11_opinion_desk.sql"


def _ensure_schema():
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.agent_memory_entries') IS NOT NULL, "
                    "to_regclass('public.opinion_desk_cards') IS NOT NULL")
        memory_ready, desk_ready = cur.fetchone()
        if not memory_ready:
            cur.execute((ROOT / "db/init_db.sql").read_text())
        if not desk_ready:
            cur.execute(MIGRATION.read_text())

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


def test_withheld_press_turns_never_reach_press_excerpts_on_scratch_pg():
    import psycopg
    assert "mu_scratch_" in DSN
    _ensure_schema()
    t1, t2, t3 = 98801, 98802, 98804
    gid = 98803
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        try:
            cur.execute("INSERT INTO teams (id, name) VALUES (%s, 'Team1'), (%s, 'Team2'), (%s, 'Team3')",
                        (t1, t2, t3))
            cur.execute("INSERT INTO games (id, season, week, home_team_id, away_team_id) VALUES (%s, 2035, 8, %s, %s)",
                        (gid, t1, t2))
            cur.execute(
                "INSERT INTO press_conferences (id, season, week, game_id, team_id, subject_name, controller, "
                "status, facts) VALUES (98804, 2035, 8, %s, %s, 'Dave Canales', 'USER', 'CLOSED', '{}'), "
                "(98805, 2035, 8, %s, %s, 'Coach Two', 'AGENT', 'CLOSED', '{}'), "
                "(98806, 2035, 9, %s, %s, 'Current Week Coach', 'AGENT', 'CLOSED', '{}')",
                (gid, t1, gid, t2, gid, t3))
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, kind, text, source, on_record) VALUES "
                "(98804, 1, 'SUBJECT', 'OPENING', 'We have to play better.', 'AGENT', TRUE), "
                "(98804, 2, 'REPORTER', 'QUESTION', 'What now?', 'AGENT', TRUE), "
                "(98804, 3, 'SUBJECT', 'ANSWER', 'I am going to retire tomorrow.', 'USER', FALSE), "
                "(98804, 4, 'REPORTER', 'QUESTION', 'Injury update?', 'AGENT', TRUE), "
                "(98804, 5, 'SUBJECT', 'ANSWER', 'He is day to day and we will see.', 'AGENT', TRUE), "
                "(98805, 1, 'SUBJECT', 'OPENING', 'Withheld opening words.', 'USER', FALSE), "
                "(98805, 2, 'REPORTER', 'QUESTION', 'Withheld question words?', 'AGENT', FALSE), "
                "(98805, 3, 'SUBJECT', 'ANSWER', 'Withheld answer words.', 'USER', FALSE), "
                "(98806, 1, 'SUBJECT', 'OPENING', 'Current week opening words.', 'AGENT', TRUE)")
            out = od.load_press_excerpts(cur, 2035, 9)
            assert [p["conference_id"] for p in out] == [98804]
            item = out[0]
            assert item["opening"] == "We have to play better."
            assert item["exchanges"] == [{"question": "Injury update?",
                                          "answer": "He is day to day and we will see."}]
            blob = json.dumps(out)
            for secret in ("retire tomorrow", "Withheld", "Current week opening"):
                assert secret not in blob
        finally:
            conn.rollback()


def test_rejected_validation_persists_codes_only_and_replay_is_noop_on_scratch_pg():
    import psycopg
    from tests.test_opinion_desk import account, augmented_ctx, card_json, cfg, take
    assert "mu_scratch_" in DSN
    _ensure_schema()
    pkt = od.packet_from_context(augmented_ctx())
    acct = account("pg_m5764_reject", team_id=1)
    agent_ids = ["pg_m5764_reject"]

    def cleanup():
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM opinion_desk_cards WHERE agent_id = ANY(%s)", (agent_ids,))
            cur.execute("DELETE FROM agent_memory_entries WHERE agent_id = ANY(%s)", (agent_ids,))
            cur.execute("DELETE FROM agent_season_calls WHERE agent_id = ANY(%s)", (agent_ids,))
            cur.execute("DELETE FROM agent_predictions WHERE agent_id = ANY(%s)", (agent_ids,))
            cur.execute("DELETE FROM persona_relationships WHERE persona_type = 'writer' "
                        "AND persona_id = ANY(%s)", (agent_ids,))
            conn.commit()

    cleanup()
    try:
        secret_quote = 'Dave Canales said, "Sensitive invented coach speech here."'
        llm = lambda prompt, label: card_json([take(secret_quote, "league", None)])
        res = od.run_opinion_desk_week(DSN, 2081, 2, llm_fn=llm, config=cfg(enabled=True, similarity_threshold=1.0),
                                       log=lambda *a, **k: None, facts_packet=pkt, accounts=[acct],
                                       existing_cards=set(), prior_takes={}, corpus=[])
        assert res["status"] == "published" and res["cards"] == 1 and res["takes"] == 0
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("SELECT validation_status, validation::text FROM opinion_desk_cards "
                        "WHERE agent_id = %s AND season = 2081 AND week = 2", ("pg_m5764_reject",))
            status, validation_text = cur.fetchone()
            assert status == "empty"
            assert "Sensitive invented coach speech" not in validation_text
            validation = json.loads(validation_text)
            assert any(i["kind"] == "head_coach_quote" for i in validation["issues"])
            assert all(set(i) <= {"kind", "take_index", "field"} for i in validation["issues"])
            cur.execute("SELECT row_to_json(t)::text FROM opinion_desk_cards t WHERE agent_id = %s",
                        ("pg_m5764_reject",))
            assert "Sensitive invented coach speech" not in cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM opinion_desk_takes WHERE agent_id = %s", ("pg_m5764_reject",))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM agent_memory_entries WHERE agent_id = %s", ("pg_m5764_reject",))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM opinion_desk_cards WHERE agent_id = %s", ("pg_m5764_reject",))
            assert cur.fetchone()[0] == 1
        replay = od.run_opinion_desk_week(DSN, 2081, 2, llm_fn=llm,
                                          config=cfg(enabled=True, similarity_threshold=1.0),
                                          log=lambda *a, **k: None, facts_packet=pkt, accounts=[acct],
                                          existing_cards=None, prior_takes={}, corpus=[])
        assert replay["status"] == "published" and replay["cards"] == 0 and replay["skipped_existing"] == 1
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM opinion_desk_cards WHERE agent_id = %s", ("pg_m5764_reject",))
            assert cur.fetchone()[0] == 1
    finally:
        cleanup()
