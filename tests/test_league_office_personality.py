"""PersonalityDeps and the league office seams (docs/done/PERSONALITY_ACTIVATION_PLAN.md §2.3, U2).

Offline: fake feature adapters, faked engines and tests/test_league_office.py's FakeDeps / FakeCursor / snapshot
helpers. Shadow must return exactly the baseline and record the adjusted result; active returns the adjusted one.
"""

import pytest

from engines import free_agency_engine as fae
from engines import transactions_engine as te
from personality import features as pf
from pipeline import league_office as lo
from pipeline import league_office_personality as lop
from tests import test_league_office as tlo

LEAGUE = 7


def snap_modes(**modes):
    feats = {f: {'feature': f, 'mode': 'off', 'version': None, 'config': {}} for f in pf.FEATURES}
    for f, m in modes.items():
        feats[f] = {'feature': f, 'mode': m, 'version': f'{f}-v1', 'config': {}}
    return {'league_id': LEAGUE, 'source': 'switchboard', 'features': feats}


class FakeFeatures:
    def __init__(self, fail=False, retire_pgids=()):
        self.fail, self.calls = fail, []
        self.retire_pgids = set(retire_pgids)

    def contract_inputs(self, cur, league_id, policy, *, stage, season, week, players, batch_id):
        self.calls.append(('contracts', stage, policy['mode'] if policy else None, batch_id))
        if self.fail:
            raise RuntimeError('no universe')
        return {1: {'view': {}, 'context': {}, 'policy': policy}}

    def chart_adjustments(self, cur, league_id, row, *, team_id, season, week, roster, scheme, injuries):
        self.calls.append(('chart', team_id))
        return {'adjustments': {'WR': {roster[-1]['player_id']: 5.0}}, 'reasons': []}

    def retirement(self, cur, league_id, row, mode, *, player, season, seed):
        self.calls.append(('retirement', player['pgid'], mode))
        if player['pgid'] == 9:
            return None                                   # blocked: today's rule decides
        return {'keep': False, 'reason': 'retired by the retirement policy', 'decision': {}}

    def active_retirement(self, cur, league_id, row, mode, *, player, season, seed):
        self.calls.append(('active_retirement', player['pgid'], mode))
        if player['pgid'] == 99:
            return None
        retire = player['pgid'] in self.retire_pgids
        return {'retire': retire, 'reason': 'retired by active policy' if retire else 'kept active', 'decision': {}}

    def development_config(self, row, mode):
        from engines.personality_development import DevelopmentConfig
        return DevelopmentConfig(version='dev-v1', mode='enabled' if mode == 'active' else 'shadow')

    def development_inputs(self, cur, league_id, inputs, *, season, week):
        return {pid: dict(d, development_context={'reasons': []}) for pid, d in inputs.items()}


class PDeps(lop.PersonalityDeps, tlo.FakeDeps):
    """PersonalityDeps over the league office test fakes (FakeDeps supplies the baseline engines)."""

    def __init__(self, modes, snap=None, features=None, **kw):
        tlo.FakeDeps.__init__(self, snap, **kw)
        lop.PersonalityDeps.__init__(self, None, LEAGUE, modes, features or FakeFeatures())
        self.chart_kw = []

    def staff_depth_chart(self, roster, scheme, injuries, score_adjustments=None):
        self.chart_kw.append(score_adjustments)
        return tlo.FakeDeps.staff_depth_chart(self, roster, scheme, injuries)


@pytest.fixture
def engines(monkeypatch):
    calls = []

    def resign(cur, season, seed, *, contract_inputs=None, decisions=None):
        calls.append(('resign', contract_inputs))
        return [{'kind': 'adjusted-resign'}]

    def wave(players, offers, wave, seed, *, contract_inputs=None):
        calls.append(('wave', contract_inputs))
        return [{'status': 'adjusted-wave'}]

    def udfa(prospects, needs, seed, *, contract_inputs=None):
        calls.append(('udfa', contract_inputs))
        return [{'status': 'adjusted-udfa'}]

    monkeypatch.setattr(te, 'resign_decisions', resign)
    monkeypatch.setattr(fae, 'run_wave', wave)
    monkeypatch.setattr(fae, 'udfa_market', udfa)
    monkeypatch.setattr(lop, 'contract_policy', lambda snap, counterfactual=False: {
        'mode': 'active' if counterfactual else max((pf.snapshot_mode(snap, f) for f in lop.CONTRACT_FEATURES),
                                                     key=lop.ORDER.get)})
    return calls


class BaseDeps(lop.PersonalityDeps):
    """Baseline engine calls answered without a database (the league office's own Deps would read it)."""

    def __init__(self, modes, features=None):
        super().__init__(None, LEAGUE, modes, features or FakeFeatures())

    def free_agent_pool(self, cur, season, target):
        return []


def base_patch(monkeypatch):
    monkeypatch.setattr(lo.Deps, 'resign_decisions', lambda self, cur, s, seed: [{'kind': 'baseline-resign'}])
    monkeypatch.setattr(lo.Deps, 'run_wave', lambda self, p, o, w, seed: [{'status': 'baseline-wave'}])
    monkeypatch.setattr(lo.Deps, 'udfa_market', lambda self, p, n, seed: [{'status': 'baseline-udfa'}])


