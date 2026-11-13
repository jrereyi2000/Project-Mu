"""server/press_api.py's Press Room archive (`/api/press/*`) on a bare FastAPI app with a fake cursor.

No live database: the fake cursor answers every read the two GETs make (the `_installed` guard, `league_state`,
`team_row`, the `press_room.archive_rows` / `archive_seasons` selects, `get_conference_row` and
`build_conference`'s attendee/turn loads), so the shapes are checked against PRESSER_HISTORY_PLAN §2.2 and the
twelve fields `Mu_Network/src/types/press.ts` declares for `PressArchiveRow`.
"""
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from newsroom import press_room
from server import press_api

SEASON, WEEK = 2026, 2
CAR, ATL, AZ, CHI = 1, 2, 25, 3
GAME, ATL_GAME, AZ_GAME = 100, 110, 160
ARCHIVE_FIELDS = {"id", "season", "week", "game_id", "team", "opponent", "result", "score", "subject_name",
                  "end_reason", "tier", "turns"}

CAR_FACTS = {"teams": [{"team_id": CAR, "abbr": "CAR", "name": "Panthers", "home": True, "score": 27},
                       {"team_id": ATL, "abbr": "ATL", "name": "Falcons", "home": False, "score": 30}],
             "game": {"final": {"home": 27, "away": 30}}}
AZ_FACTS = {"teams": [{"team_id": AZ, "abbr": "AZ", "name": "Cardinals", "home": True, "score": 24},
                      {"team_id": CHI, "abbr": "CHI", "name": "Bears", "home": False, "score": 17}],
            "game": {"final": {"home": 24, "away": 17}}}
TURN = (1, 1, "REPORTER", "beat_car", "QUESTION", None, "Coach, what changed?", None, "neutral", "AGENT",
        None, True, "Joe Beat", "@beat_car", "BEAT", None)


def conference(**over):
    """A `press_conferences` row joined to its team and game, keyed like `press_room.CONFERENCE_KEYS`."""
    row = {"id": 47, "season": SEASON, "week": 1, "game_id": GAME, "team_id": CAR, "subject_type": "coach",
           "subject_id": 5, "subject_name": "Marcus Whitfield", "controller": "USER", "status": "CLOSED",
           "end_reason": "SUBJECT_ENDED", "interest": 80, "tier": "BIG", "cast_inputs": {}, "facts": CAR_FACTS,
           "patience": {}, "model": "test", "calls": 3, "input_tokens": 10, "output_tokens": 20,
           "effects_applied": True, "created_at": None, "started_at": None, "closed_at": None,
           "abbreviation": "CAR", "team_name": "Panthers", "home_team_id": CAR, "away_team_id": ATL,
           "home_score": 27, "away_score": 30, "game_type": "REG"}
    row.update(over)
    return row


def archive_row(**over):
    """The same row plus the archive's `turns` count (one CLOSED presser of the archive)."""
    return dict(conference(**over), turns=3)


def _archive_tuple(row):
    return tuple(row[k] for k in press_room.ARCHIVE_KEYS)


def _conference_tuple(row):
    return tuple(row[k] for k in press_room.CONFERENCE_KEYS)


