"""The Press Room archive against real Postgres (PRESSER_HISTORY_PLAN §4, U1; audit-cp M-1050 F6).

`tests/test_press_archive_api.py` answers through a `FakeCursor` keyed on the query comment tags, and its fake
deliberately does not apply the status filter — so the joins, the `turns` subquery and the CLOSED-only rule were
only ever checked as SQL text. The UI suites are source greps. This suite closes that gap: it seeds one presser per
status plus a second season in the integration database, then calls the real `press_room.archive_rows` /
`archive_seasons` and both `GET /api/press` routes through `TestClient` against those rows.

Every fixture row hangs off a game this test inserts, and the game is deleted in `tearDown` (the press tables
cascade), so nothing is left behind. The games trigger (`update_team_records`) also upserts W-L into `team_seasons`
for the season of every game it sees, so the teardown clears those too and puts back the rows it found first —
**every column of them, compared row for row** (audit `F6a`, N2: a five-column restore stripped a pre-existing
row's team OVR and ranks, and a count-only check could not see it). The pre-existing row the suite seeds for
itself is removed again, and the snapshot is taken before the seed, so a clone that already holds a row for
these seasons ends exactly as it began (`F6a` N3: the old setUp inserted unconditionally and the old tearDown
asserted the seasons were empty, so the suite only passed on an empty clone). It never touches a live franchise
database: the integration database is `madden_test` or `MADDEN_TEST_DB_NAME`, cloned by `tests/conftest.py`.

Run:
    MADDEN_TEST_DB_NAME=mu_scratch_presser_history_test pytest -m integration tests/test_press_archive_pg.py
"""

import unittest

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from newsroom import press_room
from server import press_api

SEASON, EARLIER_SEASON = 1997, 1996
SEASONS = (EARLIER_SEASON, SEASON)
DRAFT_TEXT = "UNAPPROVED DRAFT ANSWER FROM A REVIEW PRESSER"


def _team_season_rows(cur, seasons):
    """Every column of every `team_seasons` row those seasons hold, plus the column list, ordered by id (N2)."""
    cur.execute("SELECT * FROM team_seasons WHERE season = ANY(%s) ORDER BY id", (list(seasons),))
    return [column.name for column in cur.description], cur.fetchall()


def _restore_team_seasons(cur, columns, rows):
    """Put a snapshot back column for column. N2: the first version kept `id, team_id, season, wins, losses` and
    `team_seasons` has about 50 columns, so a pre-existing row came back with its OVR, ranks and indices gone."""
    if not rows:
        return
    cur.executemany(
        f"INSERT INTO team_seasons ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})", rows)


def _facts(home_id, home_abbr, away_id, away_abbr):
    return {"teams": [{"team_id": home_id, "abbr": home_abbr, "name": home_abbr, "home": True, "score": 24},
                      {"team_id": away_id, "abbr": away_abbr, "name": away_abbr, "home": False, "score": 17}],
            "game": {"final": {"home": 24, "away": 17}}}