# --------------------------------------------------------------------------------------------- deps_for ---
def test_deps_for_picks_plain_deps_when_everything_is_off():
    for snap in (None, snap_modes(), snap_modes(producers='active')):
        d = lop.deps_for(None, snap)
        assert type(d) is lo.Deps
    assert lop.deps_for(None, snap_modes())  .modes_snapshot == snap_modes()
    assert isinstance(lop.deps_for(None, snap_modes(retirement='shadow')), lop.PersonalityDeps)


def test_default_deps_reads_league_state_and_the_switchboard(monkeypatch):
    class Cur:
        def execute(self, sql, params=()):
            self.row = (LEAGUE,)

        def fetchone(self):
            return self.row
    monkeypatch.setattr(pf, 'snapshot', lambda cur, league: snap_modes(contracts_ambition='shadow'))
    d = lop.default_deps(Cur())
    assert isinstance(d, lop.PersonalityDeps) and d.mode('contracts_ambition') == 'shadow'


# --------------------------------------------------------------------------------------------- contracts ---
@pytest.mark.parametrize('stage_call', ['resign', 'wave', 'udfa'])
def test_contract_shadow_returns_the_baseline_and_records_the_adjusted(monkeypatch, engines, stage_call):
    base_patch(monkeypatch)
    d = BaseDeps(snap_modes(contracts_ambition='shadow'))
    d.begin_stage('RESIGN', 2026, 25, None, 'seed')
    call = {'resign': lambda: d.resign_decisions(None, 2026, 'seed'),
            'wave': lambda: d.run_wave([{'id': 1}], [], 1, 'seed'),
            'udfa': lambda: d.udfa_market([{'id': 1}], {}, 'seed')}[stage_call]
    out = call()
    assert out[0] in ({'kind': 'baseline-resign'}, {'status': 'baseline-wave'}, {'status': 'baseline-udfa'})
    r = d.receipts[-1]
    assert r['status'] == 'recorded' and r['baseline'] == out and r['adjusted'][0] != out[0]
    assert engines[-1][1][1]['policy']['mode'] == 'active'          # the counterfactual is computed as active


@pytest.mark.parametrize('stage_call', ['resign', 'wave', 'udfa'])
def test_contract_active_returns_the_adjusted(monkeypatch, engines, stage_call):
    base_patch(monkeypatch)
    d = BaseDeps(snap_modes(contracts_ambition='active', contracts_relationships='active'))
    d.begin_stage('FREE_AGENCY', 2026, 26, 1, 'seed')
    d.bind_run(55)
    out = {'resign': lambda: d.resign_decisions(None, 2026, 'seed'),
           'wave': lambda: d.run_wave([{'id': 1}], [], 1, 'seed'),
           'udfa': lambda: d.udfa_market([{'id': 1}], {}, 'seed')}[stage_call]()
    assert 'adjusted' in str(out[0]) and d.receipts[-1]['status'] == 'applied'
    assert d.features.calls[-1][3] == '55:FREE_AGENCY:1'             # one frozen batch per stage write


def test_contract_off_is_the_exact_original_call(monkeypatch, engines):
    base_patch(monkeypatch)
    d = BaseDeps(snap_modes(retirement='shadow'))
    assert d.resign_decisions(None, 2026, 'seed') == [{'kind': 'baseline-resign'}]
    assert engines == [] and d.receipts == []


def test_shadow_adjusted_error_is_recorded_not_raised(monkeypatch, engines):
    base_patch(monkeypatch)
    d = BaseDeps(snap_modes(contracts_ambition='shadow'), FakeFeatures(fail=True))
    assert d.resign_decisions(None, 2026, 'seed') == [{'kind': 'baseline-resign'}]
    assert d.receipts[-1]['status'] == 'error'
    d = BaseDeps(snap_modes(contracts_ambition='active'), FakeFeatures(fail=True))
    with pytest.raises(RuntimeError):
        d.resign_decisions(None, 2026, 'seed')


def test_contract_policy_from_the_snapshot():
    assert lop.contract_policy(snap_modes()) is None
    cfg = lop.contract_policy(snap_modes(contracts_ambition='shadow'))
    assert cfg['mode'] == 'shadow' and cfg['ambition_enabled'] and not cfg['relationship_enabled']
    cfg = lop.contract_policy(snap_modes(contracts_ambition='shadow'), counterfactual=True)
    assert cfg['mode'] == 'active' and cfg['ambition_enabled']

    # Legacy {'enabled': True} placeholder in stored switchboard config is ignored (M-3795),
    # while genuine unknown keys still raise ContractPolicyError.
    legacy = snap_modes(contracts_ambition='shadow', contracts_relationships='shadow')
    legacy['features']['contracts_ambition']['config'] = {'enabled': True}
    legacy['features']['contracts_relationships']['config'] = {'enabled': True}
    cfg = lop.contract_policy(legacy, counterfactual=True)
    assert cfg['mode'] == 'active' and cfg['ambition_enabled'] and cfg['relationship_enabled']
    bad = snap_modes(contracts_ambition='shadow')
    bad['features']['contracts_ambition']['config'] = {'bogus': 1}
    from engines.personality_contract_policy import ContractPolicyError
    with pytest.raises(ContractPolicyError):
        lop.contract_policy(bad)


