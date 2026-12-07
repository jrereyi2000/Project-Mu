"""Personality feature switchboard (docs/done/PERSONALITY_ACTIVATION_PLAN.md §2.1-§2.2, §2.5; D1-D4).

One switchboard per franchise (keyed by league_state.madden_league_id): each personality feature's mode
(off | shadow | active), version, config and JR's review note, the history of every change, and shadow seasons
imported from tuning franchises as clearances. Tables from db/migrations/2027_01_31_personality_feature_modes.sql.
Nothing here switches a feature on by itself: a missing row (or a database without the tables) reads 'off'.

  mode(cur, league_id, feature) -> 'off' | 'shadow' | 'active'          missing row -> 'off'
  config(cur, league_id, feature) -> {mode, version, config, review_ref, review_note, shadow_since}
  set_mode(cur, league_id, feature, mode, *, version, config, review_ref, now, force_reason=None, set_by=None)
  snapshot(cur, league_id) -> {league_id, source, features: {feature: config}}   frozen once per ingest / write
  check(cur, league_id, feature, mode, *, version, now) -> refusal reason | None   (no write)
  relationship_policy(feature_config) -> relationships policy | None   off None, shadow observe, active enabled
  next_step(cur, league_id, feature, *, now) -> {next, allowed, why}
  history(cur, league_id, feature=None) -> [change]
  export_clearance(cur, league_id, feature, *, source_label, now, report_path=None) -> clearance document
  import_clearance(cur, league_id, document, *, cleared_by=None) -> clearance row
  activate_cleared(cur, league_id, *, now, review_ref, set_by=None) -> [result]

`set_by`/`cleared_by` name the actor that threw the switch: the argument, else MU_SET_BY, else MU_AGENT_MODEL,
and there is no further fallback (D5, JR 2026-11-12). With no identifiable actor a `shadow` or `active` write, or a
clearance import, is a bad request (exit 2, the message names the flag and the env vars); an `off` write stays
allowed and records `unattributed`; reads never need an actor.

`league_id` is the league's integer id; a lifecycle universe id ('mu:<uuid>') is accepted too and resolved through
persona_lifecycle_universes (the contract store's read_contract_activation passes one). `now` is the franchise time
{season, tick} (league_state: current_season, current_week as the 32-tick relationships calendar).

Rules (set_mode; each refusal says why):
  D2  going active needs every earlier feature in FEATURES active ('profiles' also counts once a lifecycle
      inventory batch is applied for the league's universe);
  D3  going active needs a full simulated season in shadow on this franchise (shadow_since at or before tick 24 of
      the previous season, for the same version) or an imported clearance for this feature and version (D4);
  shadow (and active) need the feature's code installed: its module importable, its migration file present in
      db/migrations/, and that migration's row in this database's own schema_migrations ledger;
  force_reason skips D2 and D3 and is recorded; going off is always allowed; every change writes history.
'producers' and 'relationships' only ever mean "observe" in shadow: consumers stay neutral until they are active.

The caller owns the transaction: nothing here connects, commits or rolls back (the CLI does). Every statement is
tagged '/* q:<name> */' for the tests' fake cursor.

CLI: python -m personality.features show|set|history|export-clearance|import-clearance|activate-cleared (see
--help). Reads DATABASE_URL or --dsn, refuses madden_2036 and postgres. Exit codes: 0 ok, 2 bad request,
4 refused by a rule.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

from db.migrate import LEDGER, version_of

FEATURES = ('producers', 'relationships', 'profiles', 'evolution', 'focus_refresh', 'contracts_ambition',
            'contracts_relationships', 'development_learning', 'trade_requests', 'retirement',
            'development_opportunity', 'coach_loop', 'player_loop', 'owner_patience', 'owner_hiring',
            'coaching_tree_hiring', 'owner_spending', 'owner_meddling', 'scout_directors', 'media_voters')     # D2 go-live order
MODES = ('off', 'shadow', 'active')
OBSERVE_ONLY = ('producers', 'relationships')
TABLES = ('personality_feature_modes', 'personality_feature_mode_changes', 'personality_feature_clearances')
SHADOW_SEASON_TICK = 24          # OFFSEASON_START: a shadow from here last season covers one full simulated season
TICKS_PER_SEASON = 32
UNATTRIBUTED = 'unattributed'    # an `off` write with no identifiable actor: honest, never an agent writing as JR
CLEARANCE_SCHEMA = 'personality-feature-clearance-v1'
REFUSED_DATABASES = ('madden_2036', 'postgres')
EXIT_OK, EXIT_INVALID, EXIT_REFUSED = 0, 2, 4
MIGRATIONS = Path(__file__).resolve().parent.parent / 'db' / 'migrations'

# feature -> (module that must import, migration file(s) that must be present and applied, or None). A feature may
# need more than one migration (a tuple). The owner, scout and voter features need the owners plan's U6 migration
# (held), so they can't reach shadow until it is written.
REQUIREMENTS = {
    # The producers need the tables (2027_01_28) and the `stop` columns (2027_03_03 on the runs, 2027_03_04 on the
    # roster observations): a database with the tables but not a column answered the run with an undefined-column
    # failure (audit-cp M-3046 MED-2 LOW-3), and without the observation's column wave 2 read tick 25 (LOW-4).
    'producers': ('engines.relationship_producers.run',
                  ('2027_01_28_relationship_producers.sql', '2027_03_03_relationship_producer_runs_stop.sql',
                   '2027_03_04_relationship_roster_observations_stop.sql')),
    'relationships': ('personality.relationships', '2027_01_27_personality_relationships.sql'),
    'profiles': ('personality.lifecycle', '2027_01_24_personality_lifecycle.sql'),
    'evolution': ('personality.evolution_run', '2027_01_30_personality_evolution.sql'),
    'focus_refresh': ('personality.focus_run', '2027_02_03_persona_focus.sql'),
    'contracts_ambition': ('engines.personality_contract_policy', '2027_01_23_contract_personality_policy.sql'),
    'contracts_relationships': ('engines.personality_contract_policy', '2027_01_23_contract_personality_policy.sql'),
    'development_learning': ('engines.personality_development', None),
    'trade_requests': ('engines.player_trade_requests', '2027_01_25_player_trade_requests.sql'),
    'retirement': ('engines.retirement_policy', '2027_01_26_retirement_policy.sql'),
    'development_opportunity': ('engines.personality_coaching', None),
    'coach_loop': ('engines.agent_loops.base', '2027_02_01_agent_loops.sql'),
    'player_loop': ('engines.agent_loops.base', '2027_02_01_agent_loops.sql'),
    'owner_patience': ('engines.owner_policy', '2027_02_02_owners_scouts_voters.sql'),
    'owner_hiring': ('engines.owner_policy', '2027_02_02_owners_scouts_voters.sql'),
    'coaching_tree_hiring': ('engines.coaching_tree_hiring', None),     # COACHING_TREES_PLAN §2.8; no migration
    'owner_spending': ('engines.owner_policy', '2027_02_02_owners_scouts_voters.sql'),
    'owner_meddling': ('engines.owner_policy', '2027_02_02_owners_scouts_voters.sql'),
    'scout_directors': ('engines.scout_directors', '2027_02_02_owners_scouts_voters.sql'),
    'media_voters': ('newsroom.award_ballots', '2027_02_02_owners_scouts_voters.sql'),
}

# Reviewed default config per feature (used when --config / config=None is omitted on shadow/active).
_CONTRACT_DEFAULT_CONFIG = {
    'coefficient': 0.10,
    'aggregate_cap': 0.08,
    'contender_floor': 0.70,
    'attachment_bonus': {'none': 0.0, 'weak': 0.015, 'established': 0.035, 'strong': 0.055},
    'home_bonus': 0.01,
    'grudge_penalty': 0.03,
}


def _relationship_default_config():
    from personality import relationships as rel
    deltas = {code: 0.0 for code in rel.CONTRIBUTION_CODES}
    deltas.update({
        'interaction.positive.routine': 0.08,
        'interaction.positive.meaningful': 0.16,
        'interaction.negative.routine': -0.08,
        'interaction.negative.meaningful': -0.16,
        'treatment.support.positive': 0.15,
        'treatment.support.negative': -0.15,
        'treatment.consultation.positive': 0.12,
        'treatment.consultation.negative': -0.12,
        'treatment.recognition.positive': 0.20,
        'treatment.recognition.negative': -0.15,
        'treatment.dismissal.negative': -0.45,
        'treatment.dismissal.mixed': -0.25,
        'treatment.disrespect.negative': -0.30,
        'treatment.disrespect.mixed': -0.15,
        'promise.kept': 0.20,
        'promise.broken': -0.40,
    })
    return {
        'trust': {
            'cap': 0.8,
            'positive_half_life_ticks': 32,
            'deltas': deltas,
            'breach_floor': {'material': -0.25, 'minor': -0.05},
            'repair_step': {'acknowledgment': 0.0, 'restitution': 0.5, 'commitment_met': 0.5, 'reconciliation': 1.0},
        },
        'attachment': {
            'tiers': {
                'weak': {'min_tenure_ticks': 16, 'min_affirmative': 1, 'min_connections': 0},
                'established': {'min_tenure_ticks': 48, 'min_affirmative': 3, 'min_connections': 1},
                'strong': {'min_tenure_ticks': 96, 'min_affirmative': 6, 'min_connections': 2},
            },
        },
        'reactions': {
            'sustained_role_windows': 2,
            'severity': {'frustrated': 0.6, 'uncertain': 0.4, 'encouraged': 0.5, 'eager': 0.5,
                         'mixed': 0.4, 'neutral': 0.0},
        },
    }


def _retirement_default_config():
    from engines import retirement_policy as rp
    policy = rp.policy_to_dict(rp.calibrated_policy())
    policy.pop('version', None)
    active_policy = rp.policy_to_dict(rp.calibrated_active_policy())
    active_policy.pop('version', None)
    return {'policy': policy, 'active_policy': active_policy}


DEFAULT_CONFIGS = {
    **{f: {'enabled': True} for f in FEATURES},
    'relationships': _relationship_default_config(),
    'contracts_ambition': dict(_CONTRACT_DEFAULT_CONFIG),
    'contracts_relationships': dict(_CONTRACT_DEFAULT_CONFIG),
    'development_learning': {
        'weights': {
            'drive': 0.15,
            'film': 0.15,
            'technical_preparation': 0.15,
            'coasting': -0.20,
            'teaching': 0.15,
            'qb_teaching': 0.20,
            'mentor': 0.10,
        },
        'max_relative_change': 0.35,
        'max_annual_abs_points': 6.0,
        'max_annual_ovr_difference': 1.5,
        'max_per_rating_annual_difference': 2.0,
    },
    'trade_requests': {
        'role_observations': 4,
        'breach_observations': 2,
        'repair_observations': 2,
        'baseline_probability': 0.08,
        'lower_probability': 0.04,
        'higher_probability': 0.14,
        'reactivity_rule': 'trait-v1',
    },
    'retirement': _retirement_default_config(),
    'development_opportunity': {
        'weights': {'youth_developer': 0.5, 'team_vision': 0.3, 'scheme_tendency': 0.2},
        'max_depth_score_shift': 2.0,
        'close_score_window': 5.0,
        'max_scheme_score_shift': 2.0,
    },
}


CONTRACT_META_KEYS = ('mode', 'ambition_enabled', 'relationship_enabled', 'report_path')


def is_legacy_placeholder(cfg):
    """True when `cfg` is the pre-M-3795 `{'enabled': True}` switchboard placeholder."""
    return cfg == {'enabled': True}


def _has_real_default(feature):
    default_cfg = DEFAULT_CONFIGS.get(feature) or {}
    return bool(default_cfg) and not is_legacy_placeholder(default_cfg)


def _has_retirement_policy_pair(cfg):
    return (
        isinstance(cfg, dict)
        and isinstance(cfg.get('policy'), dict)
        and isinstance(cfg.get('active_policy'), dict)
    )


def _active_policy_key(cfg):
    ap = (cfg or {}).get('active_policy')
    if not isinstance(ap, dict):
        return None
    stripped = {k: v for k, v in ap.items() if k != 'version'}
    return json.dumps(stripped, sort_keys=True, separators=(',', ':'))


def _validate_feature_config(feature, cfg, version, mode='shadow'):
    """Validate feature-specific config when entering shadow or active."""
    if feature == 'relationships':
        from personality import reactions as rx, relationships as rel
        unknown = sorted(set(cfg) - {'trust', 'attachment', 'reactions', 'report_path'})
        if unknown:
            raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
        policy = {'mode': 'enabled', 'rule_version': version}
        for key in ('trust', 'attachment', 'reactions'):
            if cfg.get(key) is not None:
                policy[key] = cfg[key]
        try:
            rel.validate_policy(policy)
            if policy.get('reactions') is not None:
                rx.validate_reaction_policy(policy)
        except (rel.PolicyError, rx.ReactionPolicyError) as exc:
            raise FeatureRefused(f'{feature} config invalid: {exc}') from exc
    elif feature == 'development_learning':
        from dataclasses import fields as dc_fields
        from engines import personality_development as pdev
        allowed = {f.name for f in dc_fields(pdev.DevelopmentConfig)}
        unknown = sorted(set(cfg) - (allowed | {'report_path'}))
        if unknown:
            raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
        clean = {k: v for k, v in cfg.items() if k in allowed}
        try:
            dc = pdev.DevelopmentConfig.from_dict({**clean, 'version': version, 'mode': 'enabled'})
        except pdev.DevelopmentPolicyError as exc:
            raise FeatureRefused(f'{feature} config invalid: {exc}') from exc
        if not dc.weights or not any(dc.weights.values()):
            raise FeatureRefused(f'{feature} config invalid: weights must include at least one nonzero weight')
        if dc.max_annual_ovr_difference > pdev.P5_MAX_ANNUAL_OVR_DIFFERENCE:
            raise FeatureRefused(
                f'{feature} config invalid: max_annual_ovr_difference {dc.max_annual_ovr_difference} '
                f'exceeds P5 bound {pdev.P5_MAX_ANNUAL_OVR_DIFFERENCE}')
    elif feature == 'trade_requests':
        from dataclasses import fields as dc_fields
        from engines import player_trade_requests as tr
        if 'policy' in cfg:
            unknown = sorted(set(cfg) - {'policy', 'report_path'})
            if unknown:
                raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
            raw = cfg.get('policy')
            if not isinstance(raw, dict):
                raise FeatureRefused(f'{feature} config invalid: policy must be an object')
            policy_dict = dict(raw)
        else:
            allowed = {f.name for f in dc_fields(tr.RequestPolicy)}
            unknown = sorted(set(cfg) - (allowed | {'report_path'}))
            if unknown:
                raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
            policy_dict = {k: v for k, v in cfg.items() if k in allowed}
        if 'version' not in policy_dict:
            policy_dict['version'] = version
        elif policy_dict['version'] != version:
            raise FeatureRefused(
                f'{feature} config invalid: policy version {policy_dict["version"]!r} '
                f'does not match switchboard version {version!r}')
        try:
            pol = tr.policy_from_dict(policy_dict)
            tr.validate_policy(pol, enabled=(mode == 'active'))
        except tr.TradeRequestError as exc:
            raise FeatureRefused(f'{feature} config invalid: {exc}') from exc
    elif feature == 'retirement':
        from dataclasses import fields as dc_fields
        from engines import retirement_policy as rp

        def _check_policy_dict(raw, label):
            if not isinstance(raw, dict):
                raise FeatureRefused(f'{feature} config invalid: {label} must be an object')
            policy_dict = dict(raw)
            if 'version' not in policy_dict:
                policy_dict['version'] = version
            elif policy_dict['version'] != version:
                raise FeatureRefused(
                    f'{feature} config invalid: {label} version {policy_dict["version"]!r} '
                    f'does not match switchboard version {version!r}')
            try:
                pol = rp.policy_from_dict(policy_dict)
                rp.validate_policy(pol, production=(mode == 'active'))
            except rp.RetirementPolicyError as exc:
                raise FeatureRefused(f'{feature} config invalid: {exc}') from exc

        if 'policy' in cfg or 'active_policy' in cfg:
            unknown = sorted(set(cfg) - {'policy', 'active_policy', 'report_path'})
            if unknown:
                raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
            if mode == 'active':
                if cfg.get('policy') is None:
                    raise FeatureRefused(f"{feature} active mode requires both 'policy' and 'active_policy' (missing 'policy')")
                if cfg.get('active_policy') is None:
                    raise FeatureRefused(f"{feature} active mode requires both 'policy' and 'active_policy' (missing 'active_policy')")
            if 'policy' in cfg:
                _check_policy_dict(cfg.get('policy'), 'policy')
            if 'active_policy' in cfg:
                _check_policy_dict(cfg.get('active_policy'), 'active_policy')
        else:
            if mode == 'active':
                raise FeatureRefused(f"{feature} active mode requires both 'policy' and 'active_policy'")
            allowed = {f.name for f in dc_fields(rp.RetirementPolicy)}
            unknown = sorted(set(cfg) - (allowed | {'report_path'}))
            if unknown:
                raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
            _check_policy_dict({k: v for k, v in cfg.items() if k in allowed}, 'policy')
    elif feature == 'development_opportunity':
        from dataclasses import fields as dc_fields
        from engines import personality_coaching as pc
        allowed = {f.name for f in dc_fields(pc.CoachingConfig)}
        unknown = sorted(set(cfg) - allowed)
        if unknown:
            raise FeatureRefused(f'{feature} config has unknown fields: {unknown}')
        try:
            pc.CoachingConfig.from_dict({**cfg, 'version': version, 'mode': 'enabled'})
        except pc.CoachingPolicyError as exc:
            raise FeatureRefused(f'{feature} config invalid: {exc}') from exc
    elif feature in ('contracts_ambition', 'contracts_relationships'):
        from engines import personality_contract_policy as cp
        merged = dict(cp.TRIAL_CONFIG)
        merged.update({k: v for k, v in cfg.items() if k not in CONTRACT_META_KEYS})
        merged['version'] = version
        try:
            cp.validate_contract_policy(merged)
        except cp.ContractPolicyError as exc:
            raise FeatureRefused(f'{feature} config invalid: {exc}') from exc


class FeatureError(Exception):
    """A bad request (exit 2) or, as FeatureRefused, a request a rule refuses (exit 4)."""
    code = EXIT_INVALID


class FeatureRefused(FeatureError):
    code = EXIT_REFUSED


# --------------------------------------------------------------------------------------------- validation ---
def _feature(feature):
    if feature not in FEATURES:
        raise FeatureError(f'unknown feature {feature!r} (one of: {", ".join(FEATURES)})')
    return feature


def _mode(mode):
    if mode not in MODES:
        raise FeatureError(f'mode must be one of {", ".join(MODES)}, not {mode!r}')
    return mode


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise FeatureError(f'{label} must be non-empty text')
    return value


def _actor(name, label, mode=None):
    """Who threw the switch: the argument, else MU_SET_BY, else MU_AGENT_MODEL (D5, JR 2026-11-12).

    There is no literal 'JR' fallback: an agent must never write a mode change as JR. With no identifiable actor a
    `shadow` or `active` write (and a clearance record, whose column is NOT NULL) is a bad request — exit 2, with a
    message saying how to name the actor — while an `off` write stays permissive and records `unattributed`, and the
    read paths never call this at all."""
    if name is not None:
        return _text(name, label).strip()
    for env in ('MU_SET_BY', 'MU_AGENT_MODEL'):
        value = (os.environ.get(env) or '').strip()
        if value:
            return value
    if mode == 'off':
        return UNATTRIBUTED
    flag = '--' + label.replace('_', '-')
    raise FeatureError(f'{label} is not set: no identifiable actor for a {mode or "clearance"} write (pass {flag}, '
                       f'or set MU_SET_BY or MU_AGENT_MODEL); nothing writes itself as JR')


def _now(now):
    if not isinstance(now, dict):
        raise FeatureError('now must be {season, tick}')
    season, tick = now.get('season'), now.get('tick')
    for v, label in ((season, 'season'), (tick, 'tick')):
        if isinstance(v, bool) or not isinstance(v, int):
            raise FeatureError(f'now.{label} must be an integer')
    if not 1 <= tick <= TICKS_PER_SEASON:
        raise FeatureError(f'now.tick must be 1-{TICKS_PER_SEASON}')
    return {'season': season, 'tick': tick}


def _config(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise FeatureError('config must be a JSON object')
    try:
        return json.loads(json.dumps(value, sort_keys=True))
    except (TypeError, ValueError) as e:
        raise FeatureError(f'config must be JSON: {e}') from None


def _point(season, tick):
    return None if season is None else {'season': int(season), 'tick': int(tick)}


def _before_or_at(a, b):
    return (a['season'], a['tick']) <= (b['season'], b['tick'])


def full_shadow_season(since, now):
    """True when a shadow that began at `since` has covered one full simulated season by `now` (D3)."""
    return since is not None and _before_or_at(since, {'season': now['season'] - 1, 'tick': SHADOW_SEASON_TICK})


def _jsonb(value):
    try:
        from psycopg.types.json import Jsonb
        return Jsonb(value)
    except ImportError:          # tests and tools without psycopg
        return json.dumps(value, sort_keys=True)


def _loads(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


# ---------------------------------------------------------------------------------------------- storage ---
def tables_ready(cur):
    cur.execute('/* q:ready */ SELECT to_regclass(%s) IS NOT NULL, to_regclass(%s) IS NOT NULL, '
                'to_regclass(%s) IS NOT NULL', TABLES)
    row = cur.fetchone()
    return bool(row) and all(row)


def league_key(cur, key):
    """The integer league id for `key` (an int, a numeric string or a lifecycle universe id), or None."""
    if isinstance(key, bool):
        raise FeatureError('league_id must be an integer or a universe id')
    if isinstance(key, int):
        return key
    if isinstance(key, str) and re.fullmatch(r'-?\d+', key.strip()):
        return int(key)
    if isinstance(key, str) and key.startswith('mu:'):
        cur.execute('/* q:universe_ready */ SELECT to_regclass(%s) IS NOT NULL', ('persona_lifecycle_universes',))
        if not cur.fetchone()[0]:
            return None
        cur.execute('/* q:universe_league */ SELECT league_id FROM persona_lifecycle_universes WHERE universe_id = %s',
                    (key,))
        row = cur.fetchone()
        return None if row is None or row[0] is None else int(row[0])
    raise FeatureError('league_id must be an integer or a universe id')


def _off(feature):
    return {'feature': feature, 'mode': 'off', 'version': None, 'config': {}, 'review_ref': None,
            'review_note': None, 'shadow_since': None, 'set_by': None}


def _row(r):
    feature, mode, version, cfg, review, s_season, s_tick, set_by = r
    return {'feature': feature, 'mode': mode, 'version': version, 'config': _loads(cfg), 'review_ref': review,
            'review_note': review, 'shadow_since': _point(s_season, s_tick), 'set_by': set_by}


def _read_rows(cur, league):
    cur.execute('/* q:modes */ SELECT feature, mode, version, config, review_ref, shadow_since_season, '
                'shadow_since_tick, set_by FROM personality_feature_modes WHERE league_id = %s', (league,))
    return {r[0]: _row(r) for r in cur.fetchall()}


def config(cur, league_id, feature):
    """{feature, mode, version, config, review_ref, review_note, shadow_since, set_by}; 'off' when there is no row,
    no tables or no league for the key."""
    _feature(feature)
    league = league_key(cur, league_id)
    if league is None or not tables_ready(cur):
        return _off(feature)
    return _read_rows(cur, league).get(feature) or _off(feature)


def mode(cur, league_id, feature):
    return config(cur, league_id, feature)['mode']


def snapshot(cur, league_id):
    """Every feature's config at once, frozen for one ingest or league-office write. Stable for unchanged state."""
    league = league_key(cur, league_id)
    if league is None or not tables_ready(cur):
        return {'league_id': league, 'source': 'default', 'features': {f: _off(f) for f in FEATURES}}
    rows = _read_rows(cur, league)
    return {'league_id': league, 'source': 'switchboard',
            'features': {f: rows.get(f) or _off(f) for f in FEATURES}}


