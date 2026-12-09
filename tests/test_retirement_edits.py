"""pipeline/retirement_edits.py (PERSONALITY_RETIREMENT_PLAN.md §2.6, U5). Synthetic fixtures only."""
from copy import deepcopy

import pytest

from pipeline import retirement_edits as re_

SNAP = {'source_save_hash': 'sha:in', 'stage': 'OFFSEASON_START', 'schema_version': 'm27',
        'players': [{'pgid': 1, 'status': 'Retired'}, {'pgid': 2, 'status': 'Signed'},
                    {'pgid': 3, 'status': 'Deleted'}],
        'baseline': {'1': {'status': 'Signed', 'team_index': 7}, '2': {'status': 'Signed', 'team_index': 3}},
        'pending': {}}
AUTH = {'version': re_.AUTHORITY_VERSION, 'fixture_id': 'fx-1', 'source_save_hash': 'sha:in', 'schema_version': 'm27',
        'stages': ['OFFSEASON_START'], 'exclusive_owner': True,
        'actions': {'KEEP_NATIVE_RETIREE': {'proven': True, 'proof_id': 'proof-keep',
                                            'fields': ['ContractStatus', 'TeamIndex']},
                    'RETIRE_ACTIVE': {'proven': True, 'proof_id': 'proof-retire', 'fields': ['ContractStatus']}}}
KEEP = {'decision_id': 'd1', 'pgid': 1, 'action': 'KEEP_NATIVE_RETIREE', 'state': 'AVAILABLE'}
RETIRE = {'decision_id': 'd2', 'pgid': 2, 'action': 'RETIRE_ACTIVE', 'state': 'RETIRE_PENDING',
          'operation_id': 'op-2'}


def reasons(plan, decision_id):
    return next(c['reasons'] for c in plan['conflicts'] if c['decision_id'] == decision_id)


@pytest.mark.parametrize('authority', [None, {}, dict(AUTH, version='v0')])
def test_default_deny_without_authority(authority):
    plan = re_.plan_retirement_edits(SNAP, [KEEP, RETIRE], authority)
    assert plan['edits'] == {} and plan['expected'] == {} and len(plan['conflicts']) == 2
    assert any(r.startswith('authority_') for r in reasons(plan, 'd1'))


def test_proven_authority_plans_both_actions():
    plan = re_.plan_retirement_edits(SNAP, [KEEP, RETIRE], AUTH)
    assert plan['conflicts'] == []
    assert plan['edits'] == {'players': [{'pgid': 1, 'set': {'ContractStatus': 'Signed', 'TeamIndex': 7}},
                                         {'pgid': 2, 'set': {'ContractStatus': 'Retired'}}]}
    assert plan['preconditions']['source_save_hash'] == 'sha:in'
    assert plan['preconditions']['players'][1]['proof_id'] == 'proof-keep'


def test_restore_keeps_baseline_contract_status_not_free_agent():
    plan = re_.plan_retirement_edits(SNAP, [KEEP], AUTH)
    assert plan['expected'][1]['ContractStatus'] == 'Signed'


def test_source_hash_stage_schema_and_owner_mismatch():
    for auth, reason in ((dict(AUTH, source_save_hash='sha:other'), 'source_hash_mismatch'),
                         (dict(AUTH, stages=['PRESEASON']), 'stage_mismatch:OFFSEASON_START'),
                         (dict(AUTH, schema_version='m26'), 'schema_mismatch'),
                         (dict(AUTH, exclusive_owner=False), 'restoration_owner_not_exclusive')):
        plan = re_.plan_retirement_edits(SNAP, [KEEP], auth)
        assert reason in reasons(plan, 'd1') and plan['edits'] == {}


def test_restore_and_retire_capabilities_are_separate():
    keep_only = deepcopy(AUTH)
    keep_only['actions']['RETIRE_ACTIVE'] = {'proven': False}
    plan = re_.plan_retirement_edits(SNAP, [KEEP, RETIRE], keep_only)
    assert reasons(plan, 'd2') == ['action_unproven:RETIRE_ACTIVE']
    assert plan['edits']['players'] == [{'pgid': 1, 'set': {'ContractStatus': 'Signed', 'TeamIndex': 7}}]
    retire_only = deepcopy(AUTH)
    del retire_only['actions']['KEEP_NATIVE_RETIREE']
    assert 'action_unproven:KEEP_NATIVE_RETIREE' in reasons(re_.plan_retirement_edits(SNAP, [KEEP], retire_only), 'd1')