# ------------------------------------------------------------------------------------------- retirement ---
def retire_snap():
    return tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 32, status="FreeAgent", pos="WR", ovr=75, age=29),
        tlo.player(2, 32, status="FreeAgent", years_pro=1, age=28),
        tlo.player(8, 32, status="Retired", age=30, ovr=80), tlo.player(9, 32, status="Retired", age=37, ovr=70)])


def test_retirement_shadow_keeps_todays_rule_and_records_the_policy():
    snap = retire_snap()
    base = tlo.plan("OFFSEASON_START", snap, tlo.FakeDeps(snap))
    d = PDeps(snap_modes(retirement='shadow'), snap, features=FakeFeatures(retire_pgids={2}))
    p = tlo.plan("OFFSEASON_START", snap, d)
    assert p["db"]["retirements"] == base["db"]["retirements"]
    assert p["edits"] == base["edits"]
    rec = [r for r in d.receipts if r['feature'] == 'retirement']
    # F7: only retire-intent active decisions are recorded in receipts; stay-active stays in summary counters
    assert len(rec) == 3 and all(r['status'] == 'recorded' for r in rec)
    assert {r['what'] for r in rec} == {'player:8', 'player:9', 'active:2'}
    assert p["summary"]["personality"]["counts"] == {'retirement:shadow:recorded': 3}
    assert p["summary"]["personality"]["active_retirement"] == {
        'evaluated': 2, 'retire': 1, 'stay': 1, 'blocked': 0, 'error': 0,
        'by_status': {'FreeAgent': 1}, 'by_age_bucket': {'27-29': 1},
    }


def test_retirement_active_uses_the_policy_and_falls_back_when_blocked():
    snap = retire_snap()
    d = PDeps(snap_modes(retirement='active'), snap)
    p = tlo.plan("OFFSEASON_START", snap, d)
    keeps = {r["player_id"]: (r["mu_keep"], r["reason"]) for r in p["db"]["retirements"]}
    assert keeps[tlo.pid(8)] == (False, 'retired by the retirement policy')        # today's rule kept him
    assert keeps[tlo.pid(9)][0] is False and 'blocked' in keeps[tlo.pid(9)][1]
    assert 8 not in {e["pgid"] for e in p["edits"].get("players", []) if "TeamIndex" in e.get("set", {})}


def test_retirement_decision_never_retires_an_active_player():
    d = PDeps(snap_modes(retirement='active'))
    keep, reason = d.retirement_decision(None, tlo.player(3, 1), 2026, 'seed')
    assert keep is True and 'never retires an active player' in reason
    assert d.features.calls == []


def test_base_deps_retirement_is_keep_retired():
    p = tlo.player(8, 32, status="Retired", age=30, ovr=80)
    assert lo.Deps().retirement_decision(None, p, 2026, 's') == lo.keep_retired(p, 2026, 's')
    assert lo.Deps().active_retirement_decision(None, tlo.player(1, 0), 2026, 's') == (
        False, 'native active; retire-active off'
    )


def test_active_retirement_off_shadow_active_and_exclusions():
    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 0, pos="QB", ovr=85, age=28),   # protected by Q-d/JR-C (Signed OVR >= 75 & last QB)
        tlo.player(2, 0, pos="HB", years_pro=1, age=25),
        tlo.player(6, 0, pos="HB", years_pro=1, age=26),  # 2nd HB so team 0 > RB floor=1 for player 2
        tlo.player(3, 32, status="FreeAgent", age=30, ovr=65),
        tlo.player(4, 32, status="Draft", age=22, ovr=72),
        tlo.player(5, 0, age=23, ovr=68),
        tlo.player(99, 32, status="FreeAgent", age=29, ovr=68),
        tlo.player(100, 32, status="FreeAgent", pos="WR", ovr=72, age=29),  # eligible stay-active player
    ])

    # off: no active_retirement calls, no retire edits
    d_off = PDeps(snap_modes(retirement='off'), snap, features=FakeFeatures(retire_pgids={2, 3}))
    p_off = tlo.plan("OFFSEASON_START", snap, d_off)
    assert "retire" not in p_off["edits"]
    assert [c for c in d_off.features.calls if c[0] == 'active_retirement'] == []

    # shadow: counterfactual active:<pgid> receipts recorded for retire-intent only (F7); stay/blocked in summary
    d_shadow = PDeps(snap_modes(retirement='shadow'), snap, features=FakeFeatures(retire_pgids={2, 3}))
    p_shadow = tlo.plan("OFFSEASON_START", snap, d_shadow)
    assert "retire" not in p_shadow["edits"]
    assert p_shadow["summary"].get("retired_by_mu", 0) == 0
    active_recs = [r for r in d_shadow.receipts if r['feature'] == 'retirement' and r['what'].startswith('active:')]
    assert {r['what'] for r in active_recs} == {'active:2', 'active:3'}
    assert all(r['status'] == 'recorded' and r['baseline'][0] is False and r['adjusted']['retire'] is True
               for r in active_recs)
    assert p_shadow["summary"]["personality"]["active_retirement"] == {
        'evaluated': 6, 'retire': 2, 'stay': 3, 'blocked': 1, 'error': 0,
        'by_status': {'Signed': 1, 'FreeAgent': 1}, 'by_age_bucket': {'24-26': 1, '30-32': 1},
    }

    # active: retire edits emitted, counts updated, madden_retired=False, Draft/age<24 excluded; policy asked first (NF-2)
    d_active = PDeps(snap_modes(retirement='active'), snap, features=FakeFeatures(retire_pgids={2, 3}))
    p_active = tlo.plan("OFFSEASON_START", snap, d_active)
    assert p_active["edits"]["retire"] == [2, 3]
    assert p_active["summary"]["retired_by_mu"] == 2
    assert p_active["db"]["retirements"] == [
        {"player_id": tlo.pid(2), "mu_keep": False, "madden_retired": False, "reason": "retired by active policy"},
        {"player_id": tlo.pid(3), "mu_keep": False, "madden_retired": False, "reason": "retired by active policy"},
    ]
    assert p_active["summary"]["retirement_window"]["roster_image"]["2"] == ["Retired", 32]
    assert p_active["summary"]["retirement_window"]["roster_image"]["3"] == ["Retired", 32]
    called_pgids = {c[1] for c in d_active.features.calls if c[0] == 'active_retirement'}
    assert called_pgids == {1, 2, 3, 6, 99, 100}
    assert d_active.active_retirement_decision(None, tlo.player(99, 0, age=29), 2026, 's')[0] is False