def snapshot_mode(snap, feature):
    """A feature's mode from a snapshot (None or a missing feature reads 'off')."""
    _feature(feature)
    return (((snap or {}).get('features') or {}).get(feature) or {}).get('mode') or 'off'


def relationship_policy(feature_config):
    """The relationships plan's policy for a `relationships` feature config ({mode, version, config}): None when
    off; shadow -> mode 'observe' (evidence only, consumers neutral); active -> mode 'enabled' with the reviewed
    trust / attachment / reactions sections from the feature's config. Validated by
    personality.relationships.validate_policy (PolicyError when an active config is incomplete)."""
    cfg = feature_config or {}
    mode = cfg.get('mode') or 'off'
    if mode == 'off':
        return None
    from personality import relationships as rel
    policy = {'mode': 'observe' if mode == 'shadow' else 'enabled',
              'rule_version': cfg.get('version') or 'relationships-unversioned'}
    if mode == 'active':
        policy.update({k: v for k, v in (cfg.get('config') or {}).items()
                       if k in ('trust', 'attachment', 'reactions')})
    return rel.validate_policy(policy)


def _clearance(cur, league, feature, version=None):
    if version is None:
        cur.execute('/* q:clearance_latest */ SELECT feature, version, source_db, source_label, shadow_from_season, '
                    'shadow_from_tick, shadow_to_season, shadow_to_tick, report_path, report_sha256, config, '
                    'cleared_by FROM personality_feature_clearances WHERE league_id = %s AND feature = %s '
                    'ORDER BY cleared_at DESC, version DESC LIMIT 1', (league, feature))
    else:
        cur.execute('/* q:clearance */ SELECT feature, version, source_db, source_label, shadow_from_season, '
                    'shadow_from_tick, shadow_to_season, shadow_to_tick, report_path, report_sha256, config, '
                    'cleared_by FROM personality_feature_clearances WHERE league_id = %s AND feature = %s '
                    'AND version = %s', (league, feature, version))
    r = cur.fetchone()
    if r is None:
        return None
    return {'feature': r[0], 'version': r[1], 'source_db': r[2], 'source_label': r[3],
            'shadow_from': _point(r[4], r[5]), 'shadow_to': _point(r[6], r[7]), 'report_path': r[8],
            'report_sha256': r[9], 'config': _loads(r[10]), 'cleared_by': r[11]}


