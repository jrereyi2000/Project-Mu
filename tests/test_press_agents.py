"""Offline tests for the press conference reporter and coach agents (PRESS_CONFERENCE_PLAN §2.5, U4).

No database and no network: every model call is a scripted fake, and every cursor is a fake. Run:

    pytest -m "not integration" tests/test_press_agents.py
"""
import json
import os
import time

import pytest

from newsroom import press_agents
from personality import relationship_events as rev

SEASON = 2036
WEEK = 8
CONFERENCE_ID = 77

SUBJECT = {
    "id": 9, "name": "Marcus Whitfield", "team_id": 1, "team_name": "Bills", "team_abbr": "BUF",
    "team_key": "team:1", "persona_id": "db-coach:9", "role": "coach",
}


def make_sheet():
    """A compact fact sheet matching press_facts.check_line's expectations."""
    return {
        "game": {
            "id": 800, "season": SEASON, "week": WEEK, "game_type": "REGULAR_SEASON",
            "home": {"id": 1, "name": "Bills", "city": "Buffalo", "abbr": "BUF"},
            "away": {"id": 2, "name": "Falcons", "city": "Atlanta", "abbr": "ATL"},
            "final": {"home": 24, "away": 17},
        },
        "teams": [
            {
                "team_id": 1, "name": "Bills", "city": "Buffalo", "abbr": "BUF", "home": True,
                "record_before": "6-1", "record_after": "7-1",
                "streak": {"type": "W", "count": 3}, "division_place": 1, "conference_seed": 1,
                "coach": {"id": 9, "name": "Marcus Whitfield", "tenure": 3,
                          "schemes": {"offense": "Spread", "defense": "4-3"},
                          "tendencies": {"pass_lean": "High"}, "hot_seat": None},
                "line": {"yards": 350, "pass_yards": 240, "rush_yards": 110,
                         "turnovers": 1, "takeaways": 2, "sacks": 3},
                "players": [
                    {"player_id": 101, "name": "Josh Allen", "team": "BUF", "position": "QB",
                     "line": {"pass_yards": 240, "pass_tds": 2, "interceptions": 1,
                              "rush_yards": 30, "yards": 270, "touchdowns": 2},
                     "season_averages": None},
                ],
                "injuries": [], "transactions": [], "records": [],
            },
            {
                "team_id": 2, "name": "Falcons", "city": "Atlanta", "abbr": "ATL", "home": False,
                "record_before": "4-3", "record_after": "4-4",
                "streak": {"type": "L", "count": 1}, "division_place": 2, "conference_seed": 6,
                "coach": {"id": 10, "name": "Dan Quinn", "tenure": 2,
                          "schemes": {}, "tendencies": {}, "hot_seat": None},
                "line": {"yards": 300, "pass_yards": 220, "rush_yards": 80,
                         "turnovers": 2, "takeaways": 1, "sacks": 1},
                "players": [
                    {"player_id": 102, "name": "Drake London", "team": "ATL", "position": "WR",
                     "line": {"receptions": 5, "rec_yards": 80, "yards": 80, "touchdowns": 1},
                     "season_averages": None},
                ],
                "injuries": [], "transactions": [], "records": [],
            },
        ],
        "names": ["Marcus Whitfield", "Dan Quinn", "Josh Allen", "Drake London"],
        "numbers": [
            ["yards", "BUF", 350], ["pass_yards", "BUF", 240], ["rush_yards", "BUF", 110],
            ["turnovers", "BUF", 1], ["takeaways", "BUF", 2], ["sacks", "BUF", 3],
            ["yards", "ATL", 300], ["pass_yards", "ATL", 220], ["rush_yards", "ATL", 80],
            ["turnovers", "ATL", 2], ["takeaways", "ATL", 1], ["sacks", "ATL", 1],
            ["interceptions", "Josh Allen", 1], ["pass_tds", "Josh Allen", 2],
            ["pass_yards", "Josh Allen", 240], ["rush_yards", "Josh Allen", 30],
            ["yards", "Josh Allen", 270], ["touchdowns", "Josh Allen", 2],
            ["receptions", "Drake London", 5], ["rec_yards", "Drake London", 80],
            ["yards", "Drake London", 80], ["touchdowns", "Drake London", 1],
            ["points", "BUF", 24], ["points", "ATL", 17], ["score", "BUF", 24], ["score", "ATL", 17],
        ],
    }


def make_state(**overrides):
    state = {
        "conference_id": CONFERENCE_ID,
        "season": SEASON,
        "week": WEEK,
        "subject": dict(SUBJECT),
        "sheet": make_sheet(),
        "transcript": [],
        "hands": [],
        "picks": {},
        "hand_counts": {},
        "last_answer": None,
        "last_asker": None,
        "questions_asked": 0,
        "follow_ups_in_a_row": 0,
        "passes_in_a_row": {},
        "done": [],
        "mood": 3,
        "patience": {"budget": 14, "spent": 0},
        "wants_to_end": False,
        "controller": "AGENT",
        "memory_blocks": {},
    }
    state.update(overrides)
    return state


def beat(agent_id="beat1", **overrides):
    attendee = {
        "agent_id": agent_id, "person_key": "pk-" + agent_id, "persona_id": "persona-" + agent_id,
        "archetype": "LOCAL_BEAT_REPORTER", "display_name": "Dana Reed", "handle": "@DanaReed",
        "role": "BEAT", "pool_tier": None, "team_name": "Bills",
    }
    attendee.update(overrides)
    return attendee


def national(agent_id="nat1", **overrides):
    attendee = {
        "agent_id": agent_id, "person_key": "pk-" + agent_id, "persona_id": "persona-" + agent_id,
        "archetype": "SANDO", "display_name": "Mike Sando", "handle": "@Sando",
        "role": "NATIONAL", "pool_tier": "REPORTER",
    }
    attendee.update(overrides)
    return attendee


class FakeLLM:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        if not self.replies:
            return '{"action": "PASS", "text": "", "about": [], "tone": "neutral", "reply_to": null}'
        return self.replies.pop(0)


def ask_reply(text="Coach, Josh Allen threw one interception. How do you get him back on track?",
              tone="neutral", about=None):
    # check_line reads digits; use the numeral form in tests.
    return json.dumps({"action": "ASK", "text": text, "about": about or [{"type": "player", "id": 101}],
                       "tone": tone, "reply_to": None})


# --------------------------------------------------------------------------------------------- reporter turn
def test_reporter_prompt_holds_persona_memory_sheet_and_transcript():
    state = make_state(
        memory_blocks={"beat1": "PRESS-MEMORY-BLOCK"},
        transcript=[{"turn_id": 1, "speaker": "REPORTER", "agent_id": "other",
                     "kind": "QUESTION", "text": "TRANSCRIPT-QUESTION-MARKER"}],
    )
    fake = FakeLLM([ask_reply("Coach, Josh Allen threw 1 interception. How do you fix it?")])
    result = press_agents.reporter_turn(beat(), state, fake)

    prompt = fake.prompts[0]
    assert "HOW YOU WRITE A POST" in prompt                     # the persona block, POST habits
    assert "PRESS-MEMORY-BLOCK" in prompt
    assert "TRANSCRIPT-QUESTION-MARKER" in prompt
    assert '"final"' in prompt and '"teams"' in prompt          # the fact sheet
    assert "only about the Bills" in prompt
    assert result["action"] == "ASK" and result["source"] == "AGENT" and not result["dropped"]


def test_national_reporter_gets_the_national_line():
    fake = FakeLLM([ask_reply("Coach, how did the fourth quarter get away from you?")])
    press_agents.reporter_turn(national(), make_state(), fake)
    assert "a national reporter covering this game" in fake.prompts[0]
    assert "only about the Bills" not in fake.prompts[0]


def _rich_sheet():
    """`make_sheet` plus the blocks a real `press_facts.fact_sheet` also carries."""
    sheet = make_sheet()
    sheet["box"] = "BOX SCORE: Bills 24, Falcons 17"
    sheet["script"] = {"storyline": "Two fourth-quarter stops decided it.", "lead_changes": 5}
    sheet["league"] = {"top_standings": ["BUF 7-1"]}
    return sheet


PLAYER_LINE_KEYS = (
    "pass_yards", "pass_tds", "interceptions", "rush_attempts", "rush_yards", "rush_tds", "receptions",
    "rec_yards", "rec_tds", "fumbles", "def_tackles", "sacks", "def_ints", "def_tds", "def_forced_fumbles",
    "def_fumble_recoveries", "kick_fgm", "kick_fga", "kick_xpm", "kick_xpa", "yards", "touchdowns",
)


def _player(player_id, name, position, team, **stats):
    """One `press_facts` player entry: every standard key with nulls, or `stats` where a value was recorded."""
    line = {key: None for key in PLAYER_LINE_KEYS}
    line.update(stats)
    return {"player_id": player_id, "name": name, "position": position, "team": team, "line": line,
            "season_averages": {"games": 9, "pass_yards": 290.5, "receptions": 5.2, "sacks": 0.8}}


