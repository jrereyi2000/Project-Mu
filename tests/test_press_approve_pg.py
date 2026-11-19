"""P8-09's approval path against real Postgres: the CLOSED commit, the truthful effect flags and the wakeup.

`data/audit_reports/audit-codex/older-podium.md` reproduced the HIGH on a real database: `POST .../approve`
started its worker on a **different connection while the request's transaction was still open**, waited for it
in that state, and READ COMMITTED handed the worker the previous `REVIEW` row. `close_effects` therefore answered
`{"status": "not_closed"}`, the wrapper labelled it `effects_started: true`, and the wakeup check saw `REVIEW` and
held — response `CLOSED / effects_started:true / wakeup_started:false / effects_note:null`, dispatch count 0,
`effects_applied: false`. The unit tests stub the worker or its readers, so only a real database can show the
ordering.

This suite is the report's fixture, against the real schema from `db/init_db.sql`: a completed game owned by a
USER team and that team's presser in REVIEW. Only the final queue dispatch (`server.api.start_local_wakeup`) is
stubbed — the `maybe_start_team_wakeup` eligibility (league season, the presser holding the wakeup, the Local Beat
check) and `press_room.close_effects` are the real code. It proves, in order: the clean approval reports
`effects_applied true`, both flags true, one dispatch and no note; a disabled wakeup is `false` with no note; and
an effects failure is reported with its reason, leaves the presser retryable, and a retry applies the effects
once and never twice.

The database is a scratch one, built from `db/init_db.sql`; the test seeds only its own two teams and game and
deletes them again. Gated on `MU_PRESS_APPROVE_DSN` (no DSN, no run), so the offline suite skips it:

    docker exec madden-db psql -U postgres -c 'CREATE DATABASE mu_scratch_builder_72_test'
    MU_PRESS_APPROVE_DSN="host=localhost dbname=mu_scratch_builder_72_test user=postgres password=postgres" \\
        .venv/bin/python -m pytest -p no:cacheprovider tests/test_press_approve_pg.py
    docker exec madden-db psql -U postgres -c 'DROP DATABASE mu_scratch_builder_72_test WITH (FORCE)'
"""
import os
import pathlib
import threading
import time
import unittest
from contextlib import contextmanager
from unittest import mock

import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import server.api as api
from newsroom import press_agents, press_room
from server import press_api

ROOT = pathlib.Path(__file__).resolve().parent.parent
DSN = os.environ.get("MU_PRESS_APPROVE_DSN", "").strip()
SEASON, WEEK = 2036, 7

pytestmark = pytest.mark.skipif(
    not DSN, reason="set MU_PRESS_APPROVE_DSN to a mu_scratch_* database built from db/init_db.sql")


def _facts(home_id, home_abbr, away_id, away_abbr):
    return {"teams": [{"team_id": home_id, "abbr": home_abbr, "name": home_abbr, "home": True, "score": 24},
                      {"team_id": away_id, "abbr": away_abbr, "name": away_abbr, "home": False, "score": 17}],
            "game": {"final": {"home": 24, "away": 17}, "week": WEEK}}