def test_deleted_missing_baseline_and_ambiguous_pgid():
    deleted = dict(KEEP, decision_id='d3', pgid=3)
    plan = re_.plan_retirement_edits(SNAP, [deleted], AUTH)
    assert {'deleted_unrecoverable', 'baseline_missing'} <= set(reasons(plan, 'd3'))
    missing = dict(KEEP, decision_id='d9', pgid=9)
    assert 'pgid_missing' in reasons(re_.plan_retirement_edits(SNAP, [missing], AUTH), 'd9')
    dup = deepcopy(SNAP)
    dup['players'].append({'pgid': 1, 'status': 'Retired'})
    assert 'pgid_ambiguous' in reasons(re_.plan_retirement_edits(dup, [KEEP], AUTH), 'd1')
    twice = re_.plan_retirement_edits(SNAP, [KEEP, dict(KEEP, decision_id='d1b')], AUTH)
    assert all('pgid_in_several_decisions' in c['reasons'] for c in twice['conflicts'])


@pytest.mark.parametrize('pending,move', [({'release': [1]}, 'overlaps_release'),
                                          ({'sign': [{'pgid': 1}]}, 'overlaps_sign'),
                                          ({'trade': [{'pgids': [1, 5]}]}, 'overlaps_trade'),
                                          ({'players': [{'pgid': 1, 'set': {'Age': 30}}]}, 'overlaps_player_edit')])
def test_overlapping_moves_conflict(pending, move):
    snap = dict(SNAP, pending=pending)
    assert move in reasons(re_.plan_retirement_edits(snap, [KEEP], AUTH), 'd1')


def test_field_authority_and_status_and_state_checks():
    narrow = deepcopy(AUTH)
    narrow['actions']['KEEP_NATIVE_RETIREE']['fields'] = ['ContractStatus']
    assert 'field_unauthorized:TeamIndex' in reasons(re_.plan_retirement_edits(SNAP, [KEEP], narrow), 'd1')
    assert 'not_natively_retired:Signed' in reasons(
        re_.plan_retirement_edits(SNAP, [dict(KEEP, pgid=2, decision_id='dx')], AUTH), 'dx')
    assert 'state_does_not_allow_keep:RETIRE_INTENT' in reasons(
        re_.plan_retirement_edits(SNAP, [dict(KEEP, state='RETIRE_INTENT')], AUTH), 'd1')
    assert 'state_not_retire_pending:RETIRE_INTENT' in reasons(
        re_.plan_retirement_edits(SNAP, [dict(RETIRE, state='RETIRE_INTENT')], AUTH), 'd2')
    assert 'not_active:Retired' in reasons(
        re_.plan_retirement_edits(SNAP, [dict(RETIRE, pgid=1, decision_id='dy')], AUTH), 'dy')
    assert 'unknown_action:RELEASE' in reasons(
        re_.plan_retirement_edits(SNAP, [dict(KEEP, action='RELEASE')], AUTH), 'd1')


def test_baseline_must_be_active_for_restore():
    snap = deepcopy(SNAP)
    snap['baseline']['1'] = {'status': 'Retired', 'team_index': 32}
    assert 'baseline_not_active' in reasons(re_.plan_retirement_edits(snap, [KEEP], AUTH), 'd1')


def test_planner_is_pure_and_deterministic():
    snap, auth = deepcopy(SNAP), deepcopy(AUTH)
    a = re_.plan_retirement_edits(snap, [RETIRE, KEEP], auth)
    b = re_.plan_retirement_edits(snap, [KEEP, RETIRE], auth)
    assert a == b and snap == SNAP and auth == AUTH
    src = open(re_.__file__).read()
    for forbidden in ('subprocess', 'psycopg', 'open(', 'save_writer.mjs\'', 'os.environ'):
        assert forbidden not in src