class FakeCursor:
    def __init__(self, state):
        self.state = state
        self.executed = []
        self._many = []
        self._one = None

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        self._many, self._one = [], None
        if "q:ready" in sql:                                    # press_room._installed
            self._one = (self.state["installed"],)
        elif "q:api_team" in sql:                               # press_api.team_row
            team = self.state["teams"].get(params[0]) or self.state["teams"].get(params[1])
            self._one = (team["id"], team["abbr"], team["name"]) if team else None
        elif "q:api_league" in sql:                             # press_api.league_state
            self._one = self.state["league"]
        elif "q:archive_seasons" in sql:
            self._many = [(season,) for season in self.state["seasons"]]
        elif "q:archive */" in sql:
            self._many = [_archive_tuple(row) for row in self._filter(sql, params)]
        elif "q:api_game_conference" in sql:
            self._one = self.state["game_conferences"].get((params[0], params[1]))
        elif "q:conference" in sql:                             # press_room.get_conference_row
            row = self.state["conferences"].get(params[0])
            self._one = _conference_tuple(row) if row else None
        elif "q:attendees" in sql:
            self._many = []
        elif "q:turns" in sql:
            self._many = self.state["turns"].get(params[0], [])

    def _filter(self, sql, params):
        # The status filter is the query's own job; this fake only replays the filters the test asserts on.
        rows = [r for r in self.state["archive"] if r["season"] == params[0]]
        idx = 1
        if "pc.week = %s" in sql:
            rows = [r for r in rows if r["week"] == params[idx]]
            idx += 1
        if "pc.team_id = %s" in sql:
            rows = [r for r in rows if r["team_id"] == params[idx]]
        return sorted(rows, key=lambda r: (-r["week"], r["game_id"], r["team_id"]))

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._many

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.cursors = []

    def cursor(self):
        cur = FakeCursor(self.state)
        self.cursors.append(cur)
        return cur

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.state = {
            "installed": True,
            "league": (SEASON, WEEK),
            "teams": {"CAR": {"id": CAR, "abbr": "CAR", "name": "Panthers"},
                      "ATL": {"id": ATL, "abbr": "ATL", "name": "Falcons"},
                      "AZ": {"id": AZ, "abbr": "AZ", "name": "Cardinals"}},
            "archive": [
                archive_row(),                                          # CAR, week 1, 3 turns
                archive_row(id=60, team_id=AZ, abbreviation="AZ", game_id=AZ_GAME, week=1,
                            subject_name="Diego Salas", end_reason=None, facts=AZ_FACTS, turns=2),
                archive_row(id=70, team_id=ATL, abbreviation="ATL", game_id=ATL_GAME, week=2,
                            subject_name="Wes Ford", turns=0),
                archive_row(id=90, season=2025, team_id=CAR, abbreviation="CAR", game_id=900, week=3,
                            subject_name="Marcus Whitfield", end_reason=None, turns=1),
            ],
            "seasons": [SEASON, 2025],
            "conferences": {
                47: conference(),
                48: conference(id=48, team_id=ATL, abbreviation="ATL", controller="AGENT", status="SCHEDULED",
                              end_reason=None),
                60: conference(id=60, team_id=AZ, abbreviation="AZ", game_id=AZ_GAME, subject_name="Diego Salas",
                              end_reason=None, facts=AZ_FACTS),
                61: conference(id=61, team_id=CAR, game_id=AZ_GAME, team_name="Panthers"),
            },
            "game_conferences": {(GAME, ATL): (48, "SCHEDULED")},
            "turns": {47: [TURN, TURN, TURN]},
        }
        self.conn = FakeConn(self.state)
        self.patchers = [mock.patch.object(press_api, "_connect", lambda: self.conn)]
        for patcher in self.patchers:
            patcher.start()
        app = FastAPI()
        app.include_router(press_api.archive_router)
        self.client = TestClient(app)

    def tearDown(self):
        for patcher in self.patchers:
            patcher.stop()

    def cursor(self):
        return self.conn.cursors[-1]

    def archive_query(self):
        for sql, params in self.cursor().executed:
            if "q:archive */" in sql:
                return sql, params
        raise AssertionError("the archive query never ran")


