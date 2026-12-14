"""pipeline/load_save.py: mapping helpers (unit) and loads into madden_test that are always rolled back (integration)."""
import json
import os
import shutil
import subprocess
import unittest
from decimal import Decimal

import psycopg
import pytest

from pipeline import load_save as ls

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_SAVE = os.environ.get("MU_SAMPLE_SAVE", os.path.join(ROOT, "CAREER-GIANTS-AUTOSAVE"))
READER = os.path.join(ROOT, "pipeline", "save_reader", "pc_save_reader.mjs")
TEST_SEASON = 2099          # far from any real season; every load here is rolled back

PGID_SQL = ("ALTER TABLE players ADD COLUMN IF NOT EXISTS madden_pgid INT; "
            "CREATE UNIQUE INDEX IF NOT EXISTS players_madden_pgid ON players (madden_pgid) WHERE madden_pgid IS NOT NULL")


class MappingTest(unittest.TestCase):
    def test_positions(self):
        self.assertEqual(ls.position("LE"), "LEDG")
        self.assertEqual(ls.position("MLB"), "MIKE")
        self.assertEqual(ls.position("ROLB"), "WILL")
        self.assertEqual(ls.position("LOLB"), "SAM")
        self.assertEqual(ls.position("WR"), "WR")

    def test_dev_traits_by_rank(self):
        self.assertEqual(ls.dev_trait("Normal"), "Normal")
        self.assertEqual(ls.dev_trait("College_Impact"), "Star")
        self.assertEqual(ls.dev_trait("College_Star"), "Superstar")
        self.assertEqual(ls.dev_trait("College_Elite"), "X-Factor")
        self.assertEqual(ls.dev_trait("Star"), "Star")
        self.assertEqual(ls.dev_trait("Superstar"), "Superstar")
        self.assertEqual(ls.dev_trait("XFactor"), "X-Factor")
        self.assertEqual(ls.dev_trait("Hidden"), "Hidden")
        self.assertIsNone(ls.dev_trait(None))

    def test_archetypes(self):
        self.assertEqual(ls.archetype("HB_PowerBack"), "Power Back")
        self.assertEqual(ls.archetype("CB_MantoMan"), "Man To Man")
        self.assertEqual(ls.archetype("DE_SmallerSpeedRusher"), "Speed Rusher")
        self.assertEqual(ls.archetype("QB_FieldGeneral"), "Field General")

    def test_height(self):
        self.assertEqual(ls.height_text(69), "5'9\"")
        self.assertEqual(ls.height_text(72), "6'0\"")
        self.assertIsNone(ls.height_text(None))

    def test_game_weeks(self):
        self.assertEqual(ls.game_week("RegularSeason", 0), (1, "REGULAR_SEASON"))
        self.assertEqual(ls.game_week("WildcardPlayoff", 18), (19, "WILD_CARD"))
        self.assertEqual(ls.game_week("SuperBowl", 22), (23, "SUPER_BOWL"))
        self.assertIsNone(ls.game_week("PreSeason", 1))

    def test_passer_rating(self):
        self.assertEqual(ls.passer_rating(22, 27, 264, 3, 0), 144.4)
        self.assertEqual(ls.passer_rating(20, 20, 400, 5, 0), 158.3)
        self.assertIsNone(ls.passer_rating(0, 0, 0, 0, 0))

    def test_group_lines_splits_a_returner_row(self):
        row = {"stats": {"RECEIVECATCHES": 3, "RECEIVEYARDS": 40, "RECEIVELONGEST": 22, "KRETATTEMPTS": 2,
                         "KRETYARDS": 50, "KRETLONGEST": 30, "DOWNSPLAYED": 31}}
        out = ls.group_lines([row])
        self.assertEqual(out["offense"]["receptions"], 3)
        self.assertEqual(out["offense"]["rec_avg"], 13.3)
        self.assertEqual(out["kickreturn"], {"returns": 2, "yards": 50, "tds": 0, "longest": 30, "average": 25.0})
        self.assertEqual(out["general"], {"downs_played": 31})
        self.assertNotIn("defense", out)

    def test_group_lines_sums_counters_and_keeps_longest(self):
        a = {"stats": {"RUSHATTEMPTS": 10, "RUSHYARDS": 40, "RUSHLONGEST": 12}}
        b = {"stats": {"RUSHATTEMPTS": 5, "RUSHYARDS": 30, "RUSHLONGEST": 25}}
        off = ls.group_lines([a, b])["offense"]
        self.assertEqual((off["rush_attempts"], off["rush_yards"], off["rush_long"], off["rush_avg"]), (15, 70, 25, 4.7))

    def test_defense_sacks_and_tackles(self):
        d = ls.group_lines([{"stats": {"DEFTACKLES": 5, "ASSDEFTACKLES": 2, "DLINESACKS": 1, "DLINEHALFSACK": 1}}])["defense"]
        self.assertEqual((d["solo"], d["assists"], d["tackles"], d["sacks"]), (5, 2, 7, 1.5))

    def test_column_maps_carry_the_new_counters(self):
        off = ls.offense_cols({"RECEIVEDROPS": 2, "RUSH20YARDRUNS": 1})
        self.assertEqual((off["rec_drops"], off["rush_20plus"]), (2, 1))
        de = ls.defense_cols({"BIGHITS": 3, "CTHALLOWED": 4})
        self.assertEqual((de["big_hits"], de["catches_allowed"]), (3, 4))
        self.assertEqual(ls.blocking_cols({"OLINEPANCAKES": 5, "OLINESACKSALLOWED": 1}),
                         {"sacks_allowed": 1, "pancakes": 5})
        self.assertEqual(ls.offense_rates(off)["rec_drops"], 2)             # the rates keep the new keys
        self.assertEqual(ls.blocking_cols({}), {"sacks_allowed": 0, "pancakes": 0})

    def test_group_lines_takes_games_started_as_the_max(self):
        rows = [{"stats": {"GAMESSTARTED": 1, "DOWNSPLAYED": 30}}, {"stats": {"GAMESSTARTED": 0}}]
        self.assertEqual(ls.group_lines(rows)["general"], {"downs_played": 30, "games_started": 1})

    def test_group_lines_keeps_a_present_zero(self):
        # L3: a player who played but did not start gets 0, not NULL, when the row carries another stat group.
        out = ls.group_lines([{"stats": {"RECEIVECATCHES": 3, "GAMESPLAYED": 1, "GAMESSTARTED": 0, "DOWNSPLAYED": 0}}])
        self.assertEqual(out["general"], {"games_played": 1, "games_started": 0, "downs_played": 0})
        # An empty bench row (only zero general fields, no stats) adds nothing to the box score.
        self.assertEqual(ls.group_lines([{"stats": {"GAMESPLAYED": 0, "GAMESSTARTED": 0, "DOWNSPLAYED": 0}}]), {})

    def test_team_box(self):
        box = ls.team_box({"FIRSTDOWNS": 17, "OFFYARDS": 405, "TOTALYARDS": 483, "RUSHATTEMPTS": 30, "PASSATTEMPTS": 38,
                           "SACKSALLOWED": 2, "OFFRUSHYARDS": 118, "OFFPASSYARDS": 287, "THIRDDOWNS": 18,
                           "THIRDDOWNCONV": 8, "GIVEAWAYS": 1, "OFFREDZONES": 4, "OFFREDZONETDS": 2, "OFFREDZONEFGS": 1,
                           "PENALTIES": 11, "PENALTYYARDS": 119, "POSSESSIONTIME": 2166})
        self.assertEqual((box["total_offense"], box["total_yards_gained"], box["rushing_yards"], box["passing_yards"]),
                         (405, 483, 118, 287))
        self.assertEqual((box["total_plays"], box["third_down_conversions"], box["turnovers"]), (70, 8, 1))
        self.assertEqual((box["red_zone_attempts"], box["red_zone_pct"], box["time_of_possession_s"]), (4, 75.0, 2166))
        self.assertIsNone(ls.team_box({})["red_zone_pct"])

    def test_line_team_is_opposite_the_opponent(self):
        game = {"home_team_index": 3, "away_team_index": 7}
        self.assertEqual(ls.line_team([{"opponent_team_index": 3}], game, 30, 70, 99), 70)
        self.assertEqual(ls.line_team([{"opponent_team_index": 7}], game, 30, 70, 99), 30)
        self.assertEqual(ls.line_team([{}], game, 30, 70, 99), 99)

    def test_wrong_game_year_stops(self):
        with self.assertRaises(ls.LoadError):
            ls.load_snapshot(None, {"meta": {"game_year": 26}, "season": {}})


# De'Von Achane's contract in CAREER-GIANTS-AUTOSAVE (cap salary 1377 in year 1).
ACHANE_CONTRACT = {"length": 5, "current_year": 1, "salary_by_year": [114, 1050, 1422, 1422, 1571, 0, 0, 0, 0, 0],
                   "bonus_by_year": [201, 327, 297, 297, 297, 0, 0], "no_trade_clause": False}


class SaveValuesTest(unittest.TestCase):
    def test_contract_values(self):
        v = ls.contract_values(ACHANE_CONTRACT, 2027)
        self.assertEqual(v["years"], {2027: 13_770_000, 2028: 17_190_000, 2029: 17_190_000, 2030: 18_680_000})
        self.assertEqual((v["length"], v["years_remaining"]), (5, 4))
        self.assertEqual(v["total_value"], 69_980_000)
        self.assertEqual(v["bonus"], 14_190_000)
        self.assertEqual(v["cut_penalty"], 12_180_000)          # 327 + 297 * 3 still to be charged
        self.assertEqual(v["cut_savings"], 1_590_000)           # 1377 - 1218

    def test_words(self):
        self.assertEqual(ls.words("KneeACLSprain"), "KNEE ACL SPRAIN")
        self.assertEqual(ls.words("BackStrain"), "BACK STRAIN")
        self.assertEqual(ls.words("HandFingerBroken"), "HAND FINGER BROKEN")

    def test_injury_values(self):
        self.assertEqual(ls.injury_values({"type": "BackStrain", "min_weeks": 0, "max_weeks": 1}),
                         ("BACK STRAIN", "WEEK TO WEEK", 1, False))
        self.assertEqual(ls.injury_values({"type": "AnkleHighSprain", "min_weeks": 2, "max_weeks": 4, "injured_reserve": True}),
                         ("ANKLE HIGH SPRAIN", "2 - 4 WEEKS", 4, True))
        self.assertEqual(ls.injury_values({"type": "X", "min_weeks": -1, "max_weeks": 3})[1:3], ("0 - 3 WEEKS", 3))
        healed_on_ir = {"status": "Uninjured", "type": "Invalid_", "min_weeks": -1, "max_weeks": 0, "injured_reserve": True}
        self.assertEqual(ls.injury_values(healed_on_ir), (None, "WEEK TO WEEK", 1, True))

    def test_scoring_highlights_add_up_with_conversions(self):
        game = tiny_snapshot()["games"][0]
        plays = ls.scoring_highlights(game, "CHI", "AZ")
        pts = lambda team: sum(p["points"] for p in plays if p["team"] == team)
        self.assertEqual((pts("CHI"), pts("AZ")), (21, 10))
        self.assertEqual([p["play_type"] for p in plays][:3], ["TOUCHDOWN", "EXTRA POINT", "FIELD GOAL"])
        self.assertEqual((plays[0]["quarter"], plays[0]["clock"]), ("Q1", "10:00"))

    def test_current_week(self):
        snap = tiny_snapshot()
        self.assertEqual(ls.current_week(snap), 2)
        snap["season"].update(week_type="SuperBowl", week_index=22)
        self.assertEqual(ls.current_week(snap), 23)
        snap["season"].update(week_type="OffSeason", week_index=0)
        self.assertIsNone(ls.current_week(snap))