def profiles_batch_applied(cur, league):
    """True when a lifecycle inventory batch is applied for the league's universe (counts as 'profiles' active)."""
    cur.execute('/* q:lifecycle_ready */ SELECT to_regclass(%s) IS NOT NULL AND to_regclass(%s) IS NOT NULL',
                ('persona_lifecycle_universes', 'persona_lifecycle_batches'))
    if not cur.fetchone()[0]:
        return False
    cur.execute("/* q:lifecycle_batch */ SELECT EXISTS (SELECT 1 FROM persona_lifecycle_batches b "
                "JOIN persona_lifecycle_universes u ON u.universe_id = b.universe_id "
                "WHERE u.league_id = %s AND b.status = 'applied')", (str(league),))
    return bool(cur.fetchone()[0])


def migrations_for(feature):
    """The migration files a feature needs, as a tuple (a feature may need more than one; `()` when none)."""
    migration = REQUIREMENTS[_feature(feature)][1]
    if not migration:
        return ()
    return (migration,) if isinstance(migration, str) else tuple(migration)


def installed(feature):
    """(True, None) when the feature's code is installed, else (False, why)."""
    module = REQUIREMENTS[_feature(feature)][0]
    try:
        found = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        found = False
    if not found:
        return False, f'{feature} code is not installed (module {module} not found)'
    for migration in migrations_for(feature):
        if not (MIGRATIONS / migration).exists():
            return False, f'{feature} code is not installed (migration {migration} not present)'
    return True, None