# ----------------------------------------------------------------------- league_office RETIRE_ACTIVE ---
def test_plan_retire_player_accepts_active_statuses_and_updates_cap_and_view():
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 0, status="Signed", age=32),
        tlo.player(2, 0, status="PracticeSquad", age=28),
        tlo.player(3, 32, status="FreeAgent", age=30),
        tlo.player(4, 1, status="Expiring", age=31, contract_=None),
        tlo.player(5, 32, status="Draft", age=22),
        tlo.player(6, 32, status="Retired", age=35),
    ])
    snap["players"][3]["contract"] = None
    p = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI, 1: tlo.AZ},
                {tlo.pid(i): i for i in range(1, 7)}, state=tlo.STATE)

    assert p.retire_player(1, lo.PRIORITY_STAGE, "retire signed", tag="r1") is True
    assert p.retire_player(2, lo.PRIORITY_STAGE, "retire ps", tag="r2") is True
    assert p.retire_player(3, lo.PRIORITY_STAGE, "retire fa", tag="r3") is True
    assert p.retire_player(4, lo.PRIORITY_STAGE, "retire exp", tag="r4") is True
    assert p.retire_player(5, lo.PRIORITY_STAGE, "draft", tag="r5") is False
    assert p.retire_player(6, lo.PRIORITY_STAGE, "already retired", tag="r6") is False
    assert p.retire_player(1, lo.PRIORITY_STAGE, "duplicate", tag="r1b") is False

    assert p.retires == [1, 2, 3, 4]
    assert p.counts["retired_by_mu"] == 4
    assert p.free_rows == 1  # only Signed player 1 freed a contract row
    assert p.cap[0][0] != 0  # release_cap applied for Signed player 1
    assert p.view[1] == ("Retired", lo.FREE_AGENT_TEAM)
    assert p.ir[1] is False

    doc, summary = p.finalize()
    assert doc["retire"] == [1, 2, 3, 4]
    assert summary["retired_by_mu"] == 4


def test_plan_retire_player_conflicts_and_finalize_guards():
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 0, status="Signed", age=32),
        tlo.player(2, 0, status="Signed", age=30),
        tlo.player(3, 0, status="Signed", age=29),
        tlo.player(4, 0, status="Signed", age=28),
    ])
    p = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI, 1: tlo.AZ},
                {tlo.pid(i): i for i in range(1, 5)}, state=tlo.STATE)

    # Already claimed by release -> refused
    assert p.release_player(1, lo.PRIORITY_STAGE, "cut", tag="cut1") is True
    assert p.retire_player(1, lo.PRIORITY_STAGE, "retire cut", tag="ret1") is False

    # Conflicting MOVE_FIELDS["retire"] edit -> refused
    p.set_fields(2, {"ContractStatus": "FreeAgent"})
    assert p.retire_player(2, lo.PRIORITY_STAGE, "clash field", tag="ret2") is False

    # Conflicting contract edit -> refused
    p.set_contract(3, lo.PRIORITY_STAGE, "new deal", contract=tlo.contract(length=2, cur=0, sal=(200, 200), bon=(0, 0)))
    assert p.retire_player(3, lo.PRIORITY_STAGE, "clash contract", tag="ret3") is False

    # Non-conflicting players edit allowed before retire_player, but MOVE_FIELDS["retire"] added after raises on finalize
    p.set_fields(4, {"SpeedRating": 77})
    assert p.retire_player(4, lo.PRIORITY_STAGE, "retire ok", tag="ret4") is True
    doc, _ = p.finalize()
    assert doc["retire"] == [4]

    p.set_fields(4, {"TeamIndex": 0})
    with pytest.raises(lo.CompositionError, match="TeamIndex"):
        p.finalize()