def _week3_shaped_sheet():
    """A sheet the size and shape of `press_conferences` 97, the archived 2026 Week-3 sheet audit-cp measured:
    56 recorded player lines across two teams plus the flat `(stat, subject, value)` numbers index."""
    sheet = _rich_sheet()
    sheet["game"]["home"]["abbr"] = "GB"
    sheet["game"]["home"]["name"] = "Packers"
    sheet["game"]["away"]["abbr"] = "ATL"
    sheet["game"]["away"]["name"] = "Falcons"
    sheet["game"]["final"] = {"home": 27, "away": 20}
    sheet["box"] = ("BOX SCORE: Packers 27, Falcons 20\n"
                    "Jordan Love (QB, Packers): 421 pass yds, 3 TD, 1 INT.\n"
                    "J. Love (QB, Packers): 421 pass yds, 3 TD, 1 INT.\n"
                    "B. Robinson (HB, Falcons): 47 rush yds, 16 carries, 1 TD.\n"
                    "B. Robinson (HB, Falcons): 51 rush yds, 12 carries, 1 TD.")
    sheet["script"] = {"storyline": "Green Bay's third-down defense held late.", "lead_changes": 4,
                       "key_moments": ["Love 34-yard TD", "Robinson 21-yard run"]}
    sheet["league"] = {"top_standings": ["GB 7-1", "ATL 5-3"], "other_results": ["DET 24, CHI 17"]}
    teams = []
    positions = ("QB", "HB", "WR", "WR", "TE", "FB", "LT", "LG", "C", "RG", "RT", "LE", "RE", "DT", "LOLB",
                 "MLB", "ROLB", "CB", "CB", "FS", "SS", "K", "P", "WR", "HB", "TE", "DT", "LB")
    firsts = ("Jordan", "Brian", "Marcus", "Christian", "Drake", "Kyle", "Zach", "Elgton", "Josh", "Sean",
              "Rasheed", "Kenny", "Devonte", "Grady", "Quay", "De'Vondre", "Kaden", "Jaire", "Keisean",
              "Xavier", "Darnell", "Anders", "Daniel", "Jayden", "Tyler", "Josiah", "Tedarrell", "Eric")
    lasts = ("Love", "Robinson", "Golden", "Watson", "London", "Pitts", "Tom", "Jenkins", "Myers", "Rhyan",
             "Walker", "Clark", "Gary", "Jarrett", "Onwualu", "Campbell", "Elliss", "Alexander", "Nixon",
             "McKinney", "Savage", "Carlson", "Whelan", "Reed", "Dillon", "Kraft", "Slaton", "Wilson")
    for team_index, abbr in enumerate(("GB", "ATL")):
        players = []
        for index in range(28):
            pid = 2000 + team_index * 100 + index
            offset = 0 if abbr == "GB" else 11                       # different rosters, no duplicate names
            name = f"{firsts[(index + offset) % 28]} {lasts[(index + offset * 3) % 28]}"
            position = positions[index]
            if index == 0 and abbr == "GB":
                stats = {"pass_yards": 421, "pass_tds": 3, "interceptions": 1, "rush_attempts": 4,
                         "rush_yards": 18, "yards": 439, "touchdowns": 3}
            elif index in (1, 24):
                stats = {"rush_attempts": 16 + index, "rush_yards": 47 + index, "rush_tds": 1,
                         "yards": 47 + index, "touchdowns": 1}
            elif position in ("WR", "TE"):
                stats = {"receptions": 3 + (index % 6), "rec_yards": 34 + index * 7, "rec_tds": index % 2,
                         "yards": 34 + index * 7, "touchdowns": index % 2}
            elif position in ("LE", "RE", "DT", "LOLB", "MLB", "ROLB", "CB", "FS", "SS", "LB"):
                stats = {"def_tackles": 2 + (index % 9), "sacks": (index % 3) * 0.5, "def_tfl": index % 2,
                         "def_ints": 1 if index % 11 == 0 else 0}
            elif position == "K":
                stats = {"kick_fgm": 2, "kick_fga": 3, "kick_xpm": 3, "kick_xpa": 3}
            elif position == "P":
                stats = {}
            else:
                stats = {"fumbles": 0}
            players.append(_player(pid, name, position, abbr, **stats))
        teams.append({
            "team_id": team_index + 1, "name": "Packers" if abbr == "GB" else "Falcons",
            "city": "Green Bay" if abbr == "GB" else "Atlanta", "abbr": abbr, "home": team_index == 0,
            "record_before": "6-1" if abbr == "GB" else "5-2",
            "record_after": "7-1" if abbr == "GB" else "5-3",
            "streak": {"type": "W" if abbr == "GB" else "L", "count": 3 if abbr == "GB" else 1},
            "division_place": 1, "conference_seed": 1 if abbr == "GB" else 6,
            "coach": sheet["teams"][team_index]["coach"], "line": sheet["teams"][team_index]["line"],
            "players": players,
            "injuries": [], "transactions": [], "records": [],
        })
    sheet["teams"] = teams
    sheet["names"] = [p["name"] for team in teams for p in team["players"]]
    box_lines = ["BOX SCORE: Packers 27, Falcons 20",
                 "Green Bay  7 10  3  7 -- 27",
                 "Atlanta    3  7  7  3 -- 20",
                 "Team stats: first downs 22-18, total yards 412-351, passing 421-268, rushing 91-83, "
                 "turnovers 1-2, third down 7/13-5/12, time of possession 31:12-28:48."]
    for team in teams:
        for player in team["players"]:
            recorded = {key: value for key, value in player["line"].items()
                        if isinstance(value, (int, float)) and value and key not in ("yards", "touchdowns")}
            if not recorded:
                continue
            first, last = player["name"].split(" ", 1)
            stats = ", ".join(f"{int(value) if float(value).is_integer() else value} {key.replace('_', ' ')}"
                              for key, value in recorded.items())
            box_lines.append(f"{first[0]}. {last} ({player['position']}, {player['team']}): {stats}.")
    sheet["box"] = "\n".join(box_lines)
    sheet["league"] = {
        "top_standings": [f"{abbr} {record}" for abbr, record in
                          (("GB", "7-1"), ("DET", "6-2"), ("ATL", "5-3"), ("TB", "5-3"), ("SF", "5-3"),
                           ("DAL", "5-3"), ("PHI", "5-3"), ("BUF", "6-2"), ("KC", "6-2"), ("BAL", "5-3"))],
        "other_results": [f"{away} {away_score}, {home} {home_score}" for away, away_score, home, home_score in
                          (("DET", 24, "CHI", 17), ("TB", 20, "CAR", 10), ("SF", 31, "SEA", 13),
                           ("DAL", 27, "NYG", 20), ("PHI", 24, "WAS", 21), ("BUF", 30, "MIA", 14),
                           ("KC", 27, "DEN", 17), ("BAL", 23, "CLE", 16), ("CIN", 20, "PIT", 17),
                           ("HOU", 24, "IND", 20), ("JAX", 17, "TEN", 14), ("LAC", 21, "LV", 13),
                           ("LA", 27, "ARI", 23), ("MIN", 24, "DET", 20), ("NE", 17, "NYJ", 10))],
        "playoff_picture": None,
    }
    sheet["teams"][0]["injuries"] = [
        {"player_name": "Christian Watson", "status": "Questionable", "note": "ankle"},
        {"player_name": "Zach Tom", "status": "Out", "note": "knee"},
    ]
    sheet["teams"][0]["transactions"] = [{"type": "SIGNED", "player_name": "Kyle Slaton"}]
    sheet["teams"][1]["injuries"] = [{"player_name": "Grady Jarrett", "status": "Questionable", "note": "calf"}]
    sheet["teams"][1]["transactions"] = [{"type": "RELEASED", "player_name": "Eric Wilson"}]
    numbers = []
    for team in teams:
        for player in team["players"]:
            for key, value in player["line"].items():
                if value:
                    numbers.append([key, player["name"], value])
    sheet["numbers"] = numbers
    return sheet


def test_the_prompt_drops_the_numbers_index_and_the_raw_player_dumps():
    """The 128 KB sheet becomes a ~10 KB prompt (JR 2026-11-29 / audit-cp week-3 F1): the flat `numbers`
    lookup and each team's raw `players` stat dump are prompt weight, not prompt material."""
    sheet = _rich_sheet()
    fake = FakeLLM([ask_reply("Coach, how did the fourth quarter get away from you?")])
    press_agents.reporter_turn(beat(), make_state(sheet=sheet), fake)

    prompt = fake.prompts[0]
    assert '"numbers"' not in prompt                  # the internal (stat, subject, value) index
    assert '"players"' not in prompt                  # every team's raw player stat dump
    assert '"season_averages"' not in prompt          # the players-only field behind it
    assert '"pass_tds"' not in prompt                 # a stat name only those two blocks carried
    assert '"player_lines"' in prompt                 # the compact summary that replaced the dump
    assert "Josh Allen (QB): 240 pass yds, 2 pass TD, 1 INT, 30 rush yds" in prompt

    # The facts a reporter may quote are still there in full.
    assert '"box"' in prompt and "BOX SCORE: Bills 24, Falcons 17" in prompt
    assert '"game"' in prompt and '"final"' in prompt
    assert '"script"' in prompt and "Two fourth-quarter stops decided it." in prompt
    assert '"league"' in prompt and '"top_standings"' in prompt
    assert '"names"' in prompt and "Josh Allen" in prompt
    assert '"coach"' in prompt and "Marcus Whitfield" in prompt
    assert '"record_before"' in prompt and '"record_after"' in prompt
    assert '"line"' in prompt and "350" in prompt     # the team line's own numbers
    assert '"injuries"' in prompt and '"transactions"' in prompt and '"records"' in prompt
    assert '"streak"' in prompt and '"division_place"' in prompt and '"conference_seed"' in prompt