def tiny_snapshot():
    """Two teams, one finished game and one scheduled, a QB, a WR/returner, a free agent and a draft prospect."""
    def player(pgid, first, last, pos, team, status, game_stats=(), season_stats=(), contract=None, injury=None, ratings=None):
        return {"pgid": pgid, "row": pgid, "first_name": first, "last_name": last, "position": pos,
                "archetype": "QB_FieldGeneral" if pos == "QB" else "WR_Slot", "status": status, "team_index": team,
                "age": 25, "years_pro": 3, "jersey": 9, "height_in": 74, "weight_lbs": 210, "dev_trait": "College_Star",
                "overall": 80, "ratings": ratings or {"Speed": 85, "Awareness": 80, "ThrowPower": 92},
                "game_stats": list(game_stats), "season_stats": list(season_stats),
                "contract": contract, "injury": injury or {"status": "Uninjured", "injured_reserve": False}}
    qb_line = {"kind": "offense", "game_row": 1, "opponent_team_index": 1,
               "stats": {"PASSCOMPLETED": 22, "PASSATTEMPTS": 27, "PASSYARDS": 264, "PASSTDS": 3, "DOWNSPLAYED": 65}}
    wr_line = {"kind": "off_return", "game_row": 1, "opponent_team_index": 1,
               "stats": {"RECEIVECATCHES": 6, "RECEIVEYARDS": 90, "RECEIVETDS": 2, "KRETATTEMPTS": 2, "KRETYARDS": 41}}
    qb_season = {"kind": "offense", "stats": {"SEAS_YEAR": 1, "PASSCOMPLETED": 22, "PASSATTEMPTS": 27, "PASSYARDS": 264,
                                              "PASSTDS": 3, "GAMESPLAYED": 1, "DOWNSPLAYED": 65}}
    old_season = {"kind": "offense", "stats": {"SEAS_YEAR": 0, "PASSYARDS": 4000}}
    return {
        "meta": {"game_year": 27},
        "season": {"calendar_year": 2027, "franchise_year": 1, "week_index": 1, "week_type": "RegularSeason", "stage": "NFLSeason"},
        "teams": [{"team_index": 0, "short_name": "CHI"}, {"team_index": 1, "short_name": "ARI"},
                  {"team_index": 32, "short_name": "FA"}],
        "games": [
            {"row": 1, "franchise_year": 1, "week_type": "RegularSeason", "week_index": 0, "status": "HomeWon",
             "home_team_index": 0, "away_team_index": 1, "home_score": 21, "away_score": 10,
             "home_quarters": [7, 7, 0, 7], "away_quarters": [3, 0, 7, 0], "home_ot": 0, "away_ot": 0,
             "home_team_stats": {"FIRSTDOWNS": 19, "OFFYARDS": 351, "OFFPASSYARDS": 251, "OFFRUSHYARDS": 100,
                                 "PASSATTEMPTS": 27, "PASSTDS": 3, "RUSHATTEMPTS": 24, "GIVEAWAYS": 0},
             "scoring_plays": [
                 {"quarter": 1, "seconds_left": 600, "home_before": 0, "away_before": 0, "home_after": 6, "away_after": 0},
                 {"quarter": 1, "seconds_left": 120, "home_before": 7, "away_before": 0, "home_after": 7, "away_after": 3},
                 {"quarter": 2, "seconds_left": 30, "home_before": 7, "away_before": 3, "home_after": 13, "away_after": 3},
                 {"quarter": 3, "seconds_left": 400, "home_before": 14, "away_before": 3, "home_after": 14, "away_after": 9},
                 {"quarter": 4, "seconds_left": 65, "home_before": 14, "away_before": 10, "home_after": 20, "away_after": 10}]},
            {"row": 2, "franchise_year": 1, "week_type": "RegularSeason", "week_index": 1, "status": "Unplayed",
             "home_team_index": 1, "away_team_index": 0, "home_score": 0, "away_score": 0,
             "home_quarters": [0, 0, 0, 0], "away_quarters": [0, 0, 0, 0], "home_ot": 0, "away_ot": 0},
            {"row": 3, "franchise_year": 1, "week_type": "PreSeason", "week_index": 0, "status": "HomeWon",
             "home_team_index": 0, "away_team_index": 1, "home_score": 3, "away_score": 0,
             "home_quarters": [3, 0, 0, 0], "away_quarters": [0, 0, 0, 0], "home_ot": 0, "away_ot": 0},
        ],
        "players": [
            player(900001, "Test", "Passer", "QB", 0, "Signed", [qb_line], [qb_season, old_season], contract=ACHANE_CONTRACT),
            player(900002, "Test", "Catcher", "WR", 0, "Signed", [wr_line],
                   injury={"status": "Injured", "type": "KneeACLSprain", "min_weeks": 2, "max_weeks": 4,
                           "injured_reserve": False}),
            player(900003, "Free", "Agent", "WR", 32, "FreeAgent"),
            player(900004, "Draft", "Prospect", "QB", 32, "Draft"),
        ],
    }


def v4_snapshot(sliders=None, dev_flag=None):
    """tiny_snapshot() as reader_version 4: CHI's depth chart (QB: the passer then an empty slot, a prospect who isn't
    loaded and a deleted player), an unknown position, and the league settings sliders."""
    snap = tiny_snapshot()
    snap["meta"]["reader_version"] = 4
    snap["depth_charts"] = [
        {"team_index": 0, "slots": {"QB": [900001, None, 900004, 123, None, None],
                                    "WR": [900002, None, None, None, None, None],
                                    "BOGUS": [900001, None, None, None, None, None]}},
        {"team_index": 1, "slots": {"QB": [None] * 6}},
    ]
    zero_pos = {"QB": 0, "WR": 0, "LS": 0}
    zero_age = {"int0": 0, "int1": 0}
    default = {"progression_by_age": {"table_id": 5949, "row": 0, "field": "Field_165", "values": dict(zero_age)},
               "progression_by_position": {"table_id": 4317, "row": 0, "field": "Field_167", "values": dict(zero_pos)},
               "regression_by_age": {"table_id": 5949, "row": 1, "field": "Field_166", "values": dict(zero_age)},
               "regression_by_position": {"table_id": 4317, "row": 1, "field": "Field_168", "values": dict(zero_pos)}}
    snap["league_settings"] = {"sliders": sliders if sliders is not None else default,
                               "league_setting": {"table_id": 4290, "row": 0},
                               "dev_trait_regression_field": None, "dev_trait_regression_enabled": dev_flag}
    return snap


# The Panthers' raw cap fields in CAREER-WEEK1 (the Team Salary screen: cap $301M, 25 rollover $13.8M, adjusted cap
# $315M, cap space $11.7M, 26 salaries $279M, 26 cap penalty $24.6M, 26 total spend $303M)
CAR_CAP = {"SalCapCapRoom": 161169, "SalCapRosterReserve": 27868, "ThisYearCapPenalties": 2463, "RolloverCap": 1380,
           "ThisYearCapCredits": 0, "TEAM_SALARY": 10294}


def v5_snapshot():
    """v4_snapshot() as reader_version 5: Madden's team ratings on CHI and ARI (none on the free-agent pseudo-team)."""
    snap = v4_snapshot()
    snap["meta"]["reader_version"] = 5
    snap["teams"][0]["ratings"] = {"ovr": 85, "off": 88, "def": 83, "qb": 93, "st": 70}
    snap["teams"][1]["ratings"] = {"ovr": 74, "off": 72, "def": 77}
    snap["teams"][2]["ratings"] = {"ovr": 50, "off": 50, "def": 50}
    snap["teams"][0]["cap"] = dict(CAR_CAP)
    snap["draft_picks"] = [{"year_offset": 0, "round": 1, "pick_number": 0, "original_team_index": 1,
                            "current_team_index": 0},
                           {"year_offset": 1, "round": 1, "pick_number": 0, "original_team_index": 0,
                            "current_team_index": 0}]
    snap["teams"][2]["cap"] = dict(CAR_CAP)                      # the free-agent pseudo-team: never loaded
    prospect = dict(snap["players"][3], pgid=900005, row=900005, first_name="Second", last_name="Rounder",
                    position="LE", archetype="DE_SmallerSpeedRusher", overall=70, age=21, height_in=76, weight_lbs=255,
                    college={"table": 16384, "row": 1886})      # LSU in Madden's college list
    snap["players"].append(prospect)
    # board order: the edge rusher first, then the QB; an entry whose player isn't a prospect is ignored
    snap["draft_class"] = [{"pgid": 900004, "draft_position": "QB", "initial_draft_rank": 7, "true_overall_ranking": 1},
                           {"pgid": 900005, "draft_position": "DE", "initial_draft_rank": 2, "true_overall_ranking": 9},
                           {"pgid": 900003, "draft_position": "WR", "initial_draft_rank": 0, "true_overall_ranking": 0}]
    return snap


def v6_snapshot():
    """v5_snapshot() as reader_version 6: salary_cap block and decoded teams[].cap in $10k units."""
    snap = v5_snapshot()
    snap["meta"]["reader_version"] = 6
    snap["salary_cap"] = {
        "table_id": 5186,
        "row": 0,
        "raw_team_salary_cap": 18120,
        "team_salary_cap": 30120,
        "initial_salary_cap": 30120,
    }
    snap["teams"][0]["cap"] = {
        "rollover": 1380,
        "cap_credits": 0,
        "roster_reserve": 27868,
        "cap_penalties": 2463,
        "offers_reserve": 0,
        "rookie_reserve": 500,
        "fill_reserve": 0,
        "this_year_offer_reserve": 0,
        "cap_room": 1169,
        "spending_money": 1169,
        "next_year_cap_room": 1433,
        "team_salary": 10294,
    }
    return snap


def v10_snapshot():
    """v6_snapshot() as reader_version 10: career_stats on the passer and the receiver (the free agent and the
    prospect have none), plus a field the counter view has no typed column for."""
    snap = v6_snapshot()
    snap["meta"].update(reader_version=10, read_at="2026-11-11T01:00:00Z")
    snap["players"][0]["career_stats"] = {
        "table": "CareerOffensiveStats",
        "stats": {"GAMESPLAYED": 12, "TARGETS": 40, "ROUTESRUN": 120, "SHORTPASS_ATTEMPTS": 5}}
    snap["players"][1]["career_stats"] = {
        "table": "CareerOffensiveStats", "stats": {"GAMESPLAYED": 8, "TARGETS": 25}}
    return snap


class FakeCursor:
    """Records execute / executemany calls (depth_chart_engine.store's DELETE then INSERT rows)."""
    def __init__(self):
        self.calls = []
        self.result = None
        self.results = []

    def execute(self, sql, args=None):
        self.calls.append(("execute", sql, args))

    def executemany(self, sql, rows):
        self.calls.append(("executemany", sql, list(rows)))

    def fetchone(self):
        if self.results:
            return self.results.pop(0)
        return self.result

    def fetchall(self):
        return self.results.pop(0) if self.results else []

    def inserted(self):
        return [r for kind, _, rows in self.calls if kind == "executemany" for r in rows]


