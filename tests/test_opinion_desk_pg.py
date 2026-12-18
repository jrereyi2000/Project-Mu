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


# ---------------------------------------------------- M-5913 recheck PG regressions (H1, H2, H3, L3) ---

def _cleanup_agents(cur, agent_ids, extra_press_conf=None):
    cur.execute("DELETE FROM opinion_desk_takes WHERE agent_id = ANY(%s)", (list(agent_ids),))
    cur.execute("DELETE FROM opinion_desk_cards WHERE agent_id = ANY(%s)", (list(agent_ids),))
    cur.execute("DELETE FROM agent_memory_entries WHERE agent_id = ANY(%s)", (list(agent_ids),))
    cur.execute("DELETE FROM agent_predictions WHERE agent_id = ANY(%s)", (list(agent_ids),))
    cur.execute("DELETE FROM agent_season_calls WHERE agent_id = ANY(%s)", (list(agent_ids),))
    cur.execute("DELETE FROM persona_relationships WHERE persona_type = 'writer' AND persona_id = ANY(%s)",
                (list(agent_ids),))


def test_h1_close_effects_stores_off_record_memory_labelled_and_keeps_it_out_of_desk_prompts():
    import psycopg
    from newsroom import agent_memory, opinion_desk as od2, press_room as pr, relationships
    from tests.test_opinion_desk import account, augmented_ctx, card_json, cfg, take
    assert "mu_scratch_" in DSN
    _ensure_schema()
    agent_id = "pg_h1_agent"
    secret_answer = "I am going to retire tomorrow for sure."
    secret_question = "Are you retiring tomorrow?"
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM teams WHERE name = 'PgHOne'")
        row = cur.fetchone()
        if row:
            tid = row[0]
        else:
            cur.execute("INSERT INTO teams(name, city, abbreviation) VALUES ('PgHOne', 'PgCity', 'PHO') RETURNING id")
            tid = cur.fetchone()[0]
        cur.execute("SELECT id FROM teams WHERE name = 'PgHTwo'")
        row = cur.fetchone()
        if row:
            oid = row[0]
        else:
            cur.execute("INSERT INTO teams(name, city, abbreviation) VALUES ('PgHTwo', 'PgCity', 'PHT') RETURNING id")
            oid = cur.fetchone()[0]
        cur.execute("DELETE FROM agent_memories WHERE agent_id = %s", (agent_id,))
        cur.execute("INSERT INTO agent_memories(agent_id, archetype, handle, display_name) "
                    "VALUES (%s, 'LOCAL_BEAT_REPORTER', '@pgh1', 'PG H One')", (agent_id,))
        cur.execute("INSERT INTO games(season, week, home_team_id, away_team_id, home_score, away_score, status) "
                    "VALUES (2087, 8, %s, %s, 20, 17, 'COMPLETED') RETURNING id", (tid, oid))
        gid = cur.fetchone()[0]
        cur.execute("INSERT INTO press_conferences(season, week, game_id, team_id, subject_name, controller, "
                    "status, facts) VALUES (2087, 8, %s, %s, 'Dave Canales', 'USER', 'REVIEW', '{}') RETURNING id",
                    (gid, tid))
        pid = cur.fetchone()[0]
        cur.execute("INSERT INTO press_attendees(conference_id, agent_id, person_key, role) "
                    "VALUES (%s, %s, %s, 'BEAT')", (pid, agent_id, agent_id))
        cur.execute("INSERT INTO press_turns(conference_id, seq, speaker, agent_id, kind, text, source) "
                    "VALUES (%s, 1, 'REPORTER', %s, 'QUESTION', %s, 'AGENT') RETURNING id",
                    (pid, agent_id, secret_question))
        q1 = cur.fetchone()[0]
        cur.execute("INSERT INTO press_turns(conference_id, seq, speaker, kind, text, source, reply_to) "
                    "VALUES (%s, 2, 'SUBJECT', 'ANSWER', %s, 'USER', %s) RETURNING id", (pid, secret_answer, q1))
        a1 = cur.fetchone()[0]
        cur.execute("INSERT INTO press_turns(conference_id, seq, speaker, agent_id, kind, text, source) "
                    "VALUES (%s, 3, 'REPORTER', %s, 'QUESTION', 'Injury update?', 'AGENT') RETURNING id",
                    (pid, agent_id))
        q2 = cur.fetchone()[0]
        cur.execute("INSERT INTO press_turns(conference_id, seq, speaker, kind, text, source, reply_to) "
                    "VALUES (%s, 4, 'SUBJECT', 'ANSWER', 'He is day to day and we will see.', 'AGENT', %s) "
                    "RETURNING id", (pid, q2))
        a2 = cur.fetchone()[0]
        cur.execute("UPDATE press_conferences SET status = 'CLOSED' WHERE id = %s", (pid,))
        cur.execute("DELETE FROM press_turns WHERE id IN (%s, %s)", (q1, a1))
        cur.execute("INSERT INTO press_turns(id, conference_id, seq, speaker, agent_id, kind, text, source, on_record, reply_to) "
                    "VALUES (%s, %s, 1, 'REPORTER', %s, 'QUESTION', %s, 'AGENT', TRUE, NULL)", (q1, pid, agent_id, secret_question))
        cur.execute("INSERT INTO press_turns(id, conference_id, seq, speaker, kind, text, source, on_record, reply_to) "
                    "VALUES (%s, %s, 2, 'SUBJECT', 'ANSWER', %s, 'USER', FALSE, %s)", (a1, pid, secret_answer, q1))
    judged = {"exchanges": [{"turn_id": a2, "relationship_kind": "support", "outcome": "positive",
                             "significance": "routine", "reason": "He answered the injury question."}],
              "treatment": None,
              "memory": f"{secret_answer} {secret_question}"}
    prompts = []

    def fake_judge(prompt):
        prompts.append(prompt)
        return json.dumps(judged)

    try:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("UPDATE press_conferences SET status = 'REVIEW' WHERE id = %s", (pid,))
            conn.commit()
        # edit_user(on_record=False) -> approve -> close_effects, as in the audit repro
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            pr.edit_user(cur, pid, a1, on_record=False)
            pr.approve(cur, pid)
            conn.commit()
        res = pr.close_effects(DSN, pid, fake_judge)
        assert res["status"] == "ok" and res["memories"] == 1
        assert prompts and secret_answer not in prompts[0] and secret_question not in prompts[0]
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("SELECT kind, text FROM agent_memory_entries WHERE agent_id = %s ORDER BY id",
                        (agent_id,))
            rows = cur.fetchall()
            on_record = [text or "" for kind, text in rows if kind == "PRESS"]
            off_record = [text or "" for kind, text in rows if kind == "PRESS_OFF_RECORD"]
            assert on_record and off_record and len(on_record) == 1 and len(off_record) == 1
            # JR Q1 yes: the off-record answer/question is stored and labelled in the reporter's own memory
            assert secret_answer in off_record[0] and secret_question in off_record[0]
            assert "off the record" in off_record[0].lower() and "off-record" in off_record[0].lower()
            assert "never repeat or publish" in off_record[0].lower()
            assert all(secret_answer not in text and secret_question not in text for text in on_record)
            assert any("Injury update?" in text and "He is day to day and we will see." in text
                       for text in on_record)
            cur.execute("SELECT judgment::text FROM press_attendees WHERE conference_id = %s AND agent_id = %s",
                        (pid, agent_id))
            judgment_text = cur.fetchone()[0] or ""
            assert secret_answer not in judgment_text and secret_question not in judgment_text
            assert "He answered the injury question." in judgment_text
            block = agent_memory.build_memory_block(cur, agent_id, 2087, 9, tid) or ""
            assert secret_answer not in block and secret_question not in block
            assert "off the record" not in block.lower()
            assert "He is day to day and we will see." in block
        captured = []
        acct = account(agent_id, team_id=tid)
        res2 = od2.run_opinion_desk_week(
            DSN, 2087, 9, config=cfg(enabled=True, similarity_threshold=1.0, max_attempts=1),
            accounts=[acct], facts_packet=od2.packet_from_context(augmented_ctx(week=9)),
            llm_fn=lambda p, l: (captured.append(p), card_json([take("I like this team a lot right now.",
                                                                    "league", None)]))[1],
            existing_cards=set(), prior_takes={}, corpus=[], log=None)
        assert res2["status"] == "published" and captured
        assert secret_answer not in captured[0] and secret_question not in captured[0]
        assert "off the record" not in captured[0].lower()
        assert "He is day to day and we will see." in captured[0]
    finally:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _cleanup_agents(cur, [agent_id])
            cur.execute("DELETE FROM press_attendees WHERE conference_id = %s", (pid,))
            cur.execute("DELETE FROM press_turns WHERE conference_id = %s", (pid,))
            cur.execute("DELETE FROM press_conferences WHERE id = %s", (pid,))
            cur.execute("DELETE FROM games WHERE id = %s", (gid,))
            cur.execute("DELETE FROM agent_memories WHERE agent_id = %s", (agent_id,))
            conn.commit()