def migration_applied(cur, feature):
    """(True, None) when every migration the feature needs is recorded in this database's ledger, else (False, why).
    Features with no migration of their own (`migrations_for(feature) == ()`) are never checked."""
    missing = []
    for migration in migrations_for(feature):
        version = version_of(MIGRATIONS / migration)       # the filename stem is the ledger's key (db.migrate)
        cur.execute(f'/* q:migration */ SELECT 1 FROM {LEDGER} WHERE version = %s', (version,))
        if not cur.fetchone():
            missing.append(migration)
    if not missing:
        return True, None
    return False, (f'{feature} code is not installed on this database (migration {", ".join(missing)} is not '
                   f'applied; run python3 -m db.migrate apply)')


# ------------------------------------------------------------------------------------------------- rules ---
def _is_active(cur, league, rows, feature):
    if (rows.get(feature) or {}).get('mode') == 'active':
        return True
    return feature == 'profiles' and profiles_batch_applied(cur, league)


def _refusal(cur, league, rows, feature, target, version, now, force_reason):
    """The reason a change is refused, or None."""
    if target == 'off':
        return None
    ok, why = installed(feature)
    if not ok:
        return why
    ok, why = migration_applied(cur, feature)
    if not ok:
        return why
    if target == 'shadow' or force_reason:
        return None
    for earlier in FEATURES[:FEATURES.index(feature)]:
        if not _is_active(cur, league, rows, earlier):
            return f'D2: {earlier} must be active before {feature} can go active (go-live order)'
    row = rows.get(feature) or {}
    if (row.get('mode') in ('shadow', 'active') and row.get('version') == version
            and full_shadow_season(row.get('shadow_since'), now)):
        if _has_real_default(feature) and is_legacy_placeholder(row.get('config')):
            cl = _clearance(cur, league, feature, version)
            if cl is not None and not is_legacy_placeholder(cl.get('config')):
                if feature != 'retirement' or _has_retirement_policy_pair(cl.get('config')):
                    return None
            return (f'D3: {feature} {version} shadow ran a legacy {{"enabled": True}} placeholder; '
                    f're-shadow with a real config for one full simulated season before activating')
        if feature == 'retirement' and not _has_retirement_policy_pair(row.get('config')):
            cl = _clearance(cur, league, feature, version)
            if cl is not None and _has_retirement_policy_pair(cl.get('config')):
                return None
            return (f"D3: {feature} {version} shadow config must include both 'policy' and 'active_policy'; "
                    f're-shadow under a new switchboard version for one full simulated season before activating')
        return None
    cl = _clearance(cur, league, feature, version)
    if cl is not None:
        if _has_real_default(feature) and is_legacy_placeholder(cl.get('config')):
            return (f'D3: {feature} {version} clearance holds a legacy {{"enabled": True}} placeholder; '
                    f're-shadow with a real config before activating')
        if feature == 'retirement' and not _has_retirement_policy_pair(cl.get('config')):
            return (f"D3: {feature} {version} clearance is missing 'policy' or 'active_policy'; "
                    f're-shadow with both under a new switchboard version before activating')
        return None
    since = row.get('shadow_since') if row.get('version') == version else None
    where = (f'shadow since {since["season"]} tick {since["tick"]}' if since else f'no shadow of version {version}')
    return (f'D3: {feature} {version} needs one full simulated season in shadow (shadow since tick '
            f'{SHADOW_SEASON_TICK} of {now["season"] - 1} or earlier; {where}) or an imported clearance for that '
            'version')