class ArchiveTest(ApiTest):
    def test_defaults_to_the_league_season_with_every_week_and_team(self):
        response = self.client.get("/api/press/archive")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {"season", "week", "team", "seasons", "weeks", "conferences", "count"})
        self.assertEqual((body["season"], body["week"], body["team"]), (SEASON, None, None))
        self.assertEqual(body["seasons"], [SEASON, 2025])            # newest first
        self.assertEqual(body["weeks"], [2, 1])                      # every week this season pressed in
        self.assertEqual(body["count"], len(body["conferences"]))
        self.assertEqual([row["id"] for row in body["conferences"]], [70, 47, 60])   # week 2, then week 1
        self.assertEqual({row["season"] for row in body["conferences"]}, {SEASON})
        self.assertEqual(self.state["archive"][0]["status"], "CLOSED")
        sql, _params = self.archive_query()
        self.assertIn("pc.status = 'CLOSED'", sql)                  # the CLOSED-only rule is the query's
        self.assertIn("ORDER BY pc.week DESC, pc.game_id, pc.team_id", sql)

    def test_turns_is_the_count_and_the_score_is_the_subject_side(self):
        body = self.client.get("/api/press/archive").json()
        by_id = {row["id"]: row for row in body["conferences"]}
        self.assertEqual(by_id[47]["turns"], 3)
        self.assertIsInstance(by_id[47]["turns"], int)
        self.assertEqual((by_id[47]["result"], by_id[47]["score"]), ("L", "27-30"))
        # The same game from ATL's side: the result flips and the score line follows the subject.
        self.assertEqual((by_id[70]["result"], by_id[70]["score"]), ("W", "30-27"))
        self.assertEqual((by_id[47]["team"], by_id[47]["opponent"]), ("CAR", "ATL"))
        # A CLOSED row with no stored end_reason falls back the way approve/decline write it.
        self.assertEqual(by_id[60]["end_reason"], "SUBJECT_ENDED")

    def test_week_and_team_filters_resolve_the_alias(self):
        body = self.client.get("/api/press/archive?week=1&team=ARI").json()
        self.assertEqual(body["team"], "AZ")                        # ARI resolves through team_row
        self.assertEqual(body["week"], 1)
        self.assertEqual([row["id"] for row in body["conferences"]], [60])
        self.assertEqual(body["count"], 1)
        sql, params = self.archive_query()
        self.assertIn("pc.week = %s", sql)
        self.assertIn("pc.team_id = %s", sql)
        self.assertEqual(params, (SEASON, 1, AZ))                   # both filters reach the query

    def test_unknown_team_is_404(self):
        response = self.client.get("/api/press/archive?team=ZZZ")
        self.assertEqual(response.status_code, 404)

    def test_a_week_or_team_filter_never_narrows_the_week_picker(self):
        """F4: `weeks` is the season's own list, computed before the filters, so the picker keeps every week."""
        by_week = self.client.get("/api/press/archive?week=1").json()
        self.assertEqual([row["id"] for row in by_week["conferences"]], [47, 60])
        self.assertEqual(by_week["weeks"], [2, 1])

        by_team = self.client.get("/api/press/archive?team=CAR&week=1").json()
        self.assertEqual([row["id"] for row in by_team["conferences"]], [47])
        self.assertEqual(by_team["weeks"], [2, 1])

        # The row query still carries the filter (and only the row query does); the week list is unfiltered.
        filtered, unfiltered = [q for q in self.cursor().executed if "q:archive */" in q[0]]
        self.assertIn("pc.week = %s", filtered[0])
        self.assertNotIn("pc.week = %s", unfiltered[0])

    def test_explicit_season_never_returns_another_season(self):
        body = self.client.get("/api/press/archive?season=2025").json()
        self.assertEqual(body["season"], 2025)
        self.assertEqual([row["id"] for row in body["conferences"]], [90])
        self.assertEqual({row["season"] for row in body["conferences"]}, {2025})
        self.assertEqual(body["seasons"], [SEASON, 2025])            # the picker still lists every season

    def test_a_season_with_no_rows_is_empty(self):
        body = self.client.get("/api/press/archive?season=2024").json()
        self.assertEqual((body["seasons"], body["conferences"], body["count"]), ([SEASON, 2025], [], 0))

    def test_press_tables_absent_is_an_empty_200(self):
        self.state["installed"] = False
        response = self.client.get("/api/press/archive")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["seasons"], body["conferences"], body["count"]), ([], [], 0))
        self.assertEqual(body["season"], SEASON)

    def test_missing_league_state_is_409(self):
        self.state["league"] = None
        self.assertEqual(self.client.get("/api/press/archive").status_code, 409)

    def test_an_archive_row_has_exactly_the_press_archive_row_fields(self):
        # Mu_Network/src/types/press.ts, `PressArchiveRow`.
        body = self.client.get("/api/press/archive").json()
        self.assertEqual(set(body["conferences"][0]), ARCHIVE_FIELDS)


class ConferenceTest(ApiTest):
    def test_closed_conference_with_the_other_coachs_presser(self):
        response = self.client.get("/api/press/47")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {"conference", "opponent"})
        conference_body = body["conference"]
        self.assertEqual(conference_body["id"], 47)
        self.assertEqual(conference_body["status"], "CLOSED")
        self.assertEqual((conference_body["team"], conference_body["opponent"]), ("CAR", "ATL"))
        self.assertEqual((conference_body["result"], conference_body["score"]), ("L", "27-30"))
        self.assertEqual(len(conference_body["turns"]), 3)
        self.assertEqual(body["opponent"], {"conference_id": 48, "status": "SCHEDULED"})

    def test_a_closed_presser_with_no_stored_end_reason_still_names_one(self):
        """F5: the detail page and its archive row agree; a hand-edited CLOSED row is not blank."""
        body = self.client.get("/api/press/60").json()
        self.assertEqual(body["conference"]["end_reason"], "SUBJECT_ENDED")
        rows = {row["id"]: row for row in self.client.get("/api/press/archive").json()["conferences"]}
        self.assertEqual(rows[60]["end_reason"], body["conference"]["end_reason"])

    def test_conference_without_an_opponent_row_is_null(self):
        body = self.client.get("/api/press/61").json()
        self.assertEqual(body["conference"]["id"], 61)
        self.assertIsNone(body["opponent"])

    def test_scheduled_conference_is_404(self):
        self.assertEqual(self.client.get("/api/press/48").status_code, 404)

    def test_missing_conference_is_404(self):
        self.assertEqual(self.client.get("/api/press/999").status_code, 404)


class RoutingTest(ApiTest):
    def test_archive_is_matched_before_the_conference_id(self):
        response = self.client.get("/api/press/archive")
        self.assertEqual(response.status_code, 200)                 # never 422: "archive" is not an id
        self.assertIn("seasons", response.json())

    def test_the_archive_route_is_get_only(self):
        self.assertEqual(self.client.post("/api/press/archive").status_code, 405)
        self.assertEqual(self.client.post("/api/press/47").status_code, 405)

    def test_the_router_prefix(self):
        self.assertEqual(press_api.archive_router.prefix, "/api/press")


if __name__ == "__main__":
    unittest.main()