def test_quote_matrix_stores_zero_rows_and_controls_keep_on_scratch_pg():
    import psycopg
    from tests.test_opinion_desk import account, augmented_ctx, card_json, cfg, take
    assert "mu_scratch_" in DSN
    _ensure_schema()
    pkt = od.packet_from_context(augmented_ctx())
    bad = [
        'Dave Canales said, "I quit today for good.',
        'Dave Canales said, \u201cI quit today for good.',
        'Dave Canales said, \u201cI quit today for good."',
        "Dave Canales said, 'I don't care anymore.'",
        'Dave Canales said, "I quit\ntoday for good."',
        'Dave Canales said, \u201eI quit today for good.\u201c',
        'Dave Canales said, \u00abI quit today for good.\u00bb',
        'Dave Canales said, `I quit today for good.`',
        'Dave Canales said, \uff02I quit today for good.\uff02',
        'Dave Canales was blunt. "I quit today for good," he said.',
        'Dave Canales walked to the podium. "I quit today for good."',
        'Dave Canales joked, "I quit today for good."',
        'Dave said, "I quit."',
        'Dave Canales said, "We own it." Then came "I quit today for good."',
    ]
    controls = [
        'The Team1\'s offense and Team2\'s defense both scare me.',
        'Dave Canales said, "We own it. We have to play better."',
        'Our coach said, "We own it."',
    ]
    bad_ids = [f"pg_quote_bad_{i}" for i in range(len(bad))]
    good_ids = [f"pg_quote_ok_{i}" for i in range(len(controls))]
    accounts = [account(aid, team_id=None) for aid in bad_ids + good_ids]
    replies = {}
    for aid, text in zip(bad_ids, bad):
        replies[aid] = card_json([take(text, "league", None)])
    for aid, text in zip(good_ids, controls):
        replies[aid] = card_json([take(text, "league", None)])
    all_ids = bad_ids + good_ids
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_agents(cur, all_ids)
        conn.commit()
    try:
        res = od.run_opinion_desk_week(
            DSN, 2088, 9, llm_fn=lambda p, l: replies[l.split()[-1]],
            config=cfg(enabled=True, similarity_threshold=1.0, max_attempts=1),
            accounts=accounts, facts_packet=pkt, existing_cards=set(), prior_takes={}, corpus=[], log=None)
        assert res["status"] == "published" and res["cards"] == len(all_ids)
        assert res["takes"] == len(controls)
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM opinion_desk_takes WHERE agent_id = ANY(%s)", (bad_ids,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM agent_memory_entries WHERE agent_id = ANY(%s)", (bad_ids,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM opinion_desk_takes WHERE agent_id = ANY(%s)", (good_ids,))
            assert cur.fetchone()[0] == len(controls)
            cur.execute("SELECT count(*) FROM agent_memory_entries WHERE agent_id = ANY(%s)", (good_ids,))
            assert cur.fetchone()[0] == len(controls)
    finally:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _cleanup_agents(cur, all_ids)
            conn.commit()


def test_h3_free_text_fields_and_nul_do_not_persist_or_lose_week_on_scratch_pg():
    import psycopg
    from newsroom import agent_memory
    from tests.test_opinion_desk import account, augmented_ctx, card_json, cfg, take
    assert "mu_scratch_" in DSN
    _ensure_schema()
    pkt = od.packet_from_context(augmented_ctx())
    secret = 'Dave Canales said, "I quit today for good."'
    mixed_reply = json.dumps({
        "takes": [take(secret, "team", 1),
                  take("I like this team a lot right now.", "league", None,
                       subject_name=secret, change_note=secret + " 99-0 Vontavious")],
        "pick": None,
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": secret}],
        "about": []})
    onlycall_reply = json.dumps({
        "takes": [],
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": secret}],
        "pick": None, "about": []})
    clean_reply = json.dumps({
        "takes": [take("Give me the running game every single day.", "league", None,
                       subject_name="x" * 161, change_note="I was wrong about the defense.")],
        "pick": None,
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": "will win it"}],
        "about": []})
    nul_reply = card_json([take("Nobody wants\x00 to say it but this is fun.", "league", None)])
    good_reply = card_json([take("My gut says the defense wins this thing.", "league", None)])
    ids = ["pg_h3_mixed", "pg_h3_onlycall", "pg_h3_clean", "pg_l3_good", "pg_l3_nul"]
    replies = dict(zip(ids, [mixed_reply, onlycall_reply, clean_reply, good_reply, nul_reply]))
    accounts = [account(aid, team_id=None) for aid in ids]
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_agents(cur, ids)
        conn.commit()
    try:
        res = od.run_opinion_desk_week(
            DSN, 2089, 9, llm_fn=lambda p, l: replies[l.split()[-1]],
            config=cfg(enabled=True, similarity_threshold=1.0, max_attempts=1),
            accounts=accounts, facts_packet=pkt, existing_cards=set(), prior_takes={}, corpus=[], log=None)
        assert res["status"] == "published"
        assert res["cards"] == len(ids)
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            for table in ("opinion_desk_cards", "opinion_desk_takes", "agent_memory_entries",
                          "agent_season_calls", "agent_predictions"):
                cur.execute(f"SELECT agent_id, row_to_json(t)::text FROM {table} t WHERE agent_id = ANY(%s)",
                            (ids,))
                for aid, rowtext in cur.fetchall():
                    assert secret not in rowtext, (table, aid, rowtext)
                    assert "99-0" not in rowtext and "Vontavious" not in rowtext, (table, aid, rowtext)
            cur.execute("SELECT subject_name, change_note FROM opinion_desk_takes WHERE agent_id = %s",
                        ("pg_h3_mixed",))
            assert cur.fetchone() == ("league", None)
            cur.execute("SELECT count(*) FROM agent_season_calls WHERE agent_id = %s", ("pg_h3_mixed",))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT subject_name, change_note FROM opinion_desk_takes WHERE agent_id = %s",
                        ("pg_h3_clean",))
            assert cur.fetchone() == ("league", "I was wrong about the defense.")
            cur.execute("SELECT detail FROM agent_season_calls WHERE agent_id = %s", ("pg_h3_clean",))
            assert cur.fetchone() == ("will win it",)
            cur.execute("SELECT count(*) FROM opinion_desk_cards WHERE agent_id = %s", ("pg_h3_onlycall",))
            assert cur.fetchone()[0] == 1
            # L3: NUL stripped and the good card beside it still stored
            cur.execute("SELECT text FROM agent_memory_entries WHERE agent_id = %s", ("pg_l3_nul",))
            nul_texts = [r[0] for r in cur.fetchall()]
            assert nul_texts and all("\x00" not in t for t in nul_texts)
            cur.execute("SELECT count(*) FROM agent_memory_entries WHERE agent_id = %s", ("pg_l3_good",))
            assert cur.fetchone()[0] == 1
            block = agent_memory.build_memory_block(cur, "pg_h3_onlycall", 2089, 10, None) or ""
            assert secret not in block and "Vontavious" not in block
            block2 = agent_memory.build_memory_block(cur, "pg_h3_mixed", 2089, 10, None) or ""
            assert secret not in block2 and "Vontavious" not in block2
    finally:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _cleanup_agents(cur, ids)
            conn.commit()
