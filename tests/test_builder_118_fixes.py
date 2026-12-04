"""Targeted tests for builder-118 fixes: F1 (stage-aware ceiling & combined net delta), F2 (OFFSEASON_START
retry exhaustion), F3 (feature config validation & defaults), and M-3557 (Double Draft redraft & I1-I5 invariants).
"""
import json
import os
import shutil
import subprocess

import pytest

from engines.tuning import season_loop
from engines import transactions_engine as te
from personality import features as pf
from pipeline import league_office as lo
from tests.test_league_office import FakeCursor, FakeDeps, player, plan as lo_plan, snapshot
from tests.test_personality_features import FakeCursor as PfFakeCursor, LEAGUE, NOW


MUBASE = os.path.join(os.environ.get("MU_SAVES_DIR", "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"),
                      "CAREER-MUBASE")
P5SH2_COPY = os.path.join("data", "audit_reports", "audit", "p5sh2-double-draft", "CAREER-TUNE-P5SH2.copy")
WRITER = os.path.join("pipeline", "save_reader", "save_writer.mjs")
READER = os.path.join("pipeline", "save_reader", "pc_save_reader.mjs")


# ------------------------------------------------------------------ F1: writeSave net delta + IR roster_limit ----
def test_f1_writesave_nets_release_with_sign_and_list_promotion_at_65(tmp_path):
    if not shutil.which("node") or not os.path.exists(MUBASE):
        pytest.skip("node or CAREER-MUBASE not available")
    snap = lo.Deps().read_snapshot(MUBASE)
    # Pick a team at ActiveRosterSize == 65 (e.g. DET or CHI) with a Signed player, a PracticeSquad player, and a FA.
    team = next(t for t in snap["teams"] if t["team_index"] < 32 and len(t.get("roster") or []) == 65)
    tidx = team["team_index"]
    signed_pgid = next(p["pgid"] for p in snap["players"] if p["status"] == "Signed" and p["team_index"] == tidx)
    ps_pgid = next(p["pgid"] for p in snap["players"] if p["status"] == "PracticeSquad" and p["team_index"] == tidx)
    fa_pgid = next(p["pgid"] for p in snap["players"] if p["status"] == "FreeAgent")

    contract = {"Length": 1, "CurrentYear": 0, "SalaryYear0": 80, "BonusYear0": 0}

    # 1) release 1 + sign 1 at ceiling 65 -> WRITTEN, final Roster length 65
    doc1 = {
        "release": [signed_pgid],
        "sign": [{"pgid": fa_pgid, "team_index": tidx, "list": "Roster", "contract": contract}],
        "activeRosterMax": 65,
    }
    edits1 = tmp_path / "f1_sign.json"
    out1 = tmp_path / "f1_sign.save"
    edits1.write_text(json.dumps(doc1))
    p1 = subprocess.run(["node", WRITER, MUBASE, str(edits1), "--out", str(out1), "--overwrite-out"],
                        capture_output=True, text=True)
    assert p1.returncode == 0, p1.stderr + p1.stdout
    after1 = lo.Deps().read_snapshot(str(out1))
    t1 = next(t for t in after1["teams"] if t["team_index"] == tidx)
    assert len(t1["roster"]) == 65

    # 2) release 1 + list promote 1 at ceiling 65 -> WRITTEN, final Roster length 65
    doc2 = {
        "release": [signed_pgid],
        "lists": [{"pgid": ps_pgid, "team_index": tidx, "list": "Roster", "contract": contract}],
        "activeRosterMax": 65,
    }
    edits2 = tmp_path / "f1_list.json"
    out2 = tmp_path / "f1_list.save"
    edits2.write_text(json.dumps(doc2))
    p2 = subprocess.run(["node", WRITER, MUBASE, str(edits2), "--out", str(out2), "--overwrite-out"],
                        capture_output=True, text=True)
    assert p2.returncode == 0, p2.stderr + p2.stdout
    after2 = lo.Deps().read_snapshot(str(out2))
    t2 = next(t for t in after2["teams"] if t["team_index"] == tidx)
    assert len(t2["roster"]) == 65


