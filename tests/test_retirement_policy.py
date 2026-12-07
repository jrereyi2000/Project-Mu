"""engines/retirement_policy.py (PERSONALITY_RETIREMENT_PLAN.md §2.1-2.4, U1). Pure, synthetic numbers only."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest

from engines import retirement_policy as rp

RETIREMENT_TARGETS_FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'retirement_decision_targets.json'

POL = rp.synthetic_policy()


def ctx(**kw):
    base = dict(universe_id='u-test', person_key='person:42', player_id=42, pgid=4200, earned_season=2027,
                decision_season=2028, age=33, position='WR',
                ability={'coverage': 'complete', 'employability': 0.5, 'ratings_version': 'r1'},
                health={'coverage': 'complete', 'burden': 0.2},
                opportunity={'coverage': 'complete', 'has_contract': True, 'offer_ids': [], 'market_open': False},
                career={'verified_seasons': 10}, earnings={'coverage': 'unknown', 'secure': None},
                goals=(), attachment={}, feature_view=None, evidence={'coverage': 'complete'})
    base.update(kw)
    return rp.RetirementContext(**base)


def test_synthetic_policy_is_review_only_and_production_refuses_it():
    assert POL.review_only is True
    rp.validate_policy(POL)
    with pytest.raises(rp.RetirementPolicyError, match='review-only'):
        rp.validate_policy(POL, production=True)
    with pytest.raises(rp.RetirementPolicyError, match='review-only'):
        rp.evaluate_annual(ctx(), POL, production=True)
    approved = replace(POL, version='jr-approved-test', review_only=False)
    assert rp.evaluate_annual(ctx(), approved, production=True).policy_version == 'jr-approved-test'


def test_policy_dict_roundtrip_and_unknown_keys_refused():
    d = rp.policy_to_dict(POL)
    assert rp.policy_from_dict(json.loads(json.dumps(d))) == POL
    for bad in ('max_age', 'annual_quota'):
        with pytest.raises(rp.RetirementPolicyError, match='unknown policy keys'):
            rp.policy_from_dict(dict(d, **{bad: 40}))
    with pytest.raises(rp.RetirementPolicyError, match='missing'):
        rp.policy_from_dict({k: v for k, v in d.items() if k != 'curves'})


def test_policy_validation_rejects_bad_curves_and_terms():
    with pytest.raises(rp.RetirementPolicyError):
        rp.validate_policy(replace(POL, curves={'QB': ((30, -1.0),)}))
    with pytest.raises(rp.RetirementPolicyError):
        rp.validate_policy(replace(POL, curves=dict(POL.curves, QB=((30, -1.0), (25, 0.0)))))
    with pytest.raises(rp.RetirementPolicyError):
        rp.validate_policy(replace(POL, term_weights={'ability': 1.0}))
    with pytest.raises(rp.RetirementPolicyError):
        rp.validate_policy(replace(POL, position_groups={'QB': 'NOPE'}))


@pytest.mark.parametrize('field,value,missing', [
    ('age', None, 'age'), ('position', '', 'position'), ('position', 'XX', 'position:unsupported'),
    ('person_key', '', 'person_key'), ('universe_id', '', 'universe_id')])
def test_missing_essentials_block_with_none_not_zero(field, value, missing):
    d = rp.evaluate_annual(ctx(**{field: value}), POL)
    assert d.intent == 'BLOCKED_DATA'
    assert d.final_p is None and d.base['p'] is None
    assert missing in d.base['missing']


def test_missing_optional_evidence_is_zero_term_with_warning():
    b = rp.baseline_probability(ctx(ability={}, health={'coverage': 'unknown'}, opportunity={}), POL)
    assert b.eligible and b.p is not None
    assert b.terms['ability'] == b.terms['health'] == b.terms['opportunity'] == 0.0
    assert {'ability_unknown', 'health_unknown', 'opportunity_unknown'} <= set(b.warnings)


def test_terms_are_bounded():
    wide = replace(POL, term_weights={'ability': 50.0, 'health': 50.0, 'contract': 50.0, 'no_offer': 50.0})
    b = rp.baseline_probability(ctx(ability={'coverage': 'complete', 'employability': 0.0},
                                    health={'coverage': 'complete', 'burden': 1.0}), wide)
    for k in ('ability', 'health', 'opportunity'):
        assert abs(b.terms[k]) <= wide.term_bound


def test_age_and_position_sensitivity():
    ps = [rp.baseline_probability(ctx(age=a), POL).p for a in (28, 31, 34, 37)]
    assert ps == sorted(ps) and ps[0] < ps[-1]
    rb = rp.baseline_probability(ctx(position='HB', age=31), POL).p
    qb = rp.baseline_probability(ctx(position='QB', age=31), POL).p
    assert rb > qb


def test_no_age_cliff_or_forced_retirement():
    ps = [rp.baseline_probability(ctx(age=a, position='QB'), POL).p for a in range(30, 61)]
    assert all(0.0 < p < 1.0 for p in ps)
    jumps = [b - a for a, b in zip(ps, ps[1:])]
    assert max(jumps) < 0.2                               # smooth: no single-year cliff
    assert not hasattr(POL, 'max_age') and not hasattr(POL, 'annual_quota')


def test_ability_health_opportunity_directions():
    lo = rp.baseline_probability(ctx(ability={'coverage': 'complete', 'employability': 0.9}), POL).p
    hi = rp.baseline_probability(ctx(ability={'coverage': 'complete', 'employability': 0.1}), POL).p
    assert hi > lo
    hurt = rp.baseline_probability(ctx(health={'coverage': 'complete', 'burden': 0.9}), POL).p
    well = rp.baseline_probability(ctx(health={'coverage': 'complete', 'burden': 0.0}), POL).p
    assert hurt > well
    no_offer = rp.baseline_probability(ctx(opportunity={'coverage': 'complete', 'has_contract': False,
                                                        'offer_ids': [], 'market_open': True}), POL)
    contract = rp.baseline_probability(ctx(), POL)
    assert no_offer.p > contract.p


def test_no_offers_before_market_open_is_not_rejection():
    closed = rp.baseline_probability(ctx(opportunity={'coverage': 'complete', 'has_contract': False,
                                                      'offer_ids': [], 'market_open': False}), POL)
    assert closed.terms['opportunity'] == 0.0 and 'market_not_open' in closed.warnings
    need_only = rp.baseline_probability(ctx(opportunity={'coverage': 'complete', 'has_contract': False,
                                                         'offer_ids': [], 'market_open': False,
                                                         'team_need': 0.99}), POL)
    assert need_only.terms['opportunity'] == 0.0


def test_young_unsigned_exit_is_separate_from_retirement():
    d = rp.evaluate_annual(ctx(age=22, opportunity={'coverage': 'complete', 'has_contract': False,
                                                    'market_open': True}), POL)
    assert d.intent == 'AVAILABLE' and d.base['eligible'] is False and d.final_p == 0.0
    assert 'young_unsigned_exit_review_separately' in d.warnings


def test_draw_matches_documented_algorithm():
    raw = json.dumps(['mu-retirement-v1', 'u-test', 'person:42', 2027, 1], separators=(',', ':'))
    want = int.from_bytes(hashlib.sha256(raw.encode('utf-8')).digest()[:8], 'big') / 2 ** 64
    assert rp.annual_draw('u-test', 'person:42', 2027, 1) == want
    assert 0.0 <= want < 1.0
    assert rp.draw_hex('u-test', 'person:42', 2027, 1) == hashlib.sha256(raw.encode()).digest()[:8].hex()


def test_draw_ignores_rename_trade_order_and_policy():
    a = rp.evaluate_annual(ctx(), POL)
    b = rp.evaluate_annual(ctx(player_id=999, pgid=1, opportunity={'coverage': 'complete', 'has_contract': True,
                                                                   'team_id': 7}), POL)
    c = rp.evaluate_annual(ctx(), replace(POL, version='other-review', term_bound=1.0))
    assert a.draw == b.draw == c.draw and a.decision_id == b.decision_id == c.decision_id
    batch = [rp.evaluate_annual(ctx(person_key=f'p:{i}'), POL).draw for i in range(5)]
    assert batch == [rp.evaluate_annual(ctx(person_key=f'p:{i}'), POL).draw for i in reversed(range(5))][::-1]


def test_universe_isolation_and_season_change():
    assert rp.annual_draw('u-a', 'p', 2027, 1) != rp.annual_draw('u-b', 'p', 2027, 1)
    assert rp.annual_draw('u-a', 'p', 2027, 1) != rp.annual_draw('u-a', 'p', 2028, 1)
    assert rp.decision_id_for('u-a', 'p', 2027) != rp.decision_id_for('u-b', 'p', 2027)


def test_same_draw_across_checkpoints_threshold_moves():
    o = rp.evaluate_annual(ctx(opportunity={'coverage': 'complete', 'has_contract': False, 'market_open': False}),
                           POL, checkpoint='OPEN')
    m = rp.evaluate_annual(ctx(opportunity={'coverage': 'complete', 'has_contract': False, 'market_open': True,
                                            'offer_ids': []}), POL, checkpoint='MARKET_CLOSE')
    assert o.draw == m.draw and m.final_p > o.final_p
    with pytest.raises(rp.RetirementPolicyError):
        rp.evaluate_annual(ctx(), POL, checkpoint='WEEK_5')


def test_intent_follows_draw_vs_probability_and_replays_exactly():
    for i in range(200):
        d = rp.evaluate_annual(ctx(person_key=f'p:{i}', age=36), POL)
        assert d.intent == ('RETIRE_INTENT' if d.draw < d.final_p else 'AVAILABLE')
        assert rp.evaluate_annual(ctx(person_key=f'p:{i}', age=36), POL) == d


def test_features_off_or_missing_profile_is_exactly_neutral():
    view = {'status': 'stored', 'traits': ['LEGACY_BUILDER', 'RING_CHASER'], 'sliders': {}}
    goal = {'goal_id': 'g', 'kind': 'record', 'current_value': 900, 'target_value': 1000,
            'projected_range': [950, 1100], 'coverage': 'complete'}
    off = rp.evaluate_annual(ctx(feature_view=view, goals=(goal,)), POL, features_enabled=False)
    neutral = rp.evaluate_annual(ctx(), POL)
    missing = rp.evaluate_annual(ctx(feature_view=None), POL, features_enabled=True)
    empty = rp.evaluate_annual(ctx(feature_view={'status': 'stored', 'traits': [], 'sliders': {}}), POL,
                               features_enabled=True)
    for d in (off, missing, empty):
        assert (d.final_p, d.intent, d.draw) == (neutral.final_p, neutral.intent, neutral.draw)
    on = rp.evaluate_annual(ctx(feature_view=view, goals=(goal,)), POL, features_enabled=True)
    assert on.final_p < neutral.final_p and on.base == neutral.base


def test_feature_view_error_blocks_effects_enabled_only():
    bad = {'status': 'error'}
    assert rp.evaluate_annual(ctx(feature_view=bad), POL, features_enabled=True).intent == 'BLOCKED_DATA'
    assert rp.evaluate_annual(ctx(feature_view=bad), POL).intent in ('AVAILABLE', 'RETIRE_INTENT')


def test_modifier_aggregate_is_bounded_and_never_zero():
    huge = replace(POL, modifier_coefficients={'legacy_builder': -50.0, 'ring_chaser': -50.0, 'attachment': -50.0})
    view = {'status': 'stored', 'traits': ['LEGACY_BUILDER'], 'sliders': {}}
    goal = {'goal_id': 'g', 'kind': 'title', 'current_value': 0, 'target_value': 1, 'projected_range': [0, 1],
            'coverage': 'complete'}
    d = rp.evaluate_annual(ctx(feature_view=view, goals=(goal,), age=40), huge, features_enabled=True)
    assert d.modifiers['bounded'] and abs(d.modifiers['delta']) == huge.modifier_bound
    assert 0.0 < d.final_p


def test_decision_ids_and_hash_are_stable_text():
    d = rp.evaluate_annual(ctx(), POL)
    assert len(d.input_hash) == 64 and d.decision_id.count('-') == 4
    assert rp.to_dict(d)['seed_algorithm'] == rp.SEED_ALGORITHM


def test_calibrated_policy_is_production_smooth_and_supports_pc_positions():
    cal = rp.calibrated_policy()
    assert cal.review_only is False
    rp.validate_policy(cal, production=True)
    assert 'LEDG' in cal.position_groups and 'REDG' in cal.position_groups
    assert 'LEDGE' not in cal.position_groups and 'REDGE' not in cal.position_groups
    assert rp.evaluate_annual(ctx(position='MIKE', age=30), cal, production=True).intent in ('AVAILABLE', 'RETIRE_INTENT')
    assert rp.evaluate_annual(ctx(position='REDG', age=31), cal, production=True).intent in ('AVAILABLE', 'RETIRE_INTENT')
    for grp, knots in cal.curves.items():
        ps = [rp._sigmoid(rp._curve(knots, a)) for a in range(24, 60)]
        assert all(0.0 < p < 1.0 for p in ps)
        assert max(b - a for a, b in zip(ps, ps[1:])) < 0.2
    # P3-03 longevity ordering at age 30: RB > WR > OL > QB > SPEC
    p30 = {pos: rp.baseline_probability(ctx(position=pos, age=30), cal).p for pos in ('HB', 'WR', 'LT', 'QB', 'K')}
    assert p30['HB'] > p30['WR'] > p30['LT'] > p30['QB'] > p30['K']


def test_retirement_replay_targets_and_distortion_cap_helper(tmp_path):
    from tools import retirement_replay as rr
    pos_map, drafted = rr.load_targets(RETIREMENT_TARGETS_FIXTURE)
    assert pos_map['HB'] == 'RB' and pos_map['REDG'] == 'DL' and pos_map['MIKE'] == 'LB'
    assert 'QB' in drafted and drafted['QB']['median'] > 0
    if rr.DEFAULT_TARGETS.exists():
        live_pos_map, live_drafted = rr.load_targets()
        assert live_pos_map == pos_map
        assert live_drafted == drafted
    with pytest.raises(FileNotFoundError, match='--targets'):
        rr.load_targets(tmp_path / 'missing_decision_targets.json')
    assert rr._parse_baseline({'baseline': [False, 'retired: age 36, OVR 78']}) == (False, 36, 78)


@pytest.mark.skipif(not __import__('os').environ.get('PERSONALITY_FEATURES_TEST_DSN'),
                    reason='opt-in scratch database')
def test_retirement_replay_distortion_cap_real_pg():
    """M2/Q2/L1/L3: real-PG replay via LiveFeatures.retirement satisfies <=10% keep-only distortion cap."""
    import os
    import psycopg
    from personality import features as pf
    from tools import retirement_replay as rr

    dsn = os.environ['PERSONALITY_FEATURES_TEST_DSN']
    assert (pf.database_name(dsn) or '').startswith('mu_scratch_')
    targets = rr.DEFAULT_TARGETS if rr.DEFAULT_TARGETS.exists() else RETIREMENT_TARGETS_FIXTURE
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        report = rr.replay_retirement(
            cur, season=2026, mode='shadow', targets_path=targets, max_keep_share=0.10, max_mean_shift=1.0
        )
        assert report['total_receipts'] == 55
        assert report['evaluated'] == 50 and report['blocked'] == 5
        assert report['policy_version'] == report['switchboard_version']
        assert report['keep_share_total'] <= 0.10
        assert report['keep_share_evaluated'] <= 0.10
        assert report['max_abs_mean_shift'] <= 1.0
        assert report['median_moved_further'] == []
        assert report['pass'] is True
        conn.rollback()


def test_evaluate_active_retirement_min_review_age_and_status_exclusion():
    act = rp.calibrated_active_policy()
    view = {'status': 'stored', 'traits': ['LEGACY_BUILDER'], 'sliders': {}}
    for age in (21, 22, 23):
        for status in ('FreeAgent', 'Signed', 'PracticeSquad', 'Expiring'):
            d = rp.evaluate_active_retirement(
                ctx(age=age, position='HB',
                    ability={'coverage': 'complete', 'employability': 0.1},
                    opportunity={'coverage': 'complete', 'has_contract': status != 'FreeAgent',
                                 'offer_ids': [], 'market_open': True},
                    feature_view=view),
                act, features_enabled=True, production=True, native_status=status,
            )
            assert d.base['eligible'] is False
            assert d.final_p == 0.0
            assert d.intent == 'AVAILABLE'
            assert 'below_review_age' in d.warnings

    draft = rp.evaluate_active_retirement(
        ctx(age=26, position='HB', ability={'coverage': 'complete', 'employability': 0.0}),
        act, production=True, native_status='Draft',
    )
    assert draft.base['eligible'] is False and draft.final_p == 0.0 and draft.intent == 'AVAILABLE'
    assert 'ineligible_native_status:Draft' in draft.warnings

    blocked = rp.evaluate_active_retirement(ctx(age=None, position='QB'), act, production=True)
    assert blocked.intent == 'BLOCKED_DATA' and blocked.final_p is None


def test_evaluate_active_retirement_deterministic_draw_and_replay():
    act = rp.calibrated_active_policy()
    for i in range(100):
        c = ctx(person_key=f'active:{i}', age=29, position='WR',
                ability={'coverage': 'complete', 'employability': 0.2},
                opportunity={'coverage': 'complete', 'has_contract': False, 'offer_ids': [], 'market_open': True})
        d = rp.evaluate_active_retirement(c, act, production=True, native_status='FreeAgent')
        expected_draw = rp.annual_draw(c.universe_id, c.person_key, c.earned_season, act.seed_version)
        assert d.draw == expected_draw
        assert d.intent == ('RETIRE_INTENT' if d.draw < d.final_p else 'AVAILABLE')
        assert rp.evaluate_active_retirement(c, act, production=True, native_status='FreeAgent') == d


def test_calibrated_active_policy_production_valid_smooth_and_sensitive():
    act = rp.calibrated_active_policy()
    assert act.version == rp.CALIBRATED_ACTIVE_POLICY_VERSION
    assert act.review_only is False and act.min_review_age == 24
    rp.validate_policy(act, production=True)
    assert rp.policy_from_dict(json.loads(json.dumps(rp.policy_to_dict(act)))) == act
    assert set(act.curves) == {'QB', 'RB', 'WR', 'TE', 'OL', 'DL', 'LB', 'DB', 'SPEC'}
    assert 'LEDGE' not in act.position_groups and 'REDGE' not in act.position_groups

    for grp, knots in act.curves.items():
        ps = [rp._sigmoid(rp._curve(knots, a)) for a in range(24, 60)]
        assert all(0.0 < p < 1.0 for p in ps), grp
        assert max(b - a for a, b in zip(ps, ps[1:])) < 0.2, grp

    # Longevity ordering at age 30 (RB > WR > OL > QB > SPEC)
    p30 = {pos: rp.baseline_probability(ctx(position=pos, age=30), act).p for pos in ('HB', 'WR', 'LT', 'QB', 'K')}
    assert p30['HB'] > p30['WR'] > p30['LT'] > p30['QB'] > p30['K']

    # OVR / age / opportunity sensitivity
    elite_signed = rp.evaluate_active_retirement(
        ctx(age=27, position='WR', ability={'coverage': 'complete', 'employability': 1.0},
            opportunity={'coverage': 'complete', 'has_contract': True, 'offer_ids': [], 'market_open': False}),
        act, production=True, native_status='Signed',
    )
    solid_signed = rp.evaluate_active_retirement(
        ctx(age=27, position='WR', ability={'coverage': 'complete', 'employability': 0.75},
            opportunity={'coverage': 'complete', 'has_contract': True, 'offer_ids': [], 'market_open': False}),
        act, production=True, native_status='Signed',
    )
    marginal_fa_closed = rp.evaluate_active_retirement(
        ctx(age=27, position='WR', ability={'coverage': 'complete', 'employability': 0.2},
            opportunity={'coverage': 'complete', 'has_contract': False, 'offer_ids': [], 'market_open': False}),
        act, production=True, native_status='FreeAgent',
    )
    marginal_fa_open = rp.evaluate_active_retirement(
        ctx(age=27, position='WR', ability={'coverage': 'complete', 'employability': 0.2},
            opportunity={'coverage': 'complete', 'has_contract': False, 'offer_ids': [], 'market_open': True}),
        act, production=True, native_status='FreeAgent',
    )
    older_fa_open = rp.evaluate_active_retirement(
        ctx(age=31, position='WR', ability={'coverage': 'complete', 'employability': 0.2},
            opportunity={'coverage': 'complete', 'has_contract': False, 'offer_ids': [], 'market_open': True}),
        act, production=True, native_status='FreeAgent',
    )
    assert elite_signed.final_p < 0.02
    assert elite_signed.final_p < solid_signed.final_p < marginal_fa_closed.final_p < marginal_fa_open.final_p < older_fa_open.final_p


def test_retirement_replay_score_combined_pool_and_offline_calibration():
    import random
    from tools import retirement_replay as rr

    # Direct score_combined_pool arithmetic and quantile check
    native = [
        {'pgid': 1, 'position': 'QB', 'age': 38},
        {'pgid': 2, 'position': 'QB', 'age': 36},
        {'pgid': 3, 'position': 'QB', 'age': 35},
        {'pgid': 4, 'position': 'HB', 'age': 33},
        {'pgid': 5, 'position': 'HB', 'age': 32},
    ]
    kept = [{'pgid': 3}]
    active_ret = [
        {'pgid': 10, 'position': 'QB', 'age': 26},
        {'pgid': 11, 'position': 'QB', 'age': 28},
        {'pgid': 12, 'position': 'HB', 'age': 25},
        {'pgid': 13, 'position': 'HB', 'age': 26},
    ]
    scored = rr.score_combined_pool(native, active_ret, kept=kept, targets_path=RETIREMENT_TARGETS_FIXTURE)
    assert scored['native_retired'] == 5
    assert scored['kept'] == 1
    assert scored['active_retired'] == 4
    assert scored['combined_retired'] == 8
    assert scored['by_group']['QB']['combined']['n'] == 4
    assert scored['by_group']['QB']['quantiles']['median']['target'] == 29.12
    assert scored['summary']['closer_to_target'] is True
    assert scored['summary']['combined_mean_abs_error'] < scored['summary']['native_mean_abs_error']

    # Synthetic league offline replay using calibrated_policy + calibrated_active_policy
    rng = random.Random(2026)
    group_specs = [
        ('QB', 'QB', 120), ('RB', 'HB', 210), ('WR', 'WR', 320), ('TE', 'TE', 170),
        ('OL', 'LT', 460), ('DL', 'DT', 430), ('LB', 'MLB', 380), ('DB', 'CB', 490),
        ('K', 'K', 35), ('P', 'P', 35),
    ]
    native_players, active_players = [], []
    pgid = 1000
    for _grp, pos, n in group_specs:
        for _ in range(max(1, round(n * 0.02))):
            age = rng.choices([32, 33, 34, 35, 36, 37, 38], weights=[2, 4, 6, 7, 6, 4, 2])[0]
            native_players.append({'pgid': pgid, 'position': pos, 'age': age, 'overall': rng.randint(68, 84)})
            pgid += 1
        for _ in range(n):
            age = rng.choices(
                [22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34],
                weights=[8, 10, 13, 14, 14, 13, 10, 7, 5, 3, 2, 1.5, 1],
            )[0]
            is_fa = rng.random() < 0.22
            ovr = rng.randint(56, 68) if is_fa else (rng.randint(64, 92) if age >= 28 else rng.randint(61, 88))
            active_players.append({
                'pgid': pgid, 'position': pos, 'age': age, 'overall': ovr,
                'status': 'FreeAgent' if is_fa else 'Signed',
            })
            pgid += 1

    report = rr.replay_combined_offline(
        native_players, active_players, targets_path=RETIREMENT_TARGETS_FIXTURE
    )
    assert report['active_retired'] > 0
    assert report['combined_retired'] == report['native_retired'] - report['kept'] + report['active_retired']
    assert 180 <= report['combined_retired'] <= 260
    assert report['volume_ok'] is True
    assert report['signed_retired'] <= 80 and report['signed_ok'] is True
    assert report['worsened_groups'] == [] and report['no_group_worsened'] is True
    assert all(p['age'] >= 24 for p in report['active_retired_players'])
    assert report['summary']['combined_mean_abs_error'] < report['summary']['native_mean_abs_error']
    assert report['pass'] is True
    formatted = rr.format_report(report)
    assert 'Combined retirement replay' in formatted and 'P3-03 quantile MAE' in formatted

    # Q-b (F2): keep-only fallback / purge (> 260) and single-retire (< 180) must FAIL volume gate even if MAE drops
    purge = rr.replay_combined_offline(
        native_players, active_players, active_policy=rp.calibrated_policy(),
        targets_path=RETIREMENT_TARGETS_FIXTURE,
    )
    assert purge['combined_retired'] > 260 and purge['volume_ok'] is False and purge['pass'] is False
    one_ret = rr.replay_combined_offline(
        native_players, [next(p for p in active_players if p['age'] == 27 and p['status'] == 'FreeAgent')],
        targets_path=RETIREMENT_TARGETS_FIXTURE,
    )
    assert one_ret['combined_retired'] < 180 and one_ret['volume_ok'] is False and one_ret['pass'] is False


def test_retirement_replay_db_include_active_mock_and_cli(monkeypatch):
    from personality import features as pf
    from tools import retirement_replay as rr

    receipts = [
        {'feature': 'retirement', 'what': 'player:101', 'baseline': [False, 'retired: age 37, OVR 75']},
        {'feature': 'retirement', 'what': 'player:102', 'baseline': [False, 'retired: age 36, OVR 76']},
        {'feature': 'retirement', 'what': 'active:201', 'baseline': [True, 'active: age 28, OVR 62']},
    ]
    pos_by_pgid = {101: 'QB', 102: 'HB', 201: 'HB', 202: 'WR', 203: 'HB', 204: 'WR', 205: 'TE', 206: 'CB'}
    active_rows = [
        (201, 'HB', 28, 60, None, None),   # FreeAgent
        (202, 'WR', 26, 61, None, None),   # FreeAgent
        (203, 'HB', 22, 60, None, None),   # below min_review_age -> never retired
        (204, 'WR', 27, 90, 5, None),      # Signed (active contract) -> kept active
        (205, 'TE', 29, 63, 5, None),      # PracticeSquad (no active contract)
        (206, 'CB', 30, 65, 5, None),      # Expiring (years_remaining=0)
    ]

    class FakeCur:
        def __init__(self, with_contracts=False):
            self._result = []
            self._one = None
            self.with_contracts = with_contracts

        def execute(self, sql, params=()):
            self._result, self._one = [], None
            if 'FROM league_state' in sql:
                self._one = (1,)
            elif 'FROM league_office_runs' in sql:
                self._result = [(7, 'OFFSEASON_START', 'WRITTEN', {'receipts': receipts})]
            elif 'p.madden_pgid = %s' in sql:
                pg = params[0]
                self._one = (pos_by_pgid.get(pg),)
            elif 'ORDER BY p.madden_pgid' in sql:
                self._result = list(active_rows)
            elif "to_regclass('player_contracts')" in sql:
                self._one = (self.with_contracts,)
            elif 'FROM player_contracts' in sql:
                self._result = [(204, 2), (206, 0)]

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._result

    monkeypatch.setattr(pf, 'config', lambda cur, lid, feat: {'version': rp.CALIBRATED_POLICY_VERSION, 'config': {}})

    # F10: _load_active_players distinguishes PracticeSquad and Expiring when player_contracts exists
    loaded = rr._load_active_players(FakeCur(with_contracts=True), 2026, {101, 102}, [])
    by_pg = {r['pgid']: r['status'] for r in loaded}
    assert by_pg[201] == 'FreeAgent' and by_pg[204] == 'Signed'
    assert by_pg[205] == 'PracticeSquad' and by_pg[206] == 'Expiring'

    def fake_live_retirement(self, cur, league_id, row, mode, *, player, season, seed):
        pol = rp.policy_from_dict(dict(row['config']['policy'], version=row['version']))
        c = rr._player_to_context(player, universe_id='u-mock', season=season)
        d = rp.evaluate_annual(c, pol, features_enabled=False, production=False)
        return {'keep': d.intent == 'AVAILABLE', 'reason': 'ok', 'decision': rp.to_dict(d)}

    def fake_live_active(self, cur, league_id, row, mode, *, player, season, seed):
        assert 'active_policy' in row['config']
        pol = rp.policy_from_dict(dict(row['config']['active_policy'], version=row['version']))
        c = rr._player_to_context(player, universe_id='u-mock', season=season)
        d = rp.evaluate_active_retirement(c, pol, features_enabled=False, production=False,
                                          native_status=player.get('status'))
        if player['pgid'] in (201, 202):
            return {'retire': True, 'reason': 'retired', 'decision': {'policy_version': pol.version,
                                                                       'final_p': d.final_p, 'draw': 0.01}}
        return {'retire': d.intent == 'RETIRE_INTENT', 'reason': 'ok', 'decision': rp.to_dict(d)}

    monkeypatch.setattr(rr.LiveFeatures, 'retirement', fake_live_retirement)
    monkeypatch.setattr(rr.LiveFeatures, 'active_retirement', fake_live_active)

    keep_only = rr.replay_retirement(FakeCur(), season=2026, targets_path=RETIREMENT_TARGETS_FIXTURE,
                                     include_active=False)
    assert 'include_active' not in keep_only
    assert keep_only['total_receipts'] == 2
    assert 'Distortion cap' in rr.format_report(keep_only)

    # Default volume gate (180..260) rejects a 4-retiree pool
    default_vol = rr.replay_retirement(FakeCur(), season=2026, targets_path=RETIREMENT_TARGETS_FIXTURE,
                                       include_active=True)
    assert default_vol['volume_ok'] is False and default_vol['pass'] is False

    combined = rr.replay_retirement(FakeCur(), season=2026, targets_path=RETIREMENT_TARGETS_FIXTURE,
                                    include_active=True, min_combined_retired=1, max_combined_retired=10)
    assert combined['include_active'] is True
    assert combined['native_retired'] == 2
    assert combined['active_evaluated'] == 6
    assert combined['active_retired'] == 2
    assert combined['combined_retired'] == 4
    assert combined['combined']['summary']['closer_to_target'] is True
    assert combined['pass'] is True
    assert rr.main(['--dsn', 'postgresql://localhost/postgres', '--include-active']) == rr.EXIT_INVALID


def test_retirement_replay_snapshot_guards_and_jr2_pass_rules(tmp_path, monkeypatch):
    """NF-1 + JR-2: save-snapshot guards reduce raw picks, fail when guarded<180, worsened_groups, or signed>80."""
    import random
    from personality import features as pf
    from tools import retirement_replay as rr

    rng = random.Random(2026)
    group_specs = [
        ('QB', 'QB', 120), ('RB', 'HB', 210), ('WR', 'WR', 320), ('TE', 'TE', 170),
        ('OL', 'LT', 460), ('DL', 'DT', 430), ('LB', 'MLB', 380), ('DB', 'CB', 490),
        ('K', 'K', 35), ('P', 'P', 35),
    ]
    native_players, snap_players = [], []
    pgid = 1000
    for _grp, pos, n in group_specs:
        for _ in range(max(1, round(n * 0.02))):
            age = rng.choices([32, 33, 34, 35, 36, 37, 38], weights=[2, 4, 6, 7, 6, 4, 2])[0]
            native_players.append({'pgid': pgid, 'position': pos, 'age': age, 'overall': rng.randint(68, 84)})
            pgid += 1
        for i in range(n):
            age = rng.choices(
                [22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34],
                weights=[8, 10, 13, 14, 14, 13, 10, 7, 5, 3, 2, 1.5, 1],
            )[0]
            is_fa = rng.random() < 0.22
            ovr = rng.randint(56, 68) if is_fa else (rng.randint(64, 92) if age >= 28 else rng.randint(61, 88))
            snap_players.append({
                'pgid': pgid, 'position': pos, 'age': age, 'overall': ovr,
                'status': 'FreeAgent' if is_fa else 'Signed',
                'team_index': 32 if is_fa else (i % 32),
            })
            pgid += 1

    # Add a tagged player and an Expiring OVR>=80 star who would retire without guards
    tagged_p = {'pgid': 9001, 'position': 'WR', 'age': 34, 'overall': 58, 'status': 'Signed', 'team_index': 0}
    exp_star = {'pgid': 9002, 'position': 'WR', 'age': 29, 'overall': 88, 'status': 'Expiring', 'team_index': 0}
    snap_players.extend([tagged_p, exp_star])
    snap_doc = {
        'teams': [{'team_index': 0, 'franchise_tagged_pgid': 9001, 'locked_pgids': []}],
        'players': snap_players,
    }
    guarded_rep = rr.replay_combined_offline(
        native_players, [], snapshot=snap_doc, user_team_indexes={1}, targets_path=RETIREMENT_TARGETS_FIXTURE
    )
    assert guarded_rep['pool_source'] == 'save_snapshot'
    assert guarded_rep['active_guard_blocked'] > 0
    assert guarded_rep['active_retired'] < guarded_rep['active_retired_raw']
    assert 180 <= guarded_rep['combined_retired'] <= 260
    assert guarded_rep['pass'] is True

    # Guarded drop below 180 FAILs even when raw count is in band (180..260)
    raw_in_band_players = [
        {'pgid': 5000 + i, 'position': 'WR', 'age': 34, 'overall': 85, 'status': 'Signed', 'team_index': i % 30}
        for i in range(200)
    ]
    raw_vs_guarded = rr.replay_combined_offline(
        [{'pgid': 1, 'position': 'QB', 'age': 38, 'overall': 70}],
        raw_in_band_players,
        active_policy=rp.calibrated_policy(),
        targets_path=RETIREMENT_TARGETS_FIXTURE,
    )
    assert raw_vs_guarded['active_retired_raw'] >= 180
    assert raw_vs_guarded['combined_retired'] < 180
    assert raw_vs_guarded['volume_ok'] is False and raw_vs_guarded['pass'] is False

    # Position group MAE worsening FAILs even when overall MAE improves and volume is in band
    nat_good_rb = [
        {'pgid': 1, 'position': 'QB', 'age': 39, 'overall': 70},
        {'pgid': 2, 'position': 'QB', 'age': 38, 'overall': 70},
        {'pgid': 3, 'position': 'HB', 'age': 27, 'overall': 70},
        {'pgid': 4, 'position': 'HB', 'age': 28, 'overall': 70},
    ]
    act_bad_rb = [{'pgid': 10 + i, 'position': 'HB', 'age': 34, 'status': 'FreeAgent'} for i in range(5)] + [
        {'pgid': 100 + i, 'position': 'QB', 'age': 29, 'status': 'FreeAgent'} for i in range(5)
    ]
    worsened_sc = rr.score_combined_pool(nat_good_rb, act_bad_rb, targets_path=RETIREMENT_TARGETS_FIXTURE)
    worsened_flags = rr._combined_pass_flags(
        worsened_sc, act_bad_rb, native_evaluated=4, active_evaluated=10,
        min_combined_retired=1, max_combined_retired=50, max_signed_retired=80,
    )
    assert 'RB' in worsened_flags['worsened_groups']
    assert worsened_flags['no_group_worsened'] is False and worsened_flags['pass'] is False

    # signed_retired > max_signed_retired FAILs
    act_many_signed = [{'pgid': 200 + i, 'position': 'QB', 'age': 29, 'status': 'Signed'} for i in range(5)]
    signed_sc = rr.score_combined_pool(
        [{'pgid': 1, 'position': 'QB', 'age': 39, 'overall': 70}],
        act_many_signed, targets_path=RETIREMENT_TARGETS_FIXTURE,
    )
    signed_flags = rr._combined_pass_flags(
        signed_sc, act_many_signed, native_evaluated=1, active_evaluated=5,
        min_combined_retired=1, max_combined_retired=50, max_signed_retired=4,
    )
    assert signed_flags['signed_retired'] == 5
    assert signed_flags['signed_ok'] is False and signed_flags['pass'] is False

    # DB replay_retirement --snapshot JSON & --pool roster_image
    snap_file = tmp_path / 'snap.json'
    snap_file.write_text(json.dumps({
        'teams': [{'team_index': 0, 'franchise_tagged_pgid': None, 'locked_pgids': []}],
        'players': [
            {'pgid': 201, 'position': 'HB', 'age': 28, 'overall': 60, 'status': 'FreeAgent', 'team_index': 32},
            {'pgid': 202, 'position': 'WR', 'age': 29, 'overall': 85, 'status': 'Signed', 'team_index': 0},
        ],
    }), encoding='utf-8')

    class ImgCur:
        def __init__(self):
            self._one = None
            self._all = []

        def execute(self, sql, params=()):
            self._one, self._all = None, []
            if 'FROM league_state' in sql:
                self._one = (1,)
            elif "summary->'personality'" in sql:
                self._all = [(7, 'OFFSEASON_START', 'WRITTEN', {
                    'receipts': [{'feature': 'retirement', 'what': 'player:101', 'baseline': [False, 'retired: age 37, OVR 75']}]
                })]
            elif "summary->'retirement_window'->'roster_image'" in sql:
                self._one = (7, 'OFFSEASON_START', {'201': ['FreeAgent', 32], '202': ['Signed', 0]})
            elif 'p.madden_pgid = %s' in sql:
                self._one = ('QB',)
            elif 'ORDER BY p.madden_pgid' in sql:
                self._all = [(201, 'HB', 28, 60, None, None)]
            elif 'FROM player_seasons' in sql:
                self._all = [(201, 'HB', 28, 60), (202, 'WR', 29, 85)]
            elif "to_regclass('player_contracts')" in sql:
                self._one = (False,)

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

    monkeypatch.setattr(pf, 'config', lambda cur, lid, feat: {'version': rp.CALIBRATED_POLICY_VERSION, 'config': {}})
    monkeypatch.setattr(rr.LiveFeatures, 'retirement', lambda self, cur, lid, row, mode, **kw: {
        'keep': False, 'reason': 'retire', 'decision': {'policy_version': row['version'], 'final_p': 0.9, 'draw': 0.1},
    })
    monkeypatch.setattr(rr.LiveFeatures, 'active_retirement', lambda self, cur, lid, row, mode, **kw: {
        'retire': True, 'reason': 'retire', 'decision': {'policy_version': row['version'], 'final_p': 0.8, 'draw': 0.1},
    })

    snap_rep = rr.replay_retirement(
        ImgCur(), season=2026, targets_path=RETIREMENT_TARGETS_FIXTURE,
        include_active=True, snapshot_path=str(snap_file), min_combined_retired=1, max_combined_retired=10,
    )
    assert snap_rep['pool_source'] == 'save_snapshot'
    assert snap_rep['active_retired_raw'] == 2 and snap_rep['active_retired'] == 1
    assert snap_rep['active_skipped'] == {'signed_ovr_75': 1}
    assert snap_rep['secondary_db_pool']['label'] == 'secondary_db_player_seasons'

    img_rep = rr.replay_retirement(
        ImgCur(), season=2026, targets_path=RETIREMENT_TARGETS_FIXTURE,
        include_active=True, pool_mode='roster_image', min_combined_retired=1, max_combined_retired=10,
    )
    assert img_rep['pool_source'] == 'decision_roster_image'
    assert img_rep['active_skipped'] == {'signed_ovr_75': 1}
    assert 'Secondary report' in rr.format_report(img_rep)