def test_the_coach_prompt_drops_the_same_blocks():
    sheet = _rich_sheet()
    fake = FakeLLM([json.dumps({"text": "We'll look at the tape.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(sheet=sheet), fake, "OPENING")

    prompt = fake.prompts[0]
    assert '"numbers"' not in prompt
    assert '"players"' not in prompt
    assert '"season_averages"' not in prompt
    assert '"box"' in prompt and "BOX SCORE: Bills 24, Falcons 17" in prompt
    assert '"coach"' in prompt and "Marcus Whitfield" in prompt


def test_the_prompt_carries_full_player_names_next_to_their_real_stats():
    """audit-cp M-2964 F1: the box says "J. Love", which `check_line` rejects; the prompt keeps the roster's
    full name and his own non-zero line, so a reporter can say "Jordan Love threw for 421 yards"."""
    sheet = _rich_sheet()
    sheet["box"] = "BOX SCORE: Packers 27, Falcons 20\nJ. Love (QB, Packers): 421 pass yds, 3 TD, 1 INT."
    sheet["teams"][0]["players"] = [
        _player(3001, "Jordan Love", "QB", "BUF", pass_yards=421, pass_tds=3, interceptions=1,
                rush_attempts=4, rush_yards=18, yards=439, touchdowns=3),
        _player(3002, "Drake London", "WR", "BUF", receptions=0, rec_yards=0, rec_tds=0, yards=0, touchdowns=0),
    ]
    sheet["numbers"] = [["pass_yards", "Jordan Love", 421], ["pass_tds", "Jordan Love", 3],
                        ["interceptions", "Jordan Love", 1], ["rush_yards", "Jordan Love", 18]]
    fake = FakeLLM([ask_reply("Coach, Jordan Love threw for 421 yards. How did he beat you?")])
    press_agents.reporter_turn(beat(), make_state(sheet=sheet), fake)

    prompt = fake.prompts[0]
    assert "J. Love" in sheet["box"]                                   # the box still uses the initial form
    assert "Jordan Love (QB): 421 pass yds, 3 pass TD, 1 INT" in prompt
    assert "4 carries, 18 rush yds" in prompt
    love = next(line for line in press_agents._prompt_sheet(sheet)["teams"][0]["player_lines"]
                if line.startswith("Jordan Love"))
    assert "439" not in love and "3 touchdowns" not in love            # the redundant sums stay out
    assert "Jordan Love" in prompt and "421" in prompt


def test_the_player_summary_omits_averages_zero_and_null_fields_and_touches_nothing():
    sheet = _week3_shaped_sheet()
    before = json.loads(json.dumps(sheet, default=str))

    projected = press_agents._prompt_sheet(sheet)

    lines = [line for team in projected["teams"] for line in team["player_lines"]]
    assert lines and all(isinstance(line, str) for line in lines)
    love = next(line for line in lines if line.startswith("Jordan Love"))
    assert love == "Jordan Love (QB): 421 pass yds, 3 pass TD, 1 INT, 4 carries, 18 rush yds"
    punter = next(line for line in lines if line.startswith("Daniel Whelan"))
    assert punter == "Daniel Whelan (P)"                                # an empty line is a name and a position
    for line in lines:
        assert "season_averages" not in line and "averaging" not in line
        assert " 0 " not in f" {line} " and not line.endswith(": ")
        assert "None" not in line and "null" not in line
    assert all("season_averages" not in team for team in projected["teams"])
    assert sheet == before                                             # the caller's sheet is untouched
    assert sheet["teams"][0]["players"][0]["season_averages"]["games"] == 9
    assert sheet["teams"][0]["players"][0]["line"]["pass_yards"] == 421


def test_the_compact_player_summary_stays_inside_the_audit_prompt_budget():
    """The audit's sheet-97 shape: 56 player lines, the raw dump ~49 KB and the flat index ~44 KB. The compact
    summary replaces the dump in about 2-4 KB, so the rendered prompt stays inside the audit's ~14 KB budget
    rather than the 133 KB sheet."""
    sheet = _week3_shaped_sheet()
    before = json.loads(json.dumps(sheet, default=str))
    full = len(json.dumps(sheet, indent=1, sort_keys=True, default=str))

    rendered = press_agents._sheet_json(sheet)
    projected = press_agents._prompt_sheet(sheet)
    summary = json.dumps([line for team in projected["teams"] for line in team["player_lines"]])
    raw_dump = json.dumps([player for team in sheet["teams"] for player in team["players"]], default=str)

    assert full > 50_000                                              # a real sheet, not a toy
    assert len(rendered) < 14_000                                     # under the audit's ~14 KB envelope
    assert 2_000 < len(summary) < 6_000                               # a few KB of player lines
    assert len(raw_dump) > 3 * len(summary)                            # the full dict is far heavier
    assert len(rendered) < full * 0.25
    assert sheet == before                                             # projection and rendering never mutate


def test_the_prompt_projection_is_much_smaller_and_never_mutates_the_sheet():
    sheet = _rich_sheet()
    before = json.loads(json.dumps(sheet))
    full = len(json.dumps(sheet, indent=1, sort_keys=True, default=str))

    projected = press_agents._prompt_sheet(sheet)

    assert "numbers" not in projected
    assert all("players" not in team for team in projected["teams"])
    assert all("player_lines" in team for team in projected["teams"])   # the compact summary remains
    assert projected["teams"][0] is not sheet["teams"][0]         # a copy, never the caller's team dict
    assert sheet == before                                        # nothing was removed in place
    assert sheet["numbers"] and sheet["teams"][0]["players"]      # the full sheet still holds both
    rendered = press_agents._sheet_json(sheet)
    assert len(rendered) < full * 0.6                             # the prompt is a fraction of the sheet
    assert sheet == before                                        # rendering did not mutate it either


def test_the_gate_still_receives_the_untouched_full_facts(monkeypatch):
    """`press_facts.check_line` is given the state's own sheet, `numbers` and `teams[*].players` included."""
    from newsroom import press_facts
    sheet = _rich_sheet()
    seen = []
    real = press_facts.check_line

    def spy(text, passed_sheet, speaker):
        seen.append(passed_sheet)
        return real(text, passed_sheet, speaker)

    monkeypatch.setattr(press_facts, "check_line", spy)
    fake = FakeLLM([ask_reply("Coach, how did the fourth quarter get away from you?")])
    press_agents.reporter_turn(beat(), make_state(sheet=sheet), fake)

    assert seen
    assert all(passed is sheet for passed in seen)                    # the very dict, not a projection
    assert seen[-1]["numbers"] and seen[-1]["teams"][0]["players"]    # both blocks are still there


def test_prompt_projection_tolerates_a_malformed_sheet():
    assert press_agents._prompt_sheet(None) == {}
    assert not press_agents._prompt_sheet([])
    partial = {"game": {}, "teams": [{"abbr": "BUF", "players": [{"name": "x"}]}, "not-a-team"]}
    projected = press_agents._prompt_sheet(partial)
    assert projected["teams"][0] == {"abbr": "BUF", "player_lines": ["x"]}
    assert projected["teams"][1] == "not-a-team"
    assert partial["teams"][0]["players"] == [{"name": "x"}]


def test_memory_block_comes_from_agent_memory(monkeypatch):
    monkeypatch.setattr(press_agents.agent_memory, "build_memory_block",
                        lambda *args, **kwargs: "FROM-BUILD-MEMORY-BLOCK")
    state = make_state()
    state["cur"] = object()
    fake = FakeLLM([ask_reply()])
    press_agents.reporter_turn(beat(), state, fake)
    assert "FROM-BUILD-MEMORY-BLOCK" in fake.prompts[0]


def test_relationship_block_is_omitted_when_neutral_and_shown_when_enabled():
    state = make_state(relationship_contexts={"pk-beat1": {"status": "neutral", "edges": []}})
    fake = FakeLLM([ask_reply()])
    press_agents.reporter_turn(beat(), state, fake)
    assert "YOUR RELATIONSHIP WITH THIS COACH" not in fake.prompts[0]

    enabled = {"status": "enabled", "edges": [{
        "target": {"kind": "person", "persona_id": "db-coach:9"}, "status": "known", "trust": 0.6,
        "attachment": {"tier": "established"}, "breaches": [],
    }]}
    state = make_state(relationship_contexts={"pk-beat1": enabled})
    fake = FakeLLM([ask_reply()])
    press_agents.reporter_turn(beat(), state, fake)
    assert "YOUR RELATIONSHIP WITH THIS COACH" in fake.prompts[0]
    assert "warm" in fake.prompts[0]


def test_a_failing_database_read_is_neutral_never_an_exception():
    class BoomCursor:
        def execute(self, *args, **kwargs):
            raise RuntimeError("no database")

        def fetchone(self):
            raise RuntimeError("no database")

    state = make_state(universe_id="mu:test", league_id=1)
    state["cur"] = BoomCursor()
    fake = FakeLLM([ask_reply()])
    result = press_agents.reporter_turn(beat(), state, fake)
    assert result["action"] == "ASK"
    assert "YOUR RELATIONSHIP WITH THIS COACH" not in fake.prompts[0]


@pytest.mark.parametrize("action", ["ASK", "REACT", "PASS"])
def test_reporter_actions_parse(action):
    texts = {
        "ASK": "Coach, how did the pass rush change in the second half?",
        "REACT": "To Sam's point, how did the line hold up?",
        "PASS": "",
    }
    text = texts[action]
    raw = json.dumps({"action": action, "text": text, "about": [], "tone": "light", "reply_to": None})
    result = press_agents.reporter_turn(beat(), make_state(), FakeLLM([raw]))
    assert result["action"] == action
    if action == "PASS":
        assert result["text"] == "" and result["reply_to"] is None


def _follow_up_state(**overrides):
    turns = [
        {"turn_id": 1, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "Coach, how did the line play?"},
        {"turn_id": 2, "speaker": "SUBJECT", "kind": "ANSWER", "text": "They competed.", "reply_to": 1},
    ]
    values = {"transcript": turns, "last_answer": turns[1], "last_asker": "beat1"}
    values.update(overrides)
    return make_state(**values)


def test_follow_up_defaults_to_the_last_answer_turn():
    raw = json.dumps({"action": "FOLLOW_UP", "text": "What did you see on that play?", "about": [],
                      "tone": "neutral", "reply_to": None})
    result = press_agents.reporter_turn(beat(), _follow_up_state(), FakeLLM([raw]))
    assert result["action"] == "FOLLOW_UP" and result["reply_to"] == 2


def test_follow_up_only_by_the_reporter_who_asked_then_dropped():
    raw = json.dumps({"action": "FOLLOW_UP", "text": "What did you see on that play?", "about": [],
                      "tone": "neutral", "reply_to": None})
    state = _follow_up_state(last_asker="other")
    result = press_agents.reporter_turn(beat(), state, FakeLLM([raw, raw]))
    assert result["action"] == "PASS" and result["dropped"] and result["source"] == "FALLBACK"
    assert "only the reporter who asked" in result["problem"]


def test_no_third_follow_up_in_a_row():
    raw = json.dumps({"action": "FOLLOW_UP", "text": "And what about the protection?", "about": [],
                      "tone": "neutral", "reply_to": None})
    state = _follow_up_state(follow_ups_in_a_row=2)
    result = press_agents.reporter_turn(beat(), state, FakeLLM([raw, raw]))
    assert result["action"] == "PASS" and result["dropped"]
    assert "follow-ups in a row" in result["problem"]


def test_reporter_bad_number_retried_once_with_the_problem():
    bad = json.dumps({"action": "ASK", "text": "Coach, Josh Allen threw 4 interceptions. Is he still your starter?",
                      "about": [{"type": "player", "id": 101}], "tone": "pointed", "reply_to": None})
    good = json.dumps({"action": "ASK", "text": "Coach, Josh Allen threw 1 interception. How do you fix it?",
                       "about": [{"type": "player", "id": 101}], "tone": "neutral", "reply_to": None})
    fake = FakeLLM([bad, good])
    result = press_agents.reporter_turn(beat(), make_state(), fake)
    assert result["action"] == "ASK" and result["source"] == "AGENT" and result["retries"] == 1
    assert "threw 1 interception" in result["text"]
    assert "4 interceptions" in fake.prompts[1]
    assert "recorded: 1" in fake.prompts[1]


def test_reporter_bad_twice_drops_the_hand():
    bad = json.dumps({"action": "ASK", "text": "Coach, Josh Allen threw 4 interceptions. Is he still your starter?",
                      "about": [], "tone": "neutral", "reply_to": None})
    result = press_agents.reporter_turn(beat(), make_state(), FakeLLM([bad, bad]))
    assert result["action"] == "PASS" and result["dropped"] and result["source"] == "FALLBACK"


def test_reporter_done_after_two_passes_without_a_model_call():
    fake = FakeLLM([ask_reply()])
    result = press_agents.reporter_turn(beat(), make_state(passes_in_a_row={"beat1": 2}), fake)
    assert result["action"] == "PASS" and result["source"] == "ENGINE"
    assert fake.prompts == []


def test_question_cap_stops_the_reporter_without_a_model_call():
    fake = FakeLLM([ask_reply()])
    result = press_agents.reporter_turn(beat(), make_state(questions_asked=press_agents.MAX_QUESTIONS), fake)
    assert result["action"] == "PASS" and result["source"] == "ENGINE" and fake.prompts == []


# ------------------------------------------------------------------------------------------------ coach turn
def test_coach_prompt_has_profile_facts_neutral_demeanor_and_guidance():
    fake = FakeLLM([json.dumps({"text": "We competed and the players deserve the credit.",
                                "mood": 4, "wants_to_end": False})])
    result = press_agents.coach_turn(SUBJECT, make_state(), fake, "ANSWER")
    prompt = fake.prompts[0]
    assert "Marcus Whitfield" in prompt and "Spread" in prompt and "7-1" in prompt
    assert press_agents.NEUTRAL_COACH_LINE in prompt
    assert "Refuse injury details" in prompt
    assert '"final"' in prompt
    assert result["source"] == "AGENT" and result["mood"] == 4 and result["wants_to_end"] is False


def test_coach_personality_view_replaces_the_neutral_line():
    from personality import core
    identity = core.Identity(universe_id="mu:test", role="coach", birth_key="coach:test")
    profile = core.initialize(identity, "generated", SEASON)
    subject = dict(SUBJECT, personality_profile=profile)
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(subject, make_state(), fake, "OPENING")
    assert "YOUR PERSONALITY" in fake.prompts[0]
    assert press_agents.NEUTRAL_COACH_LINE not in fake.prompts[0]


def test_a_precomputed_personality_view_is_used():
    subject = dict(SUBJECT, personality_view={"status": "stored", "traits": ["QUOTABLE"],
                                              "sliders": {"temperament": 8, "sociability": 5,
                                                          "confidence": 5, "openness": 5,
                                                          "warmth": 5, "drive": 5}})
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(subject, make_state(), fake, "CLOSING")
    assert "volatile" in fake.prompts[0]


def test_coach_bad_number_is_retried_once():
    bad = json.dumps({"text": "We ran for 200 yards.", "mood": 3, "wants_to_end": False})
    good = json.dumps({"text": "We ran for 110 yards.", "mood": 3, "wants_to_end": False})
    fake = FakeLLM([bad, good])
    result = press_agents.coach_turn(SUBJECT, make_state(), fake, "ANSWER")
    assert result["source"] == "AGENT" and result["retries"] == 1 and "110 yards" in result["text"]
    assert "200 yards" in fake.prompts[1] and "recorded: 110" in fake.prompts[1]


def test_coach_keeps_the_passing_sentences_after_two_bad_replies():
    bad = json.dumps({"text": "We ran for 200 yards.", "mood": 3, "wants_to_end": False})
    mixed = json.dumps({"text": "We ran for 200 yards. We competed.", "mood": 4, "wants_to_end": True})
    result = press_agents.coach_turn(SUBJECT, make_state(), FakeLLM([bad, mixed]), "ANSWER")
    assert result["source"] == "FALLBACK"
    assert result["text"] == "We competed."
    assert result["wants_to_end"] is True


def test_coach_falls_back_to_the_non_answer():
    bad = json.dumps({"text": "We ran for 200 yards.", "mood": 2, "wants_to_end": False})
    result = press_agents.coach_turn(SUBJECT, make_state(), FakeLLM([bad, bad]), "CLOSING")
    assert result["source"] == "FALLBACK" and result["text"] == press_agents.COACH_NON_ANSWER


# ------------------------------------------------------------------------------------------------- coach pick
def test_coach_pick_prompt_has_hands_history_and_no_question_text():
    hands = [dict(beat(), follow_up=False, text="SECRET-DRAFTED-QUESTION"),
             national()]
    state = make_state(skip_history={"pk-beat1": {"hands": 6, "picked": 1},
                                     "pk-nat1": {"hands": 4, "picked": 2}})
    fake = FakeLLM([json.dumps({"agent_id": "beat1", "reason": "The local beat opens."})])
    result = press_agents.coach_pick(SUBJECT, hands, state, fake)
    prompt = fake.prompts[0]
    assert "Dana Reed" in prompt and "Mike Sando" in prompt
    assert "beat reporter" in prompt and "national reporter" in prompt
    assert "hands up 6, picked 1" in prompt
    assert "SECRET-DRAFTED-QUESTION" not in prompt
    assert result == {"agent_id": "beat1", "reason": "The local beat opens.", "source": "AGENT", "retries": 0}


def test_coach_views_slot_is_left_out_when_none_and_shown_when_given():
    hands = [beat(), national()]
    fake = FakeLLM([json.dumps({"agent_id": "beat1", "reason": "Beat opens."})])
    press_agents.coach_pick(SUBJECT, hands, make_state(), fake)
    assert "YOUR OWN VIEWS OF THE REPORTERS" not in fake.prompts[0]

    views = {"pk-beat1": {"trust": "warm", "note": "always fair"}}
    fake = FakeLLM([json.dumps({"agent_id": "beat1", "reason": "Beat opens."})])
    press_agents.coach_pick(SUBJECT, hands, make_state(), fake, coach_views=views)
    assert "YOUR OWN VIEWS OF THE REPORTERS" in fake.prompts[0]
    assert "always fair" in fake.prompts[0]


def test_invalid_pick_retried_once_then_fallback():
    hands = [beat(), national()]
    state = make_state(picks={"beat1": 2, "nat1": 0})
    fake = FakeLLM([json.dumps({"agent_id": "nobody", "reason": "?"}),
                    json.dumps({"agent_id": "nobody", "reason": "?"})])
    result = press_agents.coach_pick(SUBJECT, hands, state, fake)
    assert result["source"] == "FALLBACK" and result["retries"] == 1
    assert result["agent_id"] == "nat1"          # nat1 was picked least (0), and no beat is tied at 0


def test_invalid_pick_then_a_valid_retry():
    hands = [beat(), national()]
    fake = FakeLLM([json.dumps({"agent_id": "nobody", "reason": "?"}),
                    json.dumps({"agent_id": "nat1", "reason": "A national followed up."})])
    result = press_agents.coach_pick(SUBJECT, hands, make_state(), fake)
    assert result["source"] == "AGENT" and result["agent_id"] == "nat1" and result["retries"] == 1


def test_fallback_pick_prefers_the_last_askers_follow_up():
    hands = [dict(beat("beat1"), follow_up=True), dict(national(), follow_up=False)]
    state = make_state(last_asker="beat1")
    result = press_agents.fallback_pick(hands, state)
    assert result["agent_id"] == "beat1" and "follow-up" in result["reason"]


def test_fallback_pick_least_picked_then_beats_before_nationals():
    hands = [beat("beat1"), beat("beat2"), national("nat1")]
    state = make_state(picks={"beat1": 2, "beat2": 0, "nat1": 0})
    result = press_agents.fallback_pick(hands, state)
    assert result["agent_id"] == "beat2"         # tied at 0 with nat1, but a beat wins


def test_fallback_pick_ties_are_seeded_and_deterministic():
    hands = [beat("beat1"), beat("beat2")]
    state = make_state(picks={"beat1": 1, "beat2": 1})
    first = press_agents.fallback_pick(hands, state)
    second = press_agents.fallback_pick(list(reversed(hands)), state)
    assert first["agent_id"] == second["agent_id"]


def test_fallback_pick_with_no_hands():
    assert press_agents.fallback_pick([], make_state())["agent_id"] is None


# --------------------------------------------------------------------------------------------------- patience
def _patience_sheet(outcome="win", margin=7, streak=("W", 3), hot_seat=None):
    sheet = make_sheet()
    team = sheet["teams"][0]
    team["streak"] = {"type": streak[0], "count": streak[1]}
    team["coach"]["hot_seat"] = hot_seat
    if outcome == "win":
        sheet["game"]["final"] = {"home": 24, "away": 24 - margin}
    elif outcome == "loss":
        sheet["game"]["final"] = {"home": 24 - margin, "away": 24}
    else:
        sheet["game"]["final"] = {"home": 20, "away": 20}
    return sheet


def test_patience_by_result():
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("win")) == 15
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("loss", margin=7)) == 14
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("tie")) == 14
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("loss", margin=17)) == 13