def test_f1_in_season_planners_cap_at_roster_limit_with_ir():
    # Team 0 has 63 active + 2 IR = 65 on Roster: live_active == 63 (MAX_ACTIVE), so 0 spots open.
    players = [
        player(100 + i, 0, "Signed", injury={"status": "Uninjured", "type": "Invalid_", "min_weeks": 0,
                                             "max_weeks": 0, "injured_reserve": (i >= 63)})
        for i in range(65)
    ]
    ps_player = player(900, 0, "PracticeSquad")
    fa_player = player(901, 32, "FreeAgent")
    snap = snapshot("REGULAR_WEEK", week=4, players=players + [ps_player, fa_player])
    snap["teams"] = [{"team_index": 0, "roster": [p["pgid"] for p in players], "practice_squad": [900]}]
    p = lo.Plan(snap, lo.REGULAR_WEEK, 2026, 4, None, "f1-ir", {0: 1}, {100 + i: 100 + i for i in range(65)})
    p.pgid_by_pid[900] = 900
    p.pid_by_pgid[900] = 900
    p.pgid_by_pid[901] = 901
    p.pid_by_pgid[901] = 901
    assert p.live_roster_count(0) == 65

    class _Deps(FakeDeps):
        def practice_squad(self, cur, season, seed, **kw):
            return [{"kind": "PS_PROMOTE", "player_id": 900, "team_id": 1, "list": "Roster"}]
        def market_needs(self, cur, season, target, week=None):
            return {1: {"roster_spots": 2, "cap_room": 5000}}
        def free_agent_pool(self, cur, season, target):
            return [{"id": 901, "pos": "WR", "ovr": 70, "age": 24, "yoe": 2}]
        def street_market(self, pool, needs, seed):
            assert needs[1]["roster_spots"] == 0
            return []

    lo.step_practice_squad(p, _Deps(), FakeCursor(), "seed", phases=("PS_PROMOTE",))
    assert p.list_changes == []
    lo.step_street_fa(p, _Deps(), FakeCursor(), "seed")
    assert p.signs == []


# ------------------------------------------------------------------ F2: OFFSEASON_START retry exhaustion ----
class _RetryCursor:
    def __init__(self, *, needs_retry, exhausted):
        self.needs_retry = needs_retry
        self.exhausted = exhausted
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        if "NOT EXISTS" in sql and "retried_offseason_start" in sql and "AND EXISTS" in sql:
            self._last = (self.exhausted,)
        elif "AND NOT EXISTS" in sql and "retried_offseason_start" in sql:
            self._last = (self.needs_retry,)
        else:
            self._last = (False,)

    def fetchone(self):
        return self._last


def test_f2_offseason_start_retry_runs_once_then_warns_and_skips():
    c1 = _RetryCursor(needs_retry=True, exhausted=False)
    assert lo._offseason_start_needs_retry(c1, 2027, lo.RESIGN) is True
    assert lo._offseason_start_retry_exhausted(c1, 2027, lo.RESIGN) is False

    # After a failed retry, later stops do not retry again and report exhausted.
    c2 = _RetryCursor(needs_retry=False, exhausted=True)
    assert lo._offseason_start_needs_retry(c2, 2027, lo.FREE_AGENCY) is False
    assert lo._offseason_start_retry_exhausted(c2, 2027, lo.FREE_AGENCY) is True


# ------------------------------------------------------------------ F3: feature config validation ----
def test_f3_development_opportunity_validates_config():
    cur = PfFakeCursor()
    with pytest.raises(pf.FeatureRefused, match="unknown fields"):
        pf.set_mode(cur, LEAGUE, "development_opportunity", "shadow", version="v1",
                    config={"k": 1}, review_ref="r", now=NOW, set_by="builder-118")
    rec = pf.set_mode(
        cur, LEAGUE, "development_opportunity", "shadow", version="v1",
        config={"weights": {"youth_developer": 1.0}, "max_depth_score_shift": 2.0,
                "close_score_window": 4.0, "max_scheme_score_shift": 0.0},
        review_ref="r", now=NOW, set_by="builder-118",
    )
    assert rec["config"]["max_depth_score_shift"] == 2.0