def _require_tables(cur):
    if not tables_ready(cur):
        raise FeatureRefused('the switchboard tables are not migrated (db/migrations/'
                             '2027_01_31_personality_feature_modes.sql)')


def _league(cur, league_id):
    league = league_key(cur, league_id)
    if league is None:
        raise FeatureError(f'no league for {league_id!r}')
    return league


def check(cur, league_id, feature, target, *, version, now, force_reason=None):
    """The refusal set_mode would give, or None (writes nothing)."""
    _feature(feature), _mode(target)
    now = _now(now)
    league = _league(cur, league_id)
    if not tables_ready(cur):
        return None if target == 'off' else 'the switchboard tables are not migrated'
    return _refusal(cur, league, _read_rows(cur, league), feature, target, version, now, force_reason)


def set_mode(cur, league_id, feature, mode, *, version, config=None, review_ref=None, now, force_reason=None,
             set_by=None):
    """Change one feature's mode under D2/D3 (module docstring). Returns the change receipt. config None keeps the
    current config (or, going active on a clearance, the clearance's config), replacing a stored legacy
    `{'enabled': True}` placeholder with `DEFAULT_CONFIGS[feature]` when going to `shadow`; going to `shadow`
    over a stored legacy placeholder resets `shadow_since` whether `config` is None or explicit numeric so D3
    requires a full simulated season on the numeric config, while `active` refuses a stored or cleared legacy
    placeholder (`off` preserves it). set_by is resolved by _actor."""
    _feature(feature), _mode(mode)
    _text(version, 'version')
    set_by = _actor(set_by, 'set_by', mode=mode)
    now = _now(now)
    if force_reason is not None:
        _text(force_reason, 'force_reason')
    league = _league(cur, league_id)
    _require_tables(cur)
    rows = _read_rows(cur, league)
    why = _refusal(cur, league, rows, feature, mode, version, now, force_reason)
    if why:
        raise FeatureRefused(why)
    current = rows.get(feature) or _off(feature)
    upgraded_placeholder = (
        mode == 'shadow'
        and _has_real_default(feature)
        and current['version'] == version
        and is_legacy_placeholder(current['config'])
    )
    if config is None:
        cfg = deepcopy(current['config']) if current['version'] == version else {}
        default_cfg = DEFAULT_CONFIGS.get(feature) or {}
        if _has_real_default(feature) and is_legacy_placeholder(cfg):
            if mode == 'active':
                cl = _clearance(cur, league, feature, version)
                if cl is not None and not is_legacy_placeholder(cl.get('config')):
                    cfg = deepcopy(cl['config'])
                else:
                    raise FeatureRefused(
                        f'D3: {feature} {version} shadow ran a legacy {{"enabled": True}} placeholder; '
                        f're-shadow with a real config before activating')
            elif mode == 'shadow':
                cfg = {}
        if mode == 'active' and not cfg:
            cl = _clearance(cur, league, feature, version)
            cfg = deepcopy(cl['config']) if cl else {}
            if _has_real_default(feature) and is_legacy_placeholder(cfg):
                raise FeatureRefused(
                    f'D3: {feature} {version} clearance holds a legacy {{"enabled": True}} placeholder; '
                    f're-shadow with a real config before activating')
        if mode in ('shadow', 'active') and not cfg:
            cfg = deepcopy(default_cfg)
    else:
        cfg = _config(config)
    if mode == 'shadow' and not cfg:
        raise FeatureRefused(f'{feature} cannot enter shadow with an empty config {{}}')
    if mode in ('shadow', 'active'):
        _validate_feature_config(feature, cfg, version, mode=mode)
    if (feature == 'retirement' and mode in ('shadow', 'active')
            and current['mode'] in ('shadow', 'active') and current['version'] == version
            and not is_legacy_placeholder(current['config'])
            and _active_policy_key(current['config']) != _active_policy_key(cfg)):
        raise FeatureRefused(
            f'D3: adding or changing retirement active_policy requires a new switchboard version '
            f'(current version {version!r}) and a fresh full simulated season in shadow'
        )
    since = current['shadow_since'] if current['version'] == version else None
    if mode == 'shadow' and (upgraded_placeholder or not (current['mode'] == 'shadow' and since is not None)):
        since = dict(now)                         # a new shadow, new version, or placeholder upgrade starts now
    if mode == 'off':
        since = None
    cur.execute('/* q:upsert */ INSERT INTO personality_feature_modes (league_id, feature, mode, version, config, '
                'review_ref, shadow_since_season, shadow_since_tick, set_by, set_at) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now()) ON CONFLICT (league_id, feature) DO UPDATE SET '
                'mode = EXCLUDED.mode, version = EXCLUDED.version, config = EXCLUDED.config, '
                'review_ref = EXCLUDED.review_ref, shadow_since_season = EXCLUDED.shadow_since_season, '
                'shadow_since_tick = EXCLUDED.shadow_since_tick, set_by = EXCLUDED.set_by, set_at = now()',
                (league, feature, mode, version, _jsonb(cfg), review_ref,
                 since and since['season'], since and since['tick'], set_by))
    cur.execute('/* q:change */ INSERT INTO personality_feature_mode_changes (league_id, feature, from_mode, to_mode, '
                'version, review_ref, force_reason, at_season, at_tick, set_by) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                (league, feature, None if feature not in rows else current['mode'], mode, version, review_ref,
                 force_reason, now['season'], now['tick'], set_by))
    return {'league_id': league, 'feature': feature, 'from_mode': current['mode'], 'to_mode': mode,
            'version': version, 'config': cfg, 'review_ref': review_ref, 'force_reason': force_reason,
            'shadow_since': since, 'at': now, 'set_by': set_by}