def test_patience_losing_streak_beyond_two_and_hot_seat():
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("loss", margin=7, streak=("L", 4))) == 12
    hot = {"line": "Hot seat: score 0.81, retained", "fired": False}
    assert press_agents.patience_budget(SUBJECT, _patience_sheet("win", hot_seat=hot)) == 13


def test_patience_temperament_only_when_a_personality_exists():
    sheet = _patience_sheet("win")
    assert press_agents.patience_budget(SUBJECT, sheet) == 15
    assert press_agents.patience_budget(dict(SUBJECT, temperament=8), sheet) == 17
    assert press_agents.patience_budget(dict(SUBJECT, temperament=2), sheet) == 13


def test_patience_is_clamped():
    sheet = _patience_sheet("loss", margin=17, streak=("L", 12),
                            hot_seat={"line": "Hot seat: 0.95, retained", "fired": False})
    assert press_agents.patience_budget(dict(SUBJECT, temperament=0), sheet) == press_agents.MIN_PATIENCE
    assert press_agents.patience_budget(dict(SUBJECT, temperament=10), _patience_sheet("win")) \
        <= press_agents.MAX_PATIENCE


def test_question_cost():
    assert press_agents.question_cost("neutral") == 1
    assert press_agents.question_cost("light") == 1
    assert press_agents.question_cost("pointed") == 2
    assert press_agents.question_cost("neutral", repeated=True) == 2
    assert press_agents.question_cost("pointed", repeated=True) == 2