class DepthChartsAndSettingsTest(unittest.TestCase):
    # pgid -> (player id, team id, position, name), as load_players returns
    PLAYERS = {900001: (11, 100, "QB", "T. Passer"), 900002: (12, 100, "WR", "T. Catcher"),
               900003: (13, None, "WR", "F. Agent")}
    TEAMS = {0: 100, 1: 101}

    def test_depth_charts_load_as_madden(self):
        cur, report = FakeCursor(), {}
        ls.load_depth_charts(cur, v4_snapshot(), TEST_SEASON, 2, self.TEAMS, self.PLAYERS, report)
        rows = cur.inserted()
        self.assertEqual(sorted(rows), sorted([(100, TEST_SEASON, 2, "QB", 1, 11, "MADDEN"),
                                               (100, TEST_SEASON, 2, "WR", 1, 12, "MADDEN")]))
        deletes = [args for kind, sql, args in cur.calls if kind == "execute" and sql.startswith("DELETE")]
        self.assertEqual(deletes, [(100, TEST_SEASON, 2, "MADDEN"), (101, TEST_SEASON, 2, "MADDEN")])
        self.assertEqual((report["depth_charts"], report["depth_chart_rows"], report["depth_chart_unknown_players"]),
                         (2, 2, 2))      # the prospect and the deleted player

    def test_depth_charts_skipped_outside_a_week(self):
        cur, report = FakeCursor(), {}
        ls.load_depth_charts(cur, v4_snapshot(), TEST_SEASON, None, self.TEAMS, self.PLAYERS, report)
        self.assertEqual(cur.calls, [])
        self.assertTrue(report["depth_charts"].startswith("skipped"))

    def test_settings_report_all_zero(self):
        report = {}
        ls.league_settings_report(v4_snapshot(), report)
        self.assertEqual(report["settings_warnings"], [])
        self.assertEqual(report["league_settings"]["sliders"]["progression_by_position"], {"QB": 0, "WR": 0, "LS": 0})
        self.assertEqual(set(report["league_settings"]["sliders"]), set(ls.SLIDER_KEYS))
        self.assertIsNone(report["league_settings"]["dev_trait_regression_enabled"])

    def test_settings_warnings_for_nonzero_sliders(self):
        snap = v4_snapshot(dev_flag=True)
        snap["league_settings"]["sliders"]["progression_by_position"]["values"]["LS"] = 100
        snap["league_settings"]["sliders"]["regression_by_age"]["values"]["int1"] = -20
        snap["league_settings"]["sliders"]["progression_by_age"] = None
        report = {}
        ls.league_settings_report(snap, report)
        self.assertEqual(report["settings_warnings"], [
            "progression_by_age: slider record not found in the save",
            "progression_by_position.LS = 100 (Project Mu expects 0)",
            "regression_by_age.int1 = -20 (Project Mu expects 0)"])
        self.assertIsNone(report["league_settings"]["sliders"]["progression_by_age"])
        self.assertIs(report["league_settings"]["dev_trait_regression_enabled"], True)

    def test_team_ratings_upserted_per_real_team(self):
        cur, report = FakeCursor(), {}
        ls.load_team_ratings(cur, v5_snapshot(), TEST_SEASON, self.TEAMS, report)
        self.assertEqual([args for _, _, args in cur.calls], [(100, TEST_SEASON, 85, 88, 83), (101, TEST_SEASON, 74, 72, 77)])
        self.assertIn("ON CONFLICT (team_id, season) DO UPDATE SET team_ovr = EXCLUDED.team_ovr", cur.calls[0][1])
        self.assertEqual(report["team_ratings"], 2)

    def test_draft_board_from_the_save(self):
        board = ls.draft_board_prospects(v5_snapshot())
        self.assertEqual([(p.projected_pick, p.full_name, p.position, p.archetype, p.projected_round, p.round_pick)
                          for p in board],
                         [(1, "Second Rounder", "LEDG", "Speed Rusher", "1", 1),
                          (2, "Draft Prospect", "QB", "Field General", "1", 2)])
        self.assertEqual((board[0].height, board[0].weight, board[0].age, board[0].overall_rating, board[0].college),
                         ("6'4\"", 255, 21, 70, "LSU"))
        self.assertIsNone(board[1].college)                     # no college reference

    def test_draft_board_rounds_then_udfa(self):
        snap = v5_snapshot()
        base = snap["players"][3]
        snap["players"] = [dict(base, pgid=i, first_name=f"P{i}") for i in range(230)]
        snap["draft_class"] = [{"pgid": i, "initial_draft_rank": i} for i in range(230)]
        board = ls.draft_board_prospects(snap)
        self.assertEqual([(p.projected_round, p.round_pick) for p in (board[31], board[32], board[223], board[224])],
                         [("1", 32), ("2", 1), ("7", 32), ("UDFA", None)])

    def test_draft_board_empty_before_v5(self):
        self.assertEqual(ls.draft_board_prospects(v4_snapshot()), [])

    def test_cap_season(self):
        # RegularSeason / PreSeason -> season
        self.assertEqual(ls.cap_season({"season": {"week_type": "RegularSeason"}}, 2026), 2026)
        self.assertEqual(ls.cap_season({"season_info": {"week_type": "PreSeason"}}, 2026), 2026)
        # OffSeason -> season + 1
        self.assertEqual(ls.cap_season({"season": {"week_type": "OffSeason"}}, 2026), 2027)
        self.assertEqual(ls.cap_season({"season_info": {"week_type": "OffSeason"}}, 2026), 2027)

    def test_team_cap_dollars(self):
        tc = {
            "rollover": 1380,
            "cap_credits": 50,
            "roster_reserve": 27868,
            "cap_penalties": 2463,
            "offers_reserve": 100,
            "rookie_reserve": 500,
            "cap_room": 1169,
        }
        league_cap = 30120
        d = ls.team_cap_dollars(league_cap, tc)
        self.assertEqual(d["cap"], 301_200_000)
        self.assertEqual(d["rollover"], 13_800_000)
        self.assertEqual(d["adjusted_cap"], 315_500_000)
        self.assertEqual(d["cap_space"], 11_690_000)
        self.assertEqual(d["cap_penalty"], 24_630_000)
        self.assertEqual(d["total_spend"], 303_810_000)
        self.assertEqual(d["salaries"], 303_810_000 - 24_630_000 - 1_000_000)
        self.assertEqual(d["rookie_reserve_dollars"], 5_000_000)
        # Identity: adjusted_cap - total_spend == cap_space
        self.assertEqual(d["adjusted_cap"] - d["total_spend"], d["cap_space"])

        # After cap room delta (e.g. signing lowers room by 200 units)
        tc_after = dict(tc, cap_room=tc["cap_room"] - 200)
        d_after = ls.team_cap_dollars(league_cap, tc_after)
        self.assertEqual(d_after["adjusted_cap"] - d_after["total_spend"], d_after["cap_space"])

        # When rookie_reserve is 0 or missing, rookie_reserve_dollars is absent
        tc_no_rookie = dict(tc, rookie_reserve=0)
        d_no_rookie = ls.team_cap_dollars(league_cap, tc_no_rookie)
        self.assertNotIn("rookie_reserve_dollars", d_no_rookie)

    def test_team_cap_values_match_the_team_salary_screen(self):
        v = ls.team_cap_values(CAR_CAP)
        self.assertEqual(v, {"cap": 301_200_000, "rollover": 13_800_000, "adjusted_cap": 315_000_000,
                             "cap_space": 11_690_000, "salaries": 278_680_000, "cap_penalty": 24_630_000,
                             "total_spend": 303_310_000})

    def test_rookie_reserve_in_season_is_estimated_from_the_picks(self):
        # CAREER-WEEK1, CAR: overall slots 19, 51, 83, 114, 115, 179, 194, 211 -> $14.2M on its Team Salary screen
        v = ls.team_cap_values(CAR_CAP, [19, 51, 83, 114, 115, 179, 194, 211])
        self.assertEqual(v["next_rookie_reserve"], 14_200_000)
        self.assertNotIn("next_rookie_reserve", ls.team_cap_values(CAR_CAP))            # no picks read: NULL

    def test_rookie_reserve_in_the_offseason_is_maddens_own(self):
        # CAREER-STAFF (offseason stage 1), CAR: 8 picks, SalCapRookieReserve 2227 -> $22.27M, whatever the picks say
        off = dict(CAR_CAP, SalCapRookieReserve=2227, SalCapRookieCount=8)
        self.assertEqual(ls.team_cap_values(off, [1])["next_rookie_reserve"], 22_270_000)

    def test_rookie_reserve_scales_with_the_league_cap(self):
        bigger = dict(CAR_CAP, SalCapCapRoom=CAR_CAP["SalCapCapRoom"] + 3012)          # cap +$30.12M = +10%
        self.assertEqual(ls.team_cap_values(bigger, [1])["next_rookie_reserve"],
                         int(round(12_000_000 * 1.016 * 1.1 / 10_000)) * 10_000)

    def test_cap_credits_add_to_the_team_cap_like_rollover(self):
        # CAREER-GIANTS-AUTOSAVE 2027, NYG: $500K of cap credits; the league cap is $331.3M for every team
        nyg = {"SalCapCapRoom": 161475, "SalCapRosterReserve": 33221, "ThisYearCapPenalties": 803, "RolloverCap": 2317,
               "ThisYearCapCredits": 50}
        v = ls.team_cap_values(nyg)
        self.assertEqual((v["cap"], v["adjusted_cap"], v["cap_space"]), (331_320_000, 354_990_000, 14_750_000))

    def test_load_team_caps_v5_is_noop(self):
        cur, report = FakeCursor(), {}
        ls.load_team_caps(cur, v5_snapshot(), TEST_SEASON, self.TEAMS, report, capture_id=7)
        self.assertEqual(cur.calls, [])
        self.assertNotIn("team_caps", report)

    def test_load_team_caps_v6_in_regular_season(self):
        cur, report = FakeCursor(), {}
        ls.load_team_caps(cur, v6_snapshot(), TEST_SEASON, self.TEAMS, report, capture_id=7)
        self.assertEqual(len(cur.calls), 1)  # CHI only (ARI has no cap, FA not a real team)
        _, sql, args = cur.calls[0]
        self.assertIn("INSERT INTO team_cap_seasons", sql)
        self.assertIn("next_rookie_reserve", sql)                 # CHI holds pick #1 in the snapshot's draft_picks
        self.assertEqual((args[0], args[1], args[-1]), (100, TEST_SEASON, 7))
        self.assertEqual(report["team_caps"], 1)

    def test_load_team_caps_v6_in_offseason(self):
        cur, report = FakeCursor(), {}
        snap = v6_snapshot()
        snap["season"]["week_type"] = "OffSeason"
        ls.load_team_caps(cur, snap, TEST_SEASON, self.TEAMS, report, capture_id=7)
        # 1 insert for (team 100, TEST_SEASON + 1) and 1 update on TEST_SEASON row for next_rookie_reserve
        self.assertEqual(len(cur.calls), 2)
        _, ins_sql, ins_args = cur.calls[0]
        self.assertIn("INSERT INTO team_cap_seasons", ins_sql)
        self.assertEqual((ins_args[0], ins_args[1], ins_args[-1]), (100, TEST_SEASON + 1, 7))
        _, upd_sql, upd_args = cur.calls[1]
        self.assertIn("UPDATE team_cap_seasons SET next_rookie_reserve", upd_sql)
        self.assertEqual(upd_args, (5_000_000, 100, TEST_SEASON))
        self.assertEqual(report["team_caps"], 1)

    def test_v4_snapshot_has_no_team_ratings(self):
        cur, report = FakeCursor(), {}
        ls.load_team_ratings(cur, v4_snapshot(), TEST_SEASON, self.TEAMS, report)
        self.assertEqual((cur.calls, report), ([], {}))

    def test_v3_snapshot_adds_nothing(self):
        snap, cur, report = tiny_snapshot(), FakeCursor(), {}
        ls.load_depth_charts(cur, snap, TEST_SEASON, 2, self.TEAMS, self.PLAYERS, report)
        ls.league_settings_report(snap, report)
        self.assertEqual((cur.calls, report), ([], {}))
        self.assertIsNone(ls.slider_values(snap))
        self.assertEqual(ls.nonzero_sliders(snap), [])