class ApprovePg(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN:
            raise unittest.SkipTest("MU_PRESS_APPROVE_DSN is not set")
        try:
            cls.conn = psycopg.connect(DSN, connect_timeout=3)
        except Exception as exc:                       # pragma: no cover - the DSN was named but the server is down
            raise unittest.SkipTest(f"no database at MU_PRESS_APPROVE_DSN: {exc!r}")
        cls.conn.autocommit = True
        with cls.conn.cursor() as cur:
            cur.execute((ROOT / "db" / "init_db.sql").read_text())      # idempotent; a fresh scratch DB
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, %s, %s) "
                        "ON CONFLICT (id) DO UPDATE SET current_season = EXCLUDED.current_season, "
                        "current_week = EXCLUDED.current_week", (SEASON, WEEK))
        cls.saved_conn_info = press_api.CONN_INFO
        press_api.CONN_INFO = DSN
        app = FastAPI()
        app.include_router(press_api.router)
        cls.client = TestClient(app)
        cls.seeded_teams = []

    @classmethod
    def tearDownClass(cls):
        press_api.CONN_INFO = cls.saved_conn_info
        with cls.conn.cursor() as cur:
            cur.execute("DELETE FROM games WHERE season = %s AND week = %s", (SEASON, WEEK))
            if cls.seeded_teams:
                cur.execute("DELETE FROM team_seasons WHERE team_id = ANY(%s)", (cls.seeded_teams,))
                cur.execute("DELETE FROM teams WHERE id = ANY(%s)", (cls.seeded_teams,))
            cur.execute("DELETE FROM agent_memory_entries WHERE season = %s AND week = %s", (SEASON, WEEK))
        cls.conn.close()

    # ------------------------------------------------------------------------------------- fixture
    def _seed(self, tag, attendees=0):
        """A completed game between two new teams and HOME's presser in REVIEW, the report's fixture."""
        home_abbr, away_abbr = f"M{tag}H", f"M{tag}A"
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO teams (name, city, abbreviation) VALUES (%s, %s, %s) RETURNING id",
                        (f"MU72 {tag} Home", "Fixture", home_abbr))
            home_id = cur.fetchone()[0]
            cur.execute("INSERT INTO teams (name, city, abbreviation) VALUES (%s, %s, %s) RETURNING id",
                        (f"MU72 {tag} Away", "Fixture", away_abbr))
            away_id = cur.fetchone()[0]
            self.seeded_teams.extend([home_id, away_id])
            cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, home_score, away_score, "
                        "status) VALUES (%s, %s, %s, %s, 24, 17, 'COMPLETED') RETURNING id",
                        (SEASON, WEEK, home_id, away_id))
            game_id = cur.fetchone()[0]
            cur.execute("INSERT INTO press_conferences (season, week, game_id, team_id, subject_type, "
                        "subject_id, subject_name, controller, status, end_reason, tier, facts) "
                        "VALUES (%s, %s, %s, %s, 'coach', NULL, %s, 'USER', 'REVIEW', 'SUBJECT_ENDED', 'BIG', %s) "
                        "RETURNING id",
                        (SEASON, WEEK, game_id, home_id, f"Coach {tag}", Jsonb(_facts(home_id, home_abbr,
                                                                                     away_id, away_abbr))))
            conference_id = cur.fetchone()[0]
            for i in range(attendees):
                cur.execute("INSERT INTO press_attendees (conference_id, agent_id, person_key, role) "
                            "VALUES (%s, %s, %s, 'BEAT')", (conference_id, f"beat_{tag.lower()}_{i}",
                                                           f"beat_{tag.lower()}_{i}"))
        return conference_id, home_id, home_abbr

    def _row(self, conference_id):
        with self.conn.cursor() as cur:
            cur.execute("SELECT status, effects_applied FROM press_conferences WHERE id = %s", (conference_id,))
            return cur.fetchone()

    def _approve(self, abbr, conference_id):
        return self.client.post(f"/api/franchise/{abbr}/press/{conference_id}/approve", json={})

    @contextmanager
    def _wakeups(self):
        calls = []
        with mock.patch.object(api, "start_local_wakeup",
                               lambda team_id, season, week, label="": calls.append((team_id, season, week)) or True):
            yield calls

    # -------------------------------------------------------------------------------------- tests
    def test_approve_commits_closed_then_effects_and_wakeup_really_run(self):
        """The report's acceptance: `effects_applied true`, both flags true, one queue dispatch, no note."""
        conference_id, team_id, abbr = self._seed("A")
        with self._wakeups() as calls:
            response = self._approve(abbr, conference_id)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["conference"]["status"], "CLOSED")
        self.assertEqual((body["effects_started"], body["wakeup_started"]), (True, True),
                         f"the worker must see the committed CLOSED row (note: {body['effects_note']})")
        self.assertIsNone(body["effects_note"])
        self.assertEqual(calls, [(team_id, SEASON, WEEK)], "the immediate wakeup must dispatch exactly once")
        self.assertEqual(self._row(conference_id), ("CLOSED", True))

    def test_a_disabled_wakeup_is_false_with_no_note(self):
        conference_id, _team_id, abbr = self._seed("B")
        with self._wakeups() as calls, mock.patch.object(api, "AUTO_LOCAL_WAKEUP", False):
            body = self._approve(abbr, conference_id).json()
        self.assertEqual((body["effects_started"], body["wakeup_started"]), (True, False),
                         "a disabled wakeup is the designed answer, not a failure")
        self.assertIsNone(body["effects_note"])
        self.assertEqual(calls, [])
        self.assertEqual(self._row(conference_id), ("CLOSED", True))

    def test_a_failed_effects_run_is_reported_and_retries_apply_once(self):
        """An effects failure is `effects_started: false` with its reason, the presser stays pending, and the
        retry applies the judgments/memories/events exactly once."""
        conference_id, team_id, abbr = self._seed("C", attendees=1)
        with self._wakeups() as calls, \
                mock.patch.object(press_room, "close_effects",
                                  mock.Mock(side_effect=RuntimeError("judgments blew up"))):
            body = self._approve(abbr, conference_id).json()
        self.assertFalse(body["effects_started"])
        self.assertTrue(body["wakeup_started"], "the wakeup is an independent part")
        self.assertIn("judgments blew up", body["effects_note"])
        self.assertEqual((body["conference"]["status"]), "CLOSED")
        self.assertEqual(calls, [(team_id, SEASON, WEEK)])
        self.assertEqual(self._row(conference_id), ("CLOSED", False), "the effects are still owed")

        with self.conn.cursor() as cur:
            self.assertIn(conference_id, press_room._effects_pending_ids(cur, SEASON, WEEK),
                          "a failed run must stay retryable")

        appraisal = {"treatment": {"kind": "FAIR", "reason": "He answered straight."}, "memory": "Fair."}
        with mock.patch.object(press_agents, "reporter_judgment", lambda *a, **k: appraisal):
            first = press_room.close_effects(DSN, conference_id, None)
            second = press_room.close_effects(DSN, conference_id, None)
        self.assertEqual((first["status"], first["judged"], first["memories"]), ("ok", 1, 1))
        self.assertEqual((second["status"], second["judged"], second["memories"]), ("already", 0, 0),
                         "a second retry must not judge or remember the room again")
        self.assertEqual(self._row(conference_id), ("CLOSED", True))
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM agent_memory_entries WHERE season = %s AND week = %s "
                        "AND team_id = %s AND kind = 'PRESS'", (SEASON, WEEK, team_id))
            self.assertEqual(cur.fetchone()[0], 1, "the retry must not duplicate the PRESS memories")
            self.assertNotIn(conference_id, press_room._effects_pending_ids(cur, SEASON, WEEK))

    def test_two_concurrent_approves_release_one_and_judge_once(self):
        """M-2059 LOW-1: two approves of one presser at once gave two 200s and ran the judgments twice (30 calls
        for 15 attendees) because the REVIEW row was read unlocked. With the row lock the second waits, finds the
        presser CLOSED, and gets 409; exactly N judgments run for N attendees and a retry still answers `already`."""
        attendees = 3
        conference_id, team_id, abbr = self._seed("D", attendees=attendees)
        judged = []
        appraisal = {"treatment": {"kind": "FAIR", "reason": "He answered straight."}, "memory": "Fair."}

        def slow_judgment(attendee, conference, llm):
            judged.append(attendee.get("agent_id"))
            time.sleep(0.05)             # keep the pass inside the window an unlocked second pass would also judge in
            return appraisal

        barrier = threading.Barrier(2)
        out = []

        def go():
            barrier.wait()
            try:
                out.append(("200", press_api.approve_press(abbr, conference_id)))
            except HTTPException as exc:
                out.append((str(exc.status_code), exc.detail))

        with self._wakeups(), mock.patch.object(press_agents, "reporter_judgment", slow_judgment):
            threads = [threading.Thread(target=go) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(sorted(code for code, _ in out), ["200", "409"],
                         f"one approve must win and the other be refused: {out}")
        self.assertEqual(len(judged), attendees, f"one judgment pass for {attendees} attendees, not two: {judged}")
        self.assertEqual(self._row(conference_id), ("CLOSED", True))
        with self.conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM agent_memory_entries WHERE season = %s AND week = %s "
                        "AND team_id = %s AND kind = 'PRESS'", (SEASON, WEEK, team_id))
            self.assertEqual(cur.fetchone()[0], attendees, "one PRESS memory per attendee, never two")

        judged.clear()                   # the weekly run's pending sweep retries a closed presser; it must not judge
        later = press_room.close_effects(DSN, conference_id, None)
        self.assertEqual((later["status"], later["judged"]), ("already", 0))
        self.assertEqual(judged, [])


if __name__ == "__main__":
    unittest.main()