def test_active_retirement_policy_first_and_guard_blocked_receipts():
    """NF-2: guards apply only after policy picks retire=True, and PersonalityDeps tags blocked receipts."""
    snap = tlo.snapshot("OffSeason", "OffSeason", 0, 1, players=[
        tlo.player(1, 0, pos="QB", ovr=85, age=28),   # policy picks -> blocked by signed_ovr_75
        tlo.player(2, 0, pos="HB", ovr=62, age=28),   # policy picks -> retires (RB count 2 -> 1)
        tlo.player(6, 0, pos="HB", ovr=62, age=28),   # policy picks -> blocked by position_floor (RB count == 1)
        tlo.player(7, 1, pos="WR", ovr=62, age=28),   # policy picks -> blocked by user_team
        tlo.player(8, 0, pos="K", ovr=65, age=30),    # protected by floor, but policy says stay -> not in skipped
        tlo.player(9, 0, pos="P", ovr=65, age=30),    # protected by floor, but policy says stay -> not in skipped
    ])

    class UserDeps(PDeps):
        def user_team_ids(self, cur):
            return {tlo.AZ}

    d_shadow = UserDeps(snap_modes(retirement='shadow'), snap, features=FakeFeatures(retire_pgids={1, 2, 6, 7}))
    p_shadow = tlo.plan("OFFSEASON_START", snap, d_shadow)
    assert "retire" not in p_shadow["edits"]
    assert "active_skipped" not in p_shadow["summary"]["retirement_window"]
    ar_sh = p_shadow["summary"]["personality"]["active_retirement"]
    assert ar_sh["retire"] == 1 and ar_sh["stay"] == 2 and ar_sh["blocked_by_guard"] == 3
    assert ar_sh["by_guard"] == {'signed_ovr_75': 1, 'position_floor': 1, 'user_team': 1}
    sh_by_what = {r["what"]: r for r in d_shadow.receipts if r["what"].startswith("active:")}
    assert sh_by_what["active:1"]["status"] == "recorded" and sh_by_what["active:1"]["blocked_by_guard"] == "signed_ovr_75"
    assert sh_by_what["active:6"]["blocked_by_guard"] == "position_floor"
    assert sh_by_what["active:7"]["blocked_by_guard"] == "user_team"
    assert "blocked_by_guard" not in sh_by_what["active:2"]

    d_active = UserDeps(snap_modes(retirement='active'), snap, features=FakeFeatures(retire_pgids={1, 2, 6, 7}))
    p_active = tlo.plan("OFFSEASON_START", snap, d_active)
    assert p_active["edits"]["retire"] == [2]
    assert p_active["summary"]["retirement_window"]["active_skipped"] == {
        'signed_ovr_75': 1, 'position_floor': 1, 'user_team': 1,
    }
    ar_act = p_active["summary"]["personality"]["active_retirement"]
    assert ar_act["retire"] == 1 and ar_act["stay"] == 2 and ar_act["blocked_by_guard"] == 3
    assert ar_act["by_guard"] == {'signed_ovr_75': 1, 'position_floor': 1, 'user_team': 1}
    act_by_what = {r["what"]: r for r in d_active.receipts if r["what"].startswith("active:")}
    assert act_by_what["active:2"]["status"] == "applied"
    assert act_by_what["active:1"]["status"] == "blocked" and act_by_what["active:1"]["blocked_by_guard"] == "signed_ovr_75"
    assert act_by_what["active:6"]["status"] == "blocked" and act_by_what["active:6"]["blocked_by_guard"] == "position_floor"
    assert act_by_what["active:7"]["status"] == "blocked" and act_by_what["active:7"]["blocked_by_guard"] == "user_team"