def next_step(cur, league_id, feature, *, now):
    """{next, allowed, why}: the feature's next mode (off -> shadow -> active) and whether a rule allows it now."""
    row = config(cur, league_id, feature)
    if row['mode'] == 'active':
        return {'next': None, 'allowed': False, 'why': 'already active'}
    target = 'shadow' if row['mode'] == 'off' else 'active'
    version = row['version'] or '<version>'
    why = check(cur, league_id, feature, target, version=version, now=now)
    return {'next': target, 'allowed': why is None, 'why': why or 'allowed'}


def history(cur, league_id, feature=None):
    league = _league(cur, league_id)
    if not tables_ready(cur):
        return []
    if feature is not None:
        _feature(feature)
    cur.execute('/* q:history */ SELECT id, feature, from_mode, to_mode, version, review_ref, force_reason, '
                'at_season, at_tick, set_by, created_at FROM personality_feature_mode_changes WHERE league_id = %s '
                'AND (%s::text IS NULL OR feature = %s) ORDER BY id', (league, feature, feature))
    keys = ('id', 'feature', 'from_mode', 'to_mode', 'version', 'review_ref', 'force_reason', 'at_season',
            'at_tick', 'set_by', 'created_at')
    return [dict(zip(keys, r)) for r in cur.fetchall()]


