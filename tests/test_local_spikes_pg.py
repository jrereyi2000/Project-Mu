"""Opt-in scratch-Postgres proofs for the local-spikes harness (audit M-5796 M2, M3, L6).

Skipped unless ``MU_LOCAL_SPIKES_TEST_DSN`` names a ``mu_scratch_*`` database (never a
canonical database).  Every test uses only that scratch database (plus one throwaway
``mu_scratch_*`` database created and dropped by the override test) and cleans up its rows.
"""
import os
import pathlib
import uuid

import pytest

from tools import local_spikes as SPIKES

ROOT = pathlib.Path(__file__).resolve().parents[1]
DSN = os.environ.get("MU_LOCAL_SPIKES_TEST_DSN", "").strip()

pytestmark = pytest.mark.skipif(
    not DSN or "mu_scratch_" not in DSN,
    reason="set MU_LOCAL_SPIKES_TEST_DSN to a mu_scratch_* scratch database built from db/init_db.sql",
)


def _dbname(dsn: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    return str(conninfo_to_dict(dsn)["dbname"])


def _ensure_schema() -> None:
    import psycopg

    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute((ROOT / "db" / "init_db.sql").read_text())


def test_connect_read_only_verifies_database_and_refuses_writes(monkeypatch):
    import psycopg

    _ensure_schema()
    name = _dbname(DSN)
    monkeypatch.setenv("DATABASE_URL", DSN)
    conn = SPIKES.connect_read_only(name)
    try:
        assert SPIKES._actual_database(conn) == name
        with conn.cursor() as cur:
            with pytest.raises(Exception) as excinfo:
                cur.execute("CREATE TABLE zz_local_spikes_should_not_exist (i int)")
            assert "read-only" in str(excinfo.value).lower() or "readonly" in type(
                excinfo.value).__name__.lower()
        conn.rollback()
        with conn.cursor() as cur:
            with pytest.raises(Exception):
                cur.execute("INSERT INTO press_conferences "
                            "(season, week, game_id, team_id, subject_name, controller, status, facts) "
                            "VALUES (2026, 1, 1, 1, 'x', 'AGENT', 'CLOSED', '{}')")
        conn.rollback()
    finally:
        conn.close()


def test_explicit_db_beats_database_url_and_missing_db_fails(monkeypatch):
    import psycopg

    other = f"mu_scratch_ls_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {other} WITH TEMPLATE template0")
        try:
            monkeypatch.setenv("DATABASE_URL", DSN)
            conn = SPIKES.connect_read_only(other)
            try:
                assert SPIKES._actual_database(conn) == other
            finally:
                conn.close()
            missing = f"mu_scratch_missing_{uuid.uuid4().hex[:8]}"
            with pytest.raises(Exception):
                SPIKES.connect_read_only(missing)
        finally:
            admin.execute(f"DROP DATABASE IF EXISTS {other} WITH (FORCE)")


def test_extract_archived_filters_off_record_and_fallback_on_scratch_pg(monkeypatch):
    import json

    import psycopg

    _ensure_schema()
    name = _dbname(DSN)
    conf_id = 987654321
    def _delete_rows(cur):
        for table in ("press_turns", "press_attendees", "press_hands", "press_conferences"):
            cur.execute(f"DELETE FROM {table} WHERE conference_id = %s" if table != "press_conferences"
                        else "DELETE FROM press_conferences WHERE id = %s", (conf_id,))

    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SET session_replication_role = replica")
        _delete_rows(cur)
        try:
            cur.execute(
                "INSERT INTO press_conferences "
                "(id, season, week, game_id, team_id, subject_type, subject_id, subject_name, "
                " controller, status, facts) "
                "VALUES (%s, 2026, 5, 1, 1, 'coach', 9, 'Test Coach', 'AGENT', 'CLOSED', '{}')",
                (conf_id,))
            cur.execute(
                "INSERT INTO press_attendees (conference_id, agent_id, person_key, role) VALUES "
                "(%s, 'R1', 'R1', 'BEAT'), (%s, 'R2', 'R2', 'BEAT')", (conf_id, conf_id))
            cur.execute(
                "INSERT INTO press_hands (conference_id, round, agent_id, picked, pick_source) VALUES "
                "(%s, 1, 'R1', TRUE, 'AGENT'), (%s, 1, 'R2', FALSE, NULL)", (conf_id, conf_id))
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, agent_id, kind, text, source, on_record) "
                "VALUES (%s, 1, 'SUBJECT', NULL, 'ANSWER', 'OFF THE RECORD SECRET', 'USER', FALSE)",
                (conf_id,))
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, agent_id, kind, text, source, on_record) "
                "VALUES (%s, 2, 'REPORTER', 'R1', 'QUESTION', 'fallback question?', 'FALLBACK', TRUE) "
                "RETURNING id", (conf_id,))
            fallback_turn_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, agent_id, kind, text, source, on_record) "
                "VALUES (%s, 3, 'REPORTER', 'R2', 'QUESTION', 'on-record question?', 'AGENT', TRUE) "
                "RETURNING id", (conf_id,))
            agent_turn_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO press_turns (conference_id, seq, speaker, agent_id, kind, text, source, on_record) "
                "VALUES (%s, 4, 'SUBJECT', NULL, 'ANSWER', 'on-record answer', 'AGENT', TRUE)",
                (conf_id,))
            monkeypatch.setenv("DATABASE_URL", DSN)
            data = SPIKES.extract_archived(name)
            blob = json.dumps(data["decision_cases"])
            assert "OFF THE RECORD SECRET" not in blob
            ids = {case["id"] for case in data["decision_cases"]}
            assert f"reporter_action:{fallback_turn_id}" not in ids
            assert f"reporter_action:{agent_turn_id}" in ids
            assert f"coach_pick:{conf_id}:1" in ids
            case = next(c for c in data["decision_cases"]
                        if c["id"] == f"reporter_action:{agent_turn_id}")
            assert case["target"] == "ASK"
            assert "OFF THE RECORD SECRET" not in case["state"]
            assert all(c.get("meta", {}).get("source") != "FALLBACK"
                       for c in data["decision_cases"])
        finally:
            _delete_rows(cur)
