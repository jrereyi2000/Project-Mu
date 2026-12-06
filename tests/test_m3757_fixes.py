"""Targeted tests for M-3757 (N1-N5) that fail on parent 944125b1 and pass on the fix."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from pipeline import league_office as lo
from pipeline import load_save as ls
from tools import repair_double_draft as rdd
from tools import repair_redraft_facts as rrf


# ---------------------------------------------------------------------- N1 ---
@pytest.mark.parametrize(
    "db_name,first,last",
    [
        ("Marvin Mims Jr.", "Marvin", "Mims Jr"),
        ("Ja'Marr Chase", "JaMarr", "Chase"),
        ("José Alvarado", "Jose", "Alvarado"),
        ("Walter Nolen III", "Walter", "Nolen"),
    ],
)
def test_n1_same_player_identity_normalizes_punctuation_accents_suffixes(db_name, first, last):
    db_row = {"full_name": db_name, "player_name": None}
    snap_p = {"status": "Signed", "first_name": first, "last_name": last}
    assert ls.same_player_identity(db_row, snap_p) is True


# ---------------------------------------------------------------------- N2 ---
class _FakeLoadPlayersCur:
    """Minimal fake cursor for `load_save.load_players` unit tests."""

    def __init__(self, initial_rows):
        self.rows = [dict(r) for r in initial_rows]
        self._next_id = max((r["id"] for r in self.rows), default=0) + 1
        self._fetch = []
        self._one = None

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, player_name, full_name, madden_pgid"):
            self._fetch = [
                (r["id"], r["player_name"], r["full_name"], r["madden_pgid"],
                 r["draft_round"], r["draft_pick"], r["draft_team_id"])
                for r in self.rows if r["madden_pgid"] is not None
            ]
        elif s.startswith("UPDATE players SET madden_pgid = NULL"):
            pid = params[0]
            for r in self.rows:
                if r["id"] == pid:
                    r["madden_pgid"] = None
        elif s.startswith("UPDATE players SET madden_pgid = %s"):
            pgid = params[0]
            pid = params[4]
            for r in self.rows:
                if r["id"] == pid:
                    r["madden_pgid"] = pgid
        elif s.startswith("INSERT INTO players "):
            pid = self._next_id
            self._next_id += 1
            self.rows.append({
                "id": pid, "player_name": params[0], "full_name": params[1],
                "madden_pgid": params[5], "draft_round": params[6],
                "draft_pick": params[7], "draft_team_id": params[8],
            })
            self._one = (pid,)
        else:
            self._fetch = []
            self._one = None

    def fetchall(self):
        return list(self._fetch)

    def fetchone(self):
        return self._one


def _snap_player(pgid, first, last, *, status="Signed", team_index=0, draft_round=None, draft_pick=None,
                 draft_team_index=None):
    return {
        "pgid": pgid, "first_name": first, "last_name": last, "position": "WR",
        "archetype": "WR_DeepThreat", "status": status, "team_index": team_index,
        "age": 24, "years_pro": 2, "jersey": 11, "height_in": 72, "weight_lbs": 195,
        "dev_trait": "Normal", "overall": 75, "draft_round": draft_round,
        "draft_pick": draft_pick, "draft_team_index": draft_team_index,
    }


def test_n2_veteran_rookie_same_name_rookie_first_does_not_steal_veteran_pid():
    """One cleared veteran + two unmapped same-name players (rookie first): veteran's pid must go to
    the veteran via draft tie-break, NEVER to the rookie."""
    cur = _FakeLoadPlayersCur([
        {"id": 100, "player_name": "J. Smith", "full_name": "J.J. Smith",
         "madden_pgid": 500, "draft_round": 1, "draft_pick": 5, "draft_team_id": 10},
    ])
    snap = {
        "players": [
            # Old pgid 500 reused by a Draft prospect -> clears veteran pid 100
            _snap_player(500, "New", "Prospect", status="Draft", team_index=32),
            # Rookie J.J. Smith appears FIRST
            _snap_player(601, "J.J.", "Smith", draft_round=3, draft_pick=12, draft_team_index=1),
            # Veteran J.J. Smith appears SECOND (moved to pgid 602)
            _snap_player(602, "J.J.", "Smith", draft_round=1, draft_pick=5, draft_team_index=0),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {0: 10, 1: 20}, report)
    assert ids[602][0] == 100
    assert ids[601][0] != 100
    assert report["pgids_rematched"] == 1
    assert report["players_created"] == 1


def test_n2_ambiguous_same_name_without_tiebreak_leaves_unmatched_with_warning():
    cur = _FakeLoadPlayersCur([
        {"id": 101, "player_name": "J. Doe", "full_name": "John Doe",
         "madden_pgid": 501, "draft_round": None, "draft_pick": None, "draft_team_id": None},
        {"id": 102, "player_name": "J. Doe", "full_name": "John Doe",
         "madden_pgid": 502, "draft_round": None, "draft_pick": None, "draft_team_id": None},
    ])
    snap = {
        "players": [
            _snap_player(501, "Draft", "A", status="Draft", team_index=32),
            _snap_player(502, "Draft", "B", status="Draft", team_index=32),
            _snap_player(701, "John", "Doe"),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {}, report)
    assert ids[701][0] not in (101, 102)
    assert report["pgids_rematched"] == 0
    assert report["players_created"] == 1
    assert report.get("reclaim_warnings")


def test_n1_load_players_pass2_rematches_mims_and_jamarr():
    cur = _FakeLoadPlayersCur([
        {"id": 1, "player_name": "M. Mims", "full_name": "Marvin Mims Jr.",
         "madden_pgid": 401, "draft_round": 2, "draft_pick": 31, "draft_team_id": 10},
        {"id": 2, "player_name": "J. Chase", "full_name": "Ja'Marr Chase",
         "madden_pgid": 402, "draft_round": 1, "draft_pick": 5, "draft_team_id": 11},
    ])
    snap = {
        "players": [
            _snap_player(401, "Draft", "One", status="Draft", team_index=32),
            _snap_player(402, "Draft", "Two", status="Draft", team_index=32),
            _snap_player(801, "Marvin", "Mims Jr", draft_round=2, draft_pick=31, draft_team_index=0),
            _snap_player(802, "JaMarr", "Chase", draft_round=1, draft_pick=5, draft_team_index=1),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {0: 10, 1: 11}, report)
    assert ids[801][0] == 1
    assert ids[802][0] == 2
    assert report["pgids_rematched"] == 2
    assert report["players_created"] == 0


# ---------------------------------------------------------------------- N3 ---
class _FakeRepairFactsCur:
    def __init__(self, *, run_row, draft_plan, player_rows):
        self.run_row = run_row
        self.draft_plan = draft_plan
        self.player_rows = list(player_rows)
        self.updates = []
        self._one = None
        self._all = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, season, stage, status, edits->'redraft'"):
            self._one = self.run_row
        elif s.startswith("SELECT summary->'draft_plan'"):
            self._one = (self.draft_plan,)
        elif s.startswith("SELECT madden_pgid, id, draft_round, draft_pick, draft_team_id"):
            self._all = list(self.player_rows)
        elif s.startswith("UPDATE players SET draft_round"):
            self.updates.append(params)

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all


def test_n3_repair_redraft_facts_dry_run_and_apply():
    run_row = (
        31, 2027, "UDFA", "WRITTEN",
        {
            "reassign": [{"pgid": 2001, "team_index": 5, "draft_round": 2, "draft_pick": 33}],
            "sign": [{"pgid": 2002, "team_index": 6, "draft_round": 2, "draft_pick": 34}],
            "release": [2003],
        },
    )
    draft_plan = [
        {"pgid": 2001, "team_index": 5, "team_id": 15, "round": 2, "overall_pick": 33},
        {"pgid": 2002, "team_index": 6, "team_id": 16, "round": 2, "overall_pick": 34},
    ]
    player_rows = [
        (2001, 101, 3, 12, 99),     # stale Madden facts
        (2002, 102, 2, 34, 16),     # overall-scale pick 34 instead of 2
        (2003, 103, 5, 10, 22),     # released Madden-only pick still carrying facts
    ]
    cur_dry = _FakeRepairFactsCur(run_row=run_row, draft_plan=draft_plan, player_rows=player_rows)
    dry = rrf.repair_redraft_facts(cur_dry, 31, apply=False)
    assert dry["applied"] is False
    assert dry["updated"] == 2
    assert dry["released_cleared"] == 1
    assert cur_dry.updates == []

    cur_app = _FakeRepairFactsCur(run_row=run_row, draft_plan=draft_plan, player_rows=player_rows)
    app = rrf.repair_redraft_facts(cur_app, 31, apply=True)
    assert app["applied"] is True
    assert app["updated"] == 2
    assert app["released_cleared"] == 1
    assert cur_app.updates == [
        (2, 1, 15, 101),
        (2, 2, 16, 102),
        (103,),
    ]


def test_n3_main_refuses_apply_on_madden_tune_without_flag(monkeypatch, capsys):
    fake_conn = MagicMock()
    fake_conn.info.dbname = "madden_tune_pshd"
    fake_conn.__enter__.return_value = fake_conn
    monkeypatch.setattr(rrf.psycopg, "connect", lambda dsn: fake_conn)
    rc = rrf.main(["--run-id", "31", "--db", "madden_tune_pshd", "--apply"])
    assert rc == 2
    assert "--allow-tune-db" in capsys.readouterr().err
    fake_conn.commit.assert_not_called()


# ---------------------------------------------------------------------- N4 ---
def test_n4_repair_double_draft_writes_pick_within_round():
    class _Cur:
        def __init__(self):
            self.step = 0

        def execute(self, sql, params=None):
            self.step += 1

        def fetchone(self):
            draft_plan = [
                {"pgid": 100, "team_index": 1, "round": 1, "overall_pick": 1, "block": {"Length": 4}},
                {"pgid": 101, "team_index": 2, "round": 2, "overall_pick": 33, "block": {"Length": 4}},
                {"pgid": 102, "team_index": 3, "round": 2, "overall_pick": 34, "block": {"Length": 4}},
            ]
            return (10, draft_plan, [100, 101, 102], None)

        def fetchall(self):
            return []

    snap = {
        "season": {"calendar_year": 2027, "stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 1},
        "players": [
            {"pgid": 100, "status": "Signed", "years_pro": 0, "draft_round": 1, "contract": {"current_year": 0}},
            {"pgid": 101, "status": "Signed", "years_pro": 0, "draft_round": 2, "contract": {"current_year": 0}},
            {"pgid": 102, "status": "FreeAgent", "years_pro": 0, "draft_round": None, "contract": {}},
        ],
    }
    doc = rdd.build_repair_doc(_Cur(), snap, 2026)
    by_pgid = {pk["pgid"]: pk for pk in doc["redraft"]["reassign"] + doc["redraft"]["sign"]}
    assert by_pgid[100]["draft_pick"] == 1
    assert by_pgid[101]["draft_pick"] == 1
    assert by_pgid[102]["draft_pick"] == 2


# ---------------------------------------------------------------------- N5 ---
def test_n5_compose_filters_mismatched_pgids():
    edits = {"players": [{"pgid": 10, "set": {"Position": 1}}]}
    prog = {
        "players": [
            {"pgid": 10, "set": {"Speed": 90}},
            {"pgid": 2537, "set": {"Speed": 77}},
        ]
    }
    out = lo.compose(edits, prog, mismatched={2537})
    pgids = [e["pgid"] for e in out["players"]]
    assert pgids == [10]
    assert out["players"][0]["set"] == {"Position": 1, "Speed": 90}


def test_n5_step_moves_skips_make_room_release_for_skipped_mismatched_claim():
    snap = {
        "season": {"calendar_year": 2027},
        "teams": [{"team_index": 0, "short_name": "IND", "roster": [1, 2]}],
        "players": [
            {"pgid": 2537, "first_name": "Julius", "last_name": "Woodson", "status": "Draft",
             "team_index": 32, "contract": {}},
            {"pgid": 2203, "first_name": "Roster", "last_name": "Player", "status": "Signed",
             "team_index": 0, "contract": {}},
        ],
    }
    db_identities = {
        694: {"player_name": "M. Edwards", "full_name": "Mario Edwards Jr", "draft_round": 2, "draft_pick": 3},
        200: {"player_name": "R. Player", "full_name": "Roster Player", "draft_round": 5, "draft_pick": 10},
    }
    plan = lo.Plan(snap, lo.REGULAR_WEEK, 2027, 1, None, 1, {0: 1}, {694: 2537, 200: 2203},
                   db_identities=db_identities)
    assert 2537 in plan.mismatched_pgids
    moves = [
        {"kind": "WAIVER_CLAIM", "player_id": 694, "team_id": 1, "contract": {"length": 1, "salary_by_year": [1000000],
         "bonus_by_year": [0], "current_year": 0, "contract_type": "STANDARD"}},
        {"kind": "RELEASE", "player_id": 200, "team_id": 1, "for_player_id": 694},
    ]
    lo.step_moves(plan, moves, lo.PRIORITY_STAGE, "waivers")
    assert plan.release == []
    assert plan.signs == []


def test_n5_step_street_fa_skips_mismatched_pgids_before_market():
    snap = {
        "season": {"calendar_year": 2027},
        "teams": [{"team_index": 0, "short_name": "IND", "roster": []}],
        "players": [
            {"pgid": 2537, "first_name": "Julius", "last_name": "Woodson", "status": "Draft",
             "team_index": 32, "contract": {}},
        ],
    }
    db_identities = {
        694: {"player_name": "M. Edwards", "full_name": "Mario Edwards Jr", "draft_round": 2, "draft_pick": 3},
    }
    plan = lo.Plan(snap, lo.REGULAR_WEEK, 2027, 1, None, 1, {0: 1}, {694: 2537}, db_identities=db_identities)
    deps = MagicMock()
    deps.market_needs.return_value = {1: {"roster_spots": 1}}
    deps.free_agent_pool.return_value = [{"id": 694, "yoe": 5}]
    cur = MagicMock()
    cur.fetchone.return_value = None
    lo.step_street_fa(plan, deps, cur, seed=1)
    deps.street_market.assert_not_called()