def test_end_conditions():
    assert press_agents.end_condition(make_state(patience={"budget": 14, "spent": 14})) == "PATIENCE"
    assert press_agents.end_condition(make_state(patience={"budget": 14, "spent": 11},
                                                 wants_to_end=True)) == "SUBJECT_ENDED"
    assert press_agents.end_condition(make_state(attendees=["a", "b"], done=["a", "b"])) == "RAN_OUT"
    assert press_agents.end_condition(make_state(questions_asked=press_agents.MAX_QUESTIONS,
                                                 patience={"budget": 14, "spent": 2})) == "CAP"
    assert press_agents.end_condition(make_state()) is None
    # a user-controlled subject has no patience budget, so patience never ends it
    assert press_agents.end_condition(make_state(patience=None, controller="USER")) is None


# --------------------------------------------------------------------------------------------- judgments
def make_conference(status="CLOSED", **overrides):
    turns = [
        {"turn_id": 1, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "Coach, Josh Allen threw 1 interception. How do you get him back on track?"},
        {"turn_id": 2, "speaker": "SUBJECT", "kind": "ANSWER",
         "text": "We'll coach him through it.", "reply_to": 1},
        {"turn_id": 3, "speaker": "REPORTER", "agent_id": "beat2", "kind": "QUESTION",
         "text": "How did the line hold up?"},
        {"turn_id": 4, "speaker": "SUBJECT", "kind": "NO_COMMENT", "text": "", "reply_to": 3},
    ]
    conference = {
        "conference_id": CONFERENCE_ID, "status": status, "season": SEASON, "week": WEEK,
        "subject": dict(SUBJECT), "team_key": "team:1", "sheet": make_sheet(),
        "turns": turns,
        "attendees": {
            "beat1": {"display_name": "Dana Reed", "hands": 4, "picked": 1},
            "beat2": {"display_name": "Sam Cole", "hands": 2, "picked": 2},
        },
        "hand_rounds": {"beat1": [1, 2, 3, 4], "beat2": [2, 3]},
        "skip_history": {"pk-beat1": {"hands": 6, "picked": 1}},
        "memory_blocks": {"beat1": "MY-PRESS-MEMORY"},
        "universe_id": "mu:test",
    }
    conference.update(overrides)
    return conference


def valid_judgment(turn_id=2, treatment_kind="recognition"):
    return {
        "exchanges": [{"turn_id": turn_id, "relationship_kind": "support", "outcome": "positive",
                       "significance": "routine", "reason": "He gave me a real answer."}],
        "treatment": {"treatment_kind": treatment_kind, "outcome": "positive",
                      "significance": "routine", "reason": "He picked me once."},
        "memory": "I asked about Josh Allen and the coach answered.",
    }


def test_judgment_prompt_holds_exchanges_treatment_and_history():
    fake = FakeLLM([json.dumps(valid_judgment())])
    result = press_agents.reporter_judgment(beat(), make_conference(), fake)
    prompt = fake.prompts[0]
    assert "MY-PRESS-MEMORY" in prompt
    assert "You asked" in prompt and "He answered" in prompt
    assert "the coach picked you 1 time" in prompt
    assert "hands up 6, picked 1" in prompt
    assert result["source"] == "AGENT" and result["exchanges"][0]["turn_id"] == 2


def test_declined_judgment_prompt_says_the_coach_did_not_show():
    fake = FakeLLM([json.dumps({
        "exchanges": [], "treatment": {"treatment_kind": "dismissal", "outcome": "negative",
                                       "significance": "meaningful", "reason": "He stood us up."},
        "memory": "The coach did not show."})])
    result = press_agents.reporter_judgment(beat(), make_conference(status="DECLINED"), fake)
    assert "did not take questions" in fake.prompts[0]
    assert result["treatment"]["treatment_kind"] == "dismissal"


def test_bad_judgment_json_retried_once_then_neutral():
    result = press_agents.reporter_judgment(beat(), make_conference(), FakeLLM(["not json", "still not json"]))
    assert result["source"] == "FALLBACK" and result["retries"] == 1
    assert result["exchanges"] == [] and result["treatment"] is None
    assert result["memory"]


def test_bad_judgment_retried_then_valid():
    fake = FakeLLM(["not json", json.dumps(valid_judgment())])
    result = press_agents.reporter_judgment(beat(), make_conference(), fake)
    assert result["source"] == "AGENT" and result["retries"] == 1
    assert result["exchanges"][0]["turn_id"] == 2


def test_judgment_foreign_turn_ids_are_dropped():
    raw = valid_judgment(turn_id=4)          # beat2's answer, not beat1's
    result = press_agents.validate_judgment(raw, beat(), make_conference())
    assert result["exchanges"] == []
    assert result["source"] == "AGENT"


def test_no_comment_can_never_be_positive():
    raw = {"exchanges": [{"turn_id": 4, "relationship_kind": "conflict", "outcome": "positive",
                          "significance": "routine", "reason": "He answered me."}],
           "treatment": None, "memory": "He said nothing."}
    result = press_agents.validate_judgment(raw, beat("beat2"), make_conference())
    assert result["exchanges"][0]["outcome"] == "mixed"


def test_recognition_needs_a_pick_and_dismissal_needs_a_skip():
    attendee = beat("beat3", display_name="Alex Kim")
    conference = make_conference(attendees={"beat3": {"display_name": "Alex Kim", "hands": 3, "picked": 0}})
    recognition = press_agents.validate_judgment(valid_judgment(treatment_kind="recognition"), attendee, conference)
    assert recognition["treatment"] is None
    dismissal = press_agents.validate_judgment(
        {**valid_judgment(treatment_kind="dismissal"),
         "treatment": {"treatment_kind": "dismissal", "outcome": "negative",
                       "significance": "routine", "reason": "He kept skipping me."}},
        attendee, conference)
    assert dismissal["treatment"]["treatment_kind"] == "dismissal"


def test_declined_presser_allows_only_dismissal_or_disrespect():
    conference = make_conference(status="DECLINED")
    recognition = press_agents.validate_judgment(valid_judgment(treatment_kind="recognition"),
                                                 beat(), conference)
    assert recognition["treatment"] is None
    dismissal = press_agents.validate_judgment(
        {**valid_judgment(), "treatment": {"treatment_kind": "dismissal", "outcome": "negative",
                                           "significance": "meaningful", "reason": "He did not show."}},
        beat(), conference)
    assert dismissal["treatment"]["treatment_kind"] == "dismissal"


def test_a_memory_with_an_invented_number_is_replaced():
    raw = dict(valid_judgment())
    raw["memory"] = "I asked about Josh Allen after he threw 4 interceptions in the win."
    result = press_agents.validate_judgment(raw, beat(), make_conference())
    assert "4 interceptions" not in result["memory"]
    assert result["memory"].startswith("I was at Coach")


def test_a_reason_over_thirty_words_drops_the_exchange():
    raw = dict(valid_judgment())
    raw["exchanges"] = [dict(raw["exchanges"][0], reason=" ".join(["word"] * 31))]
    result = press_agents.validate_judgment(raw, beat(), make_conference())
    assert result["exchanges"] == []


def test_invalid_enum_becomes_the_neutral_appraisal():
    raw = dict(valid_judgment())
    raw["exchanges"] = [dict(raw["exchanges"][0], relationship_kind="romance")]
    result = press_agents.validate_judgment(raw, beat(), make_conference())
    assert result["source"] == "FALLBACK" and result["exchanges"] == []


# ------------------------------------------------------------------------------------------------ events
def test_judgment_events_build_relationships_envelopes():
    conference = make_conference()
    appraisal = {
        "exchanges": [{"turn_id": 2, "relationship_kind": "support", "outcome": "positive",
                       "significance": "routine", "reason": "He gave me a real answer."}],
        "treatment": {"treatment_kind": "recognition", "outcome": "positive",
                      "significance": "routine", "reason": "He picked me once."},
        "memory": "He answered.",
    }
    events = press_agents.judgment_events(conference, beat(), appraisal, "mu:test")
    assert [event["kind"] for event in events] == ["meaningful_interaction", "treatment"]

    exchange, treatment = events
    assert exchange["source_event_id"] == f"press:{CONFERENCE_ID}:turn:2"
    assert treatment["source_event_id"] == f"press:{CONFERENCE_ID}:treatment:beat1"
    assert exchange["source_kind"] == "press_conference"
    assert exchange["occurred_at"] == {"season": SEASON, "tick": WEEK}
    assert exchange["source_refs"] == [{"namespace": "press_turns", "key": "2"}]
    assert treatment["source_refs"] == [{"namespace": "press_conferences", "key": str(CONFERENCE_ID)}]

    # one-way: the reporter is the subject, the coach is the target and the actor
    assert exchange["subject"]["role"] == "writer" and exchange["subject"]["persona_id"] == "persona-beat1"
    assert exchange["target"]["role"] == "coach" and exchange["actor"] == exchange["target"]
    assert exchange["subject"]["persona_id"] != exchange["target"]["persona_id"]
    assert exchange["attribution"]["responsible"] == [exchange["target"]]

    assert exchange["payload"]["opportunity_ref"] == f"press:{CONFERENCE_ID}:turn:2"
    assert exchange["payload"]["reason"] == "He gave me a real answer."
    assert treatment["payload"]["team_key"] == "team:1"
    assert treatment["payload"]["treatment_kind"] == "recognition"
    assert treatment["payload"]["outcome_refs"] == [
        f"press_hands:{CONFERENCE_ID}:1", f"press_hands:{CONFERENCE_ID}:2",
        f"press_hands:{CONFERENCE_ID}:3", f"press_hands:{CONFERENCE_ID}:4",
    ]

    # the envelopes satisfy the canonical relationships contract
    registry = {"team:1": {"abbr": "BUF"}}
    for event in events:
        assert rev.validate_event(event, team_registry=registry)["kind"] == event["kind"]


def test_declined_judgment_uses_the_one_per_occurrence_source_id():
    conference = make_conference(status="DECLINED")
    appraisal = {"exchanges": [], "treatment": {"treatment_kind": "dismissal", "outcome": "negative",
                                               "significance": "meaningful", "reason": "He did not show."},
                 "memory": "He did not show."}
    events = press_agents.judgment_events(conference, beat(), appraisal, "mu:test")
    assert len(events) == 1
    assert events[0]["source_event_id"] == f"press:{CONFERENCE_ID}:declined"
    assert events[0]["kind"] == "treatment"
    assert rev.validate_event(events[0], team_registry={"team:1": {}})