def test_live_features_active_retirement_policies_and_evidence(monkeypatch):
    from engines import retirement_policy as rp

    lf = lop.LiveFeatures()
    monkeypatch.setattr(lf, '_universe_or_fail', lambda c, lid: {'universe_id': 'u-test'})
    monkeypatch.setattr('personality.store.resolve_alias', lambda *a: type('Id', (), {'birth_key': 'pk:1'})())
    monkeypatch.setattr('personality.store.read', lambda *a: None)
    cur = type('C', (), {
        'execute': lambda self, sql, params=(): None,
        'fetchone': lambda self: (10,),
    })()

    signed = {'pgid': 501, 'age': 31, 'position': 'WR', 'overall': 62, 'status': 'Signed'}
    fa = {'pgid': 501, 'age': 31, 'position': 'WR', 'overall': 62, 'status': 'FreeAgent'}
    draft = {'pgid': 501, 'age': 22, 'position': 'WR', 'overall': 70, 'status': 'Draft'}
    no_age = {'pgid': 501, 'age': None, 'position': 'WR', 'overall': 62, 'status': 'FreeAgent'}

    # Shadow legacy placeholder falls back to calibrated_active_policy
    res_shadow = lf.active_retirement(cur, LEAGUE, {'version': 'sb-act-v1', 'config': {'enabled': True}},
                                      'shadow', player=fa, season=2026, seed='s')
    assert res_shadow['decision']['policy_version'] == 'sb-act-v1'
    assert res_shadow['placeholder_fallback'] is True
    assert 'legacy placeholder fallback' in res_shadow['reason']
    assert res_shadow['decision']['base']['terms']['opportunity'] == 0.0

    # Active legacy placeholder raises StageError
    with pytest.raises(lo.StageError, match='reviewed active policy'):
        lf.active_retirement(cur, LEAGUE, {'config': {'enabled': True}}, 'active', player=fa, season=2026, seed='s')

    # DEFAULT_CONFIGS['retirement'] uses active_policy (not keep policy) and sets contract opportunity for Signed
    res_signed = lf.active_retirement(cur, LEAGUE, {'version': 'sb-act-v2', 'config': pf.DEFAULT_CONFIGS['retirement']},
                                      'active', player=signed, season=2026, seed='s')
    res_fa = lf.active_retirement(cur, LEAGUE, {'version': 'sb-act-v2', 'config': pf.DEFAULT_CONFIGS['retirement']},
                                  'active', player=fa, season=2026, seed='s')
    assert res_signed['decision']['policy_version'] == 'sb-act-v2'
    assert res_signed['decision']['final_p'] < res_fa['decision']['final_p']
    assert res_signed['decision']['base']['terms']['opportunity'] < 0.0
    assert res_fa['decision']['base']['terms']['opportunity'] == 0.0

    # Q-a (F1): policy-only config NEVER falls back to keep-only curves for active players:
    # active raises StageError, and shadow uses calibrated_active_policy (not calibrated_policy).
    keep_only_cfg = {'policy': rp.policy_to_dict(rp.calibrated_policy())}
    with pytest.raises(lo.StageError, match='reviewed active policy'):
        lf.active_retirement(cur, LEAGUE, {'version': rp.CALIBRATED_POLICY_VERSION, 'config': keep_only_cfg},
                             'active', player=fa, season=2026, seed='s')
    res_keep_shadow = lf.active_retirement(cur, LEAGUE, {'version': 'sb-keep-only', 'config': keep_only_cfg},
                                           'shadow', player=fa, season=2026, seed='s')
    expected_shadow_p = rp.evaluate_active_retirement(
        lf._retirement_context(cur, LEAGUE, player=fa, season=2026, extra_evidence={
            'opportunity': {'coverage': 'complete', 'fingerprint': 'opp:FreeAgent',
                            'data': {'has_contract': False, 'offer_ids': [], 'market_open': False}}
        }),
        rp.calibrated_active_policy(version='sb-keep-only'),
        features_enabled=True, production=False, native_status='FreeAgent',
    ).final_p
    assert res_keep_shadow['decision']['final_p'] == pytest.approx(expected_shadow_p)

    # F10: active_retirement_min_age reads policy.min_review_age instead of hardcoded 24
    custom_act = rp.policy_to_dict(rp.calibrated_active_policy())
    custom_act['min_review_age'] = 26
    custom_modes = snap_modes(retirement='active')
    custom_modes['features']['retirement']['config'] = {
        'policy': rp.policy_to_dict(rp.calibrated_policy()),
        'active_policy': custom_act,
    }
    assert lop.PersonalityDeps(None, LEAGUE, custom_modes).active_retirement_min_age() == 26

    # Draft returns retire=False; missing age (BLOCKED_DATA) returns None
    res_draft = lf.active_retirement(cur, LEAGUE, {'config': pf.DEFAULT_CONFIGS['retirement']},
                                     'active', player=draft, season=2026, seed='s')
    assert res_draft['retire'] is False and res_draft['decision']['intent'] == 'AVAILABLE'
    assert lf.active_retirement(cur, LEAGUE, {'config': pf.DEFAULT_CONFIGS['retirement']},
                                'active', player=no_age, season=2026, seed='s') is None


