"""Unit and integration tests for Round 1 draft results ingestion & persistence.

Tests:
- 32-pick validation (completeness, missing picks, duplicates, out-of-range, empty names)
- Team abbreviation / ID resolution
- Prospect matching against draft_prospects (exact match, suffix handling, position groups,
  position conflicts, off-board insertion, ambiguous match prevention)
- Dry-run vs live load execution
- CSV and JSON file parsing
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import draft_results as R


class FakeCursor:
    """Records SQL calls and yields queued results for testing without a live DB."""

    def __init__(self, *results):
        self.calls = []
        self.results = list(results)

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))

    def executemany(self, sql, rows):
        self.calls.append((" ".join(sql.split()), list(rows)))

    def fetchall(self):
        return self.results.pop(0) if self.results else []

    def fetchone(self):
        return (False,)                    # to_regclass: the scouting migration (Draft Room) isn't applied


def sample_32_picks():
    """Generate 32 distinct picks for testing."""
    return [
        {
            "pick": i,
            "team": "CAR" if i % 2 == 1 else "KC",
            "player_name": f"Player {i}",
            "position": "QB" if i == 1 else "CB",
            "college": "Test Univ",
            "notes": f"Note for pick {i}",
        }
        for i in range(1, 33)
    ]


class TestPickValidation(unittest.TestCase):
    def test_valid_32_picks(self):
        picks = sample_32_picks()
        parsed = R.parse_raw_picks(picks)
        R.validate_completeness(parsed)
        self.assertEqual(len(parsed), 32)

    def test_missing_pick_detection(self):
        picks = sample_32_picks()
        # Remove pick 7 and add pick 33
        picks = [p for p in picks if p["pick"] != 7]
        picks.append({"pick": 33, "team": "CAR", "player_name": "Player 33", "position": "WR"})
        parsed = R.parse_raw_picks(picks)
        with self.assertRaises(ValueError) as ctx:
            R.validate_completeness(parsed)
        self.assertIn("missing picks: [7]", str(ctx.exception))
        self.assertIn("out-of-range picks: [33]", str(ctx.exception))

    def test_duplicate_pick_detection(self):
        picks = sample_32_picks()
        # Duplicate pick 10 instead of pick 11
        picks[10] = dict(picks[9])
        parsed = R.parse_raw_picks(picks)
        with self.assertRaises(ValueError) as ctx:
            R.validate_completeness(parsed)
        self.assertIn("duplicate picks: [10]", str(ctx.exception))

    def test_valid_224_picks(self):
        picks = [
            {
                "pick": i,
                "team": "CAR" if i % 2 == 1 else "KC",
                "player_name": f"Prospect {i}",
                "position": "QB" if i % 4 == 0 else "WR",
            }
            for i in range(1, 225)
        ]
        parsed = R.parse_raw_picks(picks)
        R.validate_completeness(parsed)
        self.assertEqual(len(parsed), 224)

    def test_incorrect_pick_count(self):
        picks = sample_32_picks()[:30]  # Only 30 picks
        parsed = R.parse_raw_picks(picks)
        with self.assertRaises(ValueError) as ctx:
            R.validate_completeness(parsed)
        self.assertIn("at least 32 picks (found 30)", str(ctx.exception))

    def test_empty_player_name(self):
        picks = sample_32_picks()
        picks[4]["player_name"] = "   "
        parsed = R.parse_raw_picks(picks)
        with self.assertRaises(ValueError) as ctx:
            R.validate_completeness(parsed)
        self.assertIn("Pick 5 has empty player name", str(ctx.exception))


class TestTeamResolution(unittest.TestCase):
    def setUp(self):
        self.by_id = {1: 1, 2: 2}
        self.by_code = {
            "CAR": 1,
            "PANTHERS": 1,
            "CAROLINA PANTHERS": 1,
            "KC": 2,
            "CHIEFS": 2,
            "KANSAS CITY CHIEFS": 2,
        }

    def test_resolve_abbreviation(self):
        self.assertEqual(R.resolve_team_id("CAR", self.by_id, self.by_code, 1), 1)
        self.assertEqual(R.resolve_team_id("kc", self.by_id, self.by_code, 2), 2)

    def test_resolve_name(self):
        self.assertEqual(R.resolve_team_id("Carolina Panthers", self.by_id, self.by_code, 1), 1)
        self.assertEqual(R.resolve_team_id("Chiefs", self.by_id, self.by_code, 2), 2)

    def test_resolve_id(self):
        self.assertEqual(R.resolve_team_id(1, self.by_id, self.by_code, 1), 1)
        self.assertEqual(R.resolve_team_id("2", self.by_id, self.by_code, 2), 2)

    def test_unknown_team(self):
        with self.assertRaises(ValueError) as ctx:
            R.resolve_team_id("UNKNOWN", self.by_id, self.by_code, 5)
        self.assertIn("unable to resolve team 'UNKNOWN'", str(ctx.exception))


class TestProspectMatching(unittest.TestCase):
    def setUp(self):
        # Fake team lookup: CAR=1, KC=2
        self.team_rows = [(1, "Panthers", "CAR", "Carolina"), (2, "Chiefs", "KC", "Kansas City")]

    def test_exact_and_suffix_matching(self):
        # Prospect on board with suffix stripped
        prospect_rows = [
            (101, "Travis Hunter", "CB"),
            (102, "Cam Ward", "QB"),
        ]
        cur = FakeCursor(self.team_rows, prospect_rows)

        picks = sample_32_picks()
        picks[0]["player_name"] = "Cam Ward"
        picks[0]["position"] = "QB"
        picks[1]["player_name"] = "Travis Hunter Jr."
        picks[1]["position"] = "CB"

        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)
        self.assertEqual(report["picks_loaded"], 32)
        # First two picks should match prospects 102 and 101
        self.assertEqual(report["selections"][0]["prospect_id"], 102)
        self.assertEqual(report["selections"][1]["prospect_id"], 101)
        self.assertEqual(report["matched_prospects"], 2)

    def test_position_group_compatibility(self):
        # LEDG on board matches EDGE in results
        prospect_rows = [(201, "James Pearce", "LEDG")]
        cur = FakeCursor(self.team_rows, prospect_rows)

        picks = sample_32_picks()
        picks[0]["player_name"] = "James Pearce Jr."
        picks[0]["position"] = "EDGE"

        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)
        self.assertEqual(report["selections"][0]["prospect_id"], 201)

    def test_position_conflict_never_guesses(self):
        # Board has WR, results say CB -> conflict, keeps prospect_id None
        prospect_rows = [(301, "Alex Morgan", "WR")]
        cur = FakeCursor(self.team_rows, prospect_rows)

        picks = sample_32_picks()
        picks[0]["player_name"] = "Alex Morgan"
        picks[0]["position"] = "CB"

        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)
        self.assertIsNone(report["selections"][0]["prospect_id"])
        self.assertTrue(any("incompatible" in w for w in report["warnings"]))

    def test_ambiguous_prospect_match(self):
        # Two prospects on board with same name and same position
        prospect_rows = [
            (401, "Jordan Smith", "EDGE"),
            (402, "Jordan Smith", "EDGE"),
        ]
        cur = FakeCursor(self.team_rows, prospect_rows)

        picks = sample_32_picks()
        picks[0]["player_name"] = "Jordan Smith"
        picks[0]["position"] = "EDGE"

        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)
        self.assertIsNone(report["selections"][0]["prospect_id"])
        self.assertTrue(any("ambiguous prospect match" in w for w in report["warnings"]))

    def test_duplicate_prospect_match_across_picks(self):
        # Two picks accidentally match the same single prospect
        prospect_rows = [(501, "Star Player", "QB")]
        cur = FakeCursor(self.team_rows, prospect_rows)

        picks = sample_32_picks()
        picks[0]["player_name"] = "Star Player"
        picks[0]["position"] = "QB"
        picks[1]["player_name"] = "Star Player"
        picks[1]["position"] = "QB"

        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)
        # Both should be set to None and warned
        self.assertIsNone(report["selections"][0]["prospect_id"])
        self.assertIsNone(report["selections"][1]["prospect_id"])
        self.assertTrue(any("duplicate match" in w for w in report["warnings"]))


class TestDryRunVsLiveLoad(unittest.TestCase):
    def setUp(self):
        self.team_rows = [(1, "Panthers", "CAR", "Carolina"), (2, "Chiefs", "KC", "Kansas City")]
        self.prospect_rows = [(10, "Player 1", "QB")]

    def test_dry_run_executes_no_writes(self):
        cur = FakeCursor(self.team_rows, self.prospect_rows)
        picks = sample_32_picks()
        report = R.resolve_and_load_picks(picks, 2035, dry_run=True, cur=cur)

        self.assertEqual(report["status"], "dry_run")
        self.assertEqual(report["picks_loaded"], 32)
        # Only SELECT queries executed, no UPDATE, DELETE or INSERT
        for sql, _ in cur.calls:
            self.assertTrue(sql.startswith("SELECT"), f"Unexpected write SQL in dry-run: {sql}")

    def test_live_load_executes_writes(self):
        cur = FakeCursor(self.team_rows, self.prospect_rows)
        picks = sample_32_picks()
        report = R.resolve_and_load_picks(picks, 2035, dry_run=False, cur=cur)

        self.assertEqual(report["status"], "success")
        sql_statements = [call[0] for call in cur.calls]

        # Should delete previous off-board unprojected rows
        self.assertTrue(any("DELETE FROM draft_prospects WHERE draft_season = %s AND projected_pick IS NULL" in s for s in sql_statements))
        # Should reset actual_pick on existing prospects
        self.assertTrue(any("UPDATE draft_prospects SET actual_round = NULL" in s for s in sql_statements))
        # Should update matched prospect (Player 1 -> id 10)
        self.assertTrue(any("UPDATE draft_prospects SET actual_round = %s" in s for s in sql_statements))
        # Should insert off-board prospects (Player 2..32)
        self.assertTrue(any("INSERT INTO draft_prospects" in s for s in sql_statements))


class TestCsvAndJsonLoading(unittest.TestCase):
    def setUp(self):
        self.team_rows = [(1, "Panthers", "CAR", "Carolina"), (2, "Chiefs", "KC", "Kansas City")]
        self.prospect_rows = [(10, "Player 1", "QB")]

    def test_load_csv_file(self):
        picks = sample_32_picks()
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("overall_pick,team,player_name,position,college,selection_notes\n")
            for p in picks:
                f.write(f"{p['pick']},{p['team']},{p['player_name']},{p['position']},{p['college']},{p['notes']}\n")
            temp_path = f.name

        try:
            cur = FakeCursor(self.team_rows, self.prospect_rows)
            report = R.load_draft_results_csv(temp_path, 2035, dry_run=True, cur=cur)
            self.assertEqual(report["picks_loaded"], 32)
            self.assertEqual(report["selections"][0]["player_name"], "Player 1")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_load_json_file(self):
        picks = sample_32_picks()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"picks": picks}, f)
            temp_path = f.name

        try:
            cur = FakeCursor(self.team_rows, self.prospect_rows)
            report = R.load_draft_results_json(temp_path, 2035, dry_run=True, cur=cur)
            self.assertEqual(report["picks_loaded"], 32)
            self.assertEqual(report["selections"][0]["player_name"], "Player 1")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_load_json_data_in_memory(self):
        picks = sample_32_picks()
        cur = FakeCursor(self.team_rows, self.prospect_rows)
        report = R.load_draft_results_json(picks, 2035, dry_run=True, cur=cur)
        self.assertEqual(report["picks_loaded"], 32)


import pytest


@pytest.mark.integration
class TestLiveDatabaseExecution(unittest.TestCase):
    """Test against the isolated test Postgres database (madden_test) if available."""

    def test_live_db_round_trip(self):
        import psycopg
        conn = psycopg.connect(R.DSN)

        try:
            test_season = 9999

            # Create 2 test prospects in draft_prospects for season 9999
            with conn.cursor() as cur:
                cur.execute("DELETE FROM draft_prospects WHERE draft_season = %s", (test_season,))
                cur.execute(
                    """INSERT INTO draft_prospects 
                       (draft_season, projected_pick, projected_round, round_pick, full_name, position, college)
                       VALUES (%s, 1, '1', 1, 'Test Prospect Alpha', 'QB', 'Test State'),
                              (%s, 2, '1', 2, 'Test Prospect Beta', 'CB', 'Test Tech')""",
                    (test_season, test_season),
                )

            picks = sample_32_picks()
            picks[0]["player_name"] = "Test Prospect Alpha"
            picks[0]["position"] = "QB"
            picks[1]["player_name"] = "Test Prospect Beta"
            picks[1]["position"] = "CB"

            # Run load inside rolled-back transaction
            report = R.resolve_and_load_picks(picks, test_season, dry_run=False, conn=conn)
            self.assertEqual(report["status"], "success")
            self.assertEqual(report["picks_loaded"], 32)
            self.assertEqual(report["matched_prospects"], 2)

            # Verify records in draft_prospects
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT actual_round, actual_round_pick, actual_pick, full_name, drafted_team_id 
                       FROM draft_prospects WHERE draft_season = %s AND actual_pick IS NOT NULL 
                       ORDER BY actual_pick""",
                    (test_season,),
                )
                rows = cur.fetchall()
                self.assertEqual(len(rows), 32)
                self.assertEqual(rows[0][0], "1")
                self.assertEqual(rows[0][1], 1)
                self.assertEqual(rows[0][2], 1)
                self.assertEqual(rows[0][3], "Test Prospect Alpha")

                # Verify idempotency by loading again
                report2 = R.resolve_and_load_picks(picks, test_season, dry_run=False, conn=conn)
                self.assertEqual(report2["picks_loaded"], 32)
                cur.execute("SELECT count(*) FROM draft_prospects WHERE draft_season = %s AND actual_pick IS NOT NULL", (test_season,))
                count = cur.fetchone()[0]
                self.assertEqual(count, 32)
        finally:
            conn.rollback()
            conn.close()


