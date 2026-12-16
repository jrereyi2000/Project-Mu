"""Tests for fantasy projections with injuries (active engine; the v1 OCR/capture tests are gone)."""
import unittest

from engines import fantasy_projection_engine as FPE


class FantasyProjectionInjuryTest(unittest.TestCase):
    def test_get_player_injury_exact_and_prior(self):
        data = FPE.SeasonData(
            season=2035,
            opponent={(1, 10): 2, (1, 11): 3, (1, 12): 4},
            completed_weeks={1: {1, 2, 3, 4, 5, 6, 7, 8, 9}, 2: set(), 3: set(), 4: set()},
            roster={100: {"name": "Test Star", "team_id": 1, "position": "WR", "group": "WR", "depth": 1}},
            injuries={
                (100, 10): {"weeks_remaining": 3, "is_ir": False},
                (200, 10): {"weeks_remaining": 0, "is_ir": True},
            }
        )
        # Week 10 exact match
        inj10 = FPE.get_player_injury(data, 100, 10)
        self.assertIsNotNone(inj10)
        self.assertEqual(inj10["weeks_remaining"], 3)
        self.assertFalse(inj10["is_ir"])

        # Week 11 prior inference (3 - 1 = 2 weeks remaining)
        inj11 = FPE.get_player_injury(data, 100, 11)
        self.assertIsNotNone(inj11)
        self.assertEqual(inj11["weeks_remaining"], 2)
        self.assertFalse(inj11["is_ir"])

        # Week 13 healed (3 - 3 = 0 weeks remaining)
        inj13 = FPE.get_player_injury(data, 100, 13)
        self.assertIsNone(inj13)

        # Player on IR remains on IR
        ir_rec = FPE.get_player_injury(data, 200, 11)
        self.assertIsNotNone(ir_rec)
        self.assertTrue(ir_rec["is_ir"])

    def test_project_week_zeroes_injured_player(self):
        data = FPE.SeasonData(
            season=2035,
            opponent={(1, 2): 2, (2, 2): 1},
            completed_weeks={1: {1}, 2: {1}},
            roster={
                100: {"name": "Healthy WR", "team_id": 1, "position": "WR", "group": "WR", "depth": 1},
                101: {"name": "Injured WR", "team_id": 1, "position": "WR", "group": "WR", "depth": 2},
            },
            points={100: {1: 15.0}, 101: {1: 12.0}},
            injuries={
                (101, 2): {"weeks_remaining": 2, "is_ir": True},
            }
        )
        rows = FPE.project_week(data, 2)
        by_pid = {r["player_id"]: r for r in rows}

        self.assertGreater(by_pid[100]["projected_points"], 0.0)
        self.assertEqual(by_pid[100]["pos_rank"], "WR1")

        # Injured player projected 0.0 points and no pos_rank
        self.assertEqual(by_pid[101]["projected_points"], 0.0)
        self.assertIsNone(by_pid[101].get("pos_rank"))
        self.assertTrue(by_pid[101]["is_out"])