# ----------------------------------------------------------------------------------------------- charts ---
def test_chart_shadow_is_computed_recorded_and_not_used():
    snap = tlo.snapshot()
    base = tlo.plan("REGULAR_WEEK", snap, tlo.FakeDeps(snap))
    d = PDeps(snap_modes(development_opportunity='shadow'), snap)
    p = tlo.plan("REGULAR_WEEK", snap, d)
    assert p["edits"] == base["edits"]
    assert set(d.chart_kw) == {None} and d.features.calls
    assert {r['status'] for r in d.receipts if r['feature'] == 'development_opportunity'} == {'recorded'}


def test_chart_active_passes_the_adjustments():
    snap = tlo.snapshot()
    d = PDeps(snap_modes(development_opportunity='active'), snap)
    tlo.plan("REGULAR_WEEK", snap, d)
    assert d.chart_kw and all(kw and 'WR' in kw for kw in d.chart_kw)


def test_base_deps_chart_adjustments_are_none():
    assert lo.Deps().chart_adjustments(None, 1, 2026, 3, [], {}, {}) is None


# ---------------------------------------------------------------------------------- development learning ---
def test_development_off_uses_the_progression_hook(monkeypatch):
    d = BaseDeps(snap_modes(retirement='shadow'))
    seen = []
    monkeypatch.setattr(lo.Deps, 'progression_weekly', lambda self, *a: seen.append(a) or {'p': 1})
    assert d.progression_weekly(None, 2026, 3, {'players': []}, 'fp') == {'p': 1} and seen


def test_development_shadow_passes_a_shadow_config(monkeypatch):
    from engines import form_engine, progression_checkpoint as pc, progression_inputs
    got = {}
    monkeypatch.setattr(progression_inputs, 'fetch_inputs', lambda cur, s, w: {10: {'pgid': 1}, 11: {'pgid': 99}})
    monkeypatch.setattr(form_engine, 'weekly_form', lambda cur, s, w: {})
    monkeypatch.setattr(pc, 'prepare_pass', lambda cur, snap, s, w, **kw: got.update(kw) or {'event_ids': []})
    d = BaseDeps(snap_modes(development_learning='shadow'))
    d.progression_weekly(None, 2026, 3, {'players': [{'pgid': 1}]}, 'fp')
    assert got['development_config'].mode == 'shadow' and list(got['player_inputs']) == [10]
    assert 'development_context' in got['player_inputs'][10]
    assert d.receipts[-1]['status'] == 'recorded'


# ------------------------------------------------------------------------------------ recovery snapshot ---
def test_mode_snapshot_is_stored_in_the_operation_and_reused_by_recovery(monkeypatch, tmp_path):
    monkeypatch.delenv(lo.FRANCHISE_CLOSED_ENV, raising=False)
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    modes = snap_modes(retirement='shadow')
    deps = PDeps(modes, tlo.snapshot(), prep_doc={"players": [{"pgid": 1, "set": {"SpeedRating": 81}}],
                                                  "records": []})
    cur, run_id, _ = tlo._run(str(save), deps)
    op = cur.run_row(run_id)["summary"]["operation"]
    assert op["personality_modes"] == modes and deps.run_id == run_id
    assert "personality" in cur.run_row(run_id)["summary"]

    # recovery rebuilds deps from the stored snapshot and never reads the switchboard
    monkeypatch.setattr(pf, 'snapshot', lambda *a: pytest.fail('recovery read the switchboard'))
    seen = []
    monkeypatch.setattr(lop, 'deps_for', lambda c, s: seen.append(s) or lo.Deps())
    assert lo.recover(cur, run_id, out=lambda s: None) == "ALREADY_WRITTEN"
    assert seen == [modes]


# ---------------------------------------------------------------------------- real-PG SQL & savepoints ---
def test_live_development_inputs_reads_team_from_player_seasons_pg(scratch_pg, monkeypatch):
    from engines import personality_development_inputs as pdi
    cur = scratch_pg
    cur.execute("CREATE TABLE players (id INT PRIMARY KEY, madden_pgid INT)")
    cur.execute("CREATE TABLE player_seasons (id SERIAL PRIMARY KEY, player_id INT, team_id INT, season INT, released_week INT)")
    cur.execute("CREATE TABLE coach_tenures (id SERIAL PRIMARY KEY, coach_id INT, team_id INT, start_season INT, end_season INT)")
    cur.execute("INSERT INTO players (id, madden_pgid) VALUES (10, 1001), (11, 1002)")
    cur.execute("INSERT INTO player_seasons (player_id, team_id, season, released_week) VALUES (10, 5, 2027, NULL), (10, 4, 2027, 2), (11, 6, 2026, NULL)")
    cur.execute("INSERT INTO coach_tenures (coach_id, team_id, start_season, end_season) VALUES (77, 5, 2026, NULL)")

    seen = []
    monkeypatch.setattr(lop.LiveFeatures, "_universe_or_fail", lambda self, c, lid: {"universe_id": 1, "pgid_namespace": "madden"})
    monkeypatch.setattr(pdi, "load_development_context",
                        lambda c, **kw: seen.append((kw["player_id"], kw["staff_aliases"])) or {"ok": True})

    out = lop.LiveFeatures().development_inputs(cur, 1, {10: {"pgid": 1001}, 11: {"pgid": 1002}}, season=2027, week=3)
    assert out[10]["development_context"] == {"ok": True}
    assert out[11]["development_context"] == {"ok": True}
    assert seen == [(10, [("db-coach", "77")]), (11, [])]
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