class PlanCursor(FakeCursor):
    """`FakeCursor` whose `fetchone` pops the same queue `fetchall` reads (the plan step reads one row)."""

    def fetchone(self):
        return self.results.pop(0) if self.results else False


class TestLoadFromDraftPlan(unittest.TestCase):
    """The drafted class's DRAFT plan -> draft_prospects.actual_pick (audit-cp M-4538 N2)."""

    def plan(self):
        return [
            {"pgid": 11, "team_id": 5, "overall_pick": 1, "round": 1, "pick_in_round": 1},
            {"pgid": 12, "team_id": 7, "overall_pick": 33, "round": 2, "pick_in_round": 1},
            {"pgid": 13, "team_id": 8, "overall_pick": 40, "round": 2, "pick_in_round": 8},
        ]

    def board(self):
        # (id, full_name, position, player_id, actual_round, actual_round_pick, actual_pick, drafted_team_id)
        return [(501, "Aaron Voss", "QB", 100, None, None, None, None),
                (502, "Bo Ngata", "CB", None, None, None, None, None)]

    def loaded(self):
        # (player id, madden_pgid, name, latest position)
        return [(100, 11, "Aaron Voss", "QB"), (101, 12, "Bo Ngata", "CB"), (102, 13, "Cee Dee Lamb", "WR")]

    def test_the_plans_own_picks_become_actual_picks_and_an_off_board_pick_is_inserted(self):
        cur = PlanCursor((self.plan(),), self.board(), self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual(report["draft_season"], 2028)
        self.assertEqual((report["planned"], report["written"], report["linked"], report["inserted"]),
                         (3, 3, 2, 1))
        writes = [c for c in cur.calls if "UPDATE draft_prospects" in c[0] or "INSERT INTO draft_prospects" in c[0]]
        self.assertEqual(len(writes), 3)
        updates = [c for c in writes if "UPDATE" in c[0]]
        # pick 1: matched by the board row's own player_id; pick 33: matched by name + position group
        self.assertIn((("1",), 1), [((c[1][0],), c[1][2]) for c in updates])
        self.assertEqual([c[1][2] for c in updates], [1, 33])
        self.assertEqual([c[1][5] for c in updates], [501, 502])          # the board rows it wrote
        insert = [c for c in writes if "INSERT" in c[0]][0]
        self.assertEqual(insert[1], (2028, "2", 8, 40, 8, "Cee Dee Lamb", "WR", 102))
        # never a pick at a save-only class year, and every write names the plan's own overall pick
        self.assertNotIn("DELETE", " ".join(c[0] for c in cur.calls))

    def test_a_second_ingest_writes_nothing_and_a_held_pick_is_reported_not_overwritten(self):
        held = [(501, "Aaron Voss", "QB", 100, "1", 1, 1, 5),       # already the plan's pick
                (502, "Bo Ngata", "CB", 101, "2", 1, 33, 7),        # already the plan's pick
                (503, "Cee Dee Lamb", "WR", 102, "2", 8, 40, 8)]    # already the plan's pick
        cur = PlanCursor((self.plan(),), held, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual((report["written"], report["unchanged"], report["conflicts"]), (0, 3, []))
        self.assertFalse([c for c in cur.calls if "draft_prospects" in c[0] and "SELECT" not in c[0]])
        conflict = [(501, "Aaron Voss", "QB", 100, "1", 1, 7, 5)] + held[1:]
        cur = PlanCursor((self.plan(),), conflict, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual(report["conflicts"],
                         [{"pick": 1, "prospect": 501, "held": 7, "player_id": 100,
                           "reason": "row already holds a different pick"}])
        self.assertEqual((report["written"], report["unchanged"]), (0, 2))

    def test_an_ambiguous_name_match_is_a_conflict_not_a_duplicate_insert(self):
        # 16 of 52 classes carry duplicate names; a name-only match with two hits used to insert a
        # third, duplicate prospect (M-4546 L1).
        board = [(501, "Aaron Voss", "QB", 100, None, None, None, None),
                 (502, "Bo Ngata", "CB", None, None, None, None, None),
                 (503, "Bo Ngata", "CB", None, None, None, None, None)]
        cur = PlanCursor((self.plan(),), board, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual(report["written"], 2)          # pick 1 linked, pick 40 inserted
        self.assertEqual(report["conflicts"],
                         [{"pick": 33, "prospect": None, "player_id": 101, "name": "Bo Ngata",
                           "reason": "ambiguous name match"}])
        inserts = [c for c in cur.calls if "INSERT INTO draft_prospects" in c[0]]
        self.assertEqual(len(inserts), 1)
        self.assertNotIn("Bo Ngata", inserts[0][1])     # only the unambiguous off-board pick

    def test_two_picks_cannot_be_written_to_the_same_row(self):
        # Both plan picks resolve to the one board row with their shared name; the stale snapshot used
        # to let the second write overwrite the first with no conflict (M-4546 L1).
        plan = [{"pgid": 12, "team_id": 7, "overall_pick": 33, "round": 2, "pick_in_round": 1},
                {"pgid": 13, "team_id": 8, "overall_pick": 40, "round": 2, "pick_in_round": 8}]
        board = [(503, "Bo Ngata", "CB", None, None, None, None, None)]
        loaded = [(101, 12, "Bo Ngata", "CB"), (102, 13, "Bo Ngata", "CB")]
        cur = PlanCursor((plan,), board, loaded)
        report = R.load_from_draft_plan(cur, draft_season=2028)
        updates = [c for c in cur.calls if "UPDATE draft_prospects" in c[0]]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][1][2], 33)          # the first pick keeps the row
        self.assertEqual(updates[0][1][5], 503)
        self.assertEqual(report["written"], 1)
        self.assertEqual(len(report["conflicts"]), 1)
        self.assertEqual(report["conflicts"][0]["reason"],
                         "row already took an earlier pick in this run")
        self.assertFalse([c for c in cur.calls if "INSERT INTO draft_prospects" in c[0]])

    def test_a_name_match_on_a_row_linked_to_another_player_is_a_conflict_not_an_update(self):
        # L1 case C (audit-cp M-4557): the board row belongs to another player (999); the COALESCE update
        # used to keep his id and hand him this pick with no conflict reported.
        board = [(501, "Aaron Voss", "QB", 999, None, None, None, None)]
        cur = PlanCursor((self.plan()[:1],), board, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual((report["written"], report["linked"], report["inserted"]), (0, 0, 0))
        self.assertEqual(report["conflicts"],
                         [{"pick": 1, "prospect": 501, "player_id": 100, "name": "Aaron Voss",
                           "linked_player_id": 999,
                           "reason": "name matches a row linked to another player"}])
        self.assertFalse([c for c in cur.calls
                          if "UPDATE draft_prospects" in c[0] or "INSERT INTO draft_prospects" in c[0]])

    def test_two_off_board_rookies_of_the_same_name_each_get_their_own_row(self):
        # N1 (audit-cp M-4557): a row inserted in this run was added to the name index, so the second
        # off-board rookie of the same name matched it and his pick was lost as a conflict (c5b3a858).
        plan = [{"pgid": 11, "team_id": 5, "overall_pick": 1, "round": 1, "pick_in_round": 1},
                {"pgid": 12, "team_id": 7, "overall_pick": 33, "round": 2, "pick_in_round": 1}]
        loaded = [(100, 11, "Zed Q", "WR"), (101, 12, "Zed Q", "WR")]
        cur = PlanCursor((plan,), [], loaded, (9001,), (9002,))   # the two INSERTs' new ids
        report = R.load_from_draft_plan(cur, draft_season=2028)
        inserts = [c for c in cur.calls if "INSERT INTO draft_prospects" in c[0]]
        self.assertEqual(len(inserts), 2)
        self.assertEqual([c[1][7] for c in inserts], [100, 101])
        self.assertEqual((report["inserted"], report["written"], report["conflicts"]), (2, 2, []))

    def test_a_pick_another_row_holds_is_one_conflict_and_the_rest_commits(self):
        # The unique index on (draft_season, actual_pick) used to raise and roll back the whole class
        # on every later ingest; it is now a per-pick conflict (M-4546 L2).
        board = [(501, "Aaron Voss", "QB", 100, None, None, None, None),
                 (502, "Bo Ngata", "CB", None, None, None, None, None),
                 (503, "Wrong Holder", "WR", None, "2", 8, 40, 8)]
        cur = PlanCursor((self.plan(),), board, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual((report["written"], report["linked"], report["inserted"]), (2, 2, 0))
        self.assertEqual(len(report["conflicts"]), 1)
        conflict = report["conflicts"][0]
        self.assertEqual((conflict["pick"], conflict["prospect"], conflict["holder"], conflict["reason"]),
                         (40, None, 503, "another row holds this pick"))
        self.assertFalse([c for c in cur.calls if "INSERT INTO draft_prospects" in c[0]])
        # A second ingest writes nothing more: the two written picks are unchanged, the held pick is
        # reported again rather than raising.
        board2 = [(501, "Aaron Voss", "QB", 100, "1", 1, 1, 5),
                  (502, "Bo Ngata", "CB", 101, "2", 1, 33, 7),
                  (503, "Wrong Holder", "WR", None, "2", 8, 40, 8)]
        cur = PlanCursor((self.plan(),), board2, self.loaded())
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual((report["written"], report["unchanged"]), (0, 2))
        self.assertEqual(len(report["conflicts"]), 1)
        self.assertFalse([c for c in cur.calls
                          if "INSERT INTO draft_prospects" in c[0] or "UPDATE draft_prospects" in c[0]])

    def test_no_stored_plan_and_an_unloaded_player_write_nothing(self):
        cur = PlanCursor(None)
        self.assertEqual(R.load_from_draft_plan(cur, draft_season=2028)["reason"],
                         "no stored DRAFT plan")
        cur = PlanCursor((self.plan(),), [], [])
        report = R.load_from_draft_plan(cur, draft_season=2028)
        self.assertEqual(report["written"], 0)
        self.assertEqual(len(report["skipped"]), 3)
        self.assertTrue(all("not loaded" in s["reason"] for s in report["skipped"]))
        # the class is the newest DRAFT run's season + 1 when no class is named
        cur = PlanCursor((2027, self.plan()), self.board(), self.loaded())
        self.assertEqual(R.load_from_draft_plan(cur)["draft_season"], 2028)


if __name__ == "__main__":
    unittest.main()
