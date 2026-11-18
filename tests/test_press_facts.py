"""Unit tests for the press conference fact sheet and line checker (newsroom/press_facts.py).

No database: the cursor is a fake and the two readers that own connections (the box-score tool and the record-book
week query) are patched. Run: pytest -m "not integration" tests/test_press_facts.py
"""
import copy
import json
import re
from pathlib import Path
from unittest import mock

import pytest

from newsroom import press_facts

SEASON = 2036
WEEK = 8
GAME_ID = 800

# id, name, city, abbreviation, conference, division
TEAMS = [
    (1, "Bills", "Buffalo", "BUF", "AFC", "AFC East"),
    (2, "Dolphins", "Miami", "MIA", "AFC", "AFC East"),
    (3, "Chiefs", "Kansas City", "KC", "AFC", "AFC West"),
    (4, "Jets", "New York", "NYJ", "AFC", "AFC East"),
]


def _game(gid, week, home, away, home_score, away_score):
    return (gid, week, "REGULAR_SEASON", home, away, home_score, away_score)


def _season_games():
    """Weeks 1-7 of results plus the Week 8 game (BUF 27, KC 24)."""
    games = []
    gid = 100
    # week: (home, away, home_score, away_score); BUF's and KC's results match the sheet's records.
    plan = {
        1: [(1, 2, 24, 17), (3, 4, 24, 17)],       # BUF W, KC W
        2: [(4, 1, 17, 24), (2, 3, 24, 17)],       # BUF W, KC L
        3: [(1, 2, 17, 24), (3, 4, 24, 17)],       # BUF L, KC W
        4: [(1, 4, 24, 17), (3, 2, 17, 24)],       # BUF W, KC L (home KC loses)
        5: [(1, 2, 24, 17), (3, 4, 24, 17)],       # BUF W, KC W
        6: [(1, 4, 24, 17), (3, 2, 24, 17)],       # BUF W, KC W
        7: [(1, 2, 17, 24), (4, 3, 24, 17)],       # BUF L, KC L
    }
    for week, rows in plan.items():
        for home, away, hs, as_ in rows:
            games.append(_game(gid, week, home, away, hs, as_))
            gid += 1
    games.append(_game(GAME_ID, WEEK, 1, 3, 27, 24))
    return games


COACHES = [
    # away (KC) first, then home (BUF): id, name, slant, off, def, pass_lean, 4th, blitz, man, start_season
    (11, "Andy Reid", "OFFENSIVE", "West Coast", "4-3", "High", "Medium", "Low", "High", 2026),
    (12, "Sean McDermott", "DEFENSIVE", "Spread", "4-3", "Medium", "High", "Medium", "Low", 2026),
]

PLAYER_STATS = [
    # pid, name, team, pos, pass_yds, pass_td, ints, rush_att, rush_yds, rush_td, rec, rec_yds, rec_td, fumb
    (101, "Patrick Mahomes", 3, "QB", 312, 2, 2, 5, 20, 0, 0, 0, 0, 0),
    (102, "Isiah Pacheco", 3, "HB", 0, 0, 0, 15, 65, 0, 0, 0, 0, 0),
    (103, "Travis Kelce", 3, "TE", 0, 0, 0, 0, 0, 0, 7, 88, 1, 0),
    (201, "Josh Allen", 1, "QB", 280, 3, 1, 8, 40, 1, 0, 0, 0, 0),
    (202, "Stefon Diggs", 1, "WR", 0, 0, 0, 0, 0, 0, 9, 120, 2, 0),
]

DEFENSE_LINES = [
    # team, pid, name, pos, tackles, sacks, tfl, ints, ff, fr, def_tds, fgm, fga, xpm, xpa
    (1, 203, "Terrel Bernard", "LB", 6, 1.0, 1, 0, 0, 0, 0, None, None, None, None),
    (1, 204, "Trent McDuffie", "CB", 5, 0.0, 0, 0, 0, 0, 0, None, None, None, None),
]

OFFENSE_AVERAGES = [
    # pid, games, avg pass yds, pass td, ints, rush att, rush yds, rush td, rec, rec yds, rec td, fumb
    (101, 7, 290.0, 2.0, 1.0, 4.0, 18.0, 0.1, 0.0, 0.0, 0.0, 0.2),
    (202, 7, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 8.5, 101.0, 1.0, 0.0),
]

DEFENSE_AVERAGES = [
    # pid, games, avg tackles, sacks, tfl, ints, ff, fr, def tds, fgm, fga, xpm, xpa
    (203, 7, 5.0, 0.5, 0.3, 0.1, 0.1, 0.1, 0.0, None, None, None, None),
    (204, 7, 4.0, 0.0, 0.1, 0.2, 0.0, 0.0, 0.0, None, None, None, None),
]

TEAM_STATS = [
    # team_name, total_offense, total_yards_gained, passing, rushing, turnovers, q1, q2, q3, q4, ot
    ("Chiefs", None, None, 290, None, 2, 7, 10, 0, 7, None),
    ("Bills", None, None, 280, 50, 1, 3, 7, 10, 7, None),
]

SCRIPT = {
    "shape": "back_and_forth",
    "storyline": "The Bills edged the Chiefs in a back-and-forth fourth quarter.",
    "quarter_scores": {"BUF": [3, 7, 10, 7], "KC": [7, 10, 0, 7]},
    "halftime": "KC 17-10",
    "lead_changes": 3,
    "largest_lead": {"BUF": 10, "KC": 7},
    "winner_largest_deficit": 7,
    "overtime": False,
    "scoring": [
        {"period": "Q4", "clock": "2:11", "team": "BUF", "play": "Allen pass to Diggs for 22 yards",
         "score": "BUF 27-24", "tags": ["lead for good"]},
    ],
    "key_moments": [
        {"period": "Q4", "clock": "2:11", "team": "BUF", "type": "takeaway", "text": "Bernard intercepted Mahomes"},
    ],
    "adjustments": [],
    "defensive_standouts": {},
    "highlights": [],
}

TRANSACTIONS = {
    3: [
        (10, SEASON, WEEK, WEEK, "SIGNED", 999, "MARQUEZ VALDES-SCANTLING",
         "Marquez Valdes-Scantling", "WR", None, 3, None, "Chiefs", 1, 1_500_000, None,
         "Chiefs sign WR Marquez Valdes-Scantling"),
    ],
    1: [],
}

INJURIES = {
    3: [
        (WEEK - 1, "Travis Kelce", "TE", "HAMSTRING", "2 WEEKS", 2, False),
        (WEEK, "Isiah Pacheco", "HB", "ANKLE", "1 WEEK", 1, False),
    ],
    1: [
        (WEEK - 1, "Stefon Diggs", "WR", "NONE", "0 WEEKS", 0, False),
        (WEEK, "Stefon Diggs", "WR", "NONE", "0 WEEKS", 0, False),
        (WEEK, "Terrel Bernard", "LB", "KNEE", "2 WEEKS", 2, False),
    ],
}

RECORDS = [
    {"type": "nfl_record", "team_id": 3, "holder": "Patrick Mahomes", "label": "single-game pass yards"},
    {"type": "franchise_record", "team_id": 1, "holder": "Stefon Diggs", "label": "franchise receptions"},
    {"type": "nfl_record", "team_id": 2, "holder": "Someone Else", "label": "not this game"},
]


class FakeCursor:
    """Routes each execute() to a result set by SQL text and parameters."""

    def __init__(self):
        self._rows = []
        self._coaches = list(COACHES)

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        params = params or ()
        if "FROM coach_hot_seat" in s:
            self._rows = [(1.23, False, "BLACK_MONDAY", {})] if params[1] == 3 else []
        elif "FROM coach_tenures ct" in s:
            self._rows = [self._coaches.pop(0)] if self._coaches else []
        elif "FROM injuries" in s:
            self._rows = list(INJURIES.get(params[1], []))
        elif "FROM transactions t" in s:
            self._rows = list(TRANSACTIONS.get(params[1], []))
        elif "FROM game_scripts" in s:
            self._rows = [(SCRIPT,)] if params[0] == GAME_ID else []
        elif "FROM team_stats" in s:
            self._rows = list(TEAM_STATS) if params[0] == GAME_ID else []
        elif "GROUP BY ps.player_id" in s:
            self._rows = list(OFFENSE_AVERAGES)
        elif "GROUP BY gl.player_id" in s:
            self._rows = list(DEFENSE_AVERAGES)
        elif "FROM player_stats ps" in s and "WHERE ps.game_id" in s:
            self._rows = list(PLAYER_STATS) if params[0] == GAME_ID else []
        elif "FROM game_stat_lines gl" in s and "WHERE gl.game_id" in s:
            self._rows = list(DEFENSE_LINES) if params[1] == GAME_ID else []
        elif "FROM games g" in s and "WHERE g.id = %s" in s:
            self._rows = [(
                GAME_ID, SEASON, WEEK, "REGULAR_SEASON", "Sun 1:00 PM", "COMPLETED",
                1, "Bills", "Buffalo", "BUF", "AFC", "AFC East", 27,
                3, "Chiefs", "Kansas City", "KC", "AFC", "AFC West", 24,
            )] if params[0] == GAME_ID else []
        elif "FROM games" in s and "status = 'COMPLETED'" in s:
            self._rows = list(_season_games())
        elif "SELECT id, name, city, abbreviation, conference, division FROM teams" in s:
            self._rows = list(TEAMS)
        else:
            self._rows = []

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


def build_sheet():
    with mock.patch.object(press_facts, "get_game_box_score", return_value="BOX SCORE TEXT"), \
            mock.patch.object(press_facts, "find_records_broken_in_week", return_value=RECORDS):
        return press_facts.fact_sheet(FakeCursor(), GAME_ID)


def team(sheet, abbr):
    return next(t for t in sheet["teams"] if t["abbr"] == abbr)


def player(sheet, name):
    for t in sheet["teams"]:
        for p in t["players"]:
            if p["name"] == name:
                return p
    raise AssertionError(f"{name} not in sheet")


# ------------------------------------------------------------------------------------------------ fact sheet ---
def test_fact_sheet_shape_and_game_block():
    sheet = build_sheet()
    assert sheet["game"]["final"] == {"home": 27, "away": 24}
    assert sheet["game"]["quarter_scores"] == {"BUF": [3, 7, 10, 7], "KC": [7, 10, 0, 7]}
    assert sheet["game"]["game_type"] == "REGULAR_SEASON"
    assert sheet["game"]["week"] == WEEK
    assert sheet["game"]["broadcast_window"] == "CBS"
    assert sheet["box"] == "BOX SCORE TEXT"
    assert sheet["script"]["shape"] == "back_and_forth"
    assert sheet["script"]["lead_changes"] == 3
    assert sheet["script"]["largest_lead"] == {"BUF": 10, "KC": 7}
    assert sheet["script"]["winner_deficit"] == 7
    assert sheet["script"]["key_moments"]


def test_fact_sheet_records_streak_and_standings():
    sheet = build_sheet()
    kc, buf = team(sheet, "KC"), team(sheet, "BUF")
    assert (kc["record_before"], kc["record_after"]) == ("4-3", "4-4")
    assert (buf["record_before"], buf["record_after"]) == ("5-2", "6-2")
    assert buf["streak"] == {"type": "W", "count": 1}
    assert kc["streak"] == {"type": "L", "count": 2}
    assert buf["division_place"] == 1 and kc["division_place"] == 1
    assert buf["conference_seed"] == 1 and kc["conference_seed"] == 3


def test_fact_sheet_unknown_team_stats_stay_null():
    sheet = build_sheet()
    kc, buf = team(sheet, "KC"), team(sheet, "BUF")
    # KC's rushing yards were not recorded, so there is no team yardage and no defensive line for sacks.
    assert kc["line"]["yards"] is None
    assert kc["line"]["sacks"] is None
    assert kc["line"]["turnovers"] == 2
    assert kc["line"]["takeaways"] == 1
    # Buffalo: yards from pass + rush, a recorded sack, and the opponent's turnovers as takeaways.
    assert buf["line"]["yards"] == 330
    assert buf["line"]["sacks"] == 1.0
    assert buf["line"]["turnovers"] == 1
    assert buf["line"]["takeaways"] == 2


def test_fact_sheet_player_lines_and_averages():
    sheet = build_sheet()
    mahomes = player(sheet, "Patrick Mahomes")
    assert mahomes["line"]["pass_yards"] == 312
    assert mahomes["line"]["interceptions"] == 2
    assert mahomes["line"]["touchdowns"] == 2
    assert mahomes["season_averages"]["pass_yards"] == 290.0
    assert mahomes["season_averages"]["games"] == 7
    diggs = player(sheet, "Stefon Diggs")
    assert diggs["line"]["rec_yards"] == 120
    assert diggs["line"]["touchdowns"] == 2
    mcd = player(sheet, "Trent McDuffie")
    assert mcd["line"]["touchdowns"] == 0
    assert mcd["line"]["sacks"] == 0.0


def test_fact_sheet_coach_and_hot_seat():
    sheet = build_sheet()
    kc, buf = team(sheet, "KC"), team(sheet, "BUF")
    assert kc["coach"]["name"] == "Andy Reid"
    assert kc["coach"]["tenure"] == SEASON - 2026 + 1
    assert kc["coach"]["schemes"]["offense"] == "West Coast"
    assert kc["coach"]["tendencies"]["pass_lean"] == "High"
    assert "1.23" in kc["coach"]["hot_seat"]["line"]
    assert buf["coach"]["name"] == "Sean McDermott"
    assert buf["coach"]["hot_seat"] is None


def test_fact_sheet_injuries_transactions_records():
    sheet = build_sheet()
    kc, buf = team(sheet, "KC"), team(sheet, "BUF")
    assert [i["player_name"] for i in kc["injuries"]] == ["Isiah Pacheco"]
    assert [i["player_name"] for i in buf["injuries"]] == ["Terrel Bernard"]
    assert len(kc["transactions"]) == 1
    assert "Valdes-Scantling" in kc["transactions"][0]
    assert buf["transactions"] == []
    assert [r["holder"] for r in kc["records"]] == ["Patrick Mahomes"]
    assert [r["holder"] for r in buf["records"]] == ["Stefon Diggs"]


def test_fact_sheet_names_and_numbers():
    sheet = build_sheet()
    assert "Patrick Mahomes" in sheet["names"]
    assert "Andy Reid" in sheet["names"]
    assert "Adam Schefter" in sheet["names"]          # reporters in the room are names too
    assert "Marquez Valdes-Scantling" in sheet["names"]
    assert ["pass_yards", "Patrick Mahomes", 312] in sheet["numbers"]
    assert ["yards", "BUF", 330] in sheet["numbers"]
    assert ["rush_yards", "BUF", 50] in sheet["numbers"]
    assert ["score", "BUF", 27] in sheet["numbers"]
    assert ["season_pass_yards_pg", "Patrick Mahomes", 290.0] in sheet["numbers"]


def test_fact_sheet_missing_game_is_empty():
    with mock.patch.object(press_facts, "get_game_box_score", return_value="BOX"), \
            mock.patch.object(press_facts, "find_records_broken_in_week", return_value=[]):
        assert press_facts.fact_sheet(FakeCursor(), 9999) == {}


# ------------------------------------------------------------------------------------------------ checker ---
@pytest.fixture(scope="module")
def sheet():
    return build_sheet()


def kinds(issues):
    return [i["kind"] for i in issues]