def test_progression_weekly_shadow_sql_error_rolls_back_savepoint_pg(scratch_pg, monkeypatch):
    from engines import form_engine, progression_inputs
    cur = scratch_pg
    monkeypatch.setattr(progression_inputs, "fetch_inputs", lambda c, s, w: {10: {"pgid": 1}})
    monkeypatch.setattr(form_engine, "weekly_form", lambda c, s, w: {})
    monkeypatch.setattr(lo.Deps, "progression_weekly", lambda self, *a: {"baseline": True})

    class BadSqlFeatures(FakeFeatures):
        def development_inputs(self, c, lid, inputs, *, season, week):
            c.execute("SELECT nonexistent_col FROM nonexistent_tbl")

    d = lop.PersonalityDeps(cur, 1, snap_modes(development_learning="shadow"), features=BadSqlFeatures())
    res = d.progression_weekly(cur, 2027, 1, {"players": [{"pgid": 1}]}, "fp")
    assert res == {"baseline": True}
    assert d.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


def test_dual_shadow_sql_error_rolls_back_savepoint_pg(scratch_pg):
    cur = scratch_pg
    d = lop.PersonalityDeps(cur, 1, snap_modes(retirement="shadow"), features=FakeFeatures())

    def bad_adj():
        cur.execute("SELECT nonexistent_col FROM nonexistent_tbl")
        return {"keep": False}

    out = d._dual("retirement", "shadow", "player:1", lambda: (True, "ok"), bad_adj)
    assert out == (True, "ok")
    assert d.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


def test_other_shadow_handlers_roll_back_savepoints_pg(scratch_pg, monkeypatch):
    from engines import owner_policy as op, transactions_engine as te
    from engines.agent_loops import player as player_loop
    cur = scratch_pg

    # 1) _counter_chooser
    d = lop.PersonalityDeps(cur, 1, snap_modes(player_loop="shadow"), features=FakeFeatures())
    monkeypatch.setattr(d, "_marquee_floor", lambda c, s: None)
    monkeypatch.setattr(player_loop, "respond_contract", lambda *a, **kw: cur.execute("SELECT bad_col FROM bad_tbl"))
    chooser = d._counter_chooser(cur, {"view": {}, "context": {}}, "shadow", lop._LoopLLM())
    assert chooser({}, {"id": 1}, {"team_id": 2}, {}, 0, False) is None
    assert d.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)

    # 2) chart_adjustments (coach_loop shadow)
    d2 = lop.PersonalityDeps(cur, 1, snap_modes(coach_loop="shadow"), features=FakeFeatures())
    monkeypatch.setattr(d2, "_coach_chart", lambda *a, **kw: cur.execute("SELECT bad_col FROM bad_tbl"))
    assert d2.chart_adjustments(cur, 10, 2027, 1, [{"pgid": 1}], {}, {}) is None
    assert d2.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)

    # 3) cpu_offers (owner_spending shadow)
    d3 = lop.PersonalityDeps(cur, 1, snap_modes(owner_spending="shadow"), features=FakeFeatures())
    monkeypatch.setattr(lo.Deps, "cpu_offers", lambda self, *a: [])
    monkeypatch.setattr(d3, "_owner_views", lambda c: {1: {}})
    monkeypatch.setattr(op, "spending", lambda v: {})
    monkeypatch.setattr(te, "fetch_league", lambda *a, **kw: cur.execute("SELECT bad_col FROM bad_tbl"))
    assert d3.cpu_offers(cur, 2027, "FREE_AGENCY", 1, 42) == []
    assert d3.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)

    # 4) signings_from_decisions (owner_meddling shadow)
    d4 = lop.PersonalityDeps(cur, 1, snap_modes(owner_meddling="shadow"), features=FakeFeatures())
    monkeypatch.setattr(lo.Deps, "signings_from_decisions", lambda self, *a: [{"team_id": 1, "player_id": 2}])
    monkeypatch.setattr(d4, "_owner_views", lambda c: cur.execute("SELECT bad_col FROM bad_tbl"))
    assert d4.signings_from_decisions([], []) == [{"team_id": 1, "player_id": 2}]
    assert d4.receipts[-1]["status"] == "error"
    cur.execute("SELECT 1")
    assert cur.fetchone() == (1,)