@pytest.mark.integration
class PressArchivePostgresTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(press_api.CONN_INFO)
        self.game_ids = []
        with self.conn.cursor() as cur:
            cur.execute("SELECT id, abbreviation FROM teams WHERE abbreviation <> 'AZ' ORDER BY id LIMIT 2")
            teams = cur.fetchall()
            self.assertGreaterEqual(len(teams), 2, "the clone has no teams to hang a presser on")
            (self.home_id, self.home), (self.away_id, self.away) = teams
            cur.execute("SELECT id, abbreviation FROM teams WHERE abbreviation = 'AZ'")
            az = cur.fetchone()
            self.az = az                       # (id, 'AZ') on a clone that carries the Cardinals

            # The games trigger writes both teams' W-L into `team_seasons` for the game's season; keep every
            # column of whatever was there first so the teardown can put the clone back exactly as it found it.
            # N3: snapshot BEFORE seeding, because a clone may already hold a row for these seasons.
            self.baseline_columns, self.baseline_team_seasons = _team_season_rows(cur, SEASONS)

            # N2: a row that exists before the test must come back whole, so seed one with the columns the old
            # five-column restore dropped. The games are season 1997, so a 1996 row is never touched by the trigger.
            # N3: do not assume the clone is empty — ON CONFLICT DO NOTHING keeps an existing row, and only a row
            # this suite created is ours to remove.
            cur.execute("INSERT INTO team_seasons (team_id, season, wins, losses, team_ovr, off_ovr, def_ovr, "
                        "pass_off_rank, rush_off_rank, pass_rush_rank, coverage_rank, watchability_index, "
                        "popularity_index, third_down_pct) "
                        "VALUES (%s, %s, 5, 4, 88, 84, 86, 3, 7, 5, 9, 61.5, 0.7, 42.5) "
                        "ON CONFLICT (team_id, season) DO NOTHING RETURNING id",
                        (self.home_id, EARLIER_SEASON))
            cur.fetchone()
            # N3: either way the pre-existing row the restore check leans on must be there when the test runs.
            cur.execute("SELECT count(*) FROM team_seasons WHERE team_id = %s AND season = %s",
                        (self.home_id, EARLIER_SEASON))
            self.assertEqual(cur.fetchone()[0], 1,
                             "the pre-existing row the restore check leans on is missing")

            self.facts = _facts(self.home_id, self.home, self.away_id, self.away)

            # week 9 (the statuses), week 8 (a second CLOSED week) and week 7 (AZ, for the alias)
            self.game_a = self._game(cur, 9, self.home_id, self.away_id)
            self.game_b = self._game(cur, 8, self.home_id, self.away_id)
            self.game_c = self._game(cur, 7, self.az[0] if self.az else self.home_id, self.away_id)

            self.closed = self._presser(cur, self.game_a, 9, self.home_id, "CLOSED", "RAN_OUT", 1, turns=3)
            self.declined = self._presser(cur, self.game_a, 9, self.away_id, "DECLINED", "DECLINED", 2)
            self.review = self._presser(cur, self.game_a, 9, self.home_id, "REVIEW", None, 3,
                                        turns=1, text=DRAFT_TEXT)
            self.scheduled = self._presser(cur, self.game_a, 9, self.home_id, "SCHEDULED", None, 4)
            self.failed = self._presser(cur, self.game_a, 9, self.home_id, "FAILED", None, 5)
            self.no_reason = self._presser(cur, self.game_a, 9, self.home_id, "CLOSED", None, 6)
            self.week_eight = self._presser(cur, self.game_b, 8, self.home_id, "CLOSED", "PATIENCE", 7, turns=2)
            self.older = self._presser(cur, self.game_a, 9, self.home_id, "CLOSED", "RAN_OUT", 8,
                                       season=EARLIER_SEASON)
            self.az_row = None
            if self.az:
                self.az_row = self._presser(cur, self.game_c, 7, self.az[0], "CLOSED", "SUBJECT_ENDED", 9)
        self.conn.commit()

        app = FastAPI()
        app.include_router(press_api.archive_router)
        self.client = TestClient(app)

    def tearDown(self):
        try:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM games WHERE id = ANY(%s)", (self.game_ids,))
                # F6a: the games trigger upserted W-L into `team_seasons` for the seasons inserted above, and
                # deleting the games does not undo it. Clear those seasons and put back every column of the rows
                # found before (N2: `id, team_id, season, wins, losses` is not the whole row).
                cur.execute("DELETE FROM team_seasons WHERE season = ANY(%s)", (list(SEASONS),))
                _restore_team_seasons(cur, self.baseline_columns, self.baseline_team_seasons)
                columns, restored = _team_season_rows(cur, SEASONS)
                # N3: the clone is not assumed empty. The snapshot was taken before the seed, so restoring it
                # removes the row this suite created and keeps any row the clone already had.
            self.conn.commit()                 # commit the cleanup before asserting, so a failure leaves it clean
        finally:
            self.conn.close()
        # N2: compare the rows themselves, not their count — a restored row missing its OVR and ranks is a lost row.
        self.assertEqual(columns, self.baseline_columns, "the restored rows have a different shape")
        self.assertEqual(restored, self.baseline_team_seasons,
                         "tearDown restored the pre-existing row with columns missing")

    # ---- fixture ------------------------------------------------------------------------------------------------
    def _game(self, cur, week, home_id, away_id):
        cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, home_score, away_score, status, "
                    "game_type) VALUES (%s, %s, %s, %s, 24, 17, 'COMPLETED', 'REGULAR_SEASON') RETURNING id",
                    (SEASON, week, home_id, away_id))
        game_id = cur.fetchone()[0]
        self.game_ids.append(game_id)
        return game_id

    def _presser(self, cur, game_id, week, team_id, status, end_reason, subject_id, turns=0, text=None,
                 season=SEASON):
        cur.execute("INSERT INTO press_conferences (season, week, game_id, team_id, subject_type, subject_id, "
                    "subject_name, controller, status, end_reason, facts) "
                    "VALUES (%s, %s, %s, %s, 'coach', %s, %s, 'AGENT', %s, %s, %s) RETURNING id",
                    (season, week, game_id, team_id, subject_id, f"Coach {subject_id}", status, end_reason,
                     Jsonb(self.facts)))
        conference_id = cur.fetchone()[0]
        for seq in range(1, turns + 1):
            cur.execute("INSERT INTO press_turns (conference_id, seq, speaker, kind, text, source, on_record) "
                        "VALUES (%s, %s, 'SUBJECT', 'ANSWER', %s, 'AGENT', TRUE)",
                        (conference_id, seq, text or f"answer {seq}"))
        return conference_id

    # ---- the reader ---------------------------------------------------------------------------------------------
    def test_the_reader_returns_only_closed_rows_and_counts_their_turns(self):
        with self.conn.cursor() as cur:
            rows = press_room.archive_rows(cur, SEASON)
        expected = {self.closed, self.no_reason, self.week_eight}
        if self.az_row:
            expected.add(self.az_row)
        self.assertEqual({row["id"] for row in rows}, expected)      # DECLINED / REVIEW / SCHEDULED / FAILED out
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id[self.closed]["turns"], 3)
        self.assertEqual(by_id[self.week_eight]["turns"], 2)
        self.assertEqual(by_id[self.no_reason]["turns"], 0)
        self.assertEqual((by_id[self.closed]["result"], by_id[self.closed]["score"]), ("W", "24-17"))
        self.assertEqual(by_id[self.closed]["end_reason"], "RAN_OUT")

    def test_the_reader_orders_week_desc_then_game_then_team(self):
        with self.conn.cursor() as cur:
            rows = press_room.archive_rows(cur, SEASON)
        weeks = [row["week"] for row in rows]
        self.assertEqual(weeks, sorted(weeks, reverse=True))
        for first, second in zip(rows, rows[1:]):
            if first["week"] == second["week"]:
                self.assertLessEqual(first["game_id"], second["game_id"])

    def test_the_reader_is_season_scoped(self):
        with self.conn.cursor() as cur:
            self.assertEqual([row["id"] for row in press_room.archive_rows(cur, EARLIER_SEASON)], [self.older])
            seasons = press_room.archive_seasons(cur)
        self.assertIn(SEASON, seasons)
        self.assertIn(EARLIER_SEASON, seasons)
        self.assertLess(seasons.index(SEASON), seasons.index(EARLIER_SEASON))   # newest first

    def test_a_week_filter_narrows_the_rows_but_not_the_week_list(self):
        with self.conn.cursor() as cur:
            rows = press_room.archive_rows(cur, SEASON, week=8)
        self.assertEqual([row["id"] for row in rows], [self.week_eight])
        body = self.client.get(f"/api/press/archive?season={SEASON}&week=8").json()
        self.assertEqual([row["id"] for row in body["conferences"]], [self.week_eight])
        self.assertEqual(sorted(body["weeks"], reverse=True), [9, 8] + ([7] if self.az_row else []))

    # ---- the endpoints ------------------------------------------------------------------------------------------
    def test_the_archive_route_is_closed_only_and_private(self):
        response = self.client.get(f"/api/press/archive?season={SEASON}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        ids = {row["id"] for row in body["conferences"]}
        self.assertEqual(ids, {self.closed, self.no_reason, self.week_eight} | ({self.az_row} if self.az_row else set()))
        self.assertEqual(body["count"], len(body["conferences"]))
        self.assertEqual(body["season"], SEASON)
        self.assertEqual((body["week"], body["team"]), (None, None))
        for absent in (self.declined, self.review, self.scheduled, self.failed):
            self.assertNotIn(absent, ids)
        self.assertNotIn(DRAFT_TEXT, response.text)                  # the unapproved draft never leaks

    def test_a_non_closed_presser_is_404_and_its_draft_text_is_never_served(self):
        for conference_id in (self.declined, self.review, self.scheduled, self.failed):
            response = self.client.get(f"/api/press/{conference_id}")
            self.assertEqual(response.status_code, 404, conference_id)
            self.assertNotIn(DRAFT_TEXT, response.text)
        self.assertEqual(self.client.get("/api/press/999999999").status_code, 404)

    def test_the_opponents_declined_presser_is_a_status_not_a_transcript(self):
        body = self.client.get(f"/api/press/{self.closed}").json()
        self.assertEqual(body["opponent"], {"conference_id": self.declined, "status": "DECLINED"})
        self.assertEqual(body["conference"]["id"], self.closed)
        self.assertEqual(len(body["conference"]["turns"]), 3)

    def test_a_closed_row_with_no_stored_end_reason_names_one(self):
        """F5: the detail page and the archive row agree for a hand-edited CLOSED row."""
        body = self.client.get(f"/api/press/{self.no_reason}").json()
        self.assertEqual(body["conference"]["end_reason"], "SUBJECT_ENDED")
        row = next(r for r in self.client.get(f"/api/press/archive?season={SEASON}").json()["conferences"]
                   if r["id"] == self.no_reason)
        self.assertEqual(row["end_reason"], body["conference"]["end_reason"])

    def test_the_team_alias_resolves_and_an_unknown_team_is_404(self):
        if not self.az_row:
            self.skipTest("the clone has no AZ team")
        body = self.client.get(f"/api/press/archive?season={SEASON}&team=ari").json()
        self.assertEqual(body["team"], "AZ")
        self.assertEqual([row["id"] for row in body["conferences"]], [self.az_row])
        self.assertEqual(self.client.get(f"/api/press/archive?season={SEASON}&team=ZZZ").status_code, 404)


if __name__ == "__main__":
    unittest.main()