# -------------------------------------------------------------------------------------------- clearances ---
def file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def database_of(cur):
    cur.execute('/* q:dbname */ SELECT current_database()')
    row = cur.fetchone()
    return row[0] if row else None


def export_clearance(cur, league_id, feature, *, source_label, now, report_path=None):
    """On a tuning franchise: the clearance document for the feature's current version. Needs one full simulated
    season in shadow (D3) and a readable shadow report (its path from the argument or config['report_path'])."""
    _feature(feature)
    _text(source_label, 'source_label')
    now = _now(now)
    league = _league(cur, league_id)
    _require_tables(cur)
    row = _read_rows(cur, league).get(feature)
    if row is None or row['mode'] not in ('shadow', 'active'):
        raise FeatureRefused(f'{feature} is not in shadow on this franchise: nothing to clear')
    if _has_real_default(feature) and is_legacy_placeholder(row.get('config')):
        raise FeatureRefused(
            f'D3: {feature} {row["version"]} shadow holds a legacy {{"enabled": True}} placeholder; '
            f're-shadow with a real config before exporting a clearance')
    if feature == 'retirement' and not _has_retirement_policy_pair(row.get('config')):
        raise FeatureRefused(
            f"D3: retirement {row['version']} shadow config must include both 'policy' and 'active_policy'; "
            f're-shadow under a new switchboard version before exporting a clearance')
    if not full_shadow_season(row['shadow_since'], now):
        since = row['shadow_since']
        raise FeatureRefused(f'D3: {feature} {row["version"]} has not had a full simulated season in shadow '
                             f'(shadow since {since and (since["season"], since["tick"])}, now '
                             f'{now["season"]} tick {now["tick"]})')
    path = report_path or row['config'].get('report_path')
    if not path:
        raise FeatureError(f'{feature}: no shadow report (pass --report or set config.report_path)')
    if not os.path.isfile(path):
        raise FeatureRefused(f'{feature}: shadow report {path} not found')
    return {'schema': CLEARANCE_SCHEMA, 'feature': feature, 'version': row['version'],
            'source_db': database_of(cur) or 'unknown', 'source_label': source_label, 'source_league_id': league,
            'shadow_from': row['shadow_since'], 'shadow_to': now, 'report_path': os.path.abspath(path),
            'report_sha256': file_sha256(path), 'config': row['config']}


def _validate_document(doc):
    if not isinstance(doc, dict) or doc.get('schema') != CLEARANCE_SCHEMA:
        raise FeatureError(f'not a clearance document (schema {CLEARANCE_SCHEMA})')
    _feature(doc.get('feature'))
    for key in ('version', 'source_db', 'source_label', 'report_path', 'report_sha256'):
        _text(doc.get(key), key)
    frm, to = _now(doc.get('shadow_from') or {}), _now(doc.get('shadow_to') or {})
    if not full_shadow_season(frm, to):
        raise FeatureRefused('D3: the clearance does not cover one full simulated season in shadow')
    _config(doc.get('config'))
    return frm, to


def import_clearance(cur, league_id, document, *, cleared_by=None):
    """On the real franchise: store a tuning franchise's clearance after checking feature, version, the full
    shadow season and the report hash (the report must still read the same). Re-importing the same clearance is a
    replay; a different one for the same feature and version is refused. cleared_by is resolved by _actor."""
    frm, to = _validate_document(document)
    cleared_by = _actor(cleared_by, 'cleared_by')
    league = _league(cur, league_id)
    _require_tables(cur)
    path = document['report_path']
    if not os.path.isfile(path):
        raise FeatureRefused(f'shadow report {path} not found: the clearance cannot be checked')
    if file_sha256(path) != document['report_sha256']:
        raise FeatureRefused(f'shadow report {path} does not match the clearance hash (changed or tampered)')
    feature, version = document['feature'], document['version']
    have = _clearance(cur, league, feature, version)
    cfg = _config(document.get('config'))
    if have is not None:
        same = (have['report_sha256'] == document['report_sha256'] and have['config'] == cfg
                and have['shadow_from'] == frm and have['shadow_to'] == to)
        if not same:
            raise FeatureRefused(f'{feature} {version} already has a different clearance')
        return dict(have, status='replayed')
    cur.execute('/* q:clearance_insert */ INSERT INTO personality_feature_clearances (league_id, feature, version, '
                'source_db, source_label, shadow_from_season, shadow_from_tick, shadow_to_season, shadow_to_tick, '
                'report_path, report_sha256, config, cleared_by) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                (league, feature, version, document['source_db'], document['source_label'], frm['season'],
                 frm['tick'], to['season'], to['tick'], path, document['report_sha256'], _jsonb(cfg), cleared_by))
    return {'feature': feature, 'version': version, 'source_db': document['source_db'],
            'source_label': document['source_label'], 'shadow_from': frm, 'shadow_to': to, 'report_path': path,
            'report_sha256': document['report_sha256'], 'config': cfg, 'cleared_by': cleared_by,
            'status': 'imported'}


def activate_cleared(cur, league_id, *, now, review_ref, set_by=None):
    """On the real franchise: set every cleared feature active in FEATURES order with its clearance's version and
    config; stops at the first feature that is neither active nor cleared. Returns one result per feature reached.
    set_by is resolved once by _actor and lands on every change."""
    now = _now(now)
    _text(review_ref, 'review_ref')
    set_by = _actor(set_by, 'set_by', mode='active')
    league = _league(cur, league_id)
    _require_tables(cur)
    out = []
    for feature in FEATURES:
        rows = _read_rows(cur, league)
        if (rows.get(feature) or {}).get('mode') == 'active':
            out.append({'feature': feature, 'status': 'already_active'})
            continue
        cl = _clearance(cur, league, feature)
        if cl is None:
            if _is_active(cur, league, rows, feature):
                out.append({'feature': feature, 'status': 'already_active'})
                continue
            out.append({'feature': feature, 'status': 'stopped', 'reason': 'no clearance imported'})
            break
        try:
            receipt = set_mode(cur, league, feature, 'active', version=cl['version'], config=cl['config'],
                               review_ref=review_ref, now=now, set_by=set_by)
        except FeatureRefused as e:
            out.append({'feature': feature, 'status': 'stopped', 'reason': str(e)})
            break
        out.append({'feature': feature, 'status': 'activated', 'version': cl['version'], 'receipt': receipt})
    return out


