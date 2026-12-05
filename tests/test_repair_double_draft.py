"""Tests for N2 in tools/repair_double_draft.py (stage-based years_pro, no undrafted release, dry-run/apply parity)."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from tools import repair_double_draft as rdd


class _FakeCur:
    def __init__(self, *, class_pgids, mu_pgids):
        self.class_pgids = list(class_pgids)
        self.mu_pgids = list(mu_pgids)
        self._step = 0

    def execute(self, sql, params=None):
        self._step += 1

    def fetchone(self):
        # 1st query: DRAFT run
        draft_plan = [
            {
                "pgid": g,
                "team_index": 1,
                "round": 1,
                "overall_pick": i + 1,
                "block": {"Length": 4, "CurrentYear": 0},
            }
            for i, g in enumerate(self.mu_pgids)
        ]
        return (10, draft_plan, self.class_pgids, None)

    def fetchall(self):
        # 2nd query: later runs; 3rd query: draft_picks
        return []


def _season_info(calendar_year, stage="RegularSeason", week_type="RegularSeason", week_index=1, offseason_stage=0):
    return {
        "calendar_year": calendar_year,
        "stage": stage,
        "week_type": week_type,
        "week_index": week_index,
        "offseason_stage": offseason_stage,
    }


def _player(pgid, *, status="Signed", years_pro=0, draft_round=None):
    return {
        "pgid": pgid,
        "status": status,
        "years_pro": years_pro,
        "draft_round": draft_round,
        "contract": {"current_year": 0},
    }


def test_n2_2027_regular_season_releases_only_yp0_draftees_not_yp1_or_undrafted():
    """At 2027 RegularSeason for a 2026 draft, release only round 1-7 yp0 draftees (0 yp1, 0 undrafted)."""
    snap = {
        "season": _season_info(2027, stage="NFLSeason", week_type="RegularSeason", week_index=1),
        "players": [
            _player(100, status="Signed", years_pro=0, draft_round=1),   # Mu pick -> reassign
            _player(200, status="Signed", years_pro=0, draft_round=5),   # Madden-only 2026 draftee -> release
            _player(201, status="Signed", years_pro=0, draft_round=None),  # Madden UDFA in class_set -> keep!
            _player(202, status="Signed", years_pro=1, draft_round=3),   # 2025 draftee (yp1) -> keep!
            _player(203, status="FreeAgent", years_pro=0, draft_round=6),  # FreeAgent -> not Signed, keep!
        ],
    }
    cur = _FakeCur(class_pgids=[100, 200, 201], mu_pgids=[100])
    doc = rdd.build_repair_doc(cur, snap, 2026)

    assert [pk["pgid"] for pk in doc["redraft"]["reassign"]] == [100]
    assert doc["redraft"]["release"] == [200]
    assert doc["_breakdown"] == {
        "drafted": {"yp0": 1, "yp1": 1},
        "undrafted": {"yp0": 1},
    }


@pytest.mark.parametrize(
    "season_dict,expected_yp",
    [
        (_season_info(2026, stage="OffSeason", week_type="OffSeason", week_index=11, offseason_stage=9), 0),  # DRAFT
        (_season_info(2026, stage="OffSeason", week_type="OffSeason", week_index=15, offseason_stage=10), 0),  # UDFA
        (_season_info(2027, stage="PreSeason", week_type="PreSeason", week_index=1), 0),  # PRESEASON
        (_season_info(2027, stage="PreSeason", week_type="PreSeason", week_index=4), 0),  # CUTDOWN
        (_season_info(2027, stage="NFLSeason", week_type="RegularSeason", week_index=1), 0),  # REGULAR_WEEK
        (_season_info(2027, stage="NFLSeason", week_type="WildCard", week_index=19), 0),  # PLAYOFF_WEEK
        (_season_info(2027, stage="OffSeason", week_type="OffSeason", week_index=3, offseason_stage=2), 1),  # FREE_AGENCY
    ],
)
def test_n2_expected_rookie_years_pro_supported_window(season_dict, expected_yp):
    assert rdd.expected_rookie_years_pro({"season": season_dict}, 2026) == expected_yp


@pytest.mark.parametrize(
    "season_dict",
    [
        _season_info(2025, stage="NFLSeason", week_type="RegularSeason", week_index=1),  # before season
        _season_info(2026, stage="OffSeason", week_type="OffSeason", week_index=1, offseason_stage=1),  # RESIGN before draft
        _season_info(2027, stage="OffSeason", week_type="OffSeason", week_index=15, offseason_stage=10),  # next UDFA
        _season_info(2028, stage="NFLSeason", week_type="RegularSeason", week_index=1),  # too late
    ],
)
def test_n2_expected_rookie_years_pro_refuses_out_of_window(season_dict):
    with pytest.raises(RuntimeError):
        rdd.expected_rookie_years_pro({"season": season_dict}, 2026)


def test_n2_dry_run_and_apply_use_same_classification(tmp_path):
    """Dry-run and apply paths call the same classification and produce the exact same release list."""
    snap = {
        "season": _season_info(2027, stage="NFLSeason", week_type="RegularSeason", week_index=1),
        "roster_integrity": {"counts": {"I1": 0}},
        "players": [
            _player(100, status="Signed", years_pro=0, draft_round=1),
            _player(200, status="Signed", years_pro=0, draft_round=4),
            _player(201, status="Signed", years_pro=0, draft_round=None),
            _player(202, status="Signed", years_pro=1, draft_round=2),
        ],
    }

    class _FakeConn:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def cursor(self):
            return self
        def __iter__(self):
            return iter(())
        # Delegate cursor methods to _FakeCur
        def _cur(self):
            return _FakeCur(class_pgids=[100, 200, 201], mu_pgids=[100])

    cur_inst = _FakeCur(class_pgids=[100, 200, 201], mu_pgids=[100])

    class _ConnCtx:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def cursor(self):
            return self
        def execute(self, sql, params=None):
            return cur_inst.execute(sql, params)
        def fetchone(self):
            return cur_inst.fetchone()
        def fetchall(self):
            return cur_inst.fetchall()

    captured_docs = []

    def _fake_run(cmd, capture_output=True, text=True, check=False):
        with open(cmd[3]) as fh:
            import json
            captured_docs.append(json.load(fh))
        class _Proc:
            returncode = 0
            stderr = ""
            stdout = ""
        return _Proc()

    with patch.object(rdd.lo.Deps, "read_snapshot", return_value=snap), \
         patch.object(rdd.psycopg, "connect", side_effect=lambda dsn: _ConnCtx()), \
         patch.object(rdd.subprocess, "run", side_effect=_fake_run):
        dry = rdd.repair_save("dsn", "in.save", None, season=2026, dry_run=True)
        cur_inst = _FakeCur(class_pgids=[100, 200, 201], mu_pgids=[100])
        applied = rdd.repair_save("dsn", "in.save", str(tmp_path / "out.save"), season=2026, dry_run=False)

    assert dry["release"] == 1
    assert applied["release"] == 1
    assert dry["breakdown"] == applied["breakdown"]
    assert captured_docs[0]["redraft"]["release"] == [200]