def test_live_features_development_and_retirement_defaults(monkeypatch):
    from engines import personality_development as pdev, retirement_policy as rp
    lf = lop.LiveFeatures()
    dc = lf.development_config({'version': 'v1', 'config': pf.DEFAULT_CONFIGS['development_learning']}, 'shadow')
    assert dc.mode == 'shadow' and dc.max_annual_ovr_difference == pdev.P5_MAX_ANNUAL_OVR_DIFFERENCE
    assert all(getattr(dc, f) > 0 for f in pdev.CAP_FIELDS)

    monkeypatch.setattr(lf, '_universe_or_fail', lambda c, lid: {'universe_id': 'u-test'})
    monkeypatch.setattr('personality.store.resolve_alias', lambda *a: type('Id', (), {'birth_key': 'pk:1'})())
    monkeypatch.setattr('personality.store.read', lambda *a: None)
    cur = type('C', (), {
        'execute': lambda self, sql, params=(): None,
        'fetchone': lambda self: (10,),
    })()
    player = {'pgid': 857, 'age': 35, 'position': 'TE', 'overall': 78}
    # Legacy shadow config falls back to calibrated_policy (not synthetic-review-v1) with explicit note (L2)
    res_shadow = lf.retirement(cur, LEAGUE, {'config': {'enabled': True}}, 'shadow', player=player, season=2026, seed='s')
    assert res_shadow['decision']['policy_version'] == rp.CALIBRATED_POLICY_VERSION
    assert res_shadow['placeholder_fallback'] is True
    assert 'legacy placeholder fallback' in res_shadow['reason']
    # Q4: switchboard version propagates to nested, flat, and fallback retirement policies
    res_ver = lf.retirement(cur, LEAGUE, {'version': 'sb-ret-v2', 'config': pf.DEFAULT_CONFIGS['retirement']},
                            'active', player=player, season=2026, seed='s')
    assert res_ver['decision']['policy_version'] == 'sb-ret-v2'
    res_shadow_ver = lf.retirement(cur, LEAGUE, {'version': 'sb-ret-v2', 'config': {'enabled': True}},
                                   'shadow', player=player, season=2026, seed='s')
    assert res_shadow_ver['decision']['policy_version'] == 'sb-ret-v2'
    # Active config from DEFAULT_CONFIGS runs production validation cleanly
    res_active = lf.retirement(cur, LEAGUE, {'config': pf.DEFAULT_CONFIGS['retirement']}, 'active',
                               player=player, season=2026, seed='s')
    assert res_active['decision']['policy_version'] == rp.CALIBRATED_POLICY_VERSION
    # NIT 4: development_config enforces P5_MAX_ANNUAL_OVR_DIFFERENCE (1.5) even on raw/pre-existing rows
    over_cfg = dict(pf.DEFAULT_CONFIGS['development_learning'], max_annual_ovr_difference=2.0)
    with pytest.raises(lo.StageError, match='P5 bound'):
        lf.development_config({'version': 'v1', 'config': over_cfg}, 'shadow')


@pytest.mark.skipif(not __import__('os').environ.get('PERSONALITY_FEATURES_TEST_DSN'),
                    reason='opt-in scratch database')
def test_live_features_retirement_real_pg():
    """L3: LiveFeatures.retirement evaluates real receipts against real PG players + persona store."""
    import os
    import re
    import psycopg
    from engines import retirement_policy as rp

    dsn = os.environ['PERSONALITY_FEATURES_TEST_DSN']
    assert (pf.database_name(dsn) or '').startswith('mu_scratch_')
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        row = cur.execute('SELECT madden_league_id FROM league_state WHERE id = 1').fetchone()
        if not row or row[0] is None:
            pytest.skip('scratch DB has no league_state.madden_league_id')
        lid = int(row[0])
        run_rows = cur.execute(
            "SELECT summary->'personality' FROM league_office_runs "
            "WHERE season = 2026 AND status = 'WRITTEN' AND summary->'personality' IS NOT NULL "
            "ORDER BY id DESC"
        ).fetchall()
        ret = []
        for (pers,) in run_rows:
            recs = pers.get('receipts') if isinstance(pers, dict) else pers
            ret = [r for r in (recs or []) if isinstance(r, dict) and r.get('feature') == 'retirement']
            if ret:
                break
        if not ret:
            pytest.skip('scratch DB has no WRITTEN 2026 retirement receipts')
        lf = lop.LiveFeatures()
        evaluated = 0
        for rec in ret:
            pgid = int(rec['what'].split(':')[1])
            base_txt = rec['baseline'][1]
            age = int(re.search(r'age\s+(\d+)', base_txt).group(1))
            ovr = int(re.search(r'OVR\s+(\d+)', base_txt).group(1))
            pos_row = cur.execute(
                'SELECT ps.position FROM player_seasons ps JOIN players p ON p.id = ps.player_id '
                'WHERE p.madden_pgid = %s AND ps.season = 2026',
                (pgid,),
            ).fetchone()
            pos = pos_row[0] if pos_row else None
            res = lf.retirement(
                cur, lid, {'version': 'pg-ret-v1', 'config': pf.DEFAULT_CONFIGS['retirement']},
                'active', player={'pgid': pgid, 'age': age, 'position': pos, 'overall': ovr},
                season=2026, seed='pg-test',
            )
            if res is not None:
                evaluated += 1
                assert res['decision']['policy_version'] == 'pg-ret-v1'
                assert res['decision']['intent'] in ('AVAILABLE', 'RETIRE_INTENT')
                if evaluated >= 3:
                    break
        assert evaluated >= 1
        conn.rollback()