class CareerCountersTest(unittest.TestCase):
    # pgid -> (player id, team id, position, name), as load_players returns
    PLAYERS = {900001: (11, 100, "QB", "T. Passer"), 900002: (12, 100, "WR", "T. Catcher"),
               900003: (13, None, "WR", "F. Agent")}

    def test_career_counter_values_keeps_counters_only(self):
        vals = ls.career_counter_values({"table": "CareerOffensiveStats",
                                         "stats": {"GAMESPLAYED": 12, "TARGETS": 40, "STAT_KEEP": True, "RATIO": 1.5}})
        self.assertEqual(vals, ("CareerOffensiveStats", {"GAMESPLAYED": 12, "TARGETS": 40}, 12))
        self.assertIsNone(ls.career_counter_values(None))
        self.assertIsNone(ls.career_counter_values({"table": "CareerOffensiveStats", "stats": {}}))
        self.assertIsNone(ls.career_counter_values({"table": None, "stats": {"TARGETS": 1}}))

    def test_older_readers_write_nothing(self):
        cur, report = FakeCursor(), {}
        ls.load_career_counters(cur, tiny_snapshot(), TEST_SEASON, self.PLAYERS, None, report)
        self.assertEqual(cur.calls, [])
        self.assertEqual(report, {"career_counters": f"reader_version < {ls.CAREER_COUNTERS_READER_VERSION}"})

    def test_missing_table_reports_and_writes_nothing(self):
        cur, report = FakeCursor(), {}
        cur.result = (None,)                     # SELECT to_regclass(...) -> the table isn't there
        ls.load_career_counters(cur, v10_snapshot(), TEST_SEASON, self.PLAYERS, None, report)
        self.assertEqual([sql for kind, sql, _ in cur.calls], ["SELECT to_regclass('public.player_career_counters')"])
        self.assertEqual(report, {"career_counters": "table missing"})

    def test_missing_stage_columns_reports_and_writes_nothing(self):
        cur, report = FakeCursor(), {}
        cur.results = [("player_career_counters",), [("stage",)]]   # 2027_02_25 schema, no 2027_02_28 columns
        ls.load_career_counters(cur, v10_snapshot(), TEST_SEASON, self.PLAYERS, None, report)
        self.assertEqual(report, {"career_counters": "stage column missing (apply 2027_02_28_stats_loader_weeks)"})

    def test_upserts_one_row_per_matched_player(self):
        cur, report = FakeCursor(), {}
        cur.results = [("player_career_counters",), [("stage",), ("load_seq",)]]   # 2027_02_28, no season_games
        ls.load_career_counters(cur, v10_snapshot(), TEST_SEASON, self.PLAYERS, 7, report)
        inserts = [(sql, args) for kind, sql, args in cur.calls if "INSERT INTO player_career_counters" in sql]
        self.assertEqual(len(inserts), 2)        # the free agent and the prospect have no career_stats
        sql, args = inserts[0]
        self.assertIn("ON CONFLICT (season, week, player_id, stage) DO UPDATE", sql)
        self.assertNotIn("season_games", sql)    # the column is written only when the database has it
        self.assertEqual(args[:5], (TEST_SEASON, 1, "WEEK", 11, "CareerOffensiveStats"))
        counts = json.loads(args[5])
        self.assertEqual((counts["GAMESPLAYED"], counts["TARGETS"], counts["ROUTESRUN"], counts["SHORTPASS_ATTEMPTS"]),
                         (12, 40, 120, 5))
        self.assertEqual((args[6], args[7], args[8]), (12, 7, "2026-11-11T01:00:00Z"))
        self.assertEqual((report["career_counter_rows"], report["career_counters"]),
                         (2, f"2 rows (season {TEST_SEASON} week 1 WEEK)"))

    def test_the_load_records_the_season_games_its_own_line_gave(self):
        # 2027_02_29: the row keeps the games the snapshot's own season line reported, so a later load cannot
        # change an earlier row's BASELINE/PARTIAL verdict (audit-4 stats suspicion 2).
        cur, report = FakeCursor(), {}
        cur.results = [("player_career_counters",), [("stage",), ("load_seq",), ("season_games",)]]
        snap = v10_snapshot()
        year = snap["season"]["franchise_year"]
        snap["players"][0]["season_stats"] = [{"kind": "offense", "stats": {"SEAS_YEAR": year, "GAMESPLAYED": 7}}]
        snap["players"][1]["season_stats"] = [{"kind": "offense", "stats": {"SEAS_YEAR": year, "GAMESPLAYED": 3}}]
        ls.load_career_counters(cur, snap, TEST_SEASON, self.PLAYERS, None, report)
        inserts = [(sql, args) for kind, sql, args in cur.calls if "INSERT INTO player_career_counters" in sql]
        self.assertEqual(len(inserts), 2)
        self.assertIn("season_games = EXCLUDED.season_games", inserts[0][0])
        self.assertEqual([args[-1] for _, args in inserts], [7, 3])

    def test_off_season_loads_use_a_sentinel_week(self):
        snap = v10_snapshot()
        snap["season"].update(week_type="OffSeason", week_index=0)
        cur, report = FakeCursor(), {}
        cur.results = [("player_career_counters",), [("stage",), ("load_seq",)]]
        ls.load_career_counters(cur, snap, TEST_SEASON, self.PLAYERS, None, report)
        args = [a for kind, sql, a in cur.calls if "INSERT INTO player_career_counters" in sql][0]
        self.assertEqual(args[:3], (TEST_SEASON, -1, "OFFSEASON"))
        self.assertEqual(report["career_counters"], f"2 rows (season {TEST_SEASON} week -1 OFFSEASON)")

    def test_counter_position_is_the_last_played_week(self):
        pos = ls.counter_position
        snap = lambda kind, idx=0: {"season": {"week_type": kind, "week_index": idx}}
        self.assertEqual(pos(snap("PreSeason", 2)), ("PRESEASON", 0))
        self.assertEqual(pos(snap("RegularSeason", 0)), ("PRESEASON", 0))   # no game played yet
        self.assertEqual(pos(snap("RegularSeason", 1)), ("WEEK", 1))        # the save's current week 2
        self.assertEqual(pos(snap("RegularSeason", 17)), ("WEEK", 17))      # current week 18
        self.assertEqual(pos(snap("WildcardPlayoff")), ("WEEK", 18))        # the regular season just ended
        self.assertEqual(pos(snap("DivisionalPlayoff")), ("WEEK", 19))
        self.assertEqual(pos(snap("ConferencePlayoff")), ("WEEK", 20))
        self.assertEqual(pos(snap("SuperBowl")), ("WEEK", 21))              # week 22 is the Pro Bowl, no game
        self.assertEqual(pos(snap("ProBowl")), ("PROBOWL", -2))
        self.assertEqual(pos(snap("OffSeason")), ("OFFSEASON", -1))
        self.assertEqual(pos({"season": {}}), ("PRESEASON", 0))             # never a colliding week


