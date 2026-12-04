"""Tests for J1 (league_office trade_player on_ir guard) and J3 (season_loop sign-aware violation check)."""

import logging
import pytest

from engines.tuning import season_loop as sl
from pipeline import league_office as lo


def test_j3_season_loop_rejects_sign_flip_and_warns_same_sign_improvement(caplog):
    baseline = {"I4:0:1", "I4:1:-2", "I4:2:2"}

    # Same-sign improvements (+2 -> +1 and -2 -> -1) warn and pass.
    with caplog.at_level(logging.WARNING):
        keys = sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I4:2:1", "message": "I4: CHI delta +1"},
                {"key": "I4:1:-1", "message": "I4: BUF delta -1"},
            ]}},
            baseline_keys=baseline,
        )
    assert keys == {"I4:2:1", "I4:1:-1"}
    assert "pre-existing violations" in caplog.text

    # Sign flip +1 -> -1 raises StepFailed.
    with pytest.raises(sl.StepFailed, match="roster_integrity failed"):
        sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I4:0:-1", "message": "I4: CHI delta -1"},
            ]}},
            baseline_keys=baseline,
        )

    # Sign flip -2 -> +2 raises StepFailed.
    with pytest.raises(sl.StepFailed, match="roster_integrity failed"):
        sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I4:1:2", "message": "I4: BUF delta +2"},
            ]}},
            baseline_keys=baseline,
        )


def test_j1_trade_player_refuses_practice_squad_demotion_for_ir_player():
    snap = {
        "season": {"calendar_year": 2026},
        "players": [
            {
                "pgid": 16191,
                "first_name": "Ir",
                "last_name": "Player",
                "team_index": 0,
                "status": "Signed",
                "injury": {"injured_reserve": True},
                "contract": {"length": 2, "current_year": 0, "years": [{"salary": 100, "bonus": 0}, {"salary": 100, "bonus": 0}]},
            }
        ],
        "teams": [{"team_index": 0, "short_name": "DET"}, {"team_index": 1, "short_name": "CHI"}],
    }
    plan = lo.Plan(snap, lo.REGULAR_WEEK, 2026, 4, None, "s", {0: 100, 1: 101}, {1001: 16191})
    ok = plan.trade_player(16191, 1, 10, "trade to PS", tag="t1", lst="PracticeSquad")
    assert ok is False
    assert plan.counts["trade"] == 0
    assert plan.trades == []