def test_step_retirements_excludes_retires_from_progression_and_records_madden_retired_false():
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 0, pos="QB", ovr=85, age=27),   # protected by Q-d/JR-C (Signed OVR >= 75, last QB)
        tlo.player(2, 0, pos="HB", status="Signed", ovr=62, age=31),
        tlo.player(3, 32, status="FreeAgent", ovr=60, age=29),
        tlo.player(4, 32, status="Draft", ovr=70, age=22),
        tlo.player(5, 0, status="Signed", ovr=65, age=23),
        tlo.player(6, 0, status="Signed", ovr=65, age=None),
        tlo.player(7, 0, pos="HB", status="Signed", ovr=74, age=26),  # 2nd HB so team 0 stays above RB floor=1
        tlo.player(8, 32, status="Retired", ovr=70, age=36),
    ])

    class ActiveRetireDeps(tlo.FakeDeps):
        def active_retirement_decision(self, cur, player, season, seed):
            self.calls.append(("active_retire", player["pgid"]))
            if player["pgid"] in (2, 3):
                return True, f"retired active pgid {player['pgid']}"
            return False, "stay active"

    deps = ActiveRetireDeps(snap, prep_doc={"players": [{"pgid": 1, "set": {"ExperiencePoints": 0}}], "records": []})
    deps.offseason_seen = []
    orig_offseason = deps.progression_offseason

    def capture_offseason(cur, s, target_season, source_fingerprint):
        deps.offseason_seen = sorted(pl["pgid"] for pl in s["players"])
        return orig_offseason(cur, s, target_season, source_fingerprint)

    deps.progression_offseason = capture_offseason
    p = tlo.plan("OFFSEASON_START", snap, deps)

    # NF-2: policy is asked for all eligible active players >= 24 (Draft, age<24, missing age, Retired excluded)
    assert [c[1] for c in deps.calls if c[0] == "active_retire"] == [1, 2, 3, 7]
    assert p["edits"]["retire"] == [2, 3]
    assert p["summary"]["retired_by_mu"] == 2
    # M-4306 F2: a retired player is still a row in this save and the writer accepts his rating edits, so the
    # offseason reconcile keeps him — withholding him left 158 states frozen a season behind and refused the whole
    # 2028 WEEK 1 plan (the regression this test used to pin). Only players this write RELEASES are withheld.
    assert 2 in deps.offseason_seen and 3 in deps.offseason_seen and 1 in deps.offseason_seen
    # db["retirements"] marks madden_retired=False for Mu-retired active players and leaves native retiree true
    by_pid = {r["player_id"]: r for r in p["db"]["retirements"]}
    assert by_pid[tlo.pid(2)] == {
        "player_id": tlo.pid(2), "mu_keep": False, "madden_retired": False, "reason": "retired active pgid 2"
    }
    assert by_pid[tlo.pid(3)] == {
        "player_id": tlo.pid(3), "mu_keep": False, "madden_retired": False, "reason": "retired active pgid 3"
    }
    assert by_pid[tlo.pid(8)].get("madden_retired", True) is True
    assert [r["pgid"] for r in p["summary"]["retirement_window"]["active_retired"]] == [2, 3]

    # record_written persists madden_retired=False for active retirements and True for Madden retirees
    class RecordCur:
        def __init__(self):
            self.inserts = []

        def execute(self, sql, params=()):
            if "INSERT INTO retirement_decisions" in sql:
                self.inserts.append(params)

        def fetchall(self):
            return []

        def fetchone(self):
            return None

    rc = RecordCur()
    lo.record_written(rc, p, 101, deps=deps)
    assert sorted(rc.inserts) == sorted([
        (tlo.SEASON, tlo.pid(2), False, False, "retired active pgid 2"),
        (tlo.SEASON, tlo.pid(3), False, False, "retired active pgid 3"),
        (tlo.SEASON, tlo.pid(8), True, False, by_pid[tlo.pid(8)]["reason"]),
    ])
    # verify_read_back checks retired status/team
    assert lo.verify_read_back({"retire": [2]}, {"players": [{"pgid": 2, "status": "Retired", "team_index": 32}]}) == []
    assert lo.verify_read_back({"retire": [2]}, {"players": [{"pgid": 2, "status": "Signed", "team_index": 0}]})