def test_events_need_persona_ids():
    conference = make_conference()
    attendee = beat("beat1", persona_id=None, person_key=None)
    # falls back to the agent id, so an event is still built
    events = press_agents.judgment_events(conference, attendee, {"exchanges": [], "treatment": None}, "mu:test")
    assert events == []
    conference["subject"] = dict(SUBJECT, persona_id=None)
    events = press_agents.judgment_events(conference, beat(), {
        "exchanges": [{"turn_id": 2, "relationship_kind": "support", "outcome": "positive",
                       "significance": "routine", "reason": "fine"}], "treatment": None}, "mu:test")
    assert events == []


# -------------------------------------------------------------------------------------------- skip history
class FakeHistoryCursor:
    def __init__(self, exists=True, row=(6, 2, 3)):
        self.exists = exists
        self.row = row
        self._rows = []

    def execute(self, sql, params=None):
        if "to_regclass" in sql:
            self._rows = [(self.exists,)]
        else:
            self._rows = [self.row]

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_skip_history_counts_hands_and_picks():
    result = press_agents.skip_history(FakeHistoryCursor(row=(6, 2, 3)), "pk-beat1", 9, SEASON)
    assert result == {"hands": 6, "picked": 2, "skipped": 4, "pressers": 3}


def test_skip_history_without_the_tables_is_zero():
    assert press_agents.skip_history(FakeHistoryCursor(exists=False), "pk-beat1", 9, SEASON) == \
        {"hands": 0, "picked": 0, "skipped": 0, "pressers": 0}
    assert press_agents.skip_history(None, "pk-beat1", 9, SEASON) == \
        {"hands": 0, "picked": 0, "skipped": 0, "pressers": 0}


# ---------------------------------------------------------------------------------- U1 corpus targets
def test_constants_are_set_from_the_u1_corpus():
    path = os.path.join(os.path.dirname(press_agents.__file__), "config", "press_corpus_stats.json")
    with open(path, encoding="utf-8") as handle:
        stats = json.load(handle)
    per_presser = stats["overall"]["questions_per_presser"]
    assert press_agents.BASE_PATIENCE > per_presser["median"]
    assert press_agents.MAX_QUESTIONS >= per_presser["p90"]
    assert press_agents.MAX_QUESTIONS <= per_presser["max"]
    assert 0.05 <= stats["overall"]["follow_up_rate"] <= 0.20
    assert press_agents.MAX_FOLLOW_UPS_IN_A_ROW == 2
    assert press_agents.MIN_PATIENCE <= press_agents.BASE_PATIENCE <= press_agents.MAX_PATIENCE


def test_only_a_coach_under_real_pressure_is_on_the_hot_seat():
    """`coach_hot_seat` writes a row for all 32 teams each offseason with fired=false, so 'a retained row exists'
    flagged every returning coach and docked him patience."""
    retained_champ = {"score": -1.0, "fired": False, "line": "Hot seat: score -1.00, retained"}
    under_pressure = {"score": 0.6, "fired": False, "line": "Hot seat: score 0.60, retained"}
    assert press_agents._hot_seat_for({"hot_seat": retained_champ}, {}) is False
    assert press_agents._hot_seat_for({"hot_seat": under_pressure}, {}) is True
    assert press_agents._hot_seat_for({"hot_seat": {"score": 0.9, "fired": True}}, {}) is False
    assert press_agents._hot_seat_for({"hot_seat": True}, {}) is True            # a caller that already decided
    assert press_agents._hot_seat_for({}, {}) is False
    assert press_agents._hot_seat_for({}, {"coach": {"hot_seat": retained_champ}}) is False


# ------------------------------------------------------------------------------- coach voice (U2, plan §2.3)
def coach_reply(text, mood=3, wants_to_end=False):
    return {"text": text, "mood": mood, "wants_to_end": wants_to_end}


def test_coach_guidance_does_not_teach_a_stock_phrase():
    guidance = press_agents.COACH_GUIDANCE.lower()
    for phrase in press_agents.COACH_ECHO_PHRASES:
        assert phrase not in guidance
    assert "Take blame rarely and briefly" in press_agents.COACH_GUIDANCE
    assert "Sound like a person, not a statement" in press_agents.COACH_GUIDANCE
    assert "first name only" in press_agents.COACH_GUIDANCE


def test_coach_non_answer_carries_no_stock_phrase_either():
    """The fallback line is what JR hears when the model fails twice, so it must not teach the phrase back."""
    non_answer = press_agents.COACH_NON_ANSWER.lower()
    for phrase in press_agents.COACH_ECHO_PHRASES:
        assert phrase not in non_answer
    assert "tape" not in non_answer and "film" not in non_answer


def test_coach_opening_task_asks_for_a_correction_not_something_to_look_at():
    opening = press_agents.COACH_TASKS["OPENING"]
    assert "look at" not in opening.lower()
    assert "the one correction you will make this week" in opening


def test_a_first_use_of_an_echo_phrase_is_accepted():
    state = make_state(transcript=[
        {"turn_id": 1, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "Coach, is that loss on you? That's on me is a line we hear a lot."},
    ])
    reply, problems = press_agents._validate_coach_reply(
        coach_reply("That's on me. We competed."), SUBJECT, state)
    assert problems == []
    assert reply["text"] == "That's on me. We competed."


def test_a_second_use_of_the_same_phrase_in_one_presser_is_flagged():
    state = make_state(transcript=[
        {"turn_id": 1, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "How do you explain the fourth quarter?"},
        {"turn_id": 2, "speaker": "SUBJECT", "agent_id": "coach", "kind": "ANSWER",
         "text": "That's on me. We competed."},
    ])
    _, problems = press_agents._validate_coach_reply(
        coach_reply("That\u2019s on me again. We will get back to work."), SUBJECT, state)
    assert len(problems) == 1
    assert '"that\'s on me"' in problems[0]
    assert "already said in this press conference" in problems[0]


def test_a_phrase_not_on_the_echo_list_is_never_flagged():
    line = "We have to execute better in the red zone."
    state = make_state(transcript=[
        {"turn_id": 1, "speaker": "SUBJECT", "agent_id": "coach", "kind": "ANSWER", "text": line},
    ])
    _, problems = press_agents._validate_coach_reply(coach_reply(line), SUBJECT, state)
    assert problems == []


def test_coach_word_limit_problem_still_reported():
    long_text = "We competed and executed. " * 40
    _, problems = press_agents._validate_coach_reply(coach_reply(long_text), SUBJECT, make_state())
    assert any(f"the limit is {press_agents.MAX_COACH_WORDS}" in problem for problem in problems)


def test_coach_fact_not_on_the_sheet_still_reported():
    _, problems = press_agents._validate_coach_reply(coach_reply("We ran for 200 yards."), SUBJECT,
                                                     make_state())
    assert any("200 yards" in problem for problem in problems)


def test_coach_bad_json_still_reports_shape_problems():
    _, problems = press_agents._validate_coach_reply("not a dict", SUBJECT, make_state())
    assert problems == ["The reply was not a JSON object."]