# ------------------------------------------------------------------ M-3557: Double Draft & I1-I5 invariants ----
def test_double_draft_step_draft_plans_without_signing_and_step_redraft_plans_override():
    # 1. DRAFT plans picks without signing
    prospects = [player(5001, 32, "Draft", ovr=80), player(5002, 32, "Draft", ovr=75)]
    snap_draft = snapshot("DRAFT", players=prospects)
    p_draft = lo.Plan(snap_draft, lo.DRAFT, 2026, 1, None, "draft-seed", {0: 1, 1: 2}, {5001: 1, 5002: 2})
    slots = [{"overall_pick": 1, "team_id": 1}]
    planned = lo.step_draft(p_draft, slots, {}, {}, "draft-seed")
    assert len(planned) == 1
    assert planned[0]["pgid"] == 5001
    assert p_draft.signs == []
    assert len(p_draft.db["draft_plan"]) == 1
    assert p_draft.db["draft_class_pgids"] == [5001, 5002]

    # 2. RECAP_UDFA reads draft_plan: 5001 was drafted by team 1 in Madden (reassign to team 0),
    #    5002 was drafted by team 1 in Madden but not in Mu's draft (release).
    snap_udfa = snapshot("UDFA", players=[player(5001, 1, "Signed"), player(5002, 1, "Signed")])
    snap_udfa["teams"] = [{"team_index": 0, "roster": []}, {"team_index": 1, "roster": [5001, 5002]}]
    p_udfa = lo.Plan(snap_udfa, lo.UDFA, 2026, 1, None, "udfa-seed", {0: 1, 1: 2}, {5001: 1, 5002: 2})

    class _DraftCur:
        def execute(self, sql, params=None):
            pass
        def fetchone(self):
            return (p_draft.db["draft_plan"], p_draft.db["draft_class_pgids"])

    redraft = lo.step_redraft(p_udfa, _DraftCur())
    assert len(redraft["reassign"]) == 1 and redraft["reassign"][0]["pgid"] == 5001
    assert redraft["reassign"][0]["team_index"] == 0
    assert redraft["release"] == [5002]
    assert p_udfa.roster_status(5001) == ("Signed", 0)
    assert p_udfa.roster_status(5002)[0] == "FreeAgent"
    doc, _ = p_udfa.finalize()
    assert doc["redraft"] == redraft
    assert doc["activeRosterMax"] == 80


def test_season_loop_verify_roster_integrity_raises_on_violations():
    with pytest.raises(season_loop.StepFailed, match="roster_integrity failed"):
        season_loop.verify_roster_integrity({
            "roster_integrity": {"ok": False, "violations": [{"message": "I1: pgid 2264 appears 2 times"}]}
        })
    with pytest.raises(season_loop.StepFailed, match="expected Signed on team 9"):
        season_loop.verify_roster_integrity(
            {"roster_integrity": {"ok": True, "violations": []},
             "players": [{"pgid": 2264, "status": "Signed", "team_index": 20}]},
            expected_picks=[{"pgid": 2264, "team_index": 9}],
        )


def test_p5sh2_save_copy_roster_integrity_and_duplicate_append_refusal(tmp_path):
    if not shutil.which("node") or not os.path.exists(P5SH2_COPY):
        pytest.skip("node or P5SH2_COPY not available")
    snap = lo.Deps().read_snapshot(P5SH2_COPY)
    assert snap["roster_integrity"]["counts"]["I1"] == 215
    assert snap["roster_integrity"]["ok"] is False

    # Appending an already-Signed player onto a team's Roster via sign/list is refused.
    fa = next(p["pgid"] for p in snap["players"] if p["status"] == "FreeAgent")
    # Also verify duplicate append in same write is refused naming the pgid.
    doc = {
        "sign": [
            {"pgid": fa, "team_index": 0, "list": "Roster",
             "contract": {"Length": 1, "CurrentYear": 0, "SalaryYear0": 80, "BonusYear0": 0}},
            {"pgid": fa, "team_index": 1, "list": "Roster",
             "contract": {"Length": 1, "CurrentYear": 0, "SalaryYear0": 80, "BonusYear0": 0}},
        ],
        "activeRosterMax": 80,
    }
    edits = tmp_path / "dup.json"
    out = tmp_path / "dup.save"
    edits.write_text(json.dumps(doc))
    proc = subprocess.run(["node", WRITER, P5SH2_COPY, str(edits), "--out", str(out), "--overwrite-out"],
                          capture_output=True, text=True)
    assert proc.returncode != 0
    assert str(fa) in (proc.stderr + proc.stdout)