def test_flags_wrong_interception_count(sheet):
    issues = press_facts.check_line("Mahomes threw 4 interceptions.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["claim"] == "4 interceptions"
    assert issues[0]["recorded"] == 2
    assert issues[0]["span"] == [14, 29]


def test_flags_wrong_player_yardage_by_last_name(sheet):
    issues = press_facts.check_line("Mahomes threw for 400 yards.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["recorded"] == 312


def test_flags_wrong_score(sheet):
    issues = press_facts.check_line("They won 30-24.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["claim"] == "30-24"


def test_flags_wrong_record(sheet):
    issues = press_facts.check_line("Our record is 8-1.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["claim"] == "8-1"
    assert issues[0]["recorded"] == "6-2"


def test_flags_unknown_name(sheet):
    issues = press_facts.check_line("Bob Johnson asked about the defense.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NAME"]
    assert issues[0]["claim"] == "Bob Johnson"


def test_flags_touchdown_credited_to_player_without_one(sheet):
    issues = press_facts.check_line("McDuffie's touchdown changed the game.", sheet, "Adam Schefter")
    assert kinds(issues) == ["EVENT"]
    assert issues[0]["recorded"] == 0


def test_flags_wrong_straight_wins(sheet):
    issues = press_facts.check_line("We have won 4 straight.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["recorded"] == 1


def test_passes_correct_lines(sheet):
    text = ("Mahomes threw for 312 yards and 2 touchdowns. Stefon Diggs caught 9 passes for 120 yards. "
            "We scored 27 points and won 27-24.")
    assert press_facts.check_line(text, sheet, "Sean McDermott") == []


def test_passes_correct_event(sheet):
    assert press_facts.check_line("Mahomes's touchdown gave them the lead.", sheet, "Adam Schefter") == []


def test_passes_opinions_and_unknown_stats(sheet):
    assert press_facts.check_line("That was the worst half of football you've coached here.",
                                  sheet, "Adam Schefter") == []
    assert press_facts.check_line("He had 12 pressures and 4 hurries.", sheet, "Adam Schefter") == []


def test_reporter_names_are_allowed(sheet):
    text = "Adam Schefter and Mina Kimes both raised their hands."
    assert press_facts.check_line(text, sheet, "Adam Schefter") == []


def test_quoted_company_and_place_names_are_not_people(sheet):
    text = 'He said "Kansas City" and "Pro Football Focus" would not matter.'
    assert press_facts.check_line(text, sheet, "Adam Schefter") == []


def test_passes_first_place_and_playoffs(sheet):
    assert press_facts.check_line("We are in first place and in the playoffs.",
                                  sheet, "Sean McDermott") == []


def test_team_rushing_yards(sheet):
    assert press_facts.check_line("We ran for 50 yards.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We ran for 87 yards.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]
    assert issues[0]["recorded"] == 50


def test_unquoted_place_and_team_names_are_not_people(sheet):
    assert press_facts.check_line("Kansas City and the Bills brought pressure.",
                                  sheet, "Adam Schefter") == []


def test_points_allowed_and_margin_are_not_team_points(sheet):
    assert press_facts.check_line("We allowed 24 points.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We allowed 17 points.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 24
    assert press_facts.check_line("We held opponents to 24 points.", sheet, "Sean McDermott") == []
    assert press_facts.check_line("We held them to 24 points.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("They held us to 24 points.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 27
    assert press_facts.check_line("We lost by 3 points.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We lost by 10 points.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 3


def test_season_averages_are_used_for_averaging_claims(sheet):
    assert press_facts.check_line("Mahomes is averaging 290 yards a game.",
                                  sheet, "Adam Schefter") == []
    issues = press_facts.check_line("Mahomes is averaging 400 yards a game.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 290.0


def test_issue_objects_have_the_four_fields(sheet):
    issues = press_facts.check_line("Bob Johnson said Mahomes threw 4 interceptions.", sheet, "Adam Schefter")
    assert issues
    for issue in issues:
        assert set(issue) == {"kind", "span", "claim", "recorded"}
        assert isinstance(issue["span"], list) and len(issue["span"]) == 2
        assert issue["kind"] in ("NUMBER", "NAME", "EVENT")


# ------------------------------------------------------------------- U1: synthetic sheets (no database) ---
def _player(name, pos, team, **line):
    return {"name": name, "position": pos, "team": team, "line": dict(line), "season_averages": None}


def _team(name, city, abbr, *, home=False, record_before="1-0", record_after="2-0", coach="", players=(),
          line=None):
    return {"name": name, "city": city, "abbr": abbr, "home": home, "score": None,
            "record_before": record_before, "record_after": record_after,
            "coach": {"name": coach}, "players": list(players), "line": dict(line or {}),
            "streak": None, "division_place": None, "conference_seed": None}


def _numbers(teams, final):
    """The [stat, subject, value] rows `_numbers_index` builds, from the hand-written team and player lines."""
    rows = []
    for t in teams:
        rows += [[stat, t["abbr"], value] for stat, value in t["line"].items() if value is not None]
        for p in t["players"]:
            rows += [[stat, p["name"], value] for stat, value in p["line"].items() if value is not None]
    home = next(t["abbr"] for t in teams if t["home"])
    away = next(t["abbr"] for t in teams if not t["home"])
    rows += [["score", home, final["home"]], ["score", away, final["away"]]]
    return rows


def _names(teams):
    """The `names` list `_collect_names` builds: every player and coach on the sheet."""
    return [p["name"] for t in teams for p in t["players"]] + [t["coach"]["name"] for t in teams
                                                              if t["coach"]["name"]]


def synthetic_sheet():
    """BUF 27-24 KC, with a 24-6 second half; fabricated people for the gate's U1 regressions."""
    buf = _team("Bills", "Buffalo", "BUF", home=True, record_before="1-0", record_after="2-0",
                coach="Sean McDermott",
                players=[
                    _player("Josh Allen", "QB", "BUF", pass_yards=297, rush_yards=30, yards=327,
                            interceptions=1, touchdowns=2),
                    _player("Amon-Ra St. Brown", "WR", "BUF", rec_yards=98, receptions=7, yards=98,
                            touchdowns=1),
                    _player("Bijan Robinson", "HB", "BUF", rush_yards=83, rush_attempts=18, yards=83),
                ],
                line={"yards": 449, "pass_yards": 297, "rush_yards": 152, "turnovers": 1, "takeaways": 2})
    kc = _team("Chiefs", "Kansas City", "KC", record_before="0-2", record_after="0-3", coach="Andy Reid",
               players=[_player("Maxx Crosby", "EDGE", "KC", sacks=1.0, def_tackles=5, touchdowns=0)],
               line={"yards": 310, "pass_yards": 250, "rush_yards": 60, "turnovers": 2, "takeaways": 1})
    teams = [buf, kc]
    final = {"home": 27, "away": 24}
    return {"game": {"home": {"abbr": "BUF"}, "away": {"abbr": "KC"}, "final": final,
                     "quarter_scores": {"BUF": [3, 0, 12, 12], "KC": [10, 8, 3, 3]}},
            "teams": teams, "numbers": _numbers(teams, final), "names": _names(teams)}


def qb_sheet(extra_players=()):
    """MIA 449 team yards around Tua's 297 passing yards: a first name checked against the wrong subject."""
    mia = _team("Dolphins", "Miami", "MIA", home=True, record_before="3-1", record_after="4-1",
                coach="Mike McDaniel",
                players=[_player("Tua Tagovailoa", "QB", "MIA", pass_yards=297, rush_yards=12, yards=309),
                         *extra_players],
                line={"yards": 449, "pass_yards": 297, "rush_yards": 152, "turnovers": 1, "takeaways": 0})
    ne = _team("Patriots", "New England", "NE", record_before="2-2", record_after="2-3",
               coach="Jerod Mayo", line={"yards": 280})
    teams = [mia, ne]
    final = {"home": 30, "away": 20}
    return {"game": {"home": {"abbr": "MIA"}, "away": {"abbr": "NE"}, "final": final,
                     "quarter_scores": {"MIA": [10, 7, 3, 10], "NE": [7, 3, 3, 7]}},
            "teams": teams, "numbers": _numbers(teams, final), "names": _names(teams)}


def will_sheet():
    """A player whose first name is an English modal, and a team whose yardage is unrecorded: lowercase "will"
    must not become his stat subject, while a capitalised Will must."""
    mia = _team("Dolphins", "Miami", "MIA", home=True, coach="Mike McDaniel",
                players=[_player("Will Anderson", "EDGE", "MIA", sacks=12.0, rec_yards=120, yards=120)],
                line={"pass_yards": None})           # no team yardage: an unattributed "12 yards" passes
    ne = _team("Patriots", "New England", "NE", coach="Jerod Mayo")
    teams = [mia, ne]
    final = {"home": 30, "away": 20}
    return {"game": {"home": {"abbr": "MIA"}, "away": {"abbr": "NE"}, "final": final,
                     "quarter_scores": {"MIA": [10, 7, 3, 10], "NE": [7, 3, 3, 7]}},
            "teams": teams, "numbers": _numbers(teams, final), "names": _names(teams)}


# U1.1 name windows -------------------------------------------------------------------------------------
def test_a_known_name_does_not_flag_its_own_sub_windows():
    sheet = synthetic_sheet()
    assert press_facts.check_line("Amon-Ra St. Brown battled for 98 yards", sheet, "Adam Schefter") == []
    # "Give Maxx" is a 2-word window of the 3-word run "Give Maxx Crosby" and overlaps the accepted name
    assert press_facts.check_line("Give Maxx Crosby the credit.", sheet, "Adam Schefter") == []
    assert press_facts.check_line("Maxx won that one-on-one clean", sheet, "Adam Schefter") == []


def test_an_invented_name_still_raises_a_name_issue():
    issues = press_facts.check_line("Bob Johnson asked about the defense.", synthetic_sheet(), "Adam Schefter")
    assert kinds(issues) == ["NAME"] and issues[0]["claim"] == "Bob Johnson"


# U1.2 first names as stat subjects ---------------------------------------------------------------------
def test_a_first_name_resolves_to_its_player_not_the_team():
    sheet = qb_sheet()
    assert press_facts.check_line("Tua was efficient, 297 yards", sheet, "Adam Schefter") == []
    assert press_facts.check_line("Tua Tagovailoa threw for 297 yards", sheet, "Adam Schefter") == []
    assert press_facts.check_line("Bijan had 83 yards rushing", synthetic_sheet(), "Sean McDermott") == []


def test_a_first_name_still_checks_the_players_own_number():
    issues = press_facts.check_line("Tua threw for 449 yards", qb_sheet(), "Adam Schefter")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 297


def test_an_ambiguous_first_name_is_not_used_as_a_subject():
    # Two Joshes make "Josh" unusable, so the stat falls back to the team's 449 and the 297 claim fails. A full
    # name still resolves, which is the promise the uniqueness rule makes.
    josh_sheet = qb_sheet(extra_players=[
        _player("Josh Allen", "QB", "MIA", pass_yards=297, yards=307),
        _player("Josh Palmer", "WR", "MIA", rec_yards=55, yards=55),
    ])
    issues = press_facts.check_line("Josh was efficient, 297 yards", josh_sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 449
    assert press_facts.check_line("Josh Allen was efficient, 297 yards", josh_sheet, "Adam Schefter") == []


def test_a_lowercase_common_word_is_not_a_first_name_subject():
    # "will" is a modal, not Will Anderson: pre-fix it resolved to him and flagged his 120 receiving yards as a
    # wrong 12. A capitalised Will (or the full name) still resolves to him.
    sheet = will_sheet()
    text = "We will see 12 yards on that one."
    assert press_facts.check_line(text, sheet, "Adam Schefter") == []
    subject = press_facts._CheckContext(sheet, "Adam Schefter")._subject_before(text, text.index("12"))
    assert subject is None or subject.get("name") != "Will Anderson"
    for line in ("Will Anderson had 12 sacks this year.", "Will had 12 sacks this year."):
        assert press_facts.check_line(line, sheet, "Adam Schefter") == []
        subject = press_facts._CheckContext(sheet, "Adam Schefter")._subject_before(line, line.index("12"))
        assert subject and subject.get("name") == "Will Anderson"



# U1.3 half-game scores ---------------------------------------------------------------------------------
def test_a_true_half_score_is_recorded():
    assert press_facts.check_line("We won the second half 24-6", synthetic_sheet(), "Sean McDermott") == []


def test_a_wrong_half_score_still_fails():
    issues = press_facts.check_line("We won the second half 31-6", synthetic_sheet(), "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "31-6"


# U1.4 records without a cue word -----------------------------------------------------------------------
def test_a_record_without_a_cue_word_is_a_record():
    sheet = synthetic_sheet()
    assert press_facts.check_line("We can get to 2-0.", sheet, "Sean McDermott") == []
    assert press_facts.check_line("We're 2-0.", sheet, "Sean McDermott") == []


def test_a_record_no_team_holds_still_fails():
    issues = press_facts.check_line("We can get to 7-4.", synthetic_sheet(), "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "7-4"



# ---- U5: the four residuals the post-build read exposed (VOICE_REGISTER_AND_FACT_GATE_PLAN §10) -------------
def test_a_players_bare_yards_use_the_field_he_actually_recorded():
    sheet = qb_sheet(extra_players=[_player("Jalen Coker", "WR", "MIA", rec_yards=84, yards=84),
                                    _player("Tommy Tremble", "TE", "MIA", rec_yards=72, yards=72)])
    # A player's line carries 0 for every stat he did not record, so the old first-alias rule read 0 and failed.
    assert press_facts.check_line("Jalen Coker made plays, 84 yards and a touchdown.",
                                  sheet, "Adam Schefter") == []
    assert press_facts.check_line("Tommy Tremble had 72 yards.", sheet, "Adam Schefter") == []
    issues = press_facts.check_line("Jalen Coker had 45 yards.", sheet, "Adam Schefter")
    assert kinds(issues) == ["NUMBER"], "a wrong number must still be caught"


def test_a_players_total_yards_are_the_sum_of_his_three():
    sheet = qb_sheet(extra_players=[_player("Bijan Robinson", "HB", "MIA", rush_yards=83, rec_yards=28,
                                            yards=111)])
    assert press_facts.check_line("Bijan had 111 total yards.", sheet, "Adam Schefter") == []


def test_a_sentence_boundary_is_not_a_name():
    sheet = qb_sheet()
    # "Buffalo. Credit" is one capitalised run to the tokeniser; it is two sentences.
    assert press_facts.check_line("Credit to Buffalo. Credit to our players for the fight.",
                                  sheet, "Sean McDermott") == []


def test_a_record_is_accepted_when_any_team_on_the_sheet_holds_it():
    sheet = qb_sheet()
    sheet["teams"][0]["record_before"], sheet["teams"][0]["record_after"] = "0-1", "0-2"
    sheet["teams"][1]["record_before"], sheet["teams"][1]["record_after"] = "1-0", "2-0"
    # The nearest team to "0-2" is the opponent (2-0); the coach's own team holds it.
    assert press_facts.check_line("We came out flat and we're 0-2 because of it.",
                                  sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We came out flat and we're 7-4 because of it.",
                                    sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"], "a record no team holds must still fail"


def test_a_halfs_points_are_accepted_only_when_the_sentence_names_the_half():
    sheet = qb_sheet()          # MIA 10-7-3-10: the first half is 17, the game is 30
    sheet["numbers"] = list(sheet.get("numbers") or []) + [["points", "MIA", 30], ["points", "NE", 20]]
    assert press_facts.check_line("Miami scored 17 points in the first half.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("Miami scored 17 points.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"], "without the half named, 17 is a wrong game total"


def test_a_verb_before_a_one_word_place_is_not_a_name():
    # "Atlanta" is a single capitalised word, so no candidate of its own exists to overlap; the window is a
    # phrase. Before U5 this read as a man called "Give Atlanta".
    sheet = qb_sheet()
    assert press_facts.check_line("Give Miami credit, they made plays.", sheet, "Sean McDermott") == []
    assert press_facts.check_line("Give New England credit, they made plays.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("Give Zebulon credit, they made plays.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NAME"], "an unknown place still reads as an unknown name"


def test_a_score_read_as_a_record_still_reads_as_a_score():
    # "we were down 17-3 at the half" has a record-like cue and two small numbers; no team holds 17-3, so it must
    # fall through to the score path, which knows the half (U5).
    sheet = qb_sheet()          # MIA 10-7-3-10, NE 7-3-3-7: no half is 17-3, so this one is genuinely wrong
    sheet["game"]["home"], sheet["game"]["away"] = {"abbr": "MIA"}, {"abbr": "NE"}
    sheet["game"]["quarter_scores"] = {"MIA": [10, 7, 0, 3], "NE": [0, 3, 3, 0]}   # halftime MIA 17, NE 3
    assert press_facts.check_line("We were down 17-3 at the half.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We were down 17-3 at the half.", qb_sheet(), "Sean McDermott")
    assert kinds(issues) == ["NUMBER"], "a half that does not add up is still caught"


def test_a_verb_before_a_one_word_person_is_not_a_name():
    sheet = qb_sheet(extra_players=[_player("Bryce Young", "QB", "MIA", pass_yards=319, yards=319)])
    assert press_facts.check_line("Credit Bryce, he played clean football.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("Credit Zebulon, he played clean football.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NAME"], "an unknown name is still flagged"
    issues = press_facts.check_line("Bryce Zebulon played clean football.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NAME"], "a real first name does not launder an unknown surname"


# ---- U3 + F2: the numbers a coach's own earlier pressers handed him (COUNTERPART_MEMORY_PLAN §5 U3) ----------
# audit-cp M-1538 F2: a remembered value is not a licence to say anything. It answers only a claim of its own kind
# (a score pair for a score, a stat for that stat), only in a line that points back at the earlier presser, and
# never a record.
MEMORY_QUOTES = ["We're on a roll. Tua ran for 138 yards in that one, and we won it 24-17 on the road."]


def memory_sheet(quotes=(MEMORY_QUOTES[0],), numbers=(138, 24, 17)):
    """`qb_sheet` (MIA 30-20 NE) with the coach's earlier pressers as the sheet's `memory` block.

    138 rushing yards and the 24-17 score belong to an earlier presser: against tonight's sheet MIA ran for 152 and
    nobody scored 24-17, so a line quoting either is a callback or a false claim, and the checker must tell them
    apart. The `last_presser` rows are the shape `counterpart_memory.history_sheet_keys` writes beside the quotes.
    """
    sheet = qb_sheet()
    sheet["numbers"] = list(sheet["numbers"]) + [["points", "MIA", 30], ["points", "NE", 20]]
    sheet["numbers"] += [["last_presser", f"number_{i}", value] for i, value in enumerate(numbers, 1)]
    sheet["memory"] = {"quotes": [q for q in quotes if q]}
    return sheet


def test_the_memory_block_gives_each_number_its_kind():
    ctx = press_facts._CheckContext(memory_sheet(), "Sean McDermott")
    # D20/D21 F2: dead raw memory_numbers set is removed; structured memory_stats / memory_scores hold kinds,
    # while ("last_presser", "number_i") rows still populate ctx.numbers.
    assert not hasattr(ctx, "memory_numbers")
    assert ctx.numbers[("last_presser", "number_1")] == 138
    assert ("Tua Tagovailoa", "rush_yards", 138) in ctx.memory_stats    # "Tua ran for 138 yards"
    assert ("yards", 138) not in ctx.memory_stats
    assert (24, 17) in ctx.memory_scores and (17, 24) in ctx.memory_scores
    assert press_facts._CheckContext(qb_sheet(), "Sean McDermott").memory_scores == set()


def test_a_remembered_number_passes_only_as_a_callback():
    sheet = memory_sheet()
    # "in that one" points back at the earlier presser: the stat is legal there.
    assert press_facts.check_line("Tua ran for 138 yards in that one.", sheet, "Sean McDermott") == []
    # The same number with no such reference is a claim about tonight, and MIA ran for 152 (audit-cp F2).
    issues = press_facts.check_line("Tua ran for 138 yards today.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 yards"
    issues = press_facts.check_line("Tua ran for 138 yards.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"], "a present-tense claim is never answered from memory"


def test_a_remembered_number_does_not_answer_another_kinds_claim():
    # The audit's own case (real week-2 CAR sheet): Bryce Young threw 1 touchdown, and 24 was a *score* in the
    # remembered answer — so "24 touchdowns" keeps its issue (audit-cp M-1538 F2).
    sheet = memory_sheet(quotes=("We won it 24-17 on the road.",), numbers=(24, 17))
    sheet["teams"][0]["players"].append(_player("Bryce Young", "QB", "MIA", pass_yards=319, rush_yards=11,
                                                pass_tds=1, touchdowns=1))
    sheet["numbers"] += [["pass_yards", "Bryce Young", 319], ["rush_yards", "Bryce Young", 11],
                         ["pass_tds", "Bryce Young", 1], ["touchdowns", "Bryce Young", 1]]
    issues = press_facts.check_line("Bryce Young threw for 24 touchdowns last week.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24 touchdowns"


def test_memory_never_answers_a_record():
    sheet = memory_sheet()
    # 17 and 1 are both remembered numbers, but "17-1" is a record, and a record is checked against the sheet.
    for claim in ("We're 17-1.", "Last week we were 17-1."):
        issues = press_facts.check_line(claim, sheet, "Sean McDermott")
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "17-1"


def test_a_number_the_memory_does_not_hold_still_fails():
    sheet = memory_sheet()
    issues = press_facts.check_line("We ran for 31 yards last week.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "31 yards"


def test_a_remembered_score_passes_only_as_a_callback():
    sheet = memory_sheet()
    assert press_facts.check_line("We won that one 24-17.", sheet, "Sean McDermott") == []
    issues = press_facts.check_line("We won 24-17 tonight.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24-17"
    # one invented number in a remembered pair still fails
    issues = press_facts.check_line("We won that one 24-14.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24-14"


def test_bare_numbers_without_the_quotes_cannot_be_quoted():
    """A sheet with the old `last_presser` rows and no quotes has no kind to answer with."""
    sheet = memory_sheet(quotes=())
    assert press_facts.check_line("We ran for 138 yards in that one.", sheet, "Sean McDermott")


# ---- audit-cp M-1550 F2: the ways a callback is bypassed, each keeps exactly one issue ------------------
def test_a_cue_in_the_next_sentence_is_not_a_memory_callback():
    # "last week" is in the sentence AFTER the score, so it cannot turn the score into a callback (audit-cp M-1550 F2).
    sheet = memory_sheet()
    issues = press_facts.check_line("We won 24-17. Like I said last week, the defense travels.", sheet,
                                    "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24-17"


def test_a_bare_i_said_is_not_a_memory_callback():
    # "I said all along" names no earlier presser, so the score keeps its issue (audit-cp M-1550 F2).
    sheet = memory_sheet()
    issues = press_facts.check_line("We beat them 24-17 on Sunday. I said all along this group would respond.",
                                    sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24-17"


def test_a_remembered_stat_needs_the_same_verb():
    # the memory holds "ran for 138", so "threw for 138" is a different claim and keeps its issue
    sheet = memory_sheet()
    issues = press_facts.check_line("Like I said, Tua Tagovailoa threw for 138 yards.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 yards"


def test_a_remembered_stat_needs_the_same_subject():
    # the memory's 138 belongs to Tua, so another man's 138 is not a callback (audit-cp M-1550 F2)
    sheet = memory_sheet()
    sheet["teams"][0]["players"].append(_player("Jonathon Brooks", "HB", "MIA", rush_yards=36, yards=36))
    sheet["numbers"] += [["rush_yards", "Jonathon Brooks", 36], ["yards", "Jonathon Brooks", 36]]
    issues = press_facts.check_line("Like I said, Jonathon Brooks ran for 138 yards.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 yards"


def test_in_week_current_is_not_a_memory_callback():
    # "in week 2" on week 2 dates the claim to tonight; it is not a callback to an earlier presser
    sheet = memory_sheet()
    sheet["game"]["week"] = 2
    issues = press_facts.check_line("We won 24-17 in week 2.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "24-17"


def test_last_week_i_said_the_remembered_stat_still_passes():
    # a true callback still works: "last week I said" names the earlier presser and the remembered stat rides it
    sheet = memory_sheet()
    assert press_facts.check_line("Last week I said Tua Tagovailoa ran for 138 yards, and I meant it.", sheet,
                                  "Sean McDermott") == []


# ---- voice-register F1, F2, F3, F4, F6, F9 (real-sheet-shaped helper, no data/* dependency) --------------
def _zero_offense_player(name, pos, team, **overrides):
    line = {
        "pass_yards": 0, "pass_tds": 0, "interceptions": 0,
        "rush_attempts": 0, "rush_yards": 0, "rush_tds": 0,
        "receptions": 0, "rec_yards": 0, "rec_tds": 0, "fumbles": 0,
        "def_tackles": None, "sacks": None, "def_ints": None, "def_tds": None,
        "def_forced_fumbles": None, "def_fumble_recoveries": None,
        "kick_fgm": None, "kick_fga": None, "kick_xpm": None, "kick_xpa": None,
        "yards": 0, "touchdowns": 0,
    }
    line.update(overrides)
    return {"name": name, "position": pos, "team": team, "line": line, "season_averages": None}


def _zero_defense_player(name, pos, team, **overrides):
    line = {
        "pass_yards": None, "pass_tds": None, "interceptions": None,
        "rush_attempts": None, "rush_yards": None, "rush_tds": None,
        "receptions": None, "rec_yards": None, "rec_tds": None, "fumbles": None,
        "def_tackles": 0, "sacks": 0.0, "def_ints": 0, "def_tds": 0,
        "def_forced_fumbles": 0, "def_fumble_recoveries": 0,
        "kick_fgm": None, "kick_fga": None, "kick_xpm": None, "kick_xpa": None,
        "yards": None, "touchdowns": 0,
    }
    line.update(overrides)
    return {"name": name, "position": pos, "team": team, "line": line, "season_averages": None}


def real_game22_sheet():
    """Game-22-shaped fact sheet with zero-filled player lines, distinct records, and quarter scores.

    GB (away, 2-0) 30 @ NYJ (home, 0-2) 22; GB Qs [7, 9, 7, 7, 0], NYJ Qs [6, 3, 0, 13, 0].
    """
    gb = _team(
        "Packers", "Green Bay", "GB", home=False, record_before="1-0", record_after="2-0",
        coach="Matt LaFleur",
        players=[
            _zero_offense_player("Jordan Love", "QB", "GB", pass_yards=233, pass_tds=3,
                                 rush_attempts=2, rush_yards=7, yards=240, touchdowns=3),
            _zero_offense_player("Josh Jacobs", "HB", "GB", rush_attempts=19, rush_yards=91,
                                 receptions=3, rec_yards=8, rec_tds=1, yards=99, touchdowns=1),
            _zero_offense_player("Jayden Reed", "WR", "GB", rush_attempts=4, rush_yards=6, rush_tds=1,
                                 receptions=6, rec_yards=92, rec_tds=1, yards=98, touchdowns=2),
            _zero_offense_player("Josh Whyle", "TE", "GB", rush_attempts=2, rush_yards=5, yards=5),
            _zero_defense_player("Edgerrin Cooper", "WILL", "GB", def_tackles=6, def_ints=1),
        ],
        line={"yards": 458, "pass_yards": 233, "rush_yards": 118, "turnovers": 0, "takeaways": 1, "sacks": 1.5},
    )
    nyj = _team(
        "Jets", "New York", "NYJ", home=True, record_before="0-1", record_after="0-2",
        coach="Aaron Glenn",
        players=[
            _zero_offense_player("Geno Smith", "QB", "NYJ", pass_yards=219, pass_tds=3, interceptions=1,
                                 rush_attempts=7, rush_yards=42, yards=261, touchdowns=3),
            _zero_offense_player("Breece Hall", "HB", "NYJ", rush_attempts=7, rush_yards=78,
                                 receptions=3, rec_yards=34, rec_tds=1, yards=112, touchdowns=1),
            _zero_offense_player("Braelon Allen", "HB", "NYJ", receptions=1, rec_yards=5, yards=5),
            _zero_defense_player("Will McDonald IV", "LEDG", "NYJ", def_tackles=1, sacks=1.0),
        ],
        line={"yards": 375, "pass_yards": 219, "rush_yards": 128, "turnovers": 1, "takeaways": 0, "sacks": 3.0},
    )
    teams = [gb, nyj]
    final = {"home": 22, "away": 30}
    numbers = _numbers(teams, final) + [
        ["points", "NYJ", 22], ["points", "GB", 30],
        ["points_allowed", "NYJ", 30], ["points_allowed", "GB", 22],
        ["margin", "NYJ", 8], ["margin", "GB", 8],
    ]
    return {
        "game": {
            "home": {"abbr": "NYJ", "name": "Jets", "city": "New York"},
            "away": {"abbr": "GB", "name": "Packers", "city": "Green Bay"},
            "final": final,
            "quarter_scores": {"GB": [7, 9, 7, 7, 0], "NYJ": [6, 3, 0, 13, 0]},
        },
        "teams": teams,
        "numbers": numbers,
        "names": _names(teams),
    }


def test_f1_narrowed_stat_phrases_do_not_fall_back_to_totals():
    sheet = real_game22_sheet()
    # Narrowed yardage phrases must check the specific stat, never falling back to total yards.
    for line, expected in (
        ("Geno threw for 261 yards.", 219),
        ("Geno had 261 passing yards.", 219),
        ("Breece ran for 112 yards.", 78),
        ("Breece caught passes for 112 yards.", 34),
    ):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == expected, line

    # Narrowed touchdown phrases must check the specific TD stat, never total touchdowns.
    for line, expected in (
        ("Jayden Reed threw for 2 touchdowns.", 0),
        ("Jayden Reed ran for 2 touchdowns.", 1),
        ("Jayden Reed caught 2 touchdowns.", 1),
    ):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == expected, line

    # Bare/total phrases and matching narrowed phrases still pass.
    for line, spk in (
        ("Breece had 78 yards.", "Aaron Glenn"),
        ("Breece had 34 yards.", "Aaron Glenn"),
        ("Breece had 112 total yards.", "Aaron Glenn"),
        ("Geno threw for 219 yards.", "Aaron Glenn"),
        ("Jayden Reed had 2 touchdowns.", "Matt LaFleur"),
        ("Jayden Reed had 1 touchdown.", "Matt LaFleur"),
    ):
        assert press_facts.check_line(line, sheet, spk) == [], line


def test_f2_first_person_record_uses_speaker_team_not_opponent():
    sheet = real_game22_sheet()
    # Glenn (NYJ 0-2) cannot claim GB's 2-0 record; LaFleur (GB 2-0) cannot claim NYJ's 0-2.
    issues = press_facts.check_line("We're 2-0 and we feel good about it.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "2-0"
    issues = press_facts.check_line("Green Bay played well. Our record is 2-0.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "0-2"
    issues = press_facts.check_line("We're sitting at 0-2 if we play like that.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "0-2"

    assert press_facts.check_line("We're sitting at 0-2 and nobody is happy.", sheet, "Aaron Glenn") == []
    assert press_facts.check_line("We're 2-0 and that's all that matters.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We get to 2-0 and move on.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We're down 16-9 at the half.", sheet, "Aaron Glenn") == []


def test_f3_unknown_name_with_known_surname_or_place_is_flagged():
    sheet = real_game22_sheet()
    for invented in (
        "Josh Allen was a problem all day.",
        "Kyle Jacobs ran hard.",
        "Allen Robinson had a big day.",
        "Dallas Goedert wasn't out there.",
    ):
        issues = press_facts.check_line(invented, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NAME"], invented

    # Known team city on sheet does not launder an invented surname.
    issues = press_facts.check_line("Buffalo Johnson made a play.", synthetic_sheet(), "Sean McDermott")
    assert kinds(issues) == ["NAME"] and issues[0]["claim"] == "Buffalo Johnson"

    # Known leading verbs before known players or places still pass.
    for legal in (
        "Credit Breece, he ran hard.",
        "Give Miami credit, they fought.",
        "Give New England credit, they fought.",
        "We beat New York. Credit to them, they fought.",
    ):
        assert press_facts.check_line(legal, sheet, "Matt LaFleur") == [], legal
    assert press_facts.check_line("Give Maxx Crosby the credit.", synthetic_sheet(), "Sean McDermott") == []


def test_f4_first_name_modal_and_team_group_and_defender_fallback():
    sheet = real_game22_sheet()
    assert press_facts.check_line("Geno and the offense put up 375 yards.", sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("Geno and the offense put up 500 yards.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 375

    # Sentence-initial "Will" + modal/pronoun must not resolve to Will McDonald IV.
    for line in ("Will that hold up? We ran for 300 yards.", "Will we run for 300 yards?"):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 128, line
    assert press_facts.check_line("will that hold up? We ran for 128 yards.", sheet, "Aaron Glenn") == []

    # Defender with no offensive yardage flags with recorded=None instead of falling back to team (L1).
    issues = press_facts.check_line("Will McDonald ran for 300 yards.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] is None
    assert press_facts.check_line("Will McDonald had 1 sack.", sheet, "Aaron Glenn") == []


def test_f6_period_points_match_exact_quarter_and_half():
    sheet = real_game22_sheet()  # GB [7, 9, 7, 7] (halves 16, 14); NYJ [6, 3, 0, 13] (halves 9, 13; game 22)
    # 9 is NYJ's 1st half, NOT Q4 (13); 22 is full game, NOT 1st half (9).
    issues = press_facts.check_line("We scored 9 points in the fourth quarter.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 13
    issues = press_facts.check_line("We scored 22 points in the first half.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 9
    issues = press_facts.check_line("We scored 16 points in the second half.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 13

    for line in (
        "We scored 6 points in the first quarter.",
        "We scored 3 points in Q2.",
        "We scored 0 points in the third quarter.",
        "We scored 13 points in the fourth quarter.",
        "We scored 9 points in the 1st half.",
        "We scored 13 points in the 2nd half.",
    ):
        assert press_facts.check_line(line, sheet, "Aaron Glenn") == [], line


def test_n1_third_person_and_unresolved_speaker_record_cues():
    sheet = real_game22_sheet()
    assert press_facts.check_line("Now they're 0-2.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("They stand at 2-0.", sheet, "Aaron Glenn") == []
    for spk in (None, "Rich Eisen"):
        assert press_facts.check_line("We're 2-0.", sheet, spk) == [], spk

    issues = press_facts.check_line("We're 2-0 and we feel good about it.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "2-0"
    issues = press_facts.check_line("Now they're 7-4.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "7-4"


def test_n2_multiword_nfl_teams_starting_with_stopword_pass():
    sheet = real_game22_sheet()
    for line in (
        "Kudos to the New York Jets.",
        "The New York Jets played hard.",
        "We beat the New York Jets today.",
        "Credit the New York Jets.",
        "Next up is the New England Patriots.",
        "The New York Giants are next.",
        "The New Orleans Saints are next.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line

    for bad in ("Josh Allen was a problem all day.", "Dallas Goedert wasn't out there."):
        issues = press_facts.check_line(bad, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NAME"], bad
    issues = press_facts.check_line("Buffalo Johnson made a play.", synthetic_sheet(), "Sean McDermott")
    assert kinds(issues) == ["NAME"] and issues[0]["claim"] == "Buffalo Johnson"


def test_n3_period_points_bind_only_to_attached_period():
    sheet = real_game22_sheet()  # GB 30, Qs [7, 9, 7, 7], halves 16, 14; NYJ 22, Qs [6, 3, 0, 13]
    for line in (
        "We scored 30 points after a slow first quarter.",
        "After the first quarter, we scored 30 points.",
        "In the first quarter we were slow, we scored 30 points.",
        "In the first quarter we were slow, but we scored 30 points.",
        "We scored 30 points and 16 came in the first half.",
        "We scored 16 points in the first half and 14 points in the second half.",
        "In the first half, we scored 16 points.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line

    issues = press_facts.check_line(
        "We scored 14 points in the first half and 16 points in the second half.",
        sheet, "Matt LaFleur",
    )
    assert kinds(issues) == ["NUMBER", "NUMBER"]
    assert [i["recorded"] for i in issues] == [16, 14]

    issues = press_facts.check_line("We scored 9 points in the fourth quarter.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 13

    issues = press_facts.check_line("In the first half, we scored 22 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 16


# ---- M-1581/M-1588 (H1, H2, L1-L3, C7) and M-1589 (N3-N6) -----------------------------------------------
def test_h1_pronoun_stat_and_record_resolution():
    sheet = real_game22_sheet()
    # Two-sentence third-person singular/plural pronouns resolve to the prior sentence's player/team, never speaker's team.
    for line, spk, expected in (
        ("Breece was great. He ran for 128 yards.", "Aaron Glenn", 78),
        ("Geno was sharp. He threw for 233 yards.", "Matt LaFleur", 219),
        ("Breece? He ran for 128 yards.", "Aaron Glenn", 78),
        ("I loved Geno today. His 233 passing yards were huge.", "Matt LaFleur", 219),
        ("The Jets ran it well. They had 118 rushing yards.", "Matt LaFleur", 128),
        ("The Jets played hard. Their record is 2-0.", "Matt LaFleur", "0-2"),
        ("Will that hold up? We ran for 300 yards.", "Aaron Glenn", 128),
    ):
        issues = press_facts.check_line(line, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == expected, line

    for line, spk in (
        ("Breece was great. He ran for 78 yards.", "Aaron Glenn"),
        ("Geno was sharp. He threw for 219 yards.", "Matt LaFleur"),
        ("Breece! He ran for 78 yards.", "Aaron Glenn"),
        ("The Jets ran it well. They had 128 rushing yards.", "Matt LaFleur"),
        ("Geno was sharp. Breece ran for 78 yards. He also had 34 receiving yards.", "Aaron Glenn"),
        ("The Jets played hard. Their record is 0-2.", "Matt LaFleur"),
        ("Will we be ready? We ran for 128 yards.", "Aaron Glenn"),
        # Unresolved "He" with a real player antecedent still passes through the player's line.
        ("Honestly, he ran for 78 yards.", "Aaron Glenn"),  # Breece 78
    ):
        assert press_facts.check_line(line, sheet, spk) == [], line

    # R3: an unresolved "he" is checked against the union of every player's value, so a number no one recorded
    # flags (audit-hydrogen R3). 128 is NYJ's team total, not a single player's, so it flags under the union rule.
    for line, spk in (
        ("He ran for 128 yards.", "Aaron Glenn"),
        ("Somebody stepped up. He ran for 300 yards.", "Aaron Glenn"),
        ("Will that hold up? He ran for 300 yards.", "Aaron Glenn"),
    ):
        issues = press_facts.check_line(line, sheet, spk)
        assert kinds(issues) == ["NUMBER"], line


def test_h2_they_period_points_resolve_to_opponent():
    sheet = real_game22_sheet()  # GB Q4 7, NYJ Q4 13
    issues = press_facts.check_line("They scored 7 points in the fourth quarter.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 13
    assert press_facts.check_line("They scored 13 points in the fourth quarter.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("The Jets scored 13 points in the fourth quarter.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("The Jets scored 7 points in the fourth quarter.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 13


def test_n3_memory_stat_trailing_and_inline_modifiers():
    sheet = copy.deepcopy(real_game22_sheet())
    sheet["memory"] = {"quotes": ["Geno Smith had 138 rushing yards in the opener."]}
    issues = press_facts.check_line("Last week I said Geno Smith had 138 passing yards.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 passing yards"
    assert press_facts.check_line("Last week I said Geno Smith had 138 rushing yards.", sheet, "Aaron Glenn") == []

    sheet2 = copy.deepcopy(real_game22_sheet())
    sheet2["memory"] = {"quotes": ["Geno Smith ran for 138 yards in the opener."]}
    assert press_facts.check_line("Last week I said Geno Smith had 138 rushing yards.", sheet2, "Aaron Glenn") == []
    issues = press_facts.check_line("Last week I said Geno Smith had 138 passing yards.", sheet2, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 passing yards"


def test_n4_memory_callback_sentence_bounds_skip_decimals_and_abbrevs():
    sheet = copy.deepcopy(real_game22_sheet())
    sheet["memory"] = {"quotes": ["Geno Smith ran for 138 yards in the opener."]}
    sheet["names"] = list(sheet["names"]) + ["Odell Beckham Jr."]
    assert press_facts.check_line(
        "Last week I said he averaged 5.5 a carry and Geno Smith ran for 138 yards.",
        sheet, "Aaron Glenn",
    ) == []
    for bad in (
        "Last week I said Geno Smith ran for 138 yards, 12.5 a carry, today.",
        "Last week I said Geno Smith ran for 138 yards with Odell Beckham Jr. out tonight.",
    ):
        issues = press_facts.check_line(bad, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 yards", bad


def test_n5_memory_callback_rejects_current_and_future_weeks():
    sheet = copy.deepcopy(real_game22_sheet())
    sheet["game"]["week"] = 2
    sheet["memory"] = {"quotes": ["Geno Smith ran for 138 yards in the opener."]}
    for bad in (
        "Geno Smith ran for 138 yards in week 3.",
        "Geno Smith ran for 138 yards in week 9.",
        "Geno Smith ran for 138 yards in week 2.",
    ):
        issues = press_facts.check_line(bad, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "138 yards", bad
    assert press_facts.check_line("Geno Smith ran for 138 yards in week 1.", sheet, "Aaron Glenn") == []


def test_n6_memory_first_person_and_past_cue_variants():
    sheet = copy.deepcopy(real_game22_sheet())
    sheet["memory"] = {"quotes": ["We ran for 138 yards in the opener."]}
    for ok in (
        "Last week I said we ran for 138 yards.",
        "Last week I said the Jets ran for 138 yards.",
        "Like I told you after the opener, we ran for 138 yards.",
        "As I'd told you after the opener, we ran for 138 yards.",
    ):
        assert press_facts.check_line(ok, sheet, "Aaron Glenn") == [], ok


def test_l1_player_without_stat_value_flags_with_recorded_none():
    sheet = copy.deepcopy(real_game22_sheet())
    gb = next(t for t in sheet["teams"] if t["abbr"] == "GB")
    nyj = next(t for t in sheet["teams"] if t["abbr"] == "NYJ")
    gb["players"].extend([
        _zero_defense_player("Micah Parsons", "REDG", "GB", def_tackles=2),
        {"name": "Trey Smack", "position": "K", "team": "GB",
         "line": {"kick_fgm": 0, "kick_fga": 2, "kick_xpm": 4, "kick_xpa": 4}, "season_averages": None},
    ])
    nyj["players"].append(
        {"name": "Jason Sanders", "position": "K", "team": "NYJ",
         "line": {"kick_fgm": 1, "kick_fga": 1, "kick_xpm": 1, "kick_xpa": 3}, "season_averages": None}
    )
    sheet["names"] = _names(sheet["teams"])
    sheet["numbers"] = _numbers(sheet["teams"], sheet["game"]["final"])

    for line, spk in (
        ("Will McDonald had 375 yards.", "Aaron Glenn"),
        ("Micah Parsons had 458 yards.", "Matt LaFleur"),
        ("Jason Sanders threw for 219 yards.", "Aaron Glenn"),
        ("Trey Smack ran for 118 yards.", "Matt LaFleur"),
    ):
        issues = press_facts.check_line(line, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] is None, line
    assert press_facts.check_line("Will McDonald and the defense had 3 sacks.", sheet, "Aaron Glenn") == []


def test_l2_nearest_stat_verb_wins():
    sheet = real_game22_sheet()
    for line in (
        "Against that pass defense, Geno ran for 219 yards.",
        "Geno threw well and ran for 219 yards.",
    ):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 42, line


def test_l3_single_quarter_scores_pass():
    assert press_facts.check_line("We are 7-6 after one.", real_game22_sheet(), "Matt LaFleur") == []


def test_c7_period_points_with_by_end_of_prefix():
    assert press_facts.check_line(
        "We put up 16 points by the end of the first half.", real_game22_sheet(), "Matt LaFleur"
    ) == []


def test_r1_partial_score_pair_needs_a_period_cue():
    sheet = real_game22_sheet()  # GB 30-22 NYJ final
    for line in ("We won 23-9.", "It ended 7-6.", "We won 16-9."):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "GB 30-22 NYJ", line
    issues = press_facts.check_line("The final was 13-7.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "GB 30-22 NYJ"
    # A period cue makes the same partial pair a real period score.
    assert press_facts.check_line("We led 23-9 after three.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We are 7-6 after one.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We won 30-22.", sheet, "Matt LaFleur") == []


def test_r5_cumulative_by_the_end_of_and_through_are_running_totals():
    sheet = real_game22_sheet()  # GB 7,9,7,7 -> 23 through three
    issues = press_facts.check_line("We had 7 points by the end of the third quarter.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 23
    issues = press_facts.check_line("We had 7 points through the third quarter.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 23
    assert press_facts.check_line("We had 23 points by the end of the third quarter.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We had 23 points through the third quarter.", sheet, "Matt LaFleur") == []



def test_p1_period_scores_match_exact_period_in_sentence():
    sheet = real_game22_sheet()
    for line in (
        "We won the third quarter 7-0.",
        "It was 16-9 at the break.",
        "We led 23-9 going into the fourth.",
        "We went into the half up 16-9.",
        "We went into the locker room up 16-9.",
        "We led 16-9 at the half.",
        "We led 23-9 after three.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line
    assert press_facts.check_line("We won the fourth quarter 13-7.", sheet, "Aaron Glenn") == []

    for bad in (
        "We led 23-9 at the half.",
        "We were up 7-6 at halftime.",
        "We won 23-9. At the half it was close.",
        "We won 23-9, and the second half was tough.",
    ):
        issues = press_facts.check_line(bad, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], bad
        assert issues[0]["recorded"] == "GB 30-22 NYJ", bad


def test_p2_bare_we_us_does_not_flip_they_to_speaker_team():
    sheet = real_game22_sheet()
    for line in (
        "We played hard. They had 128 rushing yards.",
        "We couldn't stop them early. They had 128 rushing yards.",
        "We expected pressure and they had 3 sacks.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line
    for line in (
        "They beat us. They had 118 rushing yards.",
        "We knew they would run. They had 118 rushing yards.",
    ):
        assert press_facts.check_line(line, sheet, "Aaron Glenn") == [], line

    for bad, spk, rec in (
        ("We played hard. They had 118 rushing yards.", "Matt LaFleur", 128),
        ("They beat us. They had 128 rushing yards.", "Aaron Glenn", 118),
    ):
        issues = press_facts.check_line(bad, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == rec, bad


def _car_atl_wk2_sheet(mem):
    car = _team(
        "Panthers", "Carolina", "CAR", home=False, record_before="0-1", record_after="0-2",
        coach="Dave Canales",
        players=[
            _zero_offense_player("Bryce Young", "QB", "CAR", pass_yards=319, rush_yards=11, yards=330),
            _zero_offense_player("Tetairoa McMillan", "WR", "CAR", rush_yards=3, rec_yards=43, yards=46),
        ],
        line={"yards": 518, "pass_yards": 319, "rush_yards": 119, "turnovers": 0, "takeaways": 1, "sacks": 1.0},
    )
    atl = _team(
        "Falcons", "Atlanta", "ATL", home=True, record_before="1-0", record_after="2-0",
        coach="Kevin Stefanski",
        players=[
            _zero_offense_player("Bijan Robinson", "HB", "ATL", rush_yards=83, rec_yards=28, yards=111),
            _zero_offense_player("Drake London", "WR", "ATL", rush_yards=9, rec_yards=47, yards=56),
        ],
        line={"yards": 449, "pass_yards": 297, "rush_yards": 113, "turnovers": 1, "takeaways": 0, "sacks": 3.0},
    )
    teams = [car, atl]
    final = {"home": 34, "away": 15}
    numbers = _numbers(teams, final) + [
        ["points", "CAR", 15], ["points", "ATL", 34],
        ["points_allowed", "CAR", 34], ["points_allowed", "ATL", 15],
        ["margin", "CAR", 19], ["margin", "ATL", 19],
    ]
    return {
        "game": {
            "week": 2,
            "home": {"abbr": "ATL", "name": "Falcons", "city": "Atlanta"},
            "away": {"abbr": "CAR", "name": "Panthers", "city": "Carolina"},
            "final": final,
            "quarter_scores": {"CAR": [6, 3, 6, 0, 0], "ATL": [7, 3, 14, 10, 0]},
        },
        "teams": teams,
        "numbers": numbers,
        "names": _names(teams),
        "memory": {"quotes": [mem]} if mem else None,
    }


def test_p3_memory_subject_ignores_object_us_quotes_and_far_clauses():
    mem_base = "We're 1-0 and Bryce Young ran for 138 yards."
    for mem in (
        "They ran all over us for 138 yards in the opener.",
        "Saquon Barkley had a big day against us, 138 rushing yards.",
        "Our defense gave up 138 rushing yards.",
        "Bryce Young was sacked twice and they still ran for 138 yards.",
        "Their coach told me, 'we ran for 138 yards and we'll do it again.'",
        "Bryce Young went down early, so Andy Dalton came in and ran for 138 yards.",
    ):
        s = _car_atl_wk2_sheet(mem)
        issues = press_facts.check_line("Last week I said we ran for 138 yards.", s, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem

    # Far-clause player name (M9b): "we ran" stays CAR, never Bryce Young.
    s_far = _car_atl_wk2_sheet("We knew Bryce Young would be under pressure, and we ran for 138 yards.")
    assert press_facts.check_line("Last week I said we ran for 138 yards.", s_far, "Dave Canales") == []
    assert kinds(press_facts.check_line("Last week I said Bryce Young ran for 138 yards.",
                                        s_far, "Dave Canales")) == ["NUMBER"]

    s_coord = _car_atl_wk2_sheet("Bryce Young threw for 300 and ran for 138 yards.")
    assert press_facts.check_line("Last week I said Bryce Young ran for 138 yards.", s_coord, "Dave Canales") == []
    s_base = _car_atl_wk2_sheet(mem_base)
    assert press_facts.check_line("Last week I said Bryce Young ran for 138 yards.", s_base, "Dave Canales") == []


def test_p4_p5_week_past_and_leading_punct_abbrev():
    sheet = _car_atl_wk2_sheet("We're 1-0 and Bryce Young ran for 138 yards.")
    for bad in (
        "As I said after week 3, Bryce Young ran for 138 yards.",
        "Like I said in week two, Bryce Young ran for 138 yards.",
    ):
        assert kinds(press_facts.check_line(bad, sheet, "Dave Canales")) == ["NUMBER"], bad
    assert press_facts.check_line("As I said after week 1, Bryce Young ran for 138 yards.", sheet, "Dave Canales") == []
    for ok in (
        "Like I said last week (vs. the Saints), Bryce Young ran for 138 yards.",
        "Like I said last week [vs. the Saints], Bryce Young ran for 138 yards.",
        "Like I said last week (e.g., against Atlanta), Bryce Young ran for 138 yards.",
    ):
        assert press_facts.check_line(ok, sheet, "Dave Canales") == [], ok
    # ". \"Vs." starts a new sentence so "last week" in sentence 1 must not license sentence 2.
    assert kinds(press_facts.check_line('I said that last week. "Vs. Atlanta," Bryce Young ran for 138 yards.',
                                        sheet, "Dave Canales")) == ["NUMBER"]


def test_p6_p7_leading_cumulative_period_and_decimal_sacks():
    sheet = real_game22_sheet()
    baron = _zero_defense_player("Tyler Baron", "REDG", "NYJ", sacks=1.5)
    sheet["teams"][1]["players"].append(baron)
    sheet["names"] = _names(sheet["teams"])
    sheet["numbers"] += [["sacks", "Tyler Baron", 1.5]]
    for line in (
        "By the end of the third quarter, we had 23 points.",
        "Through three quarters we had 23 points.",
        "We had 16 points at the half.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line
    issues = press_facts.check_line("By the end of the third quarter, we had 7 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 23

    assert press_facts.check_line("Tyler Baron had 1.5 sacks.", sheet, "Aaron Glenn") == []
    assert press_facts.check_line("Honestly, he had 1.5 sacks.", sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("Tyler Baron had 2.5 sacks.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 1.5
    issues = press_facts.check_line("Honestly, he had 2.5 sacks.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] is None


def test_n1_n2_n3_score_period_rules_after_two_and_per_clause_binding():
    sheet = real_game22_sheet()  # GB 7-9-7-7 (H1 16, 3Q 23), NYJ 6-3-0-13 (H1 9, 3Q 9)
    for ok in (
        "We led 16-9 after two.",
        "We led 16-9 after the second quarter.",
        "We led 16-9 at the end of two.",
        "We led 23-9 after the third.",
        "We led 23-9 after the third quarter.",
        "We led 7-6 after the first quarter.",
        "We led 23-9 through the third.",
        "We led 23-9 at the end of three.",
        "We were up 7-6 after one, and we led 16-9 at the half.",
        "We led 16-9 at the half and 23-9 after three.",
        "We made adjustments at halftime and led 23-9 after three.",
        "After halftime we outscored them 14-13 in the second half.",
        "We won the second quarter 9-3.",
    ):
        assert press_facts.check_line(ok, sheet, "Matt LaFleur") == [], ok

    for bad in (
        "We led 9-3 after two.",
        "We led 16-9 after the third.",
        "We led 7-6 at the half and 23-9 after three.",
        "We led 16-9 at the half and 16-9 after three.",
        "We led 7-6 after one, and we led 7-6 at the half.",
    ):
        issues = press_facts.check_line(bad, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], bad


def test_n4_n5_r4_group_subject_vs_object_and_they_resolution():
    sheet = real_game22_sheet()  # GB rush 118 / takeaways 1; NYJ rush 128 / takeaways 0
    for ok in (
        "Our defense did everything we asked. They had 1 takeaway.",
        "Our offense gave us a lift. They had 118 rushing yards.",
        "The offense moved the ball. They had 118 rushing yards.",
        "We controlled the line of scrimmage. They had 128 rushing yards.",
        "We ran right at the defense. They had 128 rushing yards.",
        "Credit to the team across the field. They had 128 rushing yards.",
        "Hats off to the guys on the other sideline. They had 128 rushing yards.",
        "We pushed the front around. They had 128 rushing yards.",
        "The defense stood tall against them. They had 0 takeaways.",
        "Breece Hall was great. Matt LaFleur said. He ran for 78 yards.",
    ):
        assert press_facts.check_line(ok, sheet, "Matt LaFleur") == [], ok

    for bad in (
        "Our offense gave us a lift. They had 128 rushing yards.",
        "Our offense gave us a lift. They had 200 rushing yards.",
        "We ran right at the defense. They had 118 rushing yards.",
        "Credit to the team across the field. They had 118 rushing yards.",
        "Matt LaFleur said. He ran for 118 yards.",
        "Breece Hall was great. Matt LaFleur said. He ran for 118 yards.",
    ):
        issues = press_facts.check_line(bad, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], bad


def test_n7_n8_n9_memory_subject_concessive_quotes_and_appositives():
    # Concessive our/we phrases and quoted/far-clause memory must NOT grant "we ran for 138".
    for mem in (
        "Our run defense gave up 138 rushing yards.",
        "Our defense was gashed for 138 rushing yards.",
        "Our defense only allowed 138 rushing yards.",
        "We gave up 138 rushing yards.",
        "We allowed 138 rushing yards.",
        "We surrendered 138 rushing yards.",
        "They ran all over our defense for 138 yards.",
        "Their coach told me, \u201cwe ran for 138 yards and we\u2019ll do it again.\u201d",
        "Their coach told me, \u2018we ran for 138 yards.\u2019",
        "Their coach told me, 'we're going to run for 138 yards.'",
        "'Til we adjust, they're running for 138 yards.",
    ):
        s = _car_atl_wk2_sheet(mem)
        issues = press_facts.check_line("Last week I said we ran for 138 yards.", s, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem

    # M9b contrast: "We knew Bryce Young would be under pressure, and we ran for 138 yards." -> CAR, not Bryce Young!
    s_m9b = _car_atl_wk2_sheet("We knew Bryce Young would be under pressure, and we ran for 138 yards.")
    assert press_facts.check_line("Last week I said CAR ran for 138 yards.", s_m9b, "Dave Canales") == []
    issues = press_facts.check_line("Last week I said Bryce Young ran for 138 yards.", s_m9b, "Dave Canales")
    assert kinds(issues) == ["NUMBER"]

    # N7 / N9 positives: object/possessive pronouns before explicit player/team & appositives & leading elision.
    for mem, callback, wrong in (
        ("Our coaches told us Bryce Young ran for 138 yards.",
         "Last week I said Bryce Young ran for 138 yards.",
         "Last week I said we ran for 138 yards."),
        ("I told him Bryce Young ran for 138 yards.",
         "Last week I said Bryce Young ran for 138 yards.",
         "Last week I said we ran for 138 yards."),
        ("Bryce Young, our quarterback, ran for 138 yards.",
         "Last week I said Bryce Young ran for 138 yards.",
         "Last week I said we ran for 138 yards."),
        ("Against our defense, Bijan Robinson ran for 138 yards.",
         "Last week I said Bijan Robinson ran for 138 yards.",
         "Last week I said we ran for 138 yards."),
        ("'Til we stopped 'em, we ran for 138 yards.",
         "Last week I said we ran for 138 yards.",
         "Last week I said Bryce Young ran for 138 yards."),
    ):
        s = _car_atl_wk2_sheet(mem)
        assert press_facts.check_line(callback, s, "Dave Canales") == [], mem
        assert kinds(press_facts.check_line(wrong, s, "Dave Canales")) == ["NUMBER"], mem


def test_n6_unrostered_memory_subject_vs_against_us():
    s_unrostered = _car_atl_wk2_sheet("We won 24-17 and Some Rookie had 4 sacks.")
    assert press_facts.check_line("Last week I said Some Rookie had 4 sacks.", s_unrostered, "Dave Canales") == []
    issues = press_facts.check_line("Last week I said Some Rookie had 9 sacks.", s_unrostered, "Dave Canales")
    assert kinds(issues) == ["NUMBER"]

    for mem in (
        "Saquon Barkley had a big day against us, 138 rushing yards.",
        "Saquon Barkley ran for 138 yards against us.",
    ):
        s_opp = _car_atl_wk2_sheet(mem)
        issues = press_facts.check_line("Last week I said we ran for 138 yards.", s_opp, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem


def test_n10_passive_held_and_active_held_object_use_points():
    sheet = real_game22_sheet()  # GB H1=16, NYJ H1=9
    assert press_facts.check_line("We were held to 9 points through the first half.", sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("We were held to 7 points through the first half.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 9

    assert press_facts.check_line("We held them to 9 points in the first half.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("We held them to 16 points in the first half.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 9


def test_d26_cueless_record_uses_speaker_team_only_when_resolved():
    sheet = real_game22_sheet()  # GB 1-0->2-0 (LaFleur), NYJ 0-1->0-2 (Glenn)
    assert press_facts.check_line("We can get to 2-0.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We get to 2-0 and move on.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("They're 2-0 and they earned it.", sheet, "Aaron Glenn") == []
    for spk in (None, "Rich Eisen"):
        assert press_facts.check_line("We can get to 2-0.", sheet, spk) == [], spk

    for bad in ("We can get to 2-0.", "We get to 2-0 and move on."):
        issues = press_facts.check_line(bad, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "2-0", bad
    issues = press_facts.check_line("Now they're 2-0.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "2-0"


# ---- audit-c1 NEW-1..NEW-8 + C3/C5/Q8 real-sheet tests (self-contained, no data/* dependency) ----------
def _real_game22_with_league_sheet():
    sheet = real_game22_sheet()
    sheet["league"] = {
        "other_results": [
            "DET 27, BUF 31", "CAR 15, ATL 34", "MIN 14, CHI 28", "PHI 10, TEN 6",
            "PIT 27, NE 30", "CLE 14, TB 41", "NO 9, BAL 23", "CIN 24, HOU 10",
            "JAX 3, DEN 31", "LV 17, LAC 14", "WAS 12, DAL 9", "SEA 17, AZ 23",
            "MIA 6, SF 40", "IND 42, KC 0", "NYG 21, LAR 24",
        ],
        "top_standings": ["ATL 2-0", "BUF 2-0", "CHI 2-0", "GB 2-0", "IND 2-0"],
        "playoff_picture": None,
    }
    return sheet


def _real_car_atl_wk2_sheet(mem):
    car = _team(
        "Panthers", "Carolina", "CAR", home=False, record_before="0-1", record_after="0-2",
        coach="Dave Canales",
        players=[
            _zero_offense_player("Chris Brazzell II", "WR", "CAR", receptions=1, rec_yards=13, yards=13),
            _zero_offense_player("Jonathon Brooks", "HB", "CAR", rush_attempts=8, rush_yards=36,
                                 receptions=1, rec_yards=11, yards=47),
            _zero_offense_player("Jalen Coker", "WR", "CAR", receptions=6, rec_yards=84, rec_tds=1,
                                 yards=84, touchdowns=1),
            _zero_offense_player("A.J. Dillon", "HB", "CAR", rush_attempts=10, rush_yards=59,
                                 receptions=1, rec_yards=-3, fumbles=1, yards=56),
            _zero_offense_player("Trevor Etienne", "HB", "CAR", rush_attempts=3, rush_yards=10,
                                 rush_tds=1, yards=10, touchdowns=1),
            _zero_offense_player("Xavier Legette", "WR", "CAR", receptions=4, rec_yards=61, yards=61),
            _zero_offense_player("Tetairoa McMillan", "WR", "CAR", rush_attempts=2, rush_yards=3,
                                 receptions=4, rec_yards=43, yards=46),
            _zero_offense_player("John Metchie III", "WR", "CAR", receptions=5, rec_yards=42, yards=42),
            _zero_offense_player("Ja'Tavion Sanders", "TE", "CAR", receptions=2, rec_yards=-4, yards=-4),
            _zero_offense_player("Tommy Tremble", "TE", "CAR", receptions=4, rec_yards=72, yards=72),
            _zero_offense_player("Bryce Young", "QB", "CAR", pass_yards=319, pass_tds=1,
                                 rush_attempts=6, rush_yards=11, yards=330, touchdowns=1),
            _zero_defense_player("Bobby Brown III", "DT", "CAR", def_tackles=2, sacks=0.5),
            _zero_defense_player("Derrick Brown", "DT", "CAR", def_tackles=2, def_tfl=1),
            _zero_defense_player("Claudin Cherelus", "SAM", "CAR", def_tackles=5),
            _zero_defense_player("Akayleb Evans", "CB", "CAR", def_tackles=3),
            _zero_defense_player("Ryan Fitzgerald", "K", "CAR", kick_fgm=1, kick_fga=4, kick_xpa=1),
            _zero_defense_player("Trevis Gipson", "REDG", "CAR", def_tackles=1),
            _zero_defense_player("Jaycee Horn", "CB", "CAR", def_tackles=4),
            _zero_defense_player("Lee Hunter", "DT", "CAR", def_tackles=3),
            _zero_defense_player("Mike Jackson", "CB", "CAR", def_tackles=3),
            _zero_defense_player("Jackson Kuwatch", "MIKE", "CAR", def_tackles=4),
            _zero_defense_player("Will Lee III", "CB", "CAR", def_tackles=1),
            _zero_defense_player("Devin Lloyd", "MIKE", "CAR", def_tackles=3),
            _zero_defense_player("Tre'von Moehrig", "FS", "CAR", def_tackles=4),
            _zero_defense_player("Nick Scott", "SS", "CAR", def_tackles=8),
            _zero_defense_player("Nic Scourton", "LEDG", "CAR", def_tackles=3, def_tfl=1),
            _zero_defense_player("Isaiah Simmons", "FS", "CAR", def_tackles=1, def_ints=1),
            _zero_defense_player("Chau Smith-Wade", "CB", "CAR", def_tackles=3),
            _zero_defense_player("Princely Umanmielen", "REDG", "CAR", def_tackles=2, sacks=0.5),
            _zero_defense_player("Trevin Wallace", "WILL", "CAR", def_tackles=3),
            _zero_defense_player("Tershawn Wharton", "DT", "CAR", def_tackles=4, def_forced_fumbles=1),
        ],
        line={"yards": 518, "pass_yards": 319, "rush_yards": 119, "turnovers": 0, "takeaways": 1, "sacks": 1.0},
    )
    atl = _team(
        "Falcons", "Atlanta", "ATL", home=True, record_before="1-0", record_after="2-0",
        coach="Kevin Stefanski",
        players=[
            _zero_offense_player("Zachariah Branch", "WR", "ATL", receptions=3, rec_yards=26, yards=26),
            _zero_offense_player("Dylan Drummond", "WR", "ATL", receptions=3, rec_yards=41, yards=41),
            _zero_offense_player("Austin Hooper", "TE", "ATL", receptions=1, rec_yards=51, rec_tds=1,
                                 yards=51, touchdowns=1),
            _zero_offense_player("Drake London", "WR", "ATL", rush_attempts=5, rush_yards=9,
                                 receptions=7, rec_yards=47, yards=56),
            _zero_offense_player("Kyle Pitts Sr", "TE", "ATL", receptions=3, rec_yards=59, yards=59),
            _zero_offense_player("Brian Robinson Jr", "HB", "ATL", rush_attempts=4, rush_yards=17, yards=17),
            _zero_offense_player("Bijan Robinson", "HB", "ATL", rush_attempts=11, rush_yards=83, rush_tds=1,
                                 receptions=2, rec_yards=28, rec_tds=1, yards=111, touchdowns=2),
            _zero_offense_player("Tua Tagovailoa", "QB", "ATL", pass_yards=297, pass_tds=3, interceptions=1,
                                 rush_attempts=2, rush_yards=3, fumbles=1, yards=300, touchdowns=3),
            _zero_offense_player("Olamide Zaccheaus", "WR", "ATL", rush_attempts=1, rush_yards=1,
                                 receptions=3, rec_yards=45, rec_tds=1, yards=46, touchdowns=1),
            _zero_defense_player("Troy Andersen", "MIKE", "ATL", def_tackles=1, def_forced_fumbles=1),
            _zero_defense_player("Jessie Bates III", "FS", "ATL", def_tackles=2),
            _zero_defense_player("JD Bertrand", "SAM", "ATL", def_tackles=2),
            _zero_defense_player("Billy Bowman Jr", "CB", "ATL", def_tackles=4),
            _zero_defense_player("Sydney Brown", "SS", "ATL", def_tackles=3),
            _zero_defense_player("Kendal Daniels", "WILL", "ATL", def_tackles=3),
            _zero_defense_player("Divine Deablo", "MIKE", "ATL", def_tackles=6),
            _zero_defense_player("Samson Ebukam", "REDG", "ATL", def_tackles=5, sacks=0.5),
            _zero_defense_player("Nick Folk", "K", "ATL", kick_fgm=2, kick_fga=2, kick_xpm=4, kick_xpa=4),
            _zero_defense_player("Da'Shawn Hand", "DT", "ATL", def_tackles=3),
            _zero_defense_player("Christian Harris", "WILL", "ATL", def_tackles=10, sacks=0.5),
            _zero_defense_player("Zach Harrison", "DT", "ATL", def_tackles=3, sacks=1.0),
            _zero_defense_player("Mike Hughes", "CB", "ATL", def_tackles=2),
            _zero_defense_player("James Pearce Jr", "REDG", "ATL", def_tackles=1),
            _zero_defense_player("Clark Phillips III", "CB", "ATL", def_tackles=1),
            _zero_defense_player("Maason Smith", "DT", "ATL", def_tackles=3),
            _zero_defense_player("A.J. Terrell Jr", "CB", "ATL", def_tackles=7),
            _zero_defense_player("Avieon Terrell", "CB", "ATL", def_tackles=5, def_tfl=1),
            _zero_defense_player("Cameron Thomas", "LEDG", "ATL", def_tackles=2),
            _zero_defense_player("Bralen Trice", "REDG", "ATL", def_tackles=3, sacks=1.0, def_tfl=1),
            _zero_defense_player("Jalon Walker", "LEDG", "ATL", def_tackles=1),
            _zero_defense_player("Xavier Watts", "SS", "ATL", def_tackles=6),
        ],
        line={"yards": 449, "pass_yards": 297, "rush_yards": 113, "turnovers": 1, "takeaways": 0, "sacks": 3.0},
    )
    teams = [car, atl]
    final = {"home": 34, "away": 15}
    numbers = _numbers(teams, final) + [
        ["points", "CAR", 15], ["points", "ATL", 34],
        ["points_allowed", "CAR", 34], ["points_allowed", "ATL", 15],
        ["margin", "CAR", 19], ["margin", "ATL", 19],
    ]
    return {
        "game": {
            "week": 2,
            "home": {"abbr": "ATL", "name": "Falcons", "city": "Atlanta"},
            "away": {"abbr": "CAR", "name": "Panthers", "city": "Carolina"},
            "final": final,
            "quarter_scores": {"CAR": [6, 3, 6, 0, 0], "ATL": [7, 3, 14, 10, 0]},
        },
        "teams": teams,
        "numbers": numbers,
        "names": _names(teams),
        "league": {
            "other_results": [
                "DET 27, BUF 31", "MIN 14, CHI 28", "PHI 10, TEN 6", "PIT 27, NE 30",
                "GB 30, NYJ 22", "CLE 14, TB 41", "NO 9, BAL 23", "CIN 24, HOU 10",
                "JAX 3, DEN 31", "LV 17, LAC 14", "WAS 12, DAL 9", "SEA 17, AZ 23",
                "MIA 6, SF 40", "IND 42, KC 0", "NYG 21, LAR 24",
            ],
            "top_standings": ["ATL 2-0", "BUF 2-0", "CHI 2-0", "GB 2-0", "IND 2-0"],
            "playoff_picture": None,
        },
        "memory": {"quotes": [mem]} if mem else None,
    }


def test_new1_period_cue_across_intervening_comma_clause():
    sheet = real_game22_sheet()
    for good in (
        "Going into the fourth, after all that, we led 23-9.",
        "We led 16-9, which felt good, at the half.",
        "At halftime, and after a long talk, we led 16-9.",
        "We scored 14 points after halftime.",
    ):
        assert press_facts.check_line(good, sheet, "Matt LaFleur") == [], good

    for bad, claim in (
        ("Going into the fourth, after all that, we led 16-9.", "16-9"),
        ("We led 23-9, which felt good, at the half.", "23-9"),
        ("We scored 10 points after halftime.", "10 points"),
    ):
        issues = press_facts.check_line(bad, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == claim, bad


def test_new2_period_cues_ignore_non_period_nouns():
    sheet = real_game22_sheet()
    for bad, spk, claim in (
        ("After two weeks we lost 16-9.", "Aaron Glenn", "16-9"),
        ("We lost 16-9 after two turnovers.", "Aaron Glenn", "16-9"),
        ("We led 7-6 after one series.", "Matt LaFleur", "7-6"),
    ):
        issues = press_facts.check_line(bad, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == claim, bad

    for good in (
        "We led 16-9 through two.",
        "After one quarter we led 7-6.",
        "We were 1-0 after one week.",
    ):
        assert press_facts.check_line(good, sheet, "Matt LaFleur") == [], good


def test_new3_the_group_complement_verb_agnostic():
    sheet = real_game22_sheet()
    for good in (
        "I thought the defense responded. They had 1 takeaway.",
        "I loved how the defense flew around. They had 1 takeaway.",
        "I thought the offense found a rhythm. They had 118 rushing yards.",
        "We ran the ball at the defense. They had 128 rushing yards.",
    ):
        assert press_facts.check_line(good, sheet, "Matt LaFleur") == [], good

    issues = press_facts.check_line("I thought the defense responded. They had 0 takeaways.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 1
    issues = press_facts.check_line("We ran the ball at the defense. They had 118 rushing yards.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 128


def test_new4_unrostered_memory_subject_rejects_opponents_and_non_names():
    for mem, claim in (
        ("Patrick Mahomes threw for 300 yards.", "Like I said last week, we threw for 300 yards."),
        ("Head Coach had 4 sacks.", "Like I said last week, we had 4 sacks."),
        ("Arrowhead Stadium had 4 sacks.", "Like I said last week, we had 4 sacks."),
        ("Our very young secondary group gave up 138 rushing yards.", "Last week I said we had 138 rushing yards."),
    ):
        s_bad = _real_car_atl_wk2_sheet(mem)
        issues = press_facts.check_line(claim, s_bad, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem

    for mem in (
        "Otis Jones had 4 sacks for us.",
        "We won 24-17 and Otis Jones had 4 sacks.",
    ):
        s_good = _real_car_atl_wk2_sheet(mem)
        assert press_facts.check_line("Like I said last week, we had 4 sacks.", s_good, "Dave Canales") == [], mem
        issues = press_facts.check_line("Like I said last week, we had 9 sacks.", s_good, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem


def test_new5_active_held_target_overrides_r2_holder_subject():
    sheet = real_game22_sheet()
    for good, spk in (
        ("Our defense held them to 9 points in the first half.", "Matt LaFleur"),
        ("Our defense held them to 16 points in the first half.", "Aaron Glenn"),
        ("The defense held them to 0 points in the third quarter.", "Matt LaFleur"),
    ):
        assert press_facts.check_line(good, sheet, spk) == [], (spk, good)

    for bad, spk, rec in (
        ("Our defense held them to 16 points in the first half.", "Matt LaFleur", 9),
        ("Our defense held them to 0 points in the third quarter.", "Aaron Glenn", 7),
        ("The defense held them to 7 points in the third quarter.", "Matt LaFleur", 0),
    ):
        issues = press_facts.check_line(bad, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == rec, (spk, bad)


def test_new6_non_period_active_held_target_reads_points_not_points_allowed():
    sheet = real_game22_sheet()
    for good, spk in (
        ("We held them to 22 points.", "Matt LaFleur"),
        ("Our defense held the Jets to 22 points.", "Matt LaFleur"),
        ("We held the Jets to 22 points.", "Matt LaFleur"),
        ("We were held to 22 points.", "Aaron Glenn"),
    ):
        assert press_facts.check_line(good, sheet, spk) == [], (spk, good)

    for bad, spk in (
        ("We held them to 30 points.", "Matt LaFleur"),
        ("We held the Jets to 30 points.", "Matt LaFleur"),
        ("We were held to 30 points.", "Aaron Glenn"),
    ):
        issues = press_facts.check_line(bad, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 22, (spk, bad)


def test_new7_off_sheet_team_not_pinned_to_speaker():
    sheet = _real_game22_with_league_sheet()
    for good, spk in (
        ("Chicago got to 2-0 this week.", "Aaron Glenn"),
        ("Chicago is now 2-0.", "Aaron Glenn"),
        ("Green Bay, as we knew, got to 2-0.", "Aaron Glenn"),
        ("Indianapolis got to 2-0 by beating Kansas City 42-0.", "Aaron Glenn"),
        ("Atlanta is now 2-0 and so is Green Bay.", "Aaron Glenn"),
        ("Atlanta improved to 2-0.", "Matt LaFleur"),
    ):
        assert press_facts.check_line(good, sheet, spk) == [], (spk, good)

    for bad, spk, claim in (
        ("Atlanta improved to 0-2.", "Aaron Glenn", "0-2"),
        ("Chicago fell to 0-2.", "Matt LaFleur", "0-2"),
        ("Chicago started 0-2.", "Aaron Glenn", "0-2"),
        ("We can get to 0-2.", "Matt LaFleur", "0-2"),
    ):
        issues = press_facts.check_line(bad, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == claim, (spk, bad)


def test_new8_leading_apostrophe_before_digits_does_not_open_quote():
    for mem in ("Since the '90s we ran for 138 yards.", "Back in '19, we ran for 138 yards."):
        s_ok = _real_car_atl_wk2_sheet(mem)
        assert press_facts.check_line("Last week I said we ran for 138 yards.", s_ok, "Dave Canales") == [], mem
        issues = press_facts.check_line("Last week I said we ran for 145 yards.", s_ok, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], mem

    s_quoted = _real_car_atl_wk2_sheet('We heard \'em say "we ran for 138 yards" all week.')
    issues = press_facts.check_line("Last week I said we ran for 138 yards.", s_quoted, "Dave Canales")
    assert kinds(issues) == ["NUMBER"]


# ---- audit-c1 M-1759 recheck: NEW-9 / NEW-3b / NEW-4b / NEW-2b, the bare held margin, and D32 -------------------
# The real audit sheets live in the git-ignored `data/` tree, so these tests skip cleanly when it is not checked out
# and otherwise read the JSON the auditor ran against (game 22: GB 30-22 NYJ; CAR@ATL week 2).
_AUDIT_DATA = Path(__file__).resolve().parents[1] / "data" / "audit_reports"


def _audit_json(*parts):
    path = _AUDIT_DATA.joinpath(*parts)
    if not path.exists():
        pytest.skip(f"audit sheet not present: {path}")
    return json.loads(path.read_text())


def _game22_json_sheet():
    return copy.deepcopy(_audit_json("audit-hydrogen", "voice-register-aa53d8f", "sheet_22.json"))


def _car_atl_json_sheet(quote=None, week=1, game_week=None):
    sheet = copy.deepcopy(_audit_json("audit-cp", "press-facts-106019d", "sheet_car_atl_wk2.json"))
    if game_week is not None:
        sheet["game"]["week"] = game_week
    if quote is not None:
        sheet["memory"] = {"quotes": [{"week": week, "text": quote}], "dodged": []}
    return sheet


def test_new9_off_sheet_pin_is_the_clause_subject():
    """NEW-9: a location or a verb's object is not an off-sheet team the claim is about."""
    sheet = _game22_json_sheet()             # Glenn = NYJ 0-2, LaFleur = GB 2-0; league block from the real sheet
    for line, spk, claim in (
        ("In Detroit we got to 3-0.", "Aaron Glenn", "3-0"),                    # Detroit is the venue
        ("Back in Houston we got to 4-0.", "Matt LaFleur", "4-0"),
        ("Philadelphia beat Tennessee 13-6.", "Aaron Glenn", "13-6"),          # real 10-6
        ("Detroit is now 5-0.", "Aaron Glenn", "5-0"),                         # no standings row
        ("Chicago and Detroit both won, Chicago 31-27.", "Aaron Glenn", "31-27"),
        ("Atlanta beat Carolina 15-7.", "Aaron Glenn", "15-7"),                # pinned to CAR, the object
        ("The Bucs beat Cleveland 14-7.", "Aaron Glenn", "14-7"),
    ):
        issues = press_facts.check_line(line, sheet, spk)
        assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == claim, (spk, line, issues)

    # Negatives: real league rows and a first-person subject keep answering, and the subject team's own record is used.
    for line, spk in (
        ("Philadelphia beat Tennessee 10-6.", "Aaron Glenn"),
        ("Chicago beat Minnesota 28-14.", "Aaron Glenn"),
        ("Indianapolis beat Kansas City 42-0.", "Matt LaFleur"),
        ("The Bucs beat Cleveland 41-14.", "Aaron Glenn"),
        ("Chicago got to 2-0 this week.", "Aaron Glenn"),
        ("Chicago is now 2-0.", "Aaron Glenn"),
        ("Green Bay, as we knew, got to 2-0.", "Aaron Glenn"),
        ("Atlanta is now 2-0 and so is Green Bay.", "Aaron Glenn"),
        ("In Detroit we won 30-22.", "Matt LaFleur"),
    ):
        assert press_facts.check_line(line, sheet, spk) == [], (spk, line)


def test_new3b_complement_verb_beats_the_punctuation_test():
    """NEW-3b: "I thought the defense, honestly, was great" is the coach's unit however it is punctuated."""
    sheet = _game22_json_sheet()             # GB takeaways 1 / NYJ 0; GB rush 118 / NYJ 128
    for line in (
        "I thought the defense, honestly, was great. They had 1 takeaway.",
        "I thought the defense in the second half was great. They had 1 takeaway.",
        "I thought the defense up front was great. They had 1 takeaway.",
        "I saw how the defense flew around. They had 1 takeaway.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line

    # Negatives: an object reading still points at the opponent, and a wrong number still flags.
    for line in (
        "I thought the defense played well. They had 0 takeaways.",     # GB has 1
        "We challenged the defense to step up. They had 118 rushing yards.",   # NYJ ran for 128
        "We attacked the defense early. They had 1 takeaway.",          # NYJ has 0
        "We hit the defense hard. They had 118 rushing yards.",         # NYJ ran for 128
        "We ran right at the defense. They had 118 rushing yards.",
        "I thought the offense found a rhythm. They had 0 rushing yards.",
    ):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], (line, issues)


def test_new4b_first_person_anchor_is_bound_to_the_stats_clause():
    """NEW-4b: "we" in another clause does not make an opponent's stat the speaker's own."""
    claim = "Like I said last week, we threw for 300 yards."
    for quote in (
        "We lost and Patrick Mahomes threw for 300 yards.",
        "We played hard, but Josh Allen threw for 300 yards.",
        "Josh Allen threw for 300 yards and we could not stop him.",
        "Our guys tried, but Josh Allen threw for 300 yards.",
        "With us down 10, Josh Allen threw for 300 yards.",
    ):
        issues = press_facts.check_line(claim, _car_atl_json_sheet(quote), "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)

    # Negatives: the first-person clause in the stat's own clause (or coordinated with it) still answers.
    sacks = "Like I said last week, we had 4 sacks."
    for quote in (
        "Otis Jones had 4 sacks for us.",
        "We won and Otis Jones had 4 sacks.",
        "We won 24-17 and Otis Jones had 4 sacks.",
    ):
        sheet = _car_atl_json_sheet(quote)
        assert press_facts.check_line(sacks, sheet, "Dave Canales") == [], quote
    # an opposing byline is still not the speaker's man
    sheet = _car_atl_json_sheet("We lost and Derrick Henry had 4 sacks.")
    issues = press_facts.check_line(sacks, sheet, "Dave Canales")
    assert kinds(issues) == ["NUMBER"], issues
    # the invented callback still flags
    sheet = _car_atl_json_sheet("We won 24-17 and Otis Jones had 4 sacks.")
    issues = press_facts.check_line("Like I said last week, we had 9 sacks.", sheet, "Dave Canales")
    assert kinds(issues) == ["NUMBER"], issues


def test_new2b_bare_period_count_needs_a_period_word():
    """NEW-2b: "after two" is halftime only when the count ends the clause or names quarters/halves."""
    sheet = _game22_json_sheet()
    for line in (
        "We led 16-9 after two field goals.",
        "We led 16-9 after two touchdowns.",
        "We led 16-9 after two scores.",
        "We led 7-6 after one touchdown.",
        "We led 16-9 after two picks.",
        "We led 16-9 after two series.",
        "After two weeks we lost 16-9.",
    ):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], (line, issues)

    for line in (
        "We led 16-9 after two quarters.",
        "We led 23-9 after three quarters.",
        "We led 7-6 after one quarter.",
        "We led 16-9 after the second quarter.",
        "We led 30-22 after two halves.",
        "We led 16-9 after two.",
        "It was 7-6 after one and 16-9 at the half.",
        "After one quarter we led 7-6.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line


def test_bare_held_on_to_win_is_a_margin_not_points_allowed():
    """"held on to win by N" and "held serve" are not holding claims (they used to read N against points_allowed)."""
    sheet = _game22_json_sheet()             # GB 30-22: margin 8, points_allowed 22
    assert press_facts.check_line("We held on to win by 8 points.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("We held on to win by 14 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 8, issues
    assert press_facts.check_line("We held serve and scored 30 points.", sheet, "Matt LaFleur") == []
    # NEW-5/NEW-6 semantics untouched
    assert press_facts.check_line("They held us to 22 points.", sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("They held us to 30 points.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 22, issues


def test_d32_numeric_week_callback_must_match_the_quote_week():
    """D32: "in week N" must name the week the remembered quote was said; fuzzy phrases stay unverified."""
    quote = "Last week I said Bryce Young ran for 138 yards."

    def check(text, quote_week):
        # game week 13, so every week 1-12 reference is a past-tense callback candidate
        return kinds(press_facts.check_line(
            text, _car_atl_json_sheet(quote, week=quote_week, game_week=13), "Dave Canales"))

    assert check("Like I said in week 12, Bryce Young ran for 138 yards.", 12) == []
    assert check("Like I said in week 1, Bryce Young ran for 138 yards.", 1) == []
    # mismatches are fact errors, even though the week is genuinely in the past
    assert check("Like I said in week 12, Bryce Young ran for 138 yards.", 1) == ["NUMBER"]
    assert check("Like I said in week 3, Bryce Young ran for 138 yards.", 1) == ["NUMBER"]
    assert check("Like I said in week 3, Bryce Young ran for 138 yards.", 12) == ["NUMBER"]
    # fuzzy phrases carry no numeric week and stay unverified
    assert check("Like I said last week, Bryce Young ran for 138 yards.", 1) == []
    assert check("Like I said after the opener, Bryce Young ran for 138 yards.", 7) == []

    # the score half of the memory answers the same rule
    score_quote = "We won 24-17 and Otis Jones had 4 sacks."

    def check_score(text, quote_week):
        return kinds(press_facts.check_line(
            text, _car_atl_json_sheet(score_quote, week=quote_week, game_week=13), "Dave Canales"))

    assert check_score("Like I said in week 12, we won 24-17.", 12) == []
    assert check_score("Like I said in week 12, we won 24-17.", 1) == ["NUMBER"]
    assert check_score("Like I said last week, we won 24-17.", 1) == []


# ---- builder-31: probe_v6's leftovers — H3, T8, T10, F3 and Q1–Q3 (M-1795 / M-1776) -------------------------
# Synthetic sheets on purpose (real_game22_sheet / _real_car_atl_wk2_sheet), so these run in a clean worktree
# instead of skipping on the git-ignored `data/` tree (audit-c1 L-7).

def test_h3_a_held_clause_does_not_own_a_coordinated_points_claim():
    """H3: "We held them out of the end zone and scored 30 points" is the coach's own 30 points."""
    sheet = real_game22_sheet()              # GB (LaFleur) 30-22 NYJ; GB points_allowed 22
    for line in (
        "We held them out of the end zone and scored 30 points.",
        "We held them to a field goal and scored 30 points.",
        "We held them out of the end zone, and scored 30 points.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line

    # The number is still checked: the coach scored 30, not 20.
    for line, recorded in (
        ("We held them out of the end zone and scored 20 points.", 30),
        ("We held them to a field goal and scored 20 points.", 30),
        ("We held them out of the end zone, and scored 20 points.", 30),
    ):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == recorded, (line, issues)

    # NEW-5 / NEW-6 are untouched: a same-clause `held <target> to N` still owns its own number, and the bare
    # `held on` / `held serve` forms are still not holding claims.
    assert press_facts.check_line("We held them to 22 points.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("We held them to 30 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 22, issues
    assert press_facts.check_line("They held us to 22 points.", sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("They held us to 30 points.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 22, issues
    assert press_facts.check_line("We held on to win by 8 points.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We held serve and scored 30 points.", sheet, "Matt LaFleur") == []
    # a coordinated predicate whose clause is not first-person keeps the opponent as the scorer (GB 30-22: both
    # numbers are right for NYJ here, so a misfire that handed "22" to the speaker would flag it)
    assert press_facts.check_line("They held us to 30 points and scored 22 points.", sheet, "Matt LaFleur") == []


def test_t8_since_a_city_is_not_an_invented_name():
    """T8: "Since Denver, we're 2-0" is a temporal reference, not a name; the record is still checked (T9)."""
    sheet = real_game22_sheet()              # LaFleur's GB is 2-0
    assert press_facts.check_line("Since Denver, we're 2-0.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("Since Denver, we're 5-0.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "5-0", issues
    # a city used as a claim's subject is still the record check's business
    issues = press_facts.check_line("In Detroit we got to 3-0.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "3-0", issues


def test_t10_the_losing_coach_cannot_claim_the_win_with_the_score():
    """T10: the game's own final score is not enough — the speaker's side of it has to be right."""
    sheet = real_game22_sheet()              # GB 30-22 NYJ: LaFleur won, Glenn lost
    assert press_facts.check_line("In Detroit we won 30-22.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We won 30-22.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("We lost 22-30.", sheet, "Aaron Glenn") == []
    for line in (
        "In Detroit we won 30-22.",
        "We won 22-30.",
        "We won 22-30 on Sunday.",
    ):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "GB 30-22 NYJ", (line, issues)
    for line in ("We lost 30-22.", "We lost 30-22 at home."):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"], (line, issues)
    # no won/lost claim: the same final score still answers, and a neutral speaker is not side-checked
    assert press_facts.check_line("It ended 30-22.", sheet, "Matt LaFleur") == []
    assert press_facts.check_line("Adam Schefter here: they won 30-22.", sheet, "Adam Schefter") == []


def test_f3_a_predicted_stat_is_not_a_remembered_fact():
    """F3: "We knew Travis Kelce would have 4 sacks" never became the coach's own 4 sacks."""
    claim = "Like I said last week, we had 4 sacks."
    for quote in (
        "We knew Travis Kelce would have 4 sacks.",
        "We thought Travis Kelce could have 4 sacks.",
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        issues = press_facts.check_line(claim, sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)
    # what he did report is still remembered
    for quote in ("We had 4 sacks.", "Otis Jones had 4 sacks for us."):
        sheet = _real_car_atl_wk2_sheet(quote)
        assert press_facts.check_line(claim, sheet, "Dave Canales") == [], quote
        issues = press_facts.check_line("Like I said last week, we had 9 sacks.", sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)


def test_q1_q3_a_first_person_quotation_the_coach_owns_counts_as_his_words():
    """Q1–Q3: a quotation the coach attributes to himself is his own words, so the callback is legal."""
    claim = "Last week I said we ran for 138 yards."
    for quote in (
        "'We ran for 138 yards,' I told them.",
        '"We ran for 138 yards," is what I said.',
        'I said it then: "we ran for 138 yards."',
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        assert press_facts.check_line(claim, sheet, "Dave Canales") == [], quote
        issues = press_facts.check_line("Last week I said we ran for 145 yards.", sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)

    # Q4 and the other-attribution negatives: someone else's words are still not the coach's
    for quote in (
        'He said "we ran for 138 yards" about his team.',
        "We heard 'em say \"we ran for 138 yards\" all week.",
        "Their coach told me, 'we ran for 138 yards and we'll do it again.'",
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        issues = press_facts.check_line(claim, sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)


def test_med1_an_off_the_record_remark_cannot_come_back_on_the_record():
    """JR 2026-11-17 (M-1828, audit-c1 MED-1): the coach may not repeat or refer to his own off-record remark.

    `history_sheet_keys` keeps the quote's `off_record` flag, adds none of its names or numbers to the sheet, and
    `press_facts` answers no callback from it -- while the on-record quote in the same memory still answers.
    """
    from engines import counterpart_memory as cm

    history = {
        "quotes": [
            {"week": 3, "text": "Between us, we beat them 27-20 because their left tackle is hurt.",
             "off_record": True},
            {"week": 2, "text": "We won that one 31-17 and the front seven set the tone.", "off_record": False},
        ],
        "dodged": [],
    }
    base = _real_car_atl_wk2_sheet(None)
    base["game"]["week"] = 13                   # so both remembered weeks are genuinely in the past
    sheet = cm.history_sheet_keys("coach", history, base)
    # the flag rides on the quote, and nothing off the record became gate-legal
    assert sheet["memory"]["quotes"][0]["off_record"] is True
    assert sheet["memory"]["quotes"][1]["off_record"] is False
    assert "27" not in [str(r[2]) for r in sheet["numbers"] if r[0] == "last_presser"]
    assert "31" in [str(r[2]) for r in sheet["numbers"] if r[0] == "last_presser"]

    # the on-record quote still answers its own callback
    assert press_facts.check_line("Like I said back in week 2, we won 31-17.", sheet, "Dave Canales") == []
    # the off-record one does not, in any phrasing
    for line in (
        "Like I said back in week 3, we beat them 27-20.",
        "Last time out I told you we beat them 27-20.",
        "Like I told you last week, we beat them 27-20.",
    ):
        issues = press_facts.check_line(line, sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (line, issues)
    # and it is not a present-day claim either (D21 untouched)
    assert kinds(press_facts.check_line("We beat them 27-20 tonight.", sheet, "Dave Canales")) == ["NUMBER"]

    # an off-record quote alone supports nothing at all
    only_off = cm.history_sheet_keys(
        "coach", {"quotes": [{"week": 3, "text": "Between us, we beat them 27-20.", "off_record": True}],
                  "dodged": []}, base)
    ctx = press_facts._CheckContext(only_off, "Dave Canales")
    assert ctx.memory_stats == set() and ctx.memory_scores == set()
    assert ctx.memory_stat_weeks == {} and ctx.memory_score_weeks == {}


# ---- INF-4 (M-1747, pre-existing): a memory quote's name is checked against its own first name --------------
# A roster surname (or first name) must not answer a quote that names someone else: the real sheets carry
# "Derrick Brown" and "Mike Jackson", so a quote about "Derrick Henry" or "Lamar Jackson" keyed the wrong man
# and the coach's own earlier words were remembered against his roster. The resolver checks the words around the
# match now: an explicit first+surname match wins, and a surname- or first-name-only match is refused when the
# quote names a different first or surname.
COLLISION_QUOTES = [
    {"text": "Derrick Henry ran for 138 yards in that one.", "week": 5},
    {"text": "Lamar Jackson threw for 300 yards in that one.", "week": 5},
    {"text": "Geno Smith threw for 219 yards in that one.", "week": 5},
]


def real_collision_sheet():
    """Game 22's real sheet plus the two roster names a quote can collide with, and the quotes themselves."""
    s = copy.deepcopy(real_game22_sheet())
    gb, nyj = s["teams"]
    gb["players"].append(_zero_defense_player("Derrick Brown", "DT", "GB", def_tackles=4, sacks=1.0))
    gb["players"].append(_zero_defense_player("Mike Jackson", "CB", "GB", def_tackles=3, def_ints=1))
    nyj["players"].append(_zero_offense_player("Isaiah Davis", "HB", "NYJ", rush_attempts=3, rush_yards=18, yards=18))
    s["names"] = list(s["names"]) + ["Derrick Henry", "Lamar Jackson", "Derrick Brown", "Mike Jackson",
                                     "Isaiah Davis"]
    s["memory"] = {"quotes": list(COLLISION_QUOTES)}
    return s


def test_inf4_a_memory_quote_about_another_man_is_not_remembered_for_a_roster_surname():
    ctx = press_facts._CheckContext(real_collision_sheet(), "Matt LaFleur")
    # Neither quote's number may be keyed to the roster man who only shares part of the name.
    assert not any(name in ("Derrick Brown", "Mike Jackson") for name, _, _ in ctx.memory_stats)
    assert ("Derrick Brown", "rush_yards", 138.0) not in ctx.memory_stats
    assert ("Mike Jackson", "pass_yards", 300.0) not in ctx.memory_stats


def test_inf4_a_memory_quote_about_another_man_is_a_claim_about_tonight():
    s = real_collision_sheet()
    # No remembered kind exists for these men, so the number is a claim about tonight: the callback wording
    # changes nothing and the NUMBER issue stays exactly as it is unscoped.
    for plain, callback in (("Derrick Henry ran for 138 yards.", "Like I said, Derrick Henry ran for 138 yards."),
                            ("Lamar Jackson threw for 300 yards.", "Like I said, Lamar Jackson threw for 300 yards.")):
        bare, dated = press_facts.check_line(plain, s, "Matt LaFleur"), \
            press_facts.check_line(callback, s, "Matt LaFleur")
        assert kinds(dated) == kinds(bare), callback
        assert [(i["kind"], i["claim"]) for i in dated] == [(i["kind"], i["claim"]) for i in bare]
        assert any(i["kind"] == "NUMBER" and i["claim"].endswith("yards") for i in dated), callback


def test_inf4_the_quote_that_names_the_roster_man_still_resolves():
    s = real_collision_sheet()
    ctx = press_facts._CheckContext(s, "Matt LaFleur")
    # The control: the quote names a man who IS on the sheet, in full, so his 219 passes as a callback.
    assert ("Geno Smith", "pass_yards", 219.0) in ctx.memory_stats
    assert press_facts.check_line("Like I said, Geno Smith threw for 219 yards.", s, "Matt LaFleur") == []
    # And a surname-only reference to the single Smith still works, as it always has.
    assert ("Geno Smith", "pass_yards", 219.0) in press_facts._CheckContext(s, "Matt LaFleur").memory_stats


# ---- INF-5 (M-1747, pre-existing): one rule for an average, whichever path checks it ----------------------
# A coach speaks an average as a whole number: "averaging 2 sacks" for a 1.5 average. The checker accepted the
# truncated OR the Python-rounded int (`round(1.5) == 2`, banker's), so 1.5 took 1 and 2 while 0.5 took 0 and
# flagged the 1 a coach would say — a half-sack average answered differently in each direction. A whole-number
# claim now matches the average truncated or rounded UP, consistently, and an exact decimal claim is unchanged.
def average_sheet(sacks=1.5, pass_yards=79.6):
    """`qb_sheet` with Tua's earlier-game per-game averages on the sheet (the shape `fact_sheet` writes)."""
    s = qb_sheet()
    s["teams"][0]["players"][0]["season_averages"] = {"games": 2, "sacks": sacks, "pass_yards": pass_yards}
    s["numbers"] = list(s["numbers"]) + [["season_sacks_pg", "Tua Tagovailoa", sacks],
                                         ["season_pass_yards_pg", "Tua Tagovailoa", pass_yards]]
    return s


@pytest.mark.parametrize("sacks,claim,ok", [
    (1.5, "Tua is averaging 1 sack a game.", True),        # truncated
    (1.5, "Tua is averaging 2 sacks a game.", True),       # rounded up
    (1.5, "Tua is averaging 0 sacks a game.", False),
    (1.5, "Tua is averaging 3 sacks a game.", False),
    (0.5, "Tua is averaging 0 sacks a game.", True),       # truncated
    (0.5, "Tua is averaging 1 sack a game.", True),        # rounded up: the direction that used to flag
    (0.5, "Tua is averaging 2 sacks a game.", False),
])
def test_inf5_a_whole_number_average_is_truncated_or_rounded_the_same_way_both_directions(sacks, claim, ok):
    issues = press_facts.check_line(claim, average_sheet(sacks), "Sean McDermott")
    assert (issues == []) is ok, claim


def test_inf5_an_exact_decimal_average_still_compares_exactly():
    s = average_sheet(1.5, 79.6)
    assert press_facts.check_line("Tua is averaging 1.5 sacks a game.", s, "Sean McDermott") == []
    assert press_facts.check_line("Tua is averaging 79.6 yards a game.", s, "Sean McDermott") == []
    issues = press_facts.check_line("Tua is averaging 1.6 sacks a game.", s, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "1.6 sacks", "a decimal does not round"
    issues = press_facts.check_line("Tua is averaging 79.7 yards a game.", s, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "79.7 yards"


def test_inf5_the_recalled_quote_keeps_the_same_average_rule_as_the_sheet():
    """The memory path and the per-game path must not disagree about the same spoken average.

    Tua's sheet carries no earlier-game average here (his first game), so the only average the gate knows is the
    one he said at the earlier podium: "averaging 1.5 sacks". Repeating it as "averaging 2" is the same rounded
    whole number the sheet path accepts for a 1.5 average, and "averaging 3" is not.
    """
    s = qb_sheet()
    s["memory"] = {"quotes": [{"text": "Last week Tua averaged 1.5 sacks a game.", "week": 2}]}
    ctx = press_facts._CheckContext(s, "Sean McDermott")
    assert ("Tua Tagovailoa", "season_sacks_pg", 1.5) in ctx.memory_stats, \
        "a remembered average keeps its per-game kind"
    assert press_facts.check_line("Last week Tua averaged 1.5 sacks a game.", s, "Sean McDermott") == []
    assert press_facts.check_line("Last week Tua averaged 2 sacks a game.", s, "Sean McDermott") == []
    issues = press_facts.check_line("Last week Tua averaged 3 sacks a game.", s, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "3 sacks"
    # A stat that is not an average keeps the exact rule: the remembered 1.5 is not "2 sacks".
    issues = press_facts.check_line("Last week Tua had 2 sacks.", s, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]


# ---- builder-56: Batch H (B-1/B-2 INF-4, C-1..C-4 INF-5) and Batch C's press half (MED-1/2/3) --------------
# audit-h's findings (board M-1952 §3, M-1955 MED-1..3). Each test is red on `13900ec6`, the commit whose INF-4 /
# INF-5 regressions they close, and every one of them runs on a synthetic sheet so a clean worktree sees it.

def love_sheet():
    """Game 22's sheet with the audit's numbers: Jordan Love threw for 219 against a 250-yard team line.

    It carries the roster-name collisions the INF-4 guard was written for (Derrick Brown / Mike Jackson beside
    Derrick Henry / Lamar Jackson), so a fix that simply stops checking the neighbouring word shows up here.
    """
    s = real_collision_sheet()
    gb = s["teams"][0]
    for p in gb["players"]:
        if p["name"] == "Jordan Love":
            p["line"]["pass_yards"] = 219
    gb["line"]["pass_yards"] = 250
    gb["line"]["sacks"] = 3.0
    s["numbers"] = _numbers(s["teams"], s["game"]["final"]) + [
        ["points", "NYJ", 22], ["points", "GB", 30],
        ["points_allowed", "NYJ", 30], ["points_allowed", "GB", 22],
        ["margin", "NYJ", 8], ["margin", "GB", 8],
    ]
    s["memory"] = None
    return s


def test_b1_a_word_that_is_not_a_name_half_does_not_contradict_a_surname():
    """B-1: "And Love", "On Sunday Love", "QB Love" are Love's own line, never the team's.

    The INF-4 guard read any capitalised word before a surname as a conflicting first name, so the stat check fell
    back to the team total (250) and the memory quote was dropped (audit-h Batch H B-1)."""
    sheet = love_sheet()                     # Jordan Love 219, GB team line 250
    for line in (
        "And Love threw for 219 yards.",
        "But Love threw for 219 yards.",
        "Then Love threw for 219 yards.",
        "On Sunday Love threw for 219 yards.",
        "Honestly Love threw for 219 yards.",
        "QB Love threw for 219 yards.",
    ):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line
    # The number is still checked against Love's own line, never the team's: 250 is the team total.
    for line in ("And Love threw for 250 yards.", "QB Love threw for 250 yards."):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 219, (line, issues)
    # A coordinator's surname is still his own after his title.
    assert press_facts.check_line("Coach LaFleur is 2-0.", sheet, "Matt LaFleur") == []

    # And the quote is remembered against Love, not dropped.
    s = love_sheet()
    s["memory"] = {"quotes": [{"week": 2, "text": "But Love threw for 219 yards."}]}
    ctx = press_facts._CheckContext(s, "Matt LaFleur")
    assert ("Jordan Love", "pass_yards", 219.0) in ctx.memory_stats
    assert press_facts.check_line("Like I said last week, Love threw for 219 yards.", s, "Matt LaFleur") == []


def test_b1_a_stopword_after_a_first_name_does_not_contradict_it():
    """B-1: "Derrick I thought had 1 sack" is Derrick Brown, not the team and not an unmatched first name.

    `_NAME_TAIL_RE` captured "I" as a surname half and refused the match; it also matched with `\\s*`, so a word
    with no space between never counted as a boundary (audit-h Batch H B-1)."""
    sheet = love_sheet()                     # Derrick Brown 1.0 sack, GB team line 3.0
    assert press_facts.check_line("Derrick I thought had 1 sack.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line("Derrick I thought had 3 sacks.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 1.0, \
        "the player's own line answers, not the team's 3.0"
    # The guard still refuses a real conflicting half: "Derrick Henry" is not Derrick Brown.
    assert press_facts.check_line("Derrick Henry ran for 138 yards.", sheet, "Matt LaFleur") != []
    ctx = press_facts._CheckContext(sheet, "Matt LaFleur")
    assert ctx._subject_before("Derrick Henry ran for 138 yards.", 33) in (None, {"kind": "team"})


def test_b2_an_event_survives_a_sentence_opening_word_before_the_name():
    """B-2: "But Jordan Love's interceptions", "Then Love's", "And Josh Jacobs's" are still checked.

    `check_events` refused the surname fallback whenever the captured name held a space, so a leading stopword
    silently skipped the event entirely (audit-h Batch H B-2)."""
    sheet = love_sheet()                     # Love 0 interceptions, Jacobs 0 fumbles
    for line, claim in (
        ("But Jordan Love's interceptions hurt us.", "But Jordan Love's interceptions"),
        ("Then Love's interceptions hurt us.", "Then Love's interceptions"),
        ("And Love's interceptions hurt us.", "And Love's interceptions"),
        ("On Sunday Love's interceptions hurt us.", "On Sunday Love's interceptions"),
        ("And Josh Jacobs's fumbles killed us.", "And Josh Jacobs's fumbles"),
    ):
        issues = press_facts.check_line(line, sheet, "Matt LaFleur")
        assert [(i["kind"], i["claim"], i["recorded"]) for i in issues] == [("EVENT", claim, 0)], (line, issues)

    # Someone else's surname is still not the roster man's: the number of the event check is unchanged.
    ctx = press_facts._CheckContext(sheet, "Matt LaFleur")
    for line in ("Derrick Henry's touchdowns killed us.", "Lamar Jackson's interceptions hurt us."):
        assert ctx.check_events(line) == [], line


def test_c1_in_a_game_we_lost_is_not_a_per_game_average():
    """C-1: "350 yards in a game we lost" is a season total, so the quote and its callback keep one key.

    Matching the bare "a game" keyed the quote as `season_pass_yards_pg`, so the callback looked up `pass_yards`
    and failed — and the other way round (audit-h Batch H C-1)."""
    sheet = qb_sheet()
    sheet["memory"] = {"quotes": [{"week": 2, "text": "Last week Tua threw for 350 yards in a game we lost."}]}
    ctx = press_facts._CheckContext(sheet, "Sean McDermott")
    assert ("Tua Tagovailoa", "pass_yards", 350.0) in ctx.memory_stats
    assert not any(key[1].endswith("_pg") for key in ctx.memory_stats), "a game we lost is not an average"
    assert press_facts.check_line("Like I said last week, Tua threw for 350 yards.", sheet, "Sean McDermott") == []

    reverse = qb_sheet()
    reverse["memory"] = {"quotes": [{"week": 2, "text": "Last week Tua threw for 350 yards."}]}
    assert press_facts.check_line("Like I said last week, Tua threw for 350 yards in a game we lost.",
                                  reverse, "Sean McDermott") == []
    # A real average still reads as one, however the game is mentioned.
    averaged = qb_sheet()
    averaged["memory"] = {"quotes": [{"week": 2, "text": "Last week Tua averaged 1.5 sacks in a game we lost."}]}
    assert ("Tua Tagovailoa", "season_sacks_pg", 1.5) in press_facts._CheckContext(averaged,
                                                                                  "Sean McDermott").memory_stats


def test_c2_an_unresolved_pronoun_average_takes_the_average_rule():
    """C-2: "He is averaging 1/2/1.5 sacks a game" answers a 1.5 season average; 3 does not.

    The unresolved-pronoun branch checked the raw `sacks` key with exact equality, so every average claim failed
    (audit-h Batch H C-2)."""
    sheet = average_sheet(1.5)
    for claim in ("He is averaging 1 sack a game.", "He is averaging 2 sacks a game.",
                  "He is averaging 1.5 sacks a game."):
        assert press_facts.check_line(claim, sheet, "Sean McDermott") == [], claim
    issues = press_facts.check_line("He is averaging 3 sacks a game.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"] and issues[0]["claim"] == "3 sacks"


def test_c3_two_weeks_hold_the_same_averaged_integer():
    """C-3: a week-2 quote of 1.5 and a week-3 quote of 2.0 answer "in week 2 … 2 sacks".

    The recall path took one key out of a set, so it could only ever confirm one of the two weeks (audit-h C-3).
    """
    sheet = qb_sheet()
    sheet["game"]["week"] = 4
    sheet["memory"] = {"quotes": [
        {"week": 2, "text": "In week 2 Tua averaged 1.5 sacks a game."},
        {"week": 3, "text": "In week 3 Tua averaged 2.0 sacks a game."},
    ]}
    ctx = press_facts._CheckContext(sheet, "Sean McDermott")
    assert ("Tua Tagovailoa", "season_sacks_pg", 2.0) in ctx.memory_stats
    assert ("Tua Tagovailoa", "season_sacks_pg", 1.5) in ctx.memory_stats
    assert press_facts.check_line("In week 2 Tua averaged 2 sacks a game.", sheet, "Sean McDermott") == []
    assert press_facts.check_line("In week 2 Tua averaged 1 sack a game.", sheet, "Sean McDermott") == []
    assert press_facts.check_line("In week 3 Tua averaged 2 sacks a game.", sheet, "Sean McDermott") == []
    # D32 still holds: a week neither quote was said in is a fact error, not a callback.
    issues = press_facts.check_line("In week 1 Tua averaged 2 sacks a game.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]
    # …and the week that holds the other quote cannot launder a number it never said.
    issues = press_facts.check_line("In week 3 Tua averaged 1 sack a game.", sheet, "Sean McDermott")
    assert kinds(issues) == ["NUMBER"]


def test_med1_only_the_quotation_its_own_attribution_tags_is_the_coachs():
    """MED-1: a later "and I told him" does not make someone else's quotation the coach's own words.

    The attribution search ran over the whole sentence and then unmasked every quote in it (audit-h M-1955,
    `7ab474ba` Q1–Q3)."""
    claim = "Last week I said we ran for 138 yards."
    for quote in (
        '"We ran for 138 yards," their coach said, and I told him congratulations.',
        'He said "we ran for 138 yards" and I said nothing.',
        "Their coach said 'we ran for 138 yards' - that's what I told my guys to remember.",
        'He said "we ran for 138 yards" and "good job," I told him.',
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        issues = press_facts.check_line(claim, sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"], (quote, issues)
    # The coach's own three forms are still his words (the Q1–Q3 positives).
    for quote in (
        "'We ran for 138 yards,' I told them.",
        '"We ran for 138 yards," is what I said.',
        'I said it then: "we ran for 138 yards."',
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        assert press_facts.check_line(claim, sheet, "Dave Canales") == [], quote


def test_med2_a_negated_or_previous_clause_result_is_not_this_scores_claim():
    """MED-2: "we didn't lose, we won" and "we didn't win, they beat us" carry no false side; the ordinary ways of
    saying you won still do."""
    sheet = real_game22_sheet()              # GB (LaFleur) 30-22 NYJ (Glenn)
    for line, speaker in (
        ("We didn't lose, we won 30-22.", "Matt LaFleur"),
        ("We could have lost this one, but we won 30-22.", "Matt LaFleur"),
        ("We didn't win, they beat us 30-22.", "Aaron Glenn"),
    ):
        assert press_facts.check_line(line, sheet, speaker) == [], (speaker, line)
    for line in ("We came out on top 30-22.", "We defeated them 30-22."):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "GB 30-22 NYJ", (line, issues)


def test_med3_a_passive_points_tail_is_the_opponents_score_and_a_chain_still_reaches_we():
    """MED-3: "had 30 points put up on us" is points allowed, and a three-clause chain still ends in "we scored"."""
    sheet = real_game22_sheet()              # GB (LaFleur) 30, NYJ (Glenn) 22
    assert press_facts.check_line("We watched film all week and had 30 points put up on us anyway.",
                                  sheet, "Aaron Glenn") == []
    issues = press_facts.check_line("We watched film all week and had 22 points put up on us anyway.",
                                    sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 30, issues
    assert press_facts.check_line(
        "We held them out of the end zone, stayed disciplined, and scored 30 points.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line(
        "We held them out of the end zone, stayed disciplined, and scored 22 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 30, issues


# ---- builder-66: audit-codex `fbb4c7cf` PARTIAL (event attribution, quote ownership, score clauses) ----------
# The report's adjacent production cases (audit-codex press.md, B-2 / MED-1 / MED-2 / MED-3). Each synthetic
# fixture runs in a clean worktree; the archived sheets are asserted too where `data/` is checked out.

def event_conflict_sheet():
    """`love_sheet` with the roster Jackson at ZERO interceptions and a multi-token St. Brown at zero fumbles.

    The shipped B-2 negatives let a conflicting surname pass by luck (Mike Jackson's def_ints is 1), so a wrong
    resolution produced no visible event; this sheet forces the conflict to have a zero to report."""
    s = love_sheet()
    gb = s["teams"][0]
    for p in gb["players"]:
        if p["name"] == "Mike Jackson":
            p["line"]["def_ints"] = 0
    gb["players"].append(_zero_offense_player("Amon-Ra St. Brown", "WR", "GB", receptions=4, rec_yards=55,
                                              fumbles=0, yards=55))
    s["names"] = _names(s["teams"])
    return s


def test_b2_a_conflicting_first_name_is_not_a_roster_surname_event():
    """B-2: "Justin Love" is Jordan's teammate's neighbour, not Jordan, and "Lamar Jackson" is not the roster
    Jackson — even when the surname has a zero in the event column. The old lookup validated the word before
    the whole captured phrase ("nothing" before Justin/Lamar) instead of before the surname."""
    sheet = event_conflict_sheet()
    ctx = press_facts._CheckContext(sheet, "Matt LaFleur")
    for line in (
        "Justin Love's interceptions hurt us.",
        "And Justin Love's interceptions hurt us.",
        "Lamar Jackson's interceptions hurt us.",
        "And Lamar Jackson's interceptions hurt us.",
    ):
        assert ctx.check_events(line) == [], line


def test_b2_the_surnames_own_span_still_reports_a_verified_zero():
    """B-2: peeling the sentence's opener leaves the surname's own span, so a real zero still flags, and a
    multi-token suffix ("St. Brown") still answers the roster man."""
    sheet = event_conflict_sheet()
    ctx = press_facts._CheckContext(sheet, "Matt LaFleur")
    for line, claim in (
        ("And Jordan Love's interceptions hurt us.", "And Jordan Love's interceptions"),
        ("Then Love's interceptions hurt us.", "Then Love's interceptions"),
        ("But Amon-Ra St. Brown's fumbles killed us.", "Amon-Ra St. Brown's fumbles"),
    ):
        issues = ctx.check_events(line)
        assert [(i["kind"], i["claim"], i["recorded"]) for i in issues] == [("EVENT", claim, 0)], (line, issues)
    assert [(i["kind"], i["claim"]) for i in press_facts.check_line(
        "Then Love's interceptions hurt us.", sheet, "Matt LaFleur")] == [("EVENT", "Then Love's interceptions")]
    # A one-token surname suffix of a three-token roster name still answers it ("St. Brown" of Amon-Ra …).
    st_brown = synthetic_sheet()
    for p in st_brown["teams"][0]["players"]:
        if p["name"] == "Amon-Ra St. Brown":
            p["line"]["fumbles"] = 0
    events = press_facts._CheckContext(st_brown, "Adam Schefter").check_events("Then St. Brown's fumbles killed us.")
    assert [(i["kind"], i["claim"], i["recorded"]) for i in events] == [
        ("EVENT", "Then St. Brown's fumbles", 0)], events


def test_b2_the_archived_game22_sheet_keeps_the_conflicting_names_out():
    """B-2 against the saved real sheet (Jordan Love, Darrell Jackson Jr. with zero interceptions)."""
    ctx = press_facts._CheckContext(_game22_json_sheet(), "Matt LaFleur")
    for line in (
        "Justin Love's interceptions hurt us.",
        "And Justin Love's interceptions hurt us.",
        "Lamar Jackson's interceptions hurt us.",
    ):
        assert ctx.check_events(line) == [], line


def test_med1_a_named_speaker_keeps_his_quotation_out_of_the_coachs_memory():
    """MED-1: the reporting verb that touches the quote and its own subject decide who owns it, so a distant
    "I told" / "I said" cannot adopt a proper name's quotation."""
    claim = "Last week I said we ran for 138 yards."
    for quote in (
        '“We ran for 138 yards,” Arthur Smith said while I took notes.',
        '“We ran for 138 yards,” Arthur Smith said when I told him to recap the game.',
        'I told him to listen when Arthur Smith said “we ran for 138 yards.”',
        'I said Arthur Smith told me “we ran for 138 yards.”',
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        ctx = press_facts._CheckContext(sheet, "Dave Canales")
        assert ("CAR", "rush_yards", 138.0) not in ctx.memory_stats, quote
        issues = press_facts.check_line(claim, sheet, "Dave Canales")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 119, (quote, issues)

    # The coach's own three forms still store and answer, and the other-speaker masking stays.
    for quote in (
        "'We ran for 138 yards,' I told them.",
        '"We ran for 138 yards," is what I said.',
        'I said it then: "we ran for 138 yards."',
    ):
        sheet = _real_car_atl_wk2_sheet(quote)
        assert ("CAR", "rush_yards", 138.0) in press_facts._CheckContext(sheet, "Dave Canales").memory_stats, quote
        assert press_facts.check_line(claim, sheet, "Dave Canales") == [], quote
    for quote in ('He said "we ran for 138 yards" about his team.',
                  "We heard 'em say \"we ran for 138 yards\" all week."):
        sheet = _real_car_atl_wk2_sheet(quote)
        assert ("CAR", "rush_yards", 138.0) not in press_facts._CheckContext(sheet,
                                                                             "Dave Canales").memory_stats, quote


def test_med1_the_archived_car_atl_sheet_keeps_the_named_speakers_quote_out():
    """MED-1 against the saved real CAR–ATL sheet."""
    sheet = _car_atl_json_sheet('“We ran for 138 yards,” Arthur Smith said when I told him to recap the game.')
    assert ("CAR", "rush_yards", 138.0) not in press_facts._CheckContext(sheet, "Dave Canales").memory_stats
    issues = press_facts.check_line("Last week I said we ran for 138 yards.", sheet, "Dave Canales")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 119, issues


def test_med2_a_subjectless_predicate_inherits_a_first_person_claim_and_curly_negation_is_read():
    """MED-2: "We played hard and won 30-22" is a claim; its negation is read with either apostrophe."""
    sheet = real_game22_sheet()              # GB (LaFleur) 30-22 NYJ (Glenn)
    for line in (
        "We played hard and won 30-22.",
        "We controlled the ball, ran out the clock, and won 30-22.",
        "We played hard and came out on top 30-22.",
        "We played hard and defeated them 30-22.",
    ):
        issues = press_facts.check_line(line, sheet, "Aaron Glenn")
        assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == "GB 30-22 NYJ", (line, issues)
    # The same claims are true for the coach who won them.
    for line in ("We played hard and won 30-22.", "We controlled the ball, ran out the clock, and won 30-22."):
        assert press_facts.check_line(line, sheet, "Matt LaFleur") == [], line

    # A negated, curlicue, counterfactual or independently asserted result is still no claim.
    for line, speaker in (
        ("We didn’t win 30-22.", "Aaron Glenn"),
        ("We didn't win 30-22.", "Aaron Glenn"),
        ("We’ve never lost 30-22.", "Matt LaFleur"),
        ("We didn't win, they beat us 30-22.", "Aaron Glenn"),
        ("We didn't lose, we won 30-22.", "Matt LaFleur"),
        ("We could have lost this one, but we won 30-22.", "Matt LaFleur"),
        ("They played hard and won 30-22.", "Aaron Glenn"),
    ):
        assert press_facts.check_line(line, sheet, speaker) == [], (speaker, line)


def test_med3_a_named_team_after_then_breaks_the_first_person_points_chain():
    """MED-3: "…, then Green Bay got settled and scored 22 points" is Green Bay's number (30), not the coach's."""
    sheet = real_game22_sheet()              # GB (LaFleur) 30, NYJ (Glenn) 22
    assert press_facts.check_line(
        "We held them out of the end zone, then Green Bay got settled and scored 30 points.",
        sheet, "Aaron Glenn") == []
    issues = press_facts.check_line(
        "We held them out of the end zone, then Green Bay got settled and scored 22 points.", sheet, "Aaron Glenn")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 30, issues
    # A subjectless middle clause still chains to the coach, and the third-person H3 rule is untouched.
    assert press_facts.check_line(
        "We held them out of the end zone, stayed disciplined, and scored 30 points.", sheet, "Matt LaFleur") == []
    issues = press_facts.check_line(
        "We held them out of the end zone, stayed disciplined, and scored 22 points.", sheet, "Matt LaFleur")
    assert kinds(issues) == ["NUMBER"] and issues[0]["recorded"] == 30, issues
    assert press_facts.check_line("They held us to 30 points and scored 22 points.", sheet, "Matt LaFleur") == []