def test_step_retirements_enforces_eligibility_floors_tags_locks_and_min_age():
    """Q-d (F5), F9, F10, and JR-C: user teams, Signed OVR>=75 (unless age>=35), position floors, tagged/locked, min_review_age, pid=None warn."""
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(10, 0, pos="QB", status="Signed", ovr=64, age=31),   # team 0 QB #1
        tlo.player(11, 0, pos="QB", status="Signed", ovr=62, age=30),   # team 0 QB #2 -> one retires, last kept
        tlo.player(12, 0, pos="K", status="Signed", ovr=65, age=32),    # team 0 only K -> floor protects
        tlo.player(13, 0, pos="P", status="Signed", ovr=65, age=32),    # team 0 only P -> floor protects
        tlo.player(14, 0, pos="WR", status="Signed", ovr=84, age=34),   # Signed OVR>=75, age<35 -> protected
        tlo.player(15, 0, pos="WR", status="Signed", ovr=84, age=35),   # Signed OVR>=75, age>=35 -> eligible (WR count=4 > floor 3)
        tlo.player(16, 0, pos="WR", status="Signed", ovr=68, age=29),
        tlo.player(17, 0, pos="WR", status="Signed", ovr=68, age=29),
        tlo.player(18, 0, pos="WR", status="Signed", ovr=68, age=29),
        tlo.player(19, 0, pos="RB", status="Signed", ovr=68, age=29),   # team 0 RB #1 (floor 1 -> protected since 20,21 skipped before)
        tlo.player(20, 0, pos="RB", status="Signed", ovr=68, age=29),   # team 0 RB #2 (tagged)
        tlo.player(21, 0, pos="RB", status="Signed", ovr=68, age=29),   # team 0 RB #3 (depth-locked)
        tlo.player(22, 1, pos="RB", status="Signed", ovr=64, age=31),   # team 1 (user team) -> protected
        tlo.player(23, 1, pos="RB", status="Signed", ovr=64, age=31),   # team 1 RB #2 -> protected
        tlo.player(24, 32, pos="TE", status="FreeAgent", ovr=60, age=25),  # skipped when min_review_age=26
        tlo.player(25, 32, pos="TE", status="FreeAgent", ovr=60, age=29),  # eligible, no DB pid -> warns
    ])
    snap["teams"][0]["franchise_tagged_pgid"] = 20
    snap["teams"][0]["locked_pgids"] = [21]

    class GuardDeps(tlo.FakeDeps):
        def user_team_ids(self, cur):
            return {tlo.AZ}  # team_index 1

        def active_retirement_min_age(self):
            return 26

        def active_retirement_decision(self, cur, player, season, seed):
            self.calls.append(("active_retire", player["pgid"]))
            return True, f"retire {player['pgid']}"

    pgid_by_pid = {tlo.pid(g): g for g in range(10, 25)}  # omit 25 -> pid is None
    p = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI, 1: tlo.AZ},
                pgid_by_pid, state=tlo.STATE)
    deps = GuardDeps(snap)
    # Direct Plan.retire_player refuses tagged/locked (F9)
    assert p.retire_player(20, lo.PRIORITY_STAGE, "tagged") is False
    assert p.retire_player(21, lo.PRIORITY_STAGE, "locked") is False

    res = lo.step_retirements(p, "seed", deps=deps, cur=None, source_fingerprint="fp")
    retired_pgids = [r["pgid"] for r in res["active_retired"]]
    assert retired_pgids == [10, 15, 16, 19, 25]
    assert res["active_skipped"] == {
        "position_floor": 5, "signed_ovr_75": 1, "tagged_or_locked": 2, "user_team": 2,
    }
    assert any("no madden_pgid" in w for w in p.warnings)