# --------------------------------------------------------------------------------------------------- CLI ---
def connect(dsn):
    """A non-autocommit connection. Tests replace this with a fake."""
    import psycopg
    return psycopg.connect(dsn)


def database_name(dsn):
    try:
        from psycopg.conninfo import conninfo_to_dict
        return conninfo_to_dict(dsn).get('dbname')
    except Exception:  # noqa: BLE001 - an unparsable DSN is refused below
        m = re.search(r'/([^/?]+)(\?|$)', dsn or '')
        return m.group(1) if m else None


def _dsn(args):
    dsn = args.dsn or os.environ.get('DATABASE_URL')
    if not dsn:
        raise FeatureError('no database: pass --dsn or set DATABASE_URL')
    name = database_name(dsn)
    if name is None or name in REFUSED_DATABASES:
        raise FeatureError(f'refusing database {name!r} (madden_2036 and postgres are refused)')
    return dsn


def league_now(cur):
    """(league_id, {season, tick}) from league_state (current_week as a 1-32 tick)."""
    cur.execute('/* q:league_state */ SELECT madden_league_id, current_season, current_week FROM league_state '
                'WHERE id = 1')
    row = cur.fetchone()
    if not row or row[0] is None:
        raise FeatureError('league_state.madden_league_id is not set (load a save first)')
    return int(row[0]), {'season': int(row[1]), 'tick': max(1, min(TICKS_PER_SEASON, int(row[2] or 1)))}


def _show(cur, league, now):
    out = []
    for feature in FEATURES:
        row = config(cur, league, feature)
        step = next_step(cur, league, feature, now=now)
        out.append({'feature': feature, 'mode': row['mode'], 'version': row['version'],
                    'shadow_since': row['shadow_since'], 'review_ref': row['review_ref'],
                    'report': (row['config'] or {}).get('report_path'), 'next': step['next'],
                    'allowed': step['allowed'], 'why': step['why']})
    return out


def parser():
    ap = argparse.ArgumentParser(prog='python -m personality.features',
                                 description='Personality feature switchboard (PERSONALITY_ACTIVATION_PLAN.md).')
    sub = ap.add_subparsers(dest='command', required=True)

    def add(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument('--dsn', help='database (default DATABASE_URL; madden_2036 and postgres are refused)')
        return p

    add('show', "each feature's mode, version, shadow start and next allowed step")
    p = add('set', "change one feature's mode (D2 order, D3 shadow season)")
    p.add_argument('feature', choices=FEATURES)
    p.add_argument('mode', choices=MODES)
    p.add_argument('--version', required=True)
    p.add_argument('--review', required=True, help="JR's review note")
    p.add_argument('--config', help='JSON file with the feature config')
    p.add_argument('--force', metavar='REASON', help='skip the order and shadow-season rules (recorded)')
    p.add_argument('--set-by', metavar='TEXT',
                   help='who is throwing the switch (default: MU_SET_BY, else MU_AGENT_MODEL; '
                        'required for shadow/active)')
    p = add('history', 'every mode change')
    p.add_argument('--feature', choices=FEATURES)
    p = add('export-clearance', "write a tuning franchise's shadow-season clearance")
    p.add_argument('feature', choices=FEATURES)
    p.add_argument('--label', required=True, help='the tuning save, e.g. CAREER-TUNE-2026a')
    p.add_argument('--out', required=True)
    p.add_argument('--report', help="the feature's shadow report (default config.report_path)")
    p = add('import-clearance', 'import a clearance into this franchise')
    p.add_argument('path')
    p.add_argument('--cleared-by', metavar='TEXT',
                   help='who imported it (default: MU_SET_BY, else MU_AGENT_MODEL; required)')
    p = add('activate-cleared', 'switch on every cleared feature in order (real franchise, before 2026 week 1)')
    p.add_argument('--review', required=True)
    p.add_argument('--set-by', metavar='TEXT',
                   help='who is throwing the switch (default: MU_SET_BY, else MU_AGENT_MODEL; '
                        'required for shadow/active)')
    return ap


def run_cli(args, out=print):
    dsn = _dsn(args)
    conn = connect(dsn)
    try:
        cur = conn.cursor()
        league, now = league_now(cur)
        if args.command == 'show':
            result = {'league_id': league, 'now': now, 'features': _show(cur, league, now)}
        elif args.command == 'history':
            result = history(cur, league, args.feature)
        elif args.command == 'set':
            cfg = None
            if args.config:
                try:
                    cfg = json.loads(Path(args.config).read_text())
                except (OSError, ValueError) as e:
                    raise FeatureError(f'--config: {e}') from None
            result = set_mode(cur, league, args.feature, args.mode, version=args.version, config=cfg,
                              review_ref=args.review, now=now, force_reason=args.force, set_by=args.set_by)
        elif args.command == 'export-clearance':
            result = export_clearance(cur, league, args.feature, source_label=args.label, now=now,
                                      report_path=args.report)
            Path(args.out).write_text(json.dumps(result, indent=1, sort_keys=True, default=str) + '\n')
        elif args.command == 'import-clearance':
            try:
                doc = json.loads(Path(args.path).read_text())
            except (OSError, ValueError) as e:
                raise FeatureError(f'{args.path}: {e}') from None
            result = import_clearance(cur, league, doc, cleared_by=args.cleared_by)
        else:
            result = activate_cleared(cur, league, now=now, review_ref=args.review, set_by=args.set_by)
        if args.command in ('set', 'import-clearance', 'activate-cleared'):
            conn.commit()
        else:
            conn.rollback()
        out(json.dumps(result, indent=1, sort_keys=True, default=str))
        return EXIT_OK
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None, out=print, err=None):
    err = err or (lambda m: print(m, file=sys.stderr))
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return EXIT_INVALID if e.code not in (0, None) else EXIT_OK
    try:
        return run_cli(args, out=out)
    except FeatureError as e:
        err(f'{"refused" if e.code == EXIT_REFUSED else "error"}: {e}')
        return e.code


if __name__ == '__main__':
    sys.exit(main())