def test_coach_fallback_drops_repeated_echo_sentences():
    state = make_state(transcript=[
        {"turn_id": 1, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION", "text": "What happened?"},
        {"turn_id": 2, "speaker": "SUBJECT", "agent_id": "coach", "kind": "ANSWER",
         "text": "That's on me. We competed."},
        {"turn_id": 3, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION", "text": "And the red zone?"},
    ])
    mixed = json.dumps({"text": "That's on me again. We have to finish drives.", "mood": 3, "wants_to_end": False})
    fake = FakeLLM([mixed, mixed])
    result = press_agents.coach_turn(SUBJECT, state, fake, "ANSWER")
    assert result["source"] == "FALLBACK"
    assert result["retries"] == 1
    assert result["text"] == "We have to finish drives."

    only_echo = json.dumps({"text": "That's on me again.", "mood": 3, "wants_to_end": False})
    result_all_echo = press_agents.coach_turn(SUBJECT, state, FakeLLM([only_echo, only_echo]), "ANSWER")
    assert result_all_echo["source"] == "FALLBACK"
    assert result_all_echo["retries"] == 1
    assert result_all_echo["text"] == press_agents.COACH_NON_ANSWER


# ---- coach opener and stat-line check (VOICE_OPENER_AND_ENDING_PLAN §2) -------------------------------
def _opening_state(sheet=None):
    sheet = sheet or {"game": {"final": {"home": 24, "away": 17}}, "teams": [{"abbr": "CAR", "home": True}],
                      "script": {"storyline": "Close at halftime, the home side won the second half 17-3",
                                 "halftime": "10-7", "largest_lead": {"CAR": 7, "ATL": 2},
                                 "lead_changes": 3, "key_moments": ["Q3 CAR: CAR TOUCHDOWN"],
                                 "winning_score": "Q4 1:12: CAR FIELD GOAL"}}
    return {"sheet": sheet, "subject": {"name": "Dave Canales", "team_id": 1}, "transcript": [], "mood": 3}


def test_the_opener_asks_for_the_story_not_the_stat_sheet():
    opening = press_agents.COACH_TASKS["OPENING"].lower()
    assert "players who stood out" not in opening
    assert "how the game turned" in opening
    assert "box score" in opening


def test_the_opener_has_a_longer_budget_than_an_answer():
    assert press_agents.OPENING_MAX_WORDS > press_agents.MAX_COACH_WORDS
    long = " ".join(["word"] * (press_agents.MAX_COACH_WORDS + 20))
    _, opening_problems = press_agents._validate_coach_reply(
        {"text": long, "mood": 3, "wants_to_end": False}, {"name": "Dave Canales"},
        _opening_state(), "OPENING")
    _, answer_problems = press_agents._validate_coach_reply(
        {"text": long, "mood": 3, "wants_to_end": False}, {"name": "Dave Canales"},
        _opening_state(), "ANSWER")
    assert not any("limit" in p for p in opening_problems)
    assert any("limit" in p for p in answer_problems)


def test_only_the_opening_prompt_carries_the_game_script():
    state = _opening_state()
    subject = state["subject"]
    assert "HOW THE GAME TURNED" in press_agents._coach_prompt(subject, state, "OPENING")
    assert "HOW THE GAME TURNED" not in press_agents._coach_prompt(subject, state, "ANSWER")


def test_a_stat_recital_reads_like_a_box_score_but_two_numbers_do_not():
    assert press_agents._statline_problems("He had 98 yards, 9 catches and 2 touchdowns."), "four stats must flag"
    assert press_agents._statline_problems("He had 98 yards and a score.") == []
    assert press_agents._statline_problems("We lost. That is on us.") == []



def test_the_opener_fallback_is_not_trimmed_to_an_answers_length():
    state = _opening_state()
    long = ". ".join(["We have to start faster than that"] * 60) + "."
    out = press_agents._passing_sentences(long, {"name": "Dave Canales"}, state,
                                          press_agents.OPENING_MAX_WORDS)
    assert len(out.split()) > press_agents.MAX_COACH_WORDS
    assert len(out.split()) <= press_agents.OPENING_MAX_WORDS
    assert out.endswith(".")


def test_opening_budget_is_pinned_at_240():
    """D23: OPENING_MAX_WORDS is pinned at 240."""
    assert press_agents.OPENING_MAX_WORDS == 240
    exact = " ".join(["word"] * 240)
    over = " ".join(["word"] * 241)
    _, exact_problems = press_agents._validate_coach_reply(
        coach_reply(exact), {"name": "Dave Canales"}, _opening_state(), "OPENING")
    _, over_problems = press_agents._validate_coach_reply(
        coach_reply(over), {"name": "Dave Canales"}, _opening_state(), "OPENING")
    assert exact_problems == []
    assert any("the limit is 240" in p for p in over_problems)


def test_fallback_trims_to_last_whole_sentence_for_opening_answer_and_closing():
    """D25: over-budget fallback keeps whole sentences up to the cap, never cutting mid-sentence."""
    sentence_18 = " ".join(["We stayed together through every snap"] * 3) + "."
    assert len(sentence_18.split()) == 18
    opener_270 = " ".join([sentence_18] * 15)
    opener_payload = json.dumps({"text": opener_270, "mood": 3, "wants_to_end": False})
    opener_res = press_agents.coach_turn(
        {"name": "Dave Canales"}, _opening_state(), FakeLLM([opener_payload, opener_payload]), "OPENING")
    assert opener_res["source"] == "FALLBACK"
    assert opener_res["retries"] == 1
    assert len(opener_res["text"].split()) == 234
    assert opener_res["text"].endswith(".")

    sentence_12 = " ".join(["We have to execute better"] * 2) + " right here."
    assert len(sentence_12.split()) == 12
    answer_180 = " ".join([sentence_12] * 15)
    answer_payload = json.dumps({"text": answer_180, "mood": 3, "wants_to_end": False})
    for kind in ("ANSWER", "CLOSING"):
        res = press_agents.coach_turn(
            SUBJECT, make_state(), FakeLLM([answer_payload, answer_payload]), kind)
        assert res["source"] == "FALLBACK"
        assert len(res["text"].split()) == 120
        assert res["text"].endswith(".")

    single_runon = " ".join(["word"] * 130) + "."
    runon_payload = json.dumps({"text": single_runon, "mood": 3, "wants_to_end": False})
    runon_res = press_agents.coach_turn(
        SUBJECT, make_state(), FakeLLM([runon_payload, runon_payload]), "ANSWER")
    assert runon_res["source"] == "FALLBACK"
    assert runon_res["text"] == press_agents.COACH_NON_ANSWER


def test_coach_turn_wiring_and_statline_mutants():
    """M-3: 200-word OPENING succeeds without retry; 300-word fallback stays in (120, 240]; 3-stat flags."""
    clean_200 = " ".join(["We competed hard all night."] * 40)
    assert len(clean_200.split()) == 200
    fake_ok = FakeLLM([json.dumps({"text": clean_200, "mood": 4, "wants_to_end": False})])
    ok_res = press_agents.coach_turn({"name": "Dave Canales"}, _opening_state(), fake_ok, "OPENING")
    assert ok_res["source"] == "AGENT" and ok_res["retries"] == 0

    sentence_15 = " ".join(["We stayed together on every drive"] * 2) + " right out there."
    assert len(sentence_15.split()) == 15
    over_300 = json.dumps({"text": " ".join([sentence_15] * 20), "mood": 3, "wants_to_end": False})
    fb_res = press_agents.coach_turn(
        {"name": "Dave Canales"}, _opening_state(), FakeLLM([over_300, over_300]), "OPENING")
    assert fb_res["source"] == "FALLBACK"
    assert press_agents.MAX_COACH_WORDS < len(fb_res["text"].split()) <= press_agents.OPENING_MAX_WORDS
    assert fb_res["text"].endswith(".")

    _, problems = press_agents._validate_coach_reply(
        coach_reply("He had 98 yards, 9 catches and 2 touchdowns."), SUBJECT, make_state(), "ANSWER")
    assert any("box score" in p for p in problems)


def test_coach_prompt_carries_spoken_rule_in_rules():
    """D28: the coach prompt's RULES section carries engines.spoken.SPOKEN_RULE."""
    from engines.spoken import SPOKEN_RULE
    for kind in ("OPENING", "ANSWER", "CLOSING"):
        prompt = press_agents._coach_prompt(SUBJECT, make_state(), kind)
        _, _, rules_part = prompt.partition("\n\nRULES:")
        assert SPOKEN_RULE in rules_part, f"missing SPOKEN_RULE in {kind} RULES"
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(), fake, "ANSWER")
    assert SPOKEN_RULE in fake.prompts[0].partition("\n\nRULES:")[2]


# ------------------------------------------------------------------- U3: the coach remembers his own pressers
MEMORY = {
    "quotes": [{"week": 5, "text": "We won that one 31-17 and the front seven set the tone."},
               {"week": 4, "text": "The run defence has to be better."}],
    "dodged": ["Coach, is your quarterback healthy?"],
}


def test_the_answer_prompt_carries_the_coachs_own_last_pressers():
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(memory=MEMORY), fake, "ANSWER")
    prompt = fake.prompts[0]
    assert "YOUR LAST PRESSERS" in prompt and "use them only if they fit" in prompt
    assert "Week 5" in prompt and "31-17" in prompt
    assert "is your quarterback healthy" in prompt


