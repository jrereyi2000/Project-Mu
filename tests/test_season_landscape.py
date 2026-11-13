"""Unit tests for the brief's division standings (newsroom/season_landscape.py). No database required.

Run: python3 -m unittest tests.test_season_landscape
"""
import unittest

from newsroom.season_landscape import (division_standings, head_coach_lines, head_coaches,
                                       records_by_team)

TEAMS = [
    {"id": 1, "name": "Bills", "city": "Buffalo", "conference": "AFC", "division": "AFC East"},
    {"id": 2, "name": "Dolphins", "city": "Miami", "conference": "AFC", "division": "AFC East"},
    {"id": 3, "name": "Chiefs", "city": "Kansas City", "conference": "AFC", "division": "AFC West"},
]


def g(week, home, away, hs, as_):
    return {"week": week, "home_team_id": home, "away_team_id": away, "home_score": hs, "away_score": as_}


class SeasonLandscapeTests(unittest.TestCase):
    def test_records_and_order(self):
        games = [g(1, 1, 2, 24, 17), g(2, 2, 3, 30, 10), g(3, 1, 3, 20, 20)]
        st = division_standings(TEAMS, games, before_week=4)
        self.assertEqual(list(st), ["AFC East", "AFC West"])
        self.assertTrue(st["AFC East"][0].startswith("Buffalo Bills (ID: 1) 1-0-1, PF 44, PA 37, diff +7"))
        self.assertEqual(records_by_team(st), {1: "1-0-1", 2: "1-1", 3: "0-1-1"})

    def test_publication_week_and_later_are_excluded(self):
        games = [g(1, 1, 2, 24, 17), g(5, 2, 1, 40, 0)]
        self.assertEqual(records_by_team(division_standings(TEAMS, games, before_week=5))[2], "0-1")

    def test_playoff_games_do_not_count(self):
        games = [g(18, 1, 2, 24, 17), g(19, 2, 1, 40, 0)]
        self.assertEqual(records_by_team(division_standings(TEAMS, games, before_week=21))[1], "1-0")

    def test_week_1_everyone_is_winless(self):
        self.assertEqual(set(records_by_team(division_standings(TEAMS, [], before_week=1)).values()), {"0-0"})

    def test_history_chips_appended_and_records_by_team_intact(self):
        games = [g(1, 1, 2, 24, 17)]
        chips = {1: "5-Yr: 10-11-10-8-6 (1 SB)", 2: "5-Yr: 4-4-5-8-10"}
        st = division_standings(TEAMS, games, before_week=2, history_chips=chips)
        self.assertIn("| 5-Yr: 10-11-10-8-6 (1 SB)", st["AFC East"][0])
        self.assertIn("| 5-Yr: 4-4-5-8-10", st["AFC East"][1])
        # records_by_team parses record correctly regardless of chip
        self.assertEqual(records_by_team(st)[1], "1-0")
        self.assertEqual(records_by_team(st)[2], "0-1")


# Each team's head coach for the publication season, from `coach_tenures` joined `coaches` (the rule
# engines/coach_profile.fetch_team_coach applies, so the brief and `get_team_profile` agree).
TENURES = [
    {"team_id": 1, "coach_id": 10, "coach_name": "Sean McDermott", "start_season": 2017,
     "end_season": None},
    {"team_id": 1, "coach_id": 11, "coach_name": "An Old Coach", "start_season": 2010,
     "end_season": 2016},
    {"team_id": 2, "coach_id": 12, "coach_name": "Mike McDaniel", "start_season": 2022,
     "end_season": None},
    # team 3's last tenure ended before the publication season: no coach, and no placeholder line
    {"team_id": 3, "coach_id": 13, "coach_name": "Departed Coach", "start_season": 2019,
     "end_season": 2023},
]


class HeadCoachTests(unittest.TestCase):
    def test_every_team_with_a_current_head_coach_is_named(self):
        coaches = head_coaches(TENURES, 2026)

        self.assertEqual(coaches, {1: "Sean McDermott", 2: "Mike McDaniel"})
        lines = head_coach_lines(TEAMS, coaches)
        self.assertEqual(lines, ["Buffalo Bills (ID: 1): Sean McDermott",
                                 "Miami Dolphins (ID: 2): Mike McDaniel"])
        self.assertEqual(len(lines), 2)            # team 3 has no coach: a line is absent, never "None"

    def test_the_season_decides_the_tenure_and_the_latest_one_wins(self):
        # A season inside the old tenure answers that season, not the current coach.
        self.assertEqual(head_coaches(TENURES, 2012), {1: "An Old Coach"})
        # 2017 is the first season of the current one and the old one ended in 2016.
        self.assertEqual(head_coaches(TENURES, 2017)[1], "Sean McDermott")
        # Before any tenure in the fixture: no coach at all.
        self.assertEqual(head_coaches(TENURES, 2005), {})

    def test_a_blank_or_missing_coach_name_is_never_a_placeholder(self):
        rows = TENURES + [{"team_id": 3, "coach_id": 99, "coach_name": "  ",
                           "start_season": 2025, "end_season": None}]
        self.assertNotIn(3, head_coaches(rows, 2026))

    def test_the_triage_head_coach_claim_is_supportable(self):
        """The false positive of the 2026 week-2 triage: "Washington is Dan Quinn's team" was called
        unsupported because the brief carried no coach index (triage §3.1). With the block naming each
        team's coach the claim is inside the evidence the writer was given."""
        teams = [{"id": 24, "name": "Commanders", "city": "Washington", "conference": "NFC",
                  "division": "NFC East"}]
        tenures = [{"team_id": 24, "coach_id": 7, "coach_name": "Dan Quinn",
                    "start_season": 2024, "end_season": None}]

        block = "\n".join(head_coach_lines(teams, head_coaches(tenures, 2026)))

        self.assertIn("Dan Quinn", block)
        self.assertIn("Washington Commanders (ID: 24)", block)


if __name__ == "__main__":
    unittest.main()
