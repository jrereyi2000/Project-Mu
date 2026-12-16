"""Targeted tests for M-3757 (N1-N5) that fail on parent 944125b1 and pass on the fix."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from pipeline import league_office as lo
from pipeline import load_save as ls


# ---------------------------------------------------------------------- N1 ---
@pytest.mark.parametrize(
    "db_name,first,last",
    [
        ("Marvin Mims Jr.", "Marvin", "Mims Jr"),
        ("Ja'Marr Chase", "JaMarr", "Chase"),
        ("José Alvarado", "Jose", "Alvarado"),
        ("Walter Nolen III", "Walter", "Nolen"),
        ("Jaxon Smith-Njigba", "Jaxon", "Smith Njigba"),
        ("Bjørn Berg", "Bjorn", "Berg"),
    ],
)
def test_n1_same_player_identity_normalizes_punctuation_accents_suffixes(db_name, first, last):
    db_row = {"full_name": db_name, "player_name": None}
    snap_p = {"status": "Signed", "first_name": first, "last_name": last}
    assert ls.same_player_identity(db_row, snap_p) is True


def test_a2_differing_explicit_suffixes_refused_in_pass1_and_pass2():
    """M-3775 A2: 'Tim Smith Sr' and 'Tim Smith Jr' must not merge in Pass 1 or Pass 2."""
    assert ls.same_player_identity(
        {"full_name": "Tim Smith Sr", "player_name": None},
        {"status": "Signed", "first_name": "Tim", "last_name": "Smith Jr"},
    ) is False

    cur = _FakeLoadPlayersCur([
        {"id": 1, "player_name": "T. Smith", "full_name": "Tim Smith Sr",
         "madden_pgid": 10, "draft_round": 2, "draft_pick": 5, "draft_team_id": 1},
    ])
    snap = {
        "players": [
            _snap_player(10, "New", "Prospect", status="Draft", team_index=32),
            _snap_player(20, "Tim", "Smith Jr", draft_round=1, draft_pick=3, draft_team_index=0),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {0: 1, 1: 2}, report)
    assert ids[20][0] != 1
    assert report["pgids_rematched"] == 0
    assert report["players_created"] == 1
    assert len(report.get("reclaim_warnings") or []) == 1


def test_a2_exact_same_name_unique_path_with_differing_draft_round_and_team_refuses_and_warns():
    """M-3775 A2 (X1c): unique Pass 2 match refuses when both round and team are non-NULL and differ."""
    cur = _FakeLoadPlayersCur([
        {"id": 1, "player_name": "C. Jones", "full_name": "Chris Jones",
         "madden_pgid": 10, "draft_round": 2, "draft_pick": 5, "draft_team_id": 5},
    ])
    snap = {
        "players": [
            _snap_player(10, "New", "Prospect", status="Draft", team_index=32),
            _snap_player(20, "Chris", "Jones", draft_round=6, draft_pick=30, draft_team_index=0),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {0: 1}, report)
    assert ids[20][0] != 1
    assert report["pgids_rematched"] == 0
    assert report["players_created"] == 1
    assert len(report.get("reclaim_warnings") or []) == 1


def test_a3_single_db_vs_multiple_snap_without_tiebreak_warns():
    """M-3775 A3 (X2): 1 cleared DB row vs 2 unmapped same-name snap players with no tiebreak warns."""
    cur = _FakeLoadPlayersCur([
        {"id": 1, "player_name": "J. Smith", "full_name": "John Smith",
         "madden_pgid": 10, "draft_round": 2, "draft_pick": 5, "draft_team_id": 1},
    ])
    snap = {
        "players": [
            _snap_player(10, "Tim", "Draft", status="Draft", team_index=32),
            _snap_player(13, "John", "Smith", draft_round=7, draft_pick=30, draft_team_index=0),
            _snap_player(12, "John", "Smith", draft_round=3, draft_pick=1, draft_team_index=0),
        ]
    }
    report = {}
    ids = ls.load_players(cur, snap, 2027, {0: 1}, report)
    assert ids[13][0] != 1 and ids[12][0] != 1
    assert report["pgids_rematched"] == 0
    assert report["players_created"] == 2
    assert len(report.get("reclaim_warnings") or []) == 1
    assert "john smith" in report["reclaim_warnings"][0]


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


# ------------------------------------------------------------ A6 real PG ---
@pytest.mark.integration
def test_a6_real_pg_pass2_veteran_rookie_collision_rolled_back():
    """A6 / M-3784 B1: real-PG Pass 2 collision against a per-test mu_scratch_* DB templated from TEST_DB_NAME."""
    import psycopg
    from tests.conftest import TEST_DB_NAME

    scratch_db = "mu_scratch_builder_140_pass2_test"
    admin_dsn = "host=localhost dbname=postgres user=postgres password=postgres"
    with psycopg.connect(admin_dsn, autocommit=True) as aconn:
        with aconn.cursor() as acur:
            acur.execute(f'DROP DATABASE IF EXISTS "{scratch_db}"')
            acur.execute(f'CREATE DATABASE "{scratch_db}" TEMPLATE "{TEST_DB_NAME}"')
    try:
        scratch_dsn = f"host=localhost dbname={scratch_db} user=postgres password=postgres"
        with psycopg.connect(scratch_dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
                t_ids = [r[0] for r in cur.fetchall()]
                assert len(t_ids) == 2
                cur.execute("DELETE FROM players WHERE madden_pgid IN (990500, 990601, 990602)")
                cur.execute(
                    "INSERT INTO players (player_name, full_name, madden_pgid, draft_round, draft_pick, draft_team_id) "
                    "VALUES ('J. Smith', 'J.J. Smith', 990500, 1, 5, %s) RETURNING id",
                    (t_ids[0],),
                )
                vet_pid = cur.fetchone()[0]
                snap = {
                    "players": [
                        _snap_player(990500, "New", "Prospect", status="Draft", team_index=32),
                        _snap_player(990601, "J.J.", "Smith", draft_round=3, draft_pick=12, draft_team_index=1),
                        _snap_player(990602, "J.J.", "Smith", draft_round=1, draft_pick=5, draft_team_index=0),
                    ]
                }
                report = {}
                ids = ls.load_players(cur, snap, 2027, {0: t_ids[0], 1: t_ids[1]}, report)
                assert ids[990602][0] == vet_pid
                assert ids[990601][0] != vet_pid
                assert report["pgids_rematched"] == 1
                assert report["players_created"] == 1
            conn.rollback()
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as aconn:
            with aconn.cursor() as acur:
                acur.execute(f'DROP DATABASE IF EXISTS "{scratch_db}"')