def test_step_retirements_policy_first_jr5_and_release_player_nf3():
    """NF-2 (active_skipped counts only blocked picks), JR-5/JR-C (Expiring OVR>=75 + exclude IR from floors),
    and NF-3 (Plan.release_player does not apply retire tag/lock refusal)."""
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    ir_qb = {**tlo.player(31, 0, pos="QB", status="Signed", ovr=64, age=32), "injury": {"injured_reserve": True}}
    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(30, 0, pos="QB", status="Signed", ovr=64, age=31),    # healthy QB #1 (IR QB excluded -> protected!)
        ir_qb,                                                            # IR QB -> excluded from floor, can retire
        tlo.player(32, 0, pos="WR", status="Expiring", ovr=83, age=29),  # JR-5/JR-C: Expiring OVR>=75 age<35 -> protected
        tlo.player(33, 0, pos="WR", status="Expiring", ovr=83, age=35),  # JR-5/JR-C: Expiring OVR>=75 age>=35 -> eligible
        tlo.player(34, 0, pos="WR", status="Signed", ovr=68, age=28),
        tlo.player(35, 0, pos="WR", status="Signed", ovr=68, age=28),
        tlo.player(36, 0, pos="WR", status="Signed", ovr=68, age=28),    # WR non-IR count=5 > floor 3 -> 33 can retire
        tlo.player(37, 0, pos="K", status="Signed", ovr=65, age=31),     # protected by floor, NOT picked by policy
        tlo.player(38, 0, pos="RB", status="Signed", ovr=85, age=27),    # policy picks -> signed_ovr_75
        tlo.player(39, 1, pos="RB", status="Signed", ovr=64, age=29),    # user team, policy picks -> user_team
        tlo.player(40, 0, pos="TE", status="Signed", ovr=68, age=29),    # tagged: release_player ok, retire_player refused
        tlo.player(41, 0, pos="TE", status="Signed", ovr=68, age=29),    # depth-locked: release_player ok, retire_player refused
    ])
    snap["teams"][0]["franchise_tagged_pgid"] = 40
    snap["teams"][0]["locked_pgids"] = [41]

    # NF-3: release_player does not refuse tagged/locked with retire wording; retire_player still refuses
    p_rel = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI, 1: tlo.AZ},
                    {tlo.pid(g): g for g in range(30, 42)}, state=tlo.STATE)
    assert p_rel.retire_player(40, lo.PRIORITY_STAGE, "tagged") is False
    assert p_rel.retire_player(41, lo.PRIORITY_STAGE, "locked") is False
    p_rel.warnings.clear()
    assert p_rel.release_player(40, lo.PRIORITY_STAGE, "cut tagged") is True
    assert p_rel.release_player(41, lo.PRIORITY_STAGE, "cut locked") is True
    assert not any("cannot retire" in w for w in p_rel.warnings)

    class PickDeps(tlo.FakeDeps):
        def user_team_ids(self, cur):
            return {tlo.AZ}

        def active_retirement_decision(self, cur, player, season, seed):
            if player["pgid"] in (30, 31, 32, 33, 38, 39):
                return True, f"pick {player['pgid']}"
            return False, "stay"

    p = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI, 1: tlo.AZ},
                {tlo.pid(g): g for g in range(30, 42)}, state=tlo.STATE)
    res = lo.step_retirements(p, "seed", deps=PickDeps(snap), cur=None, source_fingerprint="fp")
    assert [r["pgid"] for r in res["active_retired"]] == [31, 33]
    assert res["active_skipped"] == {
        "position_floor": 1,  # 30 (healthy QB) blocked because 31 (IR QB) does not pad the floor; 37 not picked
        "signed_ovr_75": 2,   # 32 (Expiring OVR>=75 age<35) and 38 (Signed OVR>=75 age<35)
        "user_team": 1,       # 39
    }


def test_step_retirements_jr_c_ovr_75_boundary():
    """JR-C: Signed/Expiring (age < 35) guarded at OVR >= 75 (74 still eligible); FreeAgents stay unguarded."""
    from pipeline import league_office as lo
    from tests import test_league_office as tlo

    # Keep WR count >= 6 on team 0 so position_floor (3) never interferes with 50/51/52.
    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(50, 0, pos="WR", status="Signed", ovr=75, age=27),    # Signed OVR 75, age<35 -> protected
        tlo.player(51, 0, pos="WR", status="Expiring", ovr=75, age=29),  # Expiring OVR 75, age<35 -> protected
        tlo.player(52, 0, pos="WR", status="Signed", ovr=74, age=27),    # Signed OVR 74, age<35 -> eligible
        tlo.player(53, 0, pos="WR", status="Signed", ovr=70, age=26),
        tlo.player(54, 0, pos="WR", status="Signed", ovr=70, age=26),
        tlo.player(55, 0, pos="WR", status="Signed", ovr=70, age=26),
        tlo.player(56, 32, pos="WR", status="FreeAgent", ovr=78, age=27), # FreeAgent OVR 78 -> unguarded
    ])

    class PickAllDeps(tlo.FakeDeps):
        def active_retirement_decision(self, cur, player, season, seed):
            if player["pgid"] in (50, 51, 52, 56):
                return True, f"pick {player['pgid']}"
            return False, "stay"

    p = lo.Plan(snap, lo.OFFSEASON_START, tlo.SEASON, 24, None, "seed", {0: tlo.CHI},
                {tlo.pid(g): g for g in range(50, 57)}, state=tlo.STATE)
    res = lo.step_retirements(p, "seed", deps=PickAllDeps(snap), cur=None, source_fingerprint="fp")
    assert [r["pgid"] for r in res["active_retired"]] == [52, 56]
    assert res["active_skipped"] == {"signed_ovr_75": 2}