def test_the_answer_prompt_omits_the_memory_when_there_is_none():
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(), fake, "ANSWER")
    assert "YOUR LAST PRESSERS" not in fake.prompts[0]
    fake = FakeLLM([json.dumps({"text": "We competed.", "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(memory={"quotes": [], "dodged": []}), fake, "ANSWER")
    assert "YOUR LAST PRESSERS" not in fake.prompts[0]


def test_the_opening_prompt_keeps_the_game_script_and_never_carries_the_memory():
    sheet = make_sheet()
    sheet["script"] = {"storyline": "Two fourth-quarter stops decided it.", "lead_changes": 5}
    fake = FakeLLM([json.dumps({"text": "We competed and the players deserve the credit.",
                                "mood": 3, "wants_to_end": False})])
    press_agents.coach_turn(SUBJECT, make_state(sheet=sheet, memory=MEMORY), fake, "OPENING")
    prompt = fake.prompts[0]
    assert "HOW THE GAME TURNED" in prompt
    assert "YOUR LAST PRESSERS" not in prompt


def test_a_callback_quoting_a_remembered_score_passes_the_gate():
    state = make_state(memory=MEMORY)
    raw = {"text": "We won that one 31-17 and we did not flinch.", "mood": 3, "wants_to_end": False}
    _reply, problems = press_agents._validate_coach_reply(raw, SUBJECT, state, "ANSWER")
    assert problems == []
    # The memory keys are derived, never written into the state's own sheet.
    assert ["last_presser", "number_1", 31] not in state["sheet"]["numbers"]


def test_the_facts_block_excludes_remembered_numbers_and_memory_quotes():
    """D20 / M-1703 F-1: THE FACTS renders this week's sheet only; memory stays in YOUR LAST PRESSERS + gate."""
    state = make_state(memory=MEMORY)
    coach_prompt = press_agents._coach_prompt(SUBJECT, state, "ANSWER")
    coach_facts = coach_prompt.split("THE FACTS (the only numbers")[1].split("THE TRANSCRIPT SO FAR")[0]
    assert "last_presser" not in coach_facts
    assert '"memory"' not in coach_facts
    assert "front seven set the tone" not in coach_facts
    assert "YOUR LAST PRESSERS" in coach_prompt and "31-17" in coach_prompt
    assert press_agents.press_facts.check_line(
        "Last week I said we won 31-17.", press_agents._sheet(state), SUBJECT["name"]) == []

    reporter_prompt = press_agents._reporter_prompt(beat(), state)
    reporter_facts = reporter_prompt.split("THE FACTS (the only numbers")[1].split("THE TRANSCRIPT SO FAR")[0]
    assert "last_presser" not in reporter_facts
    assert '"memory"' not in reporter_facts
    assert "front seven set the tone" not in reporter_facts


def test_an_invented_score_still_fails_the_gate():
    state = make_state(memory=MEMORY)
    raw = {"text": "We won that one 31-14 and we did not flinch.", "mood": 3, "wants_to_end": False}
    _reply, problems = press_agents._validate_coach_reply(raw, SUBJECT, state, "ANSWER")
    assert any("31-14" in problem for problem in problems), problems


def test_off_record_memory_quote_is_labelled_and_excluded_from_the_facts():
    """D30: an off-the-record quote stays in memory, is labelled as off the record, and stays out of THE FACTS.

    JR 2026-11-17 (M-1828, audit-c1 MED-1): he may not repeat or refer to it on the record either, so the block
    carries the rule and the gate refuses an on-record callback that only the off-record quote supports."""
    memory = {
        "quotes": [
            {"week": 5, "text": "We won that one 31-17 and the front seven set the tone.", "off_record": False},
            {"week": 4, "text": "We ran for 138 yards and the backup quarterback struggled.", "off_record": True},
        ],
        "dodged": [],
    }
    state = make_state(memory=memory)
    coach_prompt = press_agents._coach_prompt(SUBJECT, state, "ANSWER")
    assert "YOUR LAST PRESSERS" in coach_prompt
    assert '- Week 5: you said "We won that one 31-17 and the front seven set the tone."' in coach_prompt
    assert ('- Week 4: you said (off the record) '
            '"We ran for 138 yards and the backup quarterback struggled."') in coach_prompt

    coach_facts = coach_prompt.split("THE FACTS (the only numbers")[1].split("THE TRANSCRIPT SO FAR")[0]
    assert "last_presser" not in coach_facts
    assert '"memory"' not in coach_facts
    assert "138" not in coach_facts
    assert "backup quarterback struggled" not in coach_facts

    reporter_prompt = press_agents._reporter_prompt(beat(), state)
    reporter_facts = reporter_prompt.split("THE FACTS (the only numbers")[1].split("THE TRANSCRIPT SO FAR")[0]
    assert "last_presser" not in reporter_facts
    assert '"memory"' not in reporter_facts
    assert "138" not in reporter_facts
    assert "backup quarterback struggled" not in reporter_facts

    # the rule JR added to D30 rides in the same block, right under the labelled quote
    assert ("- anything marked off the record stays between us: never repeat or refer to it in public, "
            "and do not use its numbers or names as your own") in coach_prompt
    # and the gate now refuses the callback: an off-record remark supports no on-record number (JR 2026-11-17)
    issues = press_agents.press_facts.check_line(
        "Last week I said we ran for 138 yards.", press_agents._sheet(state), SUBJECT["name"])
    assert [i["kind"] for i in issues] == ["NUMBER"] and issues[0]["claim"] == "138 yards", issues
    # the on-record quote in the same memory still answers
    assert press_agents.press_facts.check_line(
        "Last week I said we won 31-17.", press_agents._sheet(state), SUBJECT["name"]) == []
    assert press_agents.press_facts.check_line(
        "We ran for 138 yards today.", press_agents._sheet(state), SUBJECT["name"])


# ------------------------------------------------------------------------------------- T-17 (M-5374) ---

def _fallback_events(out):
    return [json.loads(line[len("[fallback] "):]) for line in out.splitlines()
            if line.startswith("[fallback] ")]


class SleepingLLM:
    """A fake model that answers with `reply` after `delay` seconds (and records every prompt)."""

    def __init__(self, reply, delay):
        self.reply, self.delay, self.prompts = reply, delay, []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        time.sleep(self.delay)
        return self.reply


class RaisingLLM:
    def __init__(self):
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        raise RuntimeError("go allowance exhausted")


def test_press_llm_timeout_env_defaults_and_clamps(monkeypatch, capsys):
    monkeypatch.delenv("MU_PRESS_LLM_TIMEOUT_S", raising=False)
    assert press_agents.PRESS_LLM_TIMEOUT_S == 10.0
    assert press_agents.press_llm_timeout_seconds() == 10.0
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "0.25")
    assert press_agents.press_llm_timeout_seconds() == 0.25
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "500")
    assert press_agents.press_llm_timeout_seconds() == 120.0
    for bad in ("abc", "0", "-1", "nan", "inf"):
        monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", bad)
        assert press_agents.press_llm_timeout_seconds() == 10.0, bad
    assert "ignoring MU_PRESS_LLM_TIMEOUT_S" in capsys.readouterr().out


def test_coach_opening_timeout_falls_back_without_retry(monkeypatch, capsys):
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "0.05")
    llm = SleepingLLM(json.dumps({"text": "We came to play.", "mood": 3, "wants_to_end": False}), 0.4)
    started = time.monotonic()
    result = press_agents.coach_turn(SUBJECT, make_state(), llm, "OPENING")
    assert time.monotonic() - started < 0.35
    assert result["source"] == "FALLBACK" and result["text"] == press_agents.COACH_NON_ANSWER
    assert result["retries"] == 0 and len(llm.prompts) == 1
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "press_agents" and event["kind"] == "OPENING"
    assert event["reason"] == "model timed out" and event["placeholder_opening"] is True
    assert event["retries"] == 0 and event["model_attempted"] is True


def test_reporter_timeout_drops_the_hand_as_fallback(monkeypatch, capsys):
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "0.05")
    llm = SleepingLLM(ask_reply(), 0.4)
    result = press_agents.reporter_turn(beat(), make_state(), llm)
    assert result["action"] == "PASS" and result["dropped"] and result["source"] == "FALLBACK"
    assert result["retries"] == 0 and "timed out" in result["problem"]
    assert len(llm.prompts) == 1
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "press_agents" and event["kind"] == "REPORTER"
    assert event["reason"] == "model timed out" and event["placeholder_opening"] is False


def test_coach_pick_empty_hands_records_one_event_without_a_model(capsys):
    """M-5473 LOW: the empty-hands FALLBACK is recorded as one PICK telemetry event, model_attempted false."""
    from engines import fallback_telemetry
    fallback_telemetry.reset()
    calls = []

    def llm(prompt):
        calls.append(prompt)
        raise AssertionError("no model call when no hands are raised")

    result = press_agents.coach_pick(SUBJECT, [], make_state(), llm)
    assert result == {"agent_id": None, "reason": "No hands were raised.", "source": "FALLBACK"}
    assert calls == []
    events = _fallback_events(capsys.readouterr().out)
    assert len(events) == 1
    event = events[0]
    assert event["site"] == "press_agents" and event["kind"] == "PICK" and event["role"] == "coach_pick"
    assert event["model_attempted"] is False and event["retries"] == 0
    assert event["reason"] == "no hands raised"
    snap = fallback_telemetry.snapshot()
    assert snap["press_agents"]["template"] == 1 and snap["press_agents"]["model_attempted"] == 0


def test_coach_pick_timeout_uses_fallback_pick(monkeypatch, capsys):
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "0.05")
    hands = [beat(), national()]
    state = make_state(picks={"beat1": 2, "nat1": 0})
    llm = SleepingLLM(json.dumps({"agent_id": "beat1", "reason": "The local beat opens."}), 0.4)
    result = press_agents.coach_pick(SUBJECT, hands, state, llm)
    assert result["source"] == "FALLBACK" and result["agent_id"] == "nat1"
    assert result["retries"] == 0 and "timed out" in result["problem"]
    assert len(llm.prompts) == 1
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "press_agents" and event["kind"] == "PICK"
    assert event["reason"] == "model timed out"


def test_reporter_judgment_timeout_returns_neutral_fallback(monkeypatch, capsys):
    monkeypatch.setenv("MU_PRESS_LLM_TIMEOUT_S", "0.05")
    llm = SleepingLLM(json.dumps({"exchanges": [], "treatment": None, "memory": "Fine."}), 0.4)
    conference = {"conference_id": CONFERENCE_ID, "season": SEASON, "week": WEEK, "turns": [],
                  "sheet": make_sheet(), "subject": dict(SUBJECT)}
    result = press_agents.reporter_judgment(beat(), conference, llm)
    assert result["source"] == "FALLBACK" and result["retries"] == 0
    assert result["exchanges"] == [] and result["memory"]
    assert len(llm.prompts) == 1
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "press_agents" and event["kind"] == "JUDGMENT"
    assert event["reason"] == "model timed out"


def test_press_provider_errors_still_raise_not_template():
    """JR 2026-11-29: a Go allowance answer raises; the AI presser becomes FAILED and retries next run-week."""
    llm = RaisingLLM()
    with pytest.raises(RuntimeError, match="allowance exhausted"):
        press_agents.coach_turn(SUBJECT, make_state(), llm, "OPENING")
    assert len(llm.prompts) == 1


def test_coach_validation_fallback_records_placeholder_opening(capsys):
    bad = json.dumps({"text": "We ran for 999 yards.", "mood": 3, "wants_to_end": False})
    result = press_agents.coach_turn(SUBJECT, make_state(), FakeLLM([bad, bad]), "OPENING")
    assert result["source"] == "FALLBACK" and result["retries"] == 1
    event = _fallback_events(capsys.readouterr().out)[0]
    assert event["site"] == "press_agents" and event["kind"] == "OPENING"
    assert event["placeholder_opening"] is True and event["retries"] == 1
    assert "999" in event["reason"] or "recorded" in event["reason"] or "text" in event["reason"]


# ------------------------------------------------- M-5913 H1: off-record answers never enter judgment/memory ---

def test_withheld_answer_never_enters_judgment_prompt_or_appraisal():
    conference = make_conference()
    conference["turns"] = [
        {"turn_id": 110, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "Are you retiring tomorrow?", "on_record": True},
        {"turn_id": 111, "speaker": "SUBJECT", "kind": "ANSWER", "reply_to": 110,
         "text": "I am going to retire tomorrow for sure.", "on_record": False},
        {"turn_id": 112, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "Injury update?", "on_record": True},
        {"turn_id": 113, "speaker": "SUBJECT", "kind": "ANSWER", "reply_to": 112,
         "text": "He is day to day and we will see.", "on_record": True},
        {"turn_id": 114, "speaker": "REPORTER", "agent_id": "beat1", "kind": "QUESTION",
         "text": "How did the line hold up?", "on_record": True},
        {"turn_id": 115, "speaker": "SUBJECT", "kind": "ANSWER", "reply_to": 114,
         "text": "The line held up well.", "on_record": True},
    ]
    reply = {
        "exchanges": [
            {"turn_id": 111, "relationship_kind": "support", "outcome": "positive",
             "significance": "routine", "reason": "He gave me a real answer."},
            {"turn_id": 113, "relationship_kind": "support", "outcome": "positive",
             "significance": "routine", "reason": "He gave a real injury answer."},
            {"turn_id": 115, "relationship_kind": "support", "outcome": "positive",
             "significance": "routine", "reason": "I am going to retire tomorrow for sure."},
        ],
        "treatment": {"treatment_kind": "recognition", "outcome": "positive", "significance": "routine",
                      "reason": "I am going to retire tomorrow for sure."},
        "memory": "I am going to retire tomorrow for sure. Are you retiring tomorrow?",
    }
    fake = FakeLLM([json.dumps(reply)])
    result = press_agents.reporter_judgment(beat(), conference, fake)
    prompt = fake.prompts[0]
    assert "retire tomorrow" not in prompt.lower()
    assert "Injury update?" in prompt and "He is day to day and we will see." in prompt
    dumped = json.dumps(result).lower()
    assert "retire tomorrow" not in dumped
    assert result["source"] == "AGENT"
    assert [e["turn_id"] for e in result["exchanges"]] == [113]
    assert result["treatment"] is None
    assert result["memory"] and "retire" not in result["memory"].lower()