@pytest.mark.integration
class LoadTinySnapshotTest(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(ls.DSN)
        self.cur = self.conn.cursor()
        self.cur.execute(PGID_SQL)

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def one(self, sql, *args):
        self.cur.execute(sql, args)
        return self.cur.fetchone()

    def test_load(self):
        r = ls.load_snapshot(self.cur, tiny_snapshot(), season=TEST_SEASON)
        self.assertEqual((r["players"], r["players_created"]), (3, 3))          # the prospect isn't loaded
        self.assertEqual(sorted(r["players_created_ids"].values()), [900001, 900002, 900003])
        self.assertEqual(r["player_attributes"], 3)
        self.assertEqual((r["games"], r["games_completed"]), (2, 1))             # preseason skipped
        self.assertEqual(r["team_stat_rows"], 2)

        qb = self.one("SELECT id, player_name, full_name, height, origin FROM players WHERE madden_pgid = 900001")
        self.assertEqual(qb[1:], ("T. Passer", "Test Passer", "6'2\"", "SAVE"))
        pa = self.one("SELECT overall_rating, confirmed, flags, ratings FROM player_attributes "
                      "WHERE player_id = %s AND season = %s", qb[0], TEST_SEASON)
        self.assertEqual(pa[:3], (80, 3, "native_save"))
        self.assertEqual(pa[3], {"Speed": 85, "Awareness": 80, "ThrowPower": 92})
        self.assertEqual(r["player_attributes_in_season_changes"], 0)
        ps = self.one("SELECT t.abbreviation, position, dev_trait, archetype, years_of_experience FROM player_seasons p "
                      "JOIN teams t ON t.id = p.team_id WHERE player_id = %s AND season = %s", qb[0], TEST_SEASON)
        self.assertEqual(ps, ("CHI", "QB", "Superstar", "Field General", 3))
        fa = self.one("SELECT team_id FROM player_seasons p JOIN players x ON x.id = p.player_id "
                      "WHERE x.madden_pgid = 900003 AND season = %s", TEST_SEASON)
        self.assertEqual(fa, (None,))

        game = self.one("SELECT g.id, g.week, g.status, g.home_score, g.away_score, h.abbreviation, a.abbreviation "
                        "FROM games g JOIN teams h ON h.id = g.home_team_id JOIN teams a ON a.id = g.away_team_id "
                        "WHERE g.season = %s AND g.week = 1", TEST_SEASON)
        self.assertEqual(game[1:], (1, "COMPLETED", 21, 10, "CHI", "AZ"))
        self.assertEqual(self.one("SELECT status FROM games WHERE season = %s AND week = 2", TEST_SEASON), ("SCHEDULED",))

        line = self.one("SELECT completions, pass_yards, pass_tds, pass_rating, line_source, t.abbreviation "
                        "FROM player_stats s JOIN teams t ON t.id = s.team_id WHERE game_id = %s AND player_id = %s",
                        game[0], qb[0])
        self.assertEqual(line, (22, 264, 3, Decimal("144.4"), "CAPTURED", "CHI"))
        kr = self.one("SELECT returns, yards FROM game_stat_kickreturn k JOIN players x ON x.id = k.player_id "
                      "WHERE game_id = %s AND x.madden_pgid = 900002", game[0])
        self.assertEqual(kr, (2, 41))
        self.assertEqual(self.one("SELECT downs_played FROM game_stat_general WHERE game_id = %s AND player_id = %s",
                                  game[0], qb[0]), (65,))

        home = self.one("SELECT score, q1, q2, q3, q4, ot, passing_completions, passing_tds FROM team_stats "
                        "WHERE game_id = %s AND team_name = (SELECT name FROM teams WHERE abbreviation = 'CHI')", game[0])
        self.assertEqual(home, (21, 7, 7, 0, 7, 0, 22, 3))
        box = self.one("SELECT total_offense, passing_yards, rushing_yards, first_downs FROM team_stats "
                       "WHERE game_id = %s AND team_name = (SELECT name FROM teams WHERE abbreviation = 'CHI')", game[0])
        self.assertEqual(box, (351, 251, 100, 19))                               # from Madden's team box score
        away = self.one("SELECT passing_attempts, total_offense FROM team_stats WHERE game_id = %s "
                        "AND team_name = (SELECT name FROM teams WHERE abbreviation = 'AZ')", game[0])
        self.assertEqual(away, (0, 0))                                           # no box score: line totals only

        season = self.one("SELECT pass_yards, pass_tds, source FROM season_stats WHERE season = %s AND player_id = %s",
                          TEST_SEASON, qb[0])
        self.assertEqual(season, (264, 3, "CAPTURE"))                           # the year-0 row isn't this season

        contract = self.one("SELECT id, years_remaining, total_value, cut_penalty, status, source FROM player_contracts "
                            "WHERE player_id = %s AND season = %s", qb[0], TEST_SEASON)
        self.assertEqual(contract[1:], (4, 69_980_000, 12_180_000, "ACTIVE", "SCAN"))
        self.cur.execute("SELECT year, cap_hit FROM player_contract_years WHERE contract_id = %s ORDER BY year", (contract[0],))
        self.assertEqual(self.cur.fetchall()[0], (TEST_SEASON, 13_770_000))

        inj = self.one("SELECT week, injury_type, duration, weeks_remaining, t.abbreviation FROM injuries i "
                       "JOIN teams t ON t.id = i.team_id WHERE season = %s AND player_name = 'T. Catcher'", TEST_SEASON)
        self.assertEqual(inj, (2, "KNEE ACL SPRAIN", "2 - 4 WEEKS", 4, "CHI"))
        self.assertEqual(self.one("SELECT count(*) FROM injuries WHERE season = %s", TEST_SEASON), (1,))

        hl = self.one("SELECT highlights FROM game_highlights WHERE game_id = %s", game[0])[0]
        self.assertEqual(sum(p["points"] for p in hl if p["team"] == "CHI"), 21)
        self.assertEqual(sum(p["points"] for p in hl if p["team"] == "AZ"), 10)
        self.assertTrue(r["league_state"].startswith("kept"))                   # 2099 isn't the league's season

    def draft_row(self, pgid):
        self.cur.execute("SELECT draft_round, draft_pick, t.abbreviation FROM players x "
                         "LEFT JOIN teams t ON t.id = x.draft_team_id WHERE x.madden_pgid = %s", (pgid,))
        return self.cur.fetchone()

    def test_load_stores_madden_draft_facts_and_fills_nulls_only(self):
        # reader v9: Madden's PLYR_DRAFTROUND/PICK/TEAM per player (§7 decision 10). 900001 is a 3rd-round pick of
        # ARI (TeamIndex 1), 900002 is undrafted, 900003 is a 7th-round pick of CHI (TeamIndex 0).
        snap = tiny_snapshot()
        snap["players"][0].update(draft_round=3, draft_pick=77, draft_team_index=1)
        snap["players"][1].update(draft_round=None, draft_pick=None, draft_team_index=None)
        snap["players"][2].update(draft_round=7, draft_pick=224, draft_team_index=0)
        r = ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.assertEqual((r["players_drafted"], r["players_undrafted"], r["players_draft_filled"]), (2, 1, 0))
        self.assertEqual(self.draft_row(900001), (3, 77, "AZ"))
        self.assertEqual(self.draft_row(900002), (None, None, None))
        self.assertEqual(self.draft_row(900003), (7, 224, "CHI"))

        # A row loaded before the reader change (draft facts still NULL) picks them up on the next load...
        self.cur.execute("UPDATE players SET draft_round = NULL, draft_pick = NULL, draft_team_id = NULL "
                         "WHERE madden_pgid = 900001")
        r = ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.assertEqual(r["players_draft_filled"], 1)
        self.assertEqual(self.draft_row(900001), (3, 77, "AZ"))

        # ... and a stored value is never overwritten by a later (or different) snapshot.
        changed = tiny_snapshot()
        changed["players"][0].update(draft_round=5, draft_pick=12, draft_team_index=0)
        changed["players"][1].update(draft_round=None, draft_pick=None, draft_team_index=None)
        changed["players"][2].update(draft_round=7, draft_pick=224, draft_team_index=0)
        r = ls.load_snapshot(self.cur, changed, season=TEST_SEASON)
        self.assertEqual(r["players_draft_filled"], 0)
        self.assertEqual(self.draft_row(900001), (3, 77, "AZ"))

    def test_v4_load_stores_madden_depth_charts(self):
        r = ls.load_snapshot(self.cur, v4_snapshot(), season=TEST_SEASON)
        self.assertEqual((r["depth_charts"], r["depth_chart_rows"]), (2, 2))
        self.assertEqual(r["settings_warnings"], [])
        self.cur.execute("SELECT d.position_slot, d.depth, x.madden_pgid FROM depth_charts d JOIN players x "
                         "ON x.id = d.player_id JOIN teams t ON t.id = d.team_id WHERE d.season = %s AND d.week = 2 "
                         "AND d.source = 'MADDEN' AND t.abbreviation = 'CHI' ORDER BY 1", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [("QB", 1, 900001), ("WR", 1, 900002)])

    def test_v5_load_stores_team_ratings(self):
        self.cur.execute("SELECT id FROM teams WHERE abbreviation = 'CHI'")
        chi = self.cur.fetchone()[0]
        self.cur.execute("INSERT INTO team_seasons (team_id, season, watchability_index) VALUES (%s, %s, 42.5)",
                         (chi, TEST_SEASON))
        r = ls.load_snapshot(self.cur, v5_snapshot(), season=TEST_SEASON)
        self.assertEqual(r["team_ratings"], 2)
        self.cur.execute("SELECT t.abbreviation, s.team_ovr, s.off_ovr, s.def_ovr, s.watchability_index FROM team_seasons s "
                         "JOIN teams t ON t.id = s.team_id WHERE s.season = %s ORDER BY 1", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [("AZ", 74, 72, 77, 0.0), ("CHI", 85, 88, 83, 42.5)])   # other columns kept

    def test_v5_load_writes_the_coming_class_once(self):
        r = ls.load_snapshot(self.cur, v5_snapshot(), season=TEST_SEASON, capture_folder="save_run_1")
        self.assertEqual((r["draft_prospects"], r["draft_class"]), (2, f"{TEST_SEASON + 1} board loaded from the save"))
        self.cur.execute("SELECT id, projected_pick, full_name, position, ovr, source_capture FROM draft_prospects "
                         "WHERE draft_season = %s ORDER BY 2", (TEST_SEASON + 1,))
        rows = self.cur.fetchall()
        self.assertEqual([r[1:] for r in rows], [(1, "Second Rounder", "LEDG", 70, "save_run_1"),
                                                 (2, "Draft Prospect", "QB", 80, "save_run_1")])
        r = ls.load_snapshot(self.cur, v5_snapshot(), season=TEST_SEASON)       # the next save: the board is kept
        self.assertNotIn("draft_prospects", r)
        self.assertTrue(r["draft_class"].startswith("kept"))
        self.cur.execute("SELECT id FROM draft_prospects WHERE draft_season = %s ORDER BY projected_pick", (TEST_SEASON + 1,))
        self.assertEqual([x[0] for x in self.cur.fetchall()], [x[0] for x in rows])

    def test_v6_load_stores_the_team_cap(self):
        ls.load_snapshot(self.cur, v6_snapshot(), season=TEST_SEASON)
        self.cur.execute("SELECT cap, rollover, adjusted_cap, cap_space, salaries, cap_penalty, total_spend, "
                         "next_rookie_reserve, derived_at FROM team_cap_seasons c JOIN teams t ON t.id = c.team_id "
                         "WHERE c.season = %s AND t.abbreviation = 'CHI'", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchone(), (301_200_000, 13_800_000, 315_000_000, 11_690_000, 278_680_000,
                                               24_630_000, 303_310_000, 12_190_000, None))
        # read, not derived; the rookie reserve is pick #1's first-year hit x 1.016 (CHI holds it in draft_picks)

    def test_v3_load_has_no_v4_keys(self):
        r = ls.load_snapshot(self.cur, tiny_snapshot(), season=TEST_SEASON)
        self.assertNotIn("depth_charts", r)
        self.assertNotIn("league_settings", r)
        self.assertNotIn("team_ratings", r)
        self.assertNotIn("draft_class", r)
        self.assertNotIn("team_caps", r)

    def test_league_state_moves_forward_only(self):
        self.cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
        season, week = self.cur.fetchone()
        report = {}
        ls.update_league_state(self.cur, season, week + 1, report)
        self.assertEqual(self.one("SELECT current_week FROM league_state WHERE id = 1"), (week + 1,))
        ls.update_league_state(self.cur, season, week, report)
        self.assertEqual(self.one("SELECT current_week FROM league_state WHERE id = 1"), (week + 1,))
        ls.update_league_state(self.cur, season + 1, 1, report)
        self.assertEqual(self.one("SELECT current_season, current_week FROM league_state WHERE id = 1"), (season + 1, 1))
        ls.update_league_state(self.cur, season + 5, 3, report)
        self.assertEqual(self.one("SELECT current_season FROM league_state WHERE id = 1"), (season + 1,))

    def test_captured_highlights_are_kept(self):
        snap = tiny_snapshot()
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        gid = self.one("SELECT id FROM games WHERE season = %s AND week = 1", TEST_SEASON)[0]
        real = [{"quarter": "Q1", "clock": "9:12", "play_type": "PASS", "play": "A REAL CAPTURED PLAY"}]
        self.cur.execute("UPDATE game_highlights SET highlights = %s WHERE game_id = %s", (json.dumps(real), gid))
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.assertEqual(self.one("SELECT highlights FROM game_highlights WHERE game_id = %s", gid)[0], real)

    def test_reload_is_idempotent(self):
        snap = tiny_snapshot()
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        r = ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.assertEqual(r["players_created"], 0)
        self.assertEqual(r["players_created_ids"], {})
        self.assertEqual(self.one("SELECT count(*) FROM player_stats s JOIN games g ON g.id = s.game_id "
                                  "WHERE g.season = %s", TEST_SEASON), (2,))
        self.assertEqual(self.one("SELECT count(*) FROM games WHERE season = %s", TEST_SEASON), (2,))

    def test_reload_after_a_retirement_keeps_the_retirees_game_lines(self):
        """audit-cp 6e665cbc F1: reloading a loaded season must not erase a retired player's game lines.

        Only LOADED_STATUSES players are re-inserted, so the game-wide delete used to wipe every line a retiree
        had while a live player's line in the same game was being replaced (51 of 53 retirees in
        `madden_tune_rply` lost theirs)."""
        snap = tiny_snapshot()
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        gid = self.one("SELECT id FROM games WHERE season = %s AND week = 1", TEST_SEASON)[0]
        catcher = self.one("SELECT id FROM players WHERE madden_pgid = 900002")[0]
        self.assertEqual(self.one("SELECT returns, yards FROM game_stat_kickreturn "
                                  "WHERE game_id = %s AND player_id = %s", gid, catcher), (2, 41))

        # The returner retires; the passer stays live and his line is corrected in the same snapshot.
        reloaded = tiny_snapshot()
        reloaded["players"][1]["status"] = "Retired"
        reloaded["players"][0]["game_stats"][0]["stats"].update(PASSCOMPLETED=30, PASSYARDS=300)
        r = ls.load_snapshot(self.cur, reloaded, season=TEST_SEASON)
        self.assertEqual(r["retirements"], 1)

        # His stored kick-return and receiving lines survive the reload ...
        self.assertEqual(self.one("SELECT returns, yards FROM game_stat_kickreturn "
                                  "WHERE game_id = %s AND player_id = %s", gid, catcher), (2, 41))
        self.assertEqual(self.one("SELECT receptions, rec_yards FROM player_stats "
                                  "WHERE game_id = %s AND player_id = %s", gid, catcher), (6, 90))
        # ... and the live passer's line was replaced, not duplicated.
        passer = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]
        self.assertEqual(self.one("SELECT count(*), max(completions), max(pass_yards) FROM player_stats "
                                  "WHERE game_id = %s AND player_id = %s", gid, passer), (1, 30, 300))

    def attribute_rows(self, pgid):
        self.cur.execute("SELECT a.season, a.capture_folder, a.flags, a.ratings FROM player_attributes a "
                         "JOIN players p ON p.id = a.player_id WHERE p.madden_pgid = %s ORDER BY a.id", (pgid,))
        return self.cur.fetchall()

    def test_attributes_written_only_when_ratings_change(self):
        snap = tiny_snapshot()
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON, capture_folder="week1")

        # Next week's capture, ratings unchanged: nothing new
        r = ls.load_snapshot(self.cur, snap, season=TEST_SEASON, capture_folder="week2")
        self.assertEqual((r["player_attributes"], r["player_attributes_unchanged"]), (0, 3))
        self.assertEqual(len(self.attribute_rows(900001)), 1)

        # A rating moves mid-season: one new row for that player, flagged
        changed = tiny_snapshot()
        changed["players"][0]["ratings"] = {"Speed": 84, "Awareness": 80, "ThrowPower": 92}
        r = ls.load_snapshot(self.cur, changed, season=TEST_SEASON, capture_folder="week3")
        self.assertEqual((r["player_attributes"], r["player_attributes_in_season_changes"]), (1, 1))
        rows = self.attribute_rows(900001)
        self.assertEqual([(f, x) for _, f, x, _ in rows], [("week1", "native_save"), ("week3", "in_season_change")])

        # Reloading a stored capture rewrites its own row, compared with what came before it
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON, capture_folder="week1")
        r = ls.load_snapshot(self.cur, changed, season=TEST_SEASON, capture_folder="week3")
        self.assertEqual(r["player_attributes_in_season_changes"], 1)
        self.assertEqual(len(self.attribute_rows(900001)), 2)

        # New season: a baseline row even with the same ratings
        r = ls.load_snapshot(self.cur, changed, season=TEST_SEASON + 1, capture_folder="next_season")
        self.assertEqual(r["player_attributes_in_season_changes"], 0)
        self.assertEqual(self.attribute_rows(900001)[-1][:3], (TEST_SEASON + 1, "next_season", "native_save"))

    def test_two_players_can_share_a_name_and_position_in_one_game(self):
        # Javonte Williams and Josh Williams are both "J. Williams" at HB, and Madden has them in
        # the same game when their teams meet; the unique key used to ignore the team and the
        # second line was refused, failing a whole tuning season's ingest (2026-11-10).
        ls.load_snapshot(self.cur, tiny_snapshot(), season=TEST_SEASON)
        game = self.one("SELECT g.id FROM games g JOIN teams h ON h.id = g.home_team_id "
                        "JOIN teams a ON a.id = g.away_team_id WHERE g.season = %s LIMIT 1", TEST_SEASON)[0]
        teams = [self.one("SELECT home_team_id FROM games WHERE id = %s", game)[0],
                 self.one("SELECT away_team_id FROM games WHERE id = %s", game)[0]]
        for team in teams:
            self.cur.execute("INSERT INTO player_stats (game_id, player_name, team_id, position, rush_attempts) "
                             "VALUES (%s, 'J. Williams', %s, 'HB', 5)", (game, team))
        self.assertEqual(self.one("SELECT count(*) FROM player_stats WHERE game_id = %s AND player_name = 'J. Williams'",
                                  game), (2,))

    def test_new_counter_columns_load_from_stat_rows(self):
        snap = tiny_snapshot()
        extra = {"RECEIVEDROPS": 2, "RUSH20YARDRUNS": 1, "BIGHITS": 3, "CTHALLOWED": 4,
                 "OLINEPANCAKES": 5, "GAMESSTARTED": 1}
        snap["players"][0]["game_stats"][0]["stats"].update(extra)
        snap["players"][0]["season_stats"][0]["stats"].update(extra)
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        pid = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]
        gid = self.one("SELECT id FROM games WHERE season = %s AND week = 1", TEST_SEASON)[0]
        self.assertEqual(self.one("SELECT rec_drops, rush_20plus FROM player_stats WHERE game_id = %s AND player_id = %s",
                                  gid, pid), (2, 1))
        self.assertEqual(self.one("SELECT rec_drops, rush_20plus FROM season_stats WHERE season = %s AND player_id = %s",
                                  TEST_SEASON, pid), (2, 1))
        self.assertEqual(self.one("SELECT big_hits, catches_allowed FROM game_stat_defense WHERE game_id = %s "
                                  "AND player_id = %s", gid, pid), (3, 4))
        self.assertEqual(self.one("SELECT big_hits, catches_allowed FROM season_stat_defense WHERE season = %s "
                                  "AND player_id = %s", TEST_SEASON, pid), (3, 4))
        self.assertEqual(self.one("SELECT pancakes FROM game_stat_blocking WHERE game_id = %s AND player_id = %s",
                                  gid, pid), (5,))
        self.assertEqual(self.one("SELECT pancakes FROM season_stat_blocking WHERE season = %s AND player_id = %s",
                                  TEST_SEASON, pid), (5,))
        self.assertEqual(self.one("SELECT downs_played, games_started FROM game_stat_general WHERE game_id = %s "
                                  "AND player_id = %s", gid, pid), (65, 1))
        self.assertEqual(self.one("SELECT games_played, downs_played, games_started FROM season_stat_general "
                                  "WHERE season = %s AND player_id = %s", TEST_SEASON, pid), (1, 65, 1))
        # The line views carry the six appended columns, in order, for existing readers.
        self.assertEqual(self.one("SELECT rec_drops, rush_20plus, def_big_hits, def_catches_allowed, blk_pancakes, "
                                  "games_started FROM season_stat_lines WHERE season = %s AND player_id = %s",
                                  TEST_SEASON, pid), (2, 1, 3, 4, 5, 1))
        self.assertEqual(self.one("SELECT rec_drops, rush_20plus, def_big_hits, def_catches_allowed, blk_pancakes, "
                                  "games_started FROM game_stat_lines WHERE game_id = %s AND player_id = %s",
                                  gid, pid), (2, 1, 3, 4, 5, 1))

    def test_a_player_who_did_not_start_writes_zero_games_started(self):
        # L3: GAMESSTARTED is a count; a non-starter's present zero is stored as 0, not NULL.
        snap = tiny_snapshot()
        snap["players"][1]["game_stats"][0]["stats"].update(
            GAMESPLAYED=1, GAMESSTARTED=0, DOWNSPLAYED=12)
        snap["players"][1]["season_stats"] = [{"kind": "offense", "stats": {
            "SEAS_YEAR": 1, "RECEIVECATCHES": 6, "RECEIVEYARDS": 90, "GAMESPLAYED": 1,
            "GAMESSTARTED": 0, "DOWNSPLAYED": 12}}]
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        gid = self.one("SELECT id FROM games WHERE season = %s AND week = 1", TEST_SEASON)[0]
        pid = self.one("SELECT id FROM players WHERE madden_pgid = 900002")[0]
        self.assertEqual(self.one("SELECT games_started, downs_played FROM game_stat_general "
                                  "WHERE game_id = %s AND player_id = %s", gid, pid), (0, 12))
        self.assertEqual(self.one("SELECT games_started, downs_played FROM season_stat_general "
                                  "WHERE season = %s AND player_id = %s", TEST_SEASON, pid), (0, 12))

    def test_career_counters_load_and_a_reload_replaces_the_week(self):
        r = ls.load_snapshot(self.cur, v10_snapshot(), season=TEST_SEASON)
        self.assertEqual(r["career_counter_rows"], 2)
        self.assertEqual(r["career_counters"], f"2 rows (season {TEST_SEASON} week 1 WEEK)")
        self.cur.execute("SELECT p.madden_pgid, c.madden_table, c.counters, c.games_played, c.week "
                         "FROM player_career_counters c JOIN players p ON p.id = c.player_id "
                         "WHERE c.season = %s ORDER BY p.madden_pgid", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [
            (900001, "CareerOffensiveStats", {"GAMESPLAYED": 12, "TARGETS": 40, "ROUTESRUN": 120,
                                              "SHORTPASS_ATTEMPTS": 5}, 12, 1),
            (900002, "CareerOffensiveStats", {"GAMESPLAYED": 8, "TARGETS": 25}, 8, 1)])

        again = v10_snapshot()                                 # the same week loaded again: replaced, not duplicated
        again["players"][0]["career_stats"]["stats"].update(GAMESPLAYED=13, TARGETS=44)
        r = ls.load_snapshot(self.cur, again, season=TEST_SEASON)
        self.assertEqual(r["career_counter_rows"], 2)
        self.assertEqual(self.one("SELECT count(*) FROM player_career_counters WHERE season = %s", TEST_SEASON), (2,))
        self.assertEqual(self.one("SELECT counters, games_played FROM player_career_counters c JOIN players p "
                                  "ON p.id = c.player_id WHERE c.season = %s AND p.madden_pgid = 900001",
                                  TEST_SEASON)[:2],
                         ({"GAMESPLAYED": 13, "TARGETS": 44, "ROUTESRUN": 120, "SHORTPASS_ATTEMPTS": 5}, 13))

    def test_a_loaded_first_row_keeps_the_games_its_load_saw(self):
        # 2027_02_29 / audit-5 L2: the loader stores the games the snapshot's own season line reported, so a
        # later load growing season_stat_general cannot turn the first row PARTIAL retrospectively.
        ls.load_snapshot(self.cur, v10_snapshot(), season=TEST_SEASON)
        pid = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]
        self.assertEqual(self.one("SELECT season_games FROM player_career_counters WHERE player_id = %s", pid), (1,))
        self.assertEqual(self.one("SELECT status, games_covered FROM player_week_counters "
                                  "WHERE player_id = %s", pid), ("PARTIAL", 1))
        self.cur.execute("UPDATE season_stat_general SET games_played = 5 WHERE season = %s AND player_id = %s",
                         (TEST_SEASON, pid))                  # a later load's season line
        self.assertEqual(self.one("SELECT status, games_covered FROM player_week_counters "
                                  "WHERE player_id = %s", pid), ("PARTIAL", 1))

    def test_off_season_career_counters_use_a_sentinel_key(self):
        snap = v10_snapshot()
        snap["season"].update(week_type="OffSeason", week_index=0)
        r = ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.assertEqual(r["career_counters"], f"2 rows (season {TEST_SEASON} week -1 OFFSEASON)")
        self.assertEqual(self.one("SELECT DISTINCT week, stage FROM player_career_counters WHERE season = %s",
                                  TEST_SEASON), (-1, "OFFSEASON"))

    def test_career_counter_views_report_statuses(self):
        ls.load_snapshot(self.cur, tiny_snapshot(), season=TEST_SEASON)
        pid = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]
        rows = [(0, "CareerOffensiveStats", {"GAMESPLAYED": 0, "TARGETS": 10}),
                (1, "CareerOffensiveStats", {"GAMESPLAYED": 1, "TARGETS": 12}),
                (2, "CareerOffensiveStats", {"GAMESPLAYED": 1, "TARGETS": 12}),
                (3, "CareerOffensiveStats", {"GAMESPLAYED": 0, "TARGETS": 12}),
                (4, "CareerOffensiveKPReturnStats", {"GAMESPLAYED": 0, "TARGETS": 100}),
                (5, "CareerOffensiveKPReturnStats", {"GAMESPLAYED": 1, "TARGETS": 103})]
        # season_games is what each load's own season line said (the loader writes it, 2027_02_29): one game.
        for week, table, counters in rows:
            self.cur.execute("INSERT INTO player_career_counters (season, week, player_id, madden_table, counters, "
                             "games_played, season_games) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                             (TEST_SEASON, week, pid, table, json.dumps(counters), counters["GAMESPLAYED"], 1))
        self.cur.execute("SELECT week, status, games_covered, delta ->> 'TARGETS', targets, madden_routes "
                         "FROM player_week_counters WHERE season = %s AND player_id = %s ORDER BY week",
                         (TEST_SEASON, pid))
        # The first career row is PARTIAL (L2): the player's season row says one game was played, so that load's
        # game is reported as lost instead of a BASELINE that silently drops it.
        self.assertEqual(self.cur.fetchall(), [
            (0, "PARTIAL", 1, None, None, None),
            (1, "OK", 1, "2", 2, None),                 # the week's difference, and NULL for an absent field
            (2, "NO_GAMES", 0, "0", 0, None),
            (3, "RESET", -1, None, None, None),         # games_played fell
            (4, "TABLE_CHANGED", 0, None, None, None),  # the career row changed table
            (5, "OK", 1, "3", 3, None)])
        self.assertEqual(self.one("SELECT games_covered, weeks_unknown, weeks_partial, games_lost, "
                                  "weeks_no_games, delta ->> 'TARGETS', targets "
                                  "FROM player_season_counters WHERE season = %s AND player_id = %s",
                                  TEST_SEASON, pid), (2, 2, 1, 1, 1, "5", 5))

    def test_missing_career_counters_table_reports_and_writes_nothing(self):
        snap = v10_snapshot()
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)          # the fixture rows are there to find
        pid = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]
        self.cur.execute("ALTER TABLE player_career_counters RENAME TO player_career_counters_off")
        report = {}
        players = {p["pgid"]: (pid if p["pgid"] == 900001 else pid + 1, None, p["position"], "x")
                   for p in snap["players"]}
        ls.load_career_counters(self.cur, snap, TEST_SEASON, players, None, report)
        self.assertEqual(report, {"career_counters": "table missing"})
        self.cur.execute("ALTER TABLE player_career_counters_off RENAME TO player_career_counters")
        self.assertEqual(self.one("SELECT count(*) FROM player_career_counters WHERE season = %s", TEST_SEASON), (2,))

    def test_season_stats_same_name_teammates_disambiguated(self):
        """(a) Two same-name/team/pos players get distinct season_stats names; (b) rerun is stable;
        (c) a player traded onto a team with his list-name twin updates cleanly; (d) full-name collision falls back."""
        def make_wr(pgid, first, last, team_idx, catches):
            return {"pgid": pgid, "row": pgid, "first_name": first, "last_name": last, "position": "WR",
                    "archetype": "WR_Slot", "status": "Signed", "team_index": team_idx, "age": 24, "years_pro": 2,
                    "jersey": 10 + (pgid % 80), "height_in": 73, "weight_lbs": 200, "dev_trait": "Star",
                    "overall": 78, "ratings": {"Speed": 90}, "game_stats": [],
                    "season_stats": [{"kind": "offense",
                                      "stats": {"SEAS_YEAR": 1, "RECEIVECATCHES": catches, "RECEIVEYARDS": catches * 12}}],
                    "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}}

        snap = tiny_snapshot()
        snap["players"].extend([
            make_wr(900010, "Adonai", "Mitchell", 0, 20),
            make_wr(900011, "Ashton", "Mitchell", 0, 15),
            make_wr(900012, "Alex", "Mitchell", 1, 10),
        ])
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)

        self.cur.execute("""
            SELECT p.madden_pgid, s.player_id, s.player_name, s.team_id, s.position
            FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid IN (900010, 900011, 900012)
            ORDER BY p.madden_pgid""", (TEST_SEASON,))
        first_rows = self.cur.fetchall()
        self.assertEqual([r[2] for r in first_rows], ["A. Mitchell", "Ashton Mitchell", "A. Mitchell"])

        # (b) Rerun gives identical names and row counts.
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.cur.execute("""
            SELECT p.madden_pgid, s.player_id, s.player_name, s.team_id, s.position
            FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid IN (900010, 900011, 900012)
            ORDER BY p.madden_pgid""", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), first_rows)

        # (c) Player 900012 traded from team 1 (ARI) to team 0 (CHI), colliding with 900010 on DO UPDATE.
        snap["players"][-1]["team_index"] = 0
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        self.cur.execute("""
            SELECT p.madden_pgid, s.player_name
            FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid IN (900010, 900011, 900012)
            ORDER BY p.madden_pgid""", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(),
                         [(900010, "A. Mitchell"), (900011, "Ashton Mitchell"), (900012, "Alex Mitchell")])

        # Full-name collision: another Ashton Mitchell on CHI falls back to "Ashton Mitchell (<player_id>)".
        snap["players"].append(make_wr(900013, "Ashton", "Mitchell", 0, 5))
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        row = self.one("""
            SELECT s.player_id, s.player_name FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid = 900013""", TEST_SEASON)
        self.assertEqual(row[1], f"Ashton Mitchell ({row[0]})")

    def test_season_stats_s1_null_holder_s2a_traded_first_s3_pos_move(self):
        """M-3739 F1/F2: (S1) legacy NULL-player_id row counts as occupied; (S2a) traded player listed first
        updates cleanly; (S3) holder moving WR->TE on same team while twin stays at WR updates cleanly."""
        def make_player(pgid, first, last, pos, team_idx, catches):
            return {"pgid": pgid, "row": pgid, "first_name": first, "last_name": last, "position": pos,
                    "archetype": "WR_Slot" if pos == "WR" else "TE_VerticalThreat", "status": "Signed",
                    "team_index": team_idx, "age": 24, "years_pro": 2, "jersey": 10 + (pgid % 80),
                    "height_in": 73, "weight_lbs": 210, "dev_trait": "Star", "overall": 78,
                    "ratings": {"Speed": 90}, "game_stats": [],
                    "season_stats": [{"kind": "offense",
                                      "stats": {"SEAS_YEAR": 1, "RECEIVECATCHES": catches, "RECEIVEYARDS": catches * 10}}],
                    "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}}

        # S1: legacy NULL-player_id row holds ('A. Mitchell', team 0, 'WR')
        self.cur.execute("SELECT id FROM teams WHERE abbreviation = 'CHI'")
        chi_id = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO season_stats (season, player_id, player_name, team_id, position, receptions) "
            "VALUES (%s, NULL, 'A. Mitchell', %s, 'WR', 9)",
            (TEST_SEASON, chi_id),
        )
        snap = tiny_snapshot()
        snap["players"].append(make_player(900020, "Adonai", "Mitchell", "WR", 0, 12))
        ls.load_snapshot(self.cur, snap, season=TEST_SEASON)
        row = self.one("""
            SELECT s.player_name FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid = 900020""", TEST_SEASON)
        self.assertEqual(row[0], "Adonai Mitchell")

        # S2a: Adonai ('A. Mitchell' on CHI via fresh snapshot) & Ashton ('Ashton Mitchell' on CHI) ->
        # Ashton traded CHI->ARI and listed FIRST in snapshot.
        self.cur.execute("DELETE FROM season_stats WHERE season = %s AND player_id IS NULL", (TEST_SEASON,))
        snap2 = tiny_snapshot()
        snap2["players"].extend([
            make_player(900021, "Adonai", "Mitchell", "WR", 0, 20),
            make_player(900022, "Ashton", "Mitchell", "WR", 0, 15),
        ])
        ls.load_snapshot(self.cur, snap2, season=TEST_SEASON)
        # Trade Ashton to ARI (team_index 1) and put Ashton FIRST
        snap2_traded = tiny_snapshot()
        snap2_traded["players"].extend([
            make_player(900022, "Ashton", "Mitchell", "WR", 1, 16),
            make_player(900021, "Adonai", "Mitchell", "WR", 0, 21),
        ])
        ls.load_snapshot(self.cur, snap2_traded, season=TEST_SEASON)
        self.cur.execute("""
            SELECT p.madden_pgid, s.player_name, s.team_id
            FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid IN (900021, 900022)
            ORDER BY p.madden_pgid""", (TEST_SEASON,))
        rows_s2a = self.cur.fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows_s2a], [(900021, "A. Mitchell"), (900022, "A. Mitchell")])

        # S3: both back on CHI, Adonai moves WR -> TE while Ashton (listed FIRST) takes 'A. Mitchell' at WR.
        snap3 = tiny_snapshot()
        snap3["players"].extend([
            make_player(900022, "Ashton", "Mitchell", "WR", 0, 18),
            make_player(900021, "Adonai", "Mitchell", "TE", 0, 22),
        ])
        ls.load_snapshot(self.cur, snap3, season=TEST_SEASON)
        self.cur.execute("""
            SELECT p.madden_pgid, s.player_name, s.position
            FROM season_stats s JOIN players p ON p.id = s.player_id
            WHERE s.season = %s AND p.madden_pgid IN (900021, 900022)
            ORDER BY p.madden_pgid""", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [(900021, "A. Mitchell", "TE"), (900022, "A. Mitchell", "WR")])

    def test_load_players_clears_reused_pgid_and_rematches_moved_player(self):
        """Reused pgids (e.g. retired veteran's pgid given to a new Draft prospect) clear the old player's
        madden_pgid, and a player who moved to a new pgid is re-matched by identity."""
        snap1 = tiny_snapshot()
        snap1["players"].extend([
            {"pgid": 900030, "row": 900030, "first_name": "Jordan", "last_name": "Phillips", "position": "DT",
             "archetype": "DT_RunStopper", "status": "Signed", "team_index": 0, "age": 35, "years_pro": 13,
             "jersey": 99, "height_in": 78, "weight_lbs": 330, "dev_trait": "Normal", "overall": 72,
             "draft_round": 2, "draft_pick": 20, "ratings": {}, "game_stats": [], "season_stats": [],
             "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}},
            {"pgid": 900031, "row": 900031, "first_name": "Moved", "last_name": "Veteran", "position": "QB",
             "archetype": "QB_FieldGeneral", "status": "Signed", "team_index": 0, "age": 28, "years_pro": 5,
             "jersey": 12, "height_in": 75, "weight_lbs": 220, "dev_trait": "Star", "overall": 82,
             "draft_round": 1, "draft_pick": 5, "ratings": {}, "game_stats": [], "season_stats": [],
             "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}},
        ])
        ls.load_snapshot(self.cur, snap1, season=TEST_SEASON)
        pid_jp = self.one("SELECT id FROM players WHERE madden_pgid = 900030")[0]
        pid_mv = self.one("SELECT id FROM players WHERE madden_pgid = 900031")[0]
        # Give Jordan Phillips an ACTIVE contract so F3's superseding is verified too
        self.cur.execute("SELECT id FROM teams WHERE abbreviation = 'CHI'")
        chi_id = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO player_contracts (player_id, team_id, season, source, status, total_value, "
            "years_remaining) VALUES (%s, %s, %s, 'SCAN', 'ACTIVE', 1000000, 1)",
            (pid_jp, chi_id, TEST_SEASON),
        )

        # Snapshot 2: 900030 is now a Draft prospect, 900031 is another Draft prospect, Moved Veteran moved to 900032
        snap2 = tiny_snapshot()
        snap2["players"].extend([
            {"pgid": 900030, "row": 900030, "first_name": "Carlos", "last_name": "Medrano", "position": "HB",
             "archetype": "HB_ElusiveBack", "status": "Draft", "team_index": 32, "age": 22, "years_pro": 0,
             "jersey": 25, "height_in": 70, "weight_lbs": 205, "dev_trait": "Normal", "overall": 70,
             "draft_round": 3, "draft_pick": 15, "ratings": {}, "game_stats": [], "season_stats": [],
             "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}},
            {"pgid": 900031, "row": 900031, "first_name": "Draft", "last_name": "Rookie", "position": "CB",
             "archetype": "CB_ManToMan", "status": "Draft", "team_index": 32, "age": 21, "years_pro": 0,
             "jersey": 21, "height_in": 72, "weight_lbs": 190, "dev_trait": "Normal", "overall": 71,
             "ratings": {}, "game_stats": [], "season_stats": [],
             "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}},
            {"pgid": 900032, "row": 900032, "first_name": "Moved", "last_name": "Veteran", "position": "QB",
             "archetype": "QB_FieldGeneral", "status": "Signed", "team_index": 0, "age": 28, "years_pro": 5,
             "jersey": 12, "height_in": 75, "weight_lbs": 220, "dev_trait": "Star", "overall": 82,
             "draft_round": 1, "draft_pick": 5, "ratings": {}, "game_stats": [], "season_stats": [],
             "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}},
        ])
        r2 = ls.load_snapshot(self.cur, snap2, season=TEST_SEASON)
        self.assertEqual(r2["pgids_cleared"], 2)
        self.assertEqual(r2["pgids_rematched"], 1)
        self.assertEqual(r2["pgids_cleared_unrematched"], 1)
        self.assertEqual(r2["players_created"], 0)
        self.assertIsNone(self.one("SELECT madden_pgid FROM players WHERE id = %s", pid_jp)[0])
        self.assertEqual(self.one("SELECT madden_pgid FROM players WHERE id = %s", pid_mv)[0], 900032)
        # F3: un-rematched pid_jp is released from roster and its ACTIVE contract is SUPERSEDED
        self.assertEqual(
            self.one("SELECT team_id, released_week FROM player_seasons WHERE player_id = %s AND season = %s",
                     pid_jp, TEST_SEASON),
            (None, 0),
        )
        self.assertEqual(
            self.one("SELECT status FROM player_contracts WHERE player_id = %s AND season = %s",
                     pid_jp, TEST_SEASON)[0],
            "SUPERSEDED",
        )

    def test_same_pgid_changed_draft_facts_keeps_pid_and_creates_zero(self):
        """M-3748 F1: same pgid + same name + changed draft facts (e.g. after Mu's UDFA redraft) must keep
        the existing player_id, clear 0 pgids, and create 0 players."""
        snap1 = tiny_snapshot()
        snap1["players"][0].update(draft_round=1, draft_pick=8, draft_team_index=0)
        ls.load_snapshot(self.cur, snap1, season=TEST_SEASON)
        pid0 = self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0]

        snap2 = tiny_snapshot()
        snap2["players"][0].update(draft_round=2, draft_pick=9, draft_team_index=1)
        r2 = ls.load_snapshot(self.cur, snap2, season=TEST_SEASON)
        self.assertEqual(r2["pgids_cleared"], 0)
        self.assertEqual(r2["players_created"], 0)
        self.assertEqual(self.one("SELECT id FROM players WHERE madden_pgid = 900001")[0], pid0)

    def test_recycled_pgid_with_retired_row_keeps_one_retiree_and_never_retires_live_player(self):
        """F1 real-PG regression (P6REH3 pgid 2548 shape): loading Draft+Retired twice in both orders, then
        Signed+Retired across two loads, never duplicates the retiree, never sets retired_season on the live
        player, and never overwrites the retiree's draft facts from the live player."""
        for felix_first in (True, False):
            self.cur.execute("SAVEPOINT f1_order")
            try:
                snap0 = tiny_snapshot()
                snap0["season"] = {"calendar_year": TEST_SEASON, "franchise_year": TEST_SEASON,
                                   "week_type": "OffSeason", "week_index": 0, "stage": "OffSeason"}
                snap0["players"] = [
                    {"pgid": 902548, "row": 2119, "first_name": "F1Test", "last_name": "Retiree",
                     "position": "DT", "archetype": "DT_RunStopper", "status": "Retired", "team_index": 32,
                     "age": 34, "years_pro": 12, "jersey": 99, "height_in": 78, "weight_lbs": 330,
                     "dev_trait": "Normal", "overall": 71, "draft_round": 2, "draft_pick": 20,
                     "ratings": {}, "game_stats": [], "season_stats": [], "contract": None,
                     "injury": {"status": "Uninjured", "injured_reserve": False}},
                ]
                r0 = ls.load_snapshot(self.cur, snap0, season=TEST_SEASON)
                self.assertEqual(r0["retirements"], 1)
                pid_retiree = self.one("SELECT id FROM players WHERE full_name = 'F1Test Retiree'")[0]

                felix_draft = {
                    "pgid": 902548, "row": 2050, "first_name": "F1Test", "last_name": "Rookie",
                    "position": "HB", "archetype": "HB_ElusiveBack", "status": "Draft", "team_index": 32,
                    "age": 22, "years_pro": 0, "jersey": 25, "height_in": 70, "weight_lbs": 205,
                    "dev_trait": "Normal", "overall": 66, "draft_round": 3, "draft_pick": 6, "draft_team_index": 0,
                    "ratings": {}, "game_stats": [], "season_stats": [], "contract": None,
                    "injury": {"status": "Uninjured", "injured_reserve": False},
                }
                retiree_row = dict(snap0["players"][0])
                pair_draft = [felix_draft, retiree_row] if felix_first else [retiree_row, felix_draft]

                for wk in (1, 2):
                    s = tiny_snapshot()
                    s["season"] = {"calendar_year": TEST_SEASON + 1, "franchise_year": TEST_SEASON + 1,
                                   "week_type": "RegularSeason", "week_index": wk, "stage": "InSeason"}
                    s["players"] = [dict(x) for x in pair_draft]
                    rep = ls.load_snapshot(self.cur, s, season=TEST_SEASON + 1)
                    self.assertEqual(rep["pgids_cleared"], 0)
                    self.assertEqual(rep["retirements"], 0)
                    # Retiree's draft_team_id stays NULL (not filled from Rookie's Draft row).
                    self.assertIsNone(self.one("SELECT draft_team_id FROM players WHERE id = %s", pid_retiree)[0])

                felix_signed = dict(felix_draft, status="Signed", team_index=0)
                pair_signed = [felix_signed, retiree_row] if felix_first else [retiree_row, felix_signed]
                s3 = tiny_snapshot()
                s3["season"] = {"calendar_year": TEST_SEASON + 2, "franchise_year": TEST_SEASON + 2,
                                "week_type": "PreSeason", "week_index": 0, "stage": "PreSeason"}
                s3["players"] = [dict(x) for x in pair_signed]
                r3 = ls.load_snapshot(self.cur, s3, season=TEST_SEASON + 2)
                self.assertEqual(r3["pgids_cleared"], 1)
                self.assertEqual(r3["retirements"], 0)

                s4 = tiny_snapshot()
                s4["season"] = {"calendar_year": TEST_SEASON + 2, "franchise_year": TEST_SEASON + 2,
                                "week_type": "RegularSeason", "week_index": 1, "stage": "InSeason"}
                s4["players"] = [dict(x) for x in pair_signed]
                r4 = ls.load_snapshot(self.cur, s4, season=TEST_SEASON + 2)
                self.assertEqual(r4["pgids_cleared"], 0)
                self.assertEqual(r4["retirements"], 0)

                self.cur.execute("SELECT id, madden_pgid, retired_season FROM players WHERE full_name = 'F1Test Retiree'")
                self.assertEqual(self.cur.fetchall(), [(pid_retiree, None, TEST_SEASON)])
                self.cur.execute("SELECT id, madden_pgid, retired_season FROM players WHERE full_name = 'F1Test Rookie'")
                rookie_rows = self.cur.fetchall()
                self.assertEqual(len(rookie_rows), 1)
                self.assertEqual(rookie_rows[0][1:], (902548, None))
                self.cur.execute(
                    "SELECT season, player_id FROM player_retirements WHERE player_id = %s ORDER BY id",
                    (pid_retiree,),
                )
                self.assertEqual(self.cur.fetchall(), [(TEST_SEASON, pid_retiree)])
            finally:
                self.cur.execute("ROLLBACK TO SAVEPOINT f1_order")
                self.cur.execute("RELEASE SAVEPOINT f1_order")

    def test_load_retirements_unlinked_match_and_db_player_identities_real_pg(self):
        """M-4073 NEW-2 & NEW-3 real-PG regression: unlinked active WR namesake stays unretired; two recycled-pgid
        same-name retirees stay 2 rows with draft facts across 2 loads; Deps.db_player_identities includes unlinked."""
        from pipeline.league_office import Deps

        self.cur.execute("SAVEPOINT new2_new3_pg")
        try:
            # Case A: active unlinked WR namesake must not be stamped retired by an unrecycled DT retirement.
            self.cur.execute(
                "INSERT INTO players (player_name, full_name, madden_pgid, origin) "
                "VALUES ('N. ThreeWr', 'New3 NameSame', NULL, 'SAVE') RETURNING id"
            )
            pid_active_wr = self.cur.fetchone()[0]
            self.cur.execute(
                "INSERT INTO player_seasons (player_id, season, position) VALUES (%s, %s, 'WR')",
                (pid_active_wr, TEST_SEASON),
            )
            snap_a = tiny_snapshot()
            snap_a["season"] = {"calendar_year": TEST_SEASON, "franchise_year": TEST_SEASON,
                                "week_type": "RegularSeason", "week_index": 1, "stage": "InSeason"}
            snap_a["players"] = [
                {"pgid": 907777, "row": 1, "first_name": "New3", "last_name": "NameSame",
                 "position": "DT", "archetype": "DT_RunStopper", "status": "Retired", "team_index": 32,
                 "age": 34, "years_pro": 12, "jersey": 99, "height_in": 78, "weight_lbs": 330,
                 "dev_trait": "Normal", "overall": 71, "draft_round": 3, "draft_pick": 10,
                 "ratings": {}, "game_stats": [], "season_stats": [], "contract": None,
                 "injury": {"status": "Uninjured", "injured_reserve": False}},
            ]
            rep_a = {}
            ls.load_retirements(self.cur, snap_a, TEST_SEASON, {}, rep_a)
            self.assertEqual(rep_a["retirements"], 1)
            self.assertIsNone(self.one("SELECT retired_season FROM players WHERE id = %s", pid_active_wr)[0])

            # Case B: two distinct same-name retirees on recycled pgids stay 2 rows with draft facts across 2 loads.
            l1 = dict(tiny_snapshot()["players"][0], pgid=908001, first_name="New3", last_name="LiveOne", status="Signed")
            l2 = dict(tiny_snapshot()["players"][0], pgid=908002, first_name="New3", last_name="LiveTwo", status="Signed")
            r1 = dict(snap_a["players"][0], pgid=908001, row=12, first_name="New3", last_name="TwinRet",
                      position="DT", draft_round=2, draft_pick=5)
            r2 = dict(snap_a["players"][0], pgid=908002, row=13, first_name="New3", last_name="TwinRet",
                      position="WR", draft_round=6, draft_pick=30)
            snap_b = dict(snap_a, players=[l1, l2, r1, r2])
            rep_b1 = {}
            ls.load_retirements(self.cur, snap_b, TEST_SEASON, {}, rep_b1)
            self.assertEqual(rep_b1["retirements"], 2)
            self.cur.execute(
                "SELECT id, madden_pgid, retired_season, draft_round, draft_pick FROM players "
                "WHERE full_name = 'New3 TwinRet' ORDER BY draft_round"
            )
            twin_rows = self.cur.fetchall()
            self.assertEqual(len(twin_rows), 2)
            self.assertEqual([r[1:] for r in twin_rows], [(None, TEST_SEASON, 2, 5), (None, TEST_SEASON, 6, 30)])

            rep_b2 = {}
            ls.load_retirements(self.cur, snap_b, TEST_SEASON, {}, rep_b2)
            self.assertEqual(rep_b2["retirements"], 0)
            self.cur.execute(
                "SELECT count(*) FROM player_retirements WHERE player_id = ANY(%s)",
                ([r[0] for r in twin_rows],),
            )
            self.assertEqual(self.cur.fetchone()[0], 2)

            # NEW-2: Deps.db_player_identities includes unlinked retirees with draft facts.
            ident = Deps().db_player_identities(self.cur)
            self.assertIn(twin_rows[0][0], ident)
            self.assertIsNone(ident[twin_rows[0][0]]["madden_pgid"])
            self.assertEqual(ident[twin_rows[0][0]]["draft_round"], 2)
            self.assertEqual(ident[twin_rows[0][0]]["draft_pick"], 5)

            # M-4088 F-B Case C: two same-name, same-position undrafted retirees on recycled pgids
            # loaded 3 times must stay 2 players rows and 2 player_retirements rows.
            lc1 = dict(l1, pgid=908101, first_name="New3", last_name="UndraftLive1")
            lc2 = dict(l2, pgid=908102, first_name="New3", last_name="UndraftLive2")
            rc1 = dict(snap_a["players"][0], pgid=908101, row=14, first_name="New3", last_name="UndraftTwin",
                       position="DT", draft_round=None, draft_pick=None, draft_team_index=None)
            rc2 = dict(snap_a["players"][0], pgid=908102, row=15, first_name="New3", last_name="UndraftTwin",
                       position="DT", draft_round=None, draft_pick=None, draft_team_index=None)
            snap_c = dict(snap_a, players=[lc1, lc2, rc1, rc2])
            for expected_new in (2, 0, 0):
                rep_c = {}
                ls.load_retirements(self.cur, snap_c, TEST_SEASON, {}, rep_c)
                self.assertEqual(rep_c["retirements"], expected_new)
                self.cur.execute("SELECT id FROM players WHERE full_name = 'New3 UndraftTwin' ORDER BY id")
                c_pids = [r[0] for r in self.cur.fetchall()]
                self.assertEqual(len(c_pids), 2)
                self.cur.execute("SELECT count(*) FROM player_retirements WHERE player_id = ANY(%s)", (c_pids,))
                self.assertEqual(self.cur.fetchone()[0], 2)
        finally:
            self.cur.execute("ROLLBACK TO SAVEPOINT new2_new3_pg")
            self.cur.execute("RELEASE SAVEPOINT new2_new3_pg")


@pytest.mark.integration
@unittest.skipUnless(os.path.exists(SAMPLE_SAVE) and shutil.which("node")
                     and os.path.isdir(os.path.join(ROOT, "pipeline", "save_reader", "node_modules")),
                     "needs the sample save, node and `npm install` in pipeline/save_reader")
class LoadSampleSaveTest(unittest.TestCase):
    """Reads the real sample save and loads it as a far-off season, rolled back."""

    @classmethod
    def setUpClass(cls):
        out = subprocess.run(["node", READER, SAMPLE_SAVE], capture_output=True, text=True, check=True, timeout=300)
        cls.snapshot = json.loads(out.stdout)

    def setUp(self):
        self.conn = psycopg.connect(ls.DSN)
        self.cur = self.conn.cursor()
        self.cur.execute(PGID_SQL)

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def test_season_totals_match_the_game_lines(self):
        r = ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.assertGreater(r["game_line_rows"], 1000)
        # In this save the season rows cover the same games as the per-game rows, so they must agree.
        self.cur.execute("""
            SELECT s.player_id, s.pass_yards, s.rush_yards, s.rec_yards,
                   COALESCE(SUM(l.pass_yards), 0), COALESCE(SUM(l.rush_yards), 0), COALESCE(SUM(l.rec_yards), 0)
            FROM season_stats s
            LEFT JOIN player_stats l ON l.player_id = s.player_id
                 AND l.game_id IN (SELECT id FROM games WHERE season = %s)
            WHERE s.season = %s
            GROUP BY s.player_id, s.pass_yards, s.rush_yards, s.rec_yards""", (TEST_SEASON, TEST_SEASON))
        rows = self.cur.fetchall()
        self.assertGreater(len(rows), 300)
        off = [row for row in rows if row[1:4] != row[4:7]]
        self.assertEqual(off, [], f"{len(off)} players' season totals differ from their game lines")

    def test_scoring_plays_add_up_to_the_final(self):
        ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.cur.execute("""
            SELECT g.id, g.home_score, g.away_score, h.abbreviation, a.abbreviation, gh.highlights
            FROM game_highlights gh JOIN games g ON g.id = gh.game_id
            JOIN teams h ON h.id = g.home_team_id JOIN teams a ON a.id = g.away_team_id WHERE g.season = %s""",
                         (TEST_SEASON,))
        rows = self.cur.fetchall()
        self.assertGreater(len(rows), 10)
        bad = [r[0] for r in rows
               if (sum(p["points"] for p in r[5] if p["team"] == r[3]), sum(p["points"] for p in r[5] if p["team"] == r[4]))
               != (r[1], r[2])]
        self.assertEqual(bad, [], f"{len(bad)} games' scoring plays don't add up to the final")

    def test_contract_cap_hit_is_the_save_cap_salary(self):
        """Contracts past their first year: this season's cap hit is PLYR_CAPSALARY for nearly all (a first-year
        contract often isn't; see load_contracts)."""
        r = ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.assertIsInstance(r["contracts_cap_hit_differs"], int)
        want = {p["pgid"]: p["cap_salary"] * ls.MONEY_UNIT for p in self.snapshot["players"]
                if p["status"] in ("Signed", "PracticeSquad") and p.get("contract")
                and p["contract"].get("length") and p["contract"]["current_year"] >= 1}
        self.cur.execute("""
            SELECT x.madden_pgid, y.cap_hit FROM player_contracts c JOIN players x ON x.id = c.player_id
            JOIN player_contract_years y ON y.contract_id = c.id AND y.year = c.season
            WHERE c.season = %s AND c.status = 'ACTIVE'""", (TEST_SEASON,))
        got = {k: v for k, v in self.cur.fetchall() if k in want}
        self.assertGreater(len(got), 500)
        off = [k for k in got if got[k] != want[k]]
        self.assertLess(len(off) / len(got), 0.05, f"{len(off)} of {len(got)} cap hits differ from the save's cap salary")

    def test_team_box_scores_match_the_game_lines(self):
        """Every completed game has Madden's team box score; its rushing yards and attempts equal the team's player
        lines wherever Madden has linked them."""
        ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.cur.execute("""
            SELECT count(*) FILTER (WHERE t.total_offense = 0) FROM team_stats t JOIN games g ON g.id = t.game_id
            WHERE g.season = %s AND g.status = 'COMPLETED'""", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchone(), (0,))
        self.cur.execute("""
            SELECT t.game_id, t.team_name FROM team_stats t JOIN games g ON g.id = t.game_id JOIN teams tm ON tm.name = t.team_name
            JOIN (SELECT game_id, team_id, SUM(rush_yards) ry, SUM(rush_attempts) ra FROM player_stats GROUP BY 1, 2) l
              ON l.game_id = t.game_id AND l.team_id = tm.id
            WHERE g.season = %s AND (l.ry, l.ra) <> (t.rushing_yards, t.rushing_attempts)""", (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [])

    def test_every_completed_game_scores_add_up(self):
        ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.cur.execute("""
            SELECT g.id FROM games g JOIN team_stats t ON t.game_id = g.id
            WHERE g.season = %s AND g.status = 'COMPLETED' AND t.score <> t.q1 + t.q2 + t.q3 + t.q4 + t.ot""",
                         (TEST_SEASON,))
        self.assertEqual(self.cur.fetchall(), [])

    def test_player_attributes_loaded(self):
        r = ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        self.assertGreater(r["player_attributes"], 1500)
        self.cur.execute("SELECT count(*) FROM player_attributes WHERE season = %s", (TEST_SEASON,))
        self.assertGreater(self.cur.fetchone()[0], 1500)

    def test_new_counter_columns_match_between_season_and_game_rows(self):
        """The six new columns (rec_drops, rush_20plus, big_hits, catches_allowed, pancakes, games_started) are
        summed from the game rows exactly as the yards are: a season value must equal the game rows' sum."""
        ls.load_snapshot(self.cur, self.snapshot, season=TEST_SEASON)
        checks = [("season_stats", "player_stats", ("rec_drops", "rush_20plus")),
                  ("season_stat_defense", "game_stat_defense", ("big_hits", "catches_allowed")),
                  ("season_stat_blocking", "game_stat_blocking", ("pancakes",)),
                  ("season_stat_general", "game_stat_general", ("games_started",))]
        for season_table, game_table, cols in checks:
            select = ", ".join(f"s.{c}, COALESCE(SUM(l.{c}), 0)" for c in cols)
            group = ", ".join(f"s.{c}" for c in cols)
            self.cur.execute(f"""
                SELECT s.player_id, {select}
                FROM {season_table} s
                LEFT JOIN {game_table} l ON l.player_id = s.player_id
                     AND l.game_id IN (SELECT id FROM games WHERE season = %s)
                WHERE s.season = %s
                GROUP BY s.player_id, {group}""", (TEST_SEASON, TEST_SEASON))
            rows = self.cur.fetchall()
            self.assertGreater(len(rows), 100)
            bad = [(r[0], cols[i]) for r in rows for i in range(len(cols))
                   if r[1 + 2 * i] is not None and r[1 + 2 * i] != r[2 + 2 * i]]
            self.assertEqual(bad, [], f"{season_table}.{cols}: {len(bad)} season counters differ from their game rows")
