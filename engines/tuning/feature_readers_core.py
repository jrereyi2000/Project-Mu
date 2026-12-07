"""Read-only feature extractors for the five core personality features (P5_FEATURE_REPORTS_PLAN §2.2, U4).

  READERS = {'producers', 'relationships', 'profiles', 'evolution', 'focus_refresh'}
  read(cur, feature, ctx) -> section dict          feature not in READERS -> KeyError

One plain dict per feature (U7 wraps it in its FeatureSection dataclass):

  {"feature", "mode", "version", "shadow_since", "status", "metrics": [metric], "reasons": [str], "sources": [str]}

  metric = {"key", "label", "value", "target", "status", "note"}

Section status: FAIL when a metric FAILs an invariant, INCOMPLETE when required evidence is absent,
otherwise PASS when a check passed and REPORT_ONLY when the section is telemetry only. Nothing passes
silently: absent tables, empty evidence, missing ticks and absent targets all produce either a
"not measured: <reason>" reason or a NOT_MEASURED metric, never a quiet zero.

Every reader is fail-soft: only SELECT statements are issued, and `read` catches any exception into an
INCOMPLETE section naming what could not be read.

`ctx` (from the caller): season (int), mode (the resolved switchboard mode), version, shadow_since, targets
(the loaded data/tuning/feature_targets.json, may be {}), outputs_root (default 'verify_output'). These five
features have no approved external target in P5 (D1-D4 cover the contract and owner families), so `targets`
only loosens the report where a caller has recorded one for `relationships.max_capped_pct` or
`profiles.max_unbound_pct`; every other check is a hard invariant from the owning plan.

Sources, per feature:
  producers      relationship_producer_runs, relationship_roster_observations, relationship_pending_events
  relationships  persona_relationship_events, personality_feature_modes (the reviewed trust config),
                 personality.relationships.project_relationships
  profiles       persona_core_profiles, persona_lifecycle_people, persona_lifecycle_bindings, players, coaches
  evolution      persona_evolution_runs / persona_evolution_candidates, personality_shadow_summaries
                 (feature='evolution'), verify_output/personality_evolution/evolution_<universe>_<season>.md
  focus_refresh  persona_focus_runs / persona_focus, personality_shadow_summaries (feature='focus_refresh'),
                 verify_output/personality_focus/focus_<universe>_<season>.md

Shadow-first order for the two rolled-back features: in `shadow` the personality_shadow_summaries row is
read before the (empty) run tables and before the .md; in `active` the run tables come first and the row and
.md are fallbacks. The .md's counts are used only when neither a run row nor a summary row exists; when a row
exists the .md is read only for the per-persona/kind detail the counts do not carry.

The caller owns the connection and transaction; this module never commits, rolls back or writes.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
from collections import Counter

from engines.relationship_producers.calendar import LAST_GAME_TICK, TICKS_PER_SEASON
from personality import relationship_events as rev
from personality import relationships as rel

PASS, FAIL, REPORT_ONLY, NOT_MEASURED, INCOMPLETE = 'PASS', 'FAIL', 'REPORT_ONLY', 'NOT_MEASURED', 'INCOMPLETE'
METRIC_STATUSES = (PASS, FAIL, REPORT_ONLY, NOT_MEASURED)
DEFAULT_OUTPUTS_ROOT = 'verify_output'
EVOLUTION_DIR = 'personality_evolution'
FOCUS_DIR = 'personality_focus'
TRUST_BEARING = ('meaningful_interaction', 'treatment', 'promise_made', 'promise_resolved', 'repair')
TRUST_QUANTILES = (('min', 0), ('p10', 10), ('median', 50), ('p75', 75), ('p90', 90), ('max', 100))

_EVOLUTION_HEADER = re.compile(
    r'(\d+) (?:changed|would change); (\d+) drawn out, (\d+) blocked, (\d+) superseded, '
    r'of (\d+) candidates for (\d+) people\.')
_FOCUS_HEADER = re.compile(
    r'(\d+) (?:changed|would change); (\d+) kept, (\d+) set by JR and stale \(not replaced\), '
    r'of (\d+) focus rows for (\d+) people\.')
_SLIDER_CHANGE = re.compile(r'^[a-z_]+ [+-]\d+$')
_MD_BLOCKED = re.compile(r'^- \S+ `[^`]+` \S+: (.+)$')


# ------------------------------------------------------------------------------------------ small helpers ---

def _loads(value):
    """A JSONB value as a Python object (psycopg gives dicts; tests and text dumps give JSON strings)."""
    if value is None:
        return {}
    if isinstance(value, (bytes, bytearray)):
        value = value.decode('utf-8', 'replace')
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return {}
    return value


def _dict(value):
    return value if isinstance(value, dict) else {}


def _count(counts, key):
    value = (counts or {}).get(key) if isinstance(counts, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _fetchall(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall() or []


def _fetchone(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()


def _scalar(cur, sql, params=()):
    row = _fetchone(cur, sql, params)
    if not row or row[0] is None:
        return 0
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return 0


def _ready(cur, table):
    row = _fetchone(cur, '/* q:table */ SELECT to_regclass(%s) IS NOT NULL', (table,))
    return bool(row and row[0])


def _season(ctx):
    season = (ctx or {}).get('season')
    if isinstance(season, bool) or not isinstance(season, int):
        raise ValueError('ctx.season must be an integer')
    return season


def _context(ctx):
    out = dict(ctx or {})
    out.setdefault('season', None)
    out.setdefault('mode', 'shadow')
    out.setdefault('version', None)
    out.setdefault('shadow_since', None)
    out.setdefault('targets', {})
    out.setdefault('outputs_root', DEFAULT_OUTPUTS_ROOT)
    return out


def _metric(key, label, value, *, target=None, status=REPORT_ONLY, note=None):
    if status not in METRIC_STATUSES:
        raise ValueError(f'metric {key}: status must be one of {METRIC_STATUSES}')
    return {'key': key, 'label': label, 'value': value, 'target': target, 'status': status, 'note': note}


def _section(feature, ctx, metrics, reasons, sources, *, incomplete=False):
    if any(m['status'] == FAIL for m in metrics):
        status = FAIL
    elif incomplete:
        status = INCOMPLETE
    elif any(m['status'] == PASS for m in metrics):
        status = PASS
    elif metrics and all(m['status'] == NOT_MEASURED for m in metrics):
        status = INCOMPLETE
        reasons.insert(0, 'not measured: every metric is NOT_MEASURED (nothing in this section was checkable)')
    else:
        status = REPORT_ONLY
    return {'feature': feature, 'mode': ctx.get('mode'), 'version': ctx.get('version'),
            'shadow_since': ctx.get('shadow_since'), 'status': status, 'metrics': list(metrics),
            'reasons': list(reasons), 'sources': list(sources)}


def _incomplete(feature, ctx, reason):
    return _section(feature, ctx, [], [f'not measured: {reason}'], [], incomplete=True)


def _not_measured(metrics, reasons, key, label, reason):
    metrics.append(_metric(key, label, None, status=NOT_MEASURED, note=f'not measured: {reason}'))
    reasons.append(f'not measured: {reason}')


def _occurred_season(envelope):
    value = (_dict(envelope).get('occurred_at') or {}).get('season')
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _quantile(values, pct):
    """Linear-interpolation percentile (the numpy default) over a non-empty list, rounded to 6 places."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 6)
    position = (len(ordered) - 1) * pct / 100.0
    lower, upper = math.floor(position), math.ceil(position)
    span = ordered[upper] - ordered[lower]
    return round(ordered[lower] + span * (position - lower), 6)


def _bounded(value, targets, feature, key, *, fmt='{}'):
    """(target text, status) for an optional caller-recorded target {min}/{max}/number, else REPORT_ONLY."""
    node = _dict(_dict(targets).get(feature))
    spec = node.get(key)
    if isinstance(spec, dict):
        low, high = spec.get('min'), spec.get('max')
    elif isinstance(spec, (int, float)) and not isinstance(spec, bool):
        low = high = spec
    else:
        return None, REPORT_ONLY
    problems = []
    if low is not None and value < low:
        problems.append(f'< min {fmt.format(low)}')
    if high is not None and value > high:
        problems.append(f'> max {fmt.format(high)}')
    pieces = []
    if low is not None:
        pieces.append(f'>= {fmt.format(low)}')
    if high is not None:
        pieces.append(f'<= {fmt.format(high)}')
    return ' and '.join(pieces) or 'set by the caller', (FAIL if problems else PASS)


def _describe_reasons(counter):
    return ', '.join(f'{reason}={n}' for reason, n in sorted(counter.items())) or 'none'


# ------------------------------------------------------------------------------------------------ producers ---

def _has_column(cur, table, column):
    row = _fetchone(cur, '/* q:column */ SELECT EXISTS (SELECT 1 FROM pg_attribute '
                         'WHERE attrelid = to_regclass(%s) AND attname = %s AND NOT attisdropped)',
                    (table, column))
    return bool(row and row[0])


def read_producers(cur, ctx):
    """Producer runs and their completeness (P5_FEATURE_REPORTS_PLAN §2.2): tick coverage, FAILED runs,
    summed appended/duplicates/held/rejected/dropped, PENDING and DROPPED events.

    The run's newest row wins per `(tick, stop)`, not per tick: the free-agency waves both tick at 26 and each
    keeps its own receipt, so keeping only the newest run per tick dropped wave 1's counts from the totals
    (audit-cp M-3046 HIGH INFO). Tick coverage stays per tick (a tick ran if any stop did). `stop` is read only
    when the column exists, so a database migrated to `2027_01_28` still reports."""
    season = _season(ctx)
    metrics, reasons, sources = [], [], []
    if not _ready(cur, 'relationship_producer_runs'):
        return _incomplete('producers', ctx,
                          'relationship_producer_runs is missing (migration 2027_01_28 not applied)')
    sources.append('relationship_producer_runs')
    stop_column = 'stop' if _has_column(cur, 'relationship_producer_runs', 'stop') else '1 AS stop'
    rows = _fetchall(cur, f'/* q:producer_runs */ SELECT tick, {stop_column}, status, counts, error, created_at, '
                          f'rules_version FROM relationship_producer_runs WHERE season = %s '
                          f'ORDER BY tick, stop, created_at DESC', (season,))
    if not rows:
        return _section('producers', ctx, [], [f'not measured: no relationship_producer_runs rows for season '
                                               f'{season}'], sources, incomplete=True)
    runs = {}
    for row in rows:                     # the newest run per (tick, stop) wins (a rerun under new rules replaces)
        tick = int(row[0])
        runs.setdefault((tick, int(row[1] or 1)), {'status': row[2], 'counts': _dict(_loads(row[3])), 'error': row[4],
                                                   'rules_version': row[6]})

    obs_ready = _ready(cur, 'relationship_roster_observations')
    obs_ticks = {}
    if obs_ready:
        sources.append('relationship_roster_observations')
        obs_rows = _fetchall(cur, '/* q:observation_ticks */ SELECT tick, COUNT(*) '
                                  'FROM relationship_roster_observations WHERE season = %s '
                                  'GROUP BY tick ORDER BY tick', (season,))
        obs_ticks = {int(r[0]): int(r[1]) for r in obs_rows}
    else:
        _not_measured(metrics, reasons, 'observations', 'Roster observation rows',
                      'relationship_roster_observations is missing')

    run_ticks = {tick for tick, _stop in runs}
    all_ticks = run_ticks | set(obs_ticks)
    max_tick = max(all_ticks)
    expected = set(range(1, max_tick + 1))
    missing_ticks = sorted(expected - run_ticks)
    covered = len(expected & run_ticks)
    metrics.append(_metric(
        'tick_coverage', 'Producer ticks run', f'{covered}/{len(expected)}',
        target=f'every tick 1..{max_tick}', status=(PASS if not missing_ticks else FAIL),
        note=(f'missing ticks: {missing_ticks}' if missing_ticks else f'ticks 1..{max_tick} all ran')))

    failed = sorted({tick for (tick, _stop), run in runs.items() if run['status'] == 'FAILED'})
    errors = [str(run['error'])[:120] for run in runs.values() if run['status'] == 'FAILED' and run['error']]
    metrics.append(_metric('failed_runs', 'FAILED producer runs', len(failed), target='0',
                           status=(PASS if not failed else FAIL),
                           note=(f'FAILED ticks: {failed}' + (f' ({errors[0]})' if errors else '')
                                 if failed else 'no FAILED runs')))

    totals = {key: 0 for key in ('appended', 'duplicates', 'held', 'rejected', 'dropped')}
    for run in runs.values():
        for key in totals:
            value = _count(run['counts'], key)
            if value:
                totals[key] += value
    for key, label in (('appended', 'Events appended'), ('duplicates', 'Duplicate events'),
                       ('held', 'Events held'), ('dropped', 'Events dropped')):
        metrics.append(_metric(key, label, totals[key]))
    metrics.append(_metric('rejected', 'Rejected envelopes', totals['rejected'], target='0',
                           status=(PASS if totals['rejected'] == 0 else FAIL),
                           note=('one rejection is a producer bug or a store refusal' if totals['rejected']
                                 else 'no rejections')))

    if obs_ready:
        required = sorted(tick for tick in run_ticks if tick <= LAST_GAME_TICK)
        missing_obs = [tick for tick in required if not obs_ticks.get(tick)]
        metrics.append(_metric(
            'observation_coverage', 'Run ticks with roster observations',
            f'{len(required) - len(missing_obs)}/{len(required)}', target='every in-season run tick',
            status=(PASS if not missing_obs else FAIL),
            note=(f'missing observations at ticks: {missing_obs}' if missing_obs else 'every run tick observed')))
        metrics.append(_metric('observations', 'Roster observation rows', sum(obs_ticks.values()),
                               note=f'{len(obs_ticks)} ticks'))

    pend_ready = _ready(cur, 'relationship_pending_events')
    if pend_ready:
        sources.append('relationship_pending_events')
        pend_rows = _fetchall(cur, '/* q:pending_events */ SELECT status, reason, COUNT(*) '
                                   'FROM relationship_pending_events '
                                   "WHERE envelope->'occurred_at'->>'season' = %s "
                                   'GROUP BY status, reason ORDER BY status, reason', (str(season),))
        by_status, pending_reasons, dropped_reasons = Counter(), Counter(), Counter()
        for status, reason, n in pend_rows:
            by_status[status] += int(n)
            if status == 'PENDING':
                pending_reasons[reason or 'no reason'] += int(n)
            elif status == 'DROPPED':
                dropped_reasons[reason or 'no reason'] += int(n)
        metrics.append(_metric('pending_events', 'PENDING events (held for identity)', by_status['PENDING'],
                               note=_describe_reasons(pending_reasons)))
        metrics.append(_metric('dropped_events', 'DROPPED events', by_status['DROPPED'],
                               note=_describe_reasons(dropped_reasons)))
    else:
        _not_measured(metrics, reasons, 'pending_events', 'PENDING events',
                      'relationship_pending_events is missing')

    incomplete = not obs_ready or not pend_ready
    if max_tick < LAST_GAME_TICK:
        incomplete = True
        reasons.append(f'not measured: producer runs stop at tick {max_tick} of {LAST_GAME_TICK} in season '
                       f'{season} (the season is not through its last game)')
    if max_tick >= LAST_GAME_TICK and max_tick < TICKS_PER_SEASON:
        metrics.append(_metric('offseason_ticks', 'Offseason ticks run (24-32)', max_tick - LAST_GAME_TICK,
                               note=f'season ran to tick {max_tick} of {TICKS_PER_SEASON}'))
    return _section('producers', ctx, metrics, reasons, sources, incomplete=incomplete)


# -------------------------------------------------------------------------------------------- relationships ---

def _relationship_policy(cur, ctx, mode, available):
    """(validated policy | None, reason | None) from the switchboard's reviewed relationships config."""
    if not available:
        return None, 'personality_feature_modes is missing (no reviewed trust config)'
    row = _fetchone(cur, '/* q:relationship_config */ SELECT config, version FROM personality_feature_modes '
                         "WHERE feature = 'relationships' ORDER BY set_at DESC NULLS LAST LIMIT 1")
    if row is None:
        return None, 'no personality_feature_modes row for relationships'
    config = _dict(_loads(row[0]))
    from personality import features as pf
    if pf.is_legacy_placeholder(config):
        return None, ("the relationships config is a legacy {'enabled': True} placeholder "
                      "(run python3 -m personality.features set relationships shadow to upgrade)")
    version = ctx.get('version') or row[1]
    policy = {'mode': 'enabled' if mode == 'active' else 'observe',
              'rule_version': version or 'relationships-observation'}
    for key in ('trust', 'attachment', 'reactions'):
        if config.get(key) is not None:
            policy[key] = config[key]
    try:
        return rel.validate_policy(policy), None
    except rel.PolicyError as exc:
        return None, f'the relationships config is not a complete policy ({exc})'


def _project_trusts(envelopes, season_events, season, policy, reasons):
    """(trust values, projected edge count, failure count) from one projection per trust-bearing subject."""
    active = {}
    for envelope in season_events:
        if envelope.get('kind') not in TRUST_BEARING or not isinstance(envelope.get('subject'), dict):
            continue
        active.setdefault((envelope.get('universe_id'), rev.subject_key(envelope['subject'])), envelope['subject'])
    by_universe = {}
    for envelope in envelopes:
        by_universe.setdefault(envelope.get('universe_id'), []).append(envelope)

    values, projected, failed = [], 0, 0
    for (universe, _key), subject in sorted(active.items(), key=lambda item: (str(item[0][0]), item[0][1])):
        events = by_universe.get(universe) or []
        mine = [e for e in events if isinstance(e.get('subject'), dict)
                and rev.same_person(e['subject'], subject)]
        ties = [e['target'] for e in mine
                if e.get('kind') == 'meaningful_interaction' and isinstance(e.get('target'), dict)
                and e['target'].get('kind') == 'person']
        others = [e for e in events
                  if e.get('kind') == 'tenure_window' and isinstance(e.get('subject'), dict)
                  and any(rev.same_person(e['subject'], person) for person in ties)]
        seasons = [(_dict(e.get('occurred_at')).get('season')) for e in mine + others]
        seasons = [s for s in seasons if isinstance(s, int) and not isinstance(s, bool)]
        calendar = {s: TICKS_PER_SEASON for s in range(min(seasons + [season]), season + 1)}
        try:
            state = rel.project_relationships(mine + others, subject=subject,
                                              as_of={'season': season, 'tick': TICKS_PER_SEASON},
                                              known_through=None, policy=policy, calendar=calendar)
        except Exception as exc:                  # noqa: BLE001 - one bad subject must not lose the section
            failed += 1
            if failed == 1:
                reasons.append(f'not measured: projection failed for {rev.subject_key(subject)} '
                               f'({type(exc).__name__}: {exc})')
            continue
        for edge in state.get('edges') or []:
            if edge.get('trust') is not None:
                values.append(float(edge['trust']))
                projected += 1
    return values, projected, failed


def read_relationships(cur, ctx):
    """Season relationship evidence and the projected end-of-season _trust distribution (§2.2)."""
    season = _season(ctx)
    mode = ctx.get('mode') or 'shadow'
    targets = ctx.get('targets') or {}
    metrics, reasons, sources = [], [], []
    if not _ready(cur, 'persona_relationship_events'):
        return _incomplete('relationships', ctx,
                          'persona_relationship_events is missing (migration 2027_01_27 not applied)')
    sources.append('persona_relationship_events')
    rows = _fetchall(cur, '/* q:relationship_events */ SELECT envelope FROM persona_relationship_events '
                          'WHERE occurred_season <= %s '
                          'ORDER BY occurred_season, occurred_tick, head, event_id', (season,))
    envelopes = []
    for row in rows:
        envelope = _loads(row[0])
        if isinstance(envelope, dict) and envelope.get('kind') and isinstance(envelope.get('subject'), dict):
            envelopes.append(envelope)
    if not envelopes:
        return _section('relationships', ctx, [], [f'not measured: no persona_relationship_events rows at or '
                                                   f'before season {season}'], sources, incomplete=True)
    season_events = [e for e in envelopes if _occurred_season(e) == season]
    if not season_events:
        return _section('relationships', ctx, [], [
            f'not measured: no persona_relationship_events rows in season {season} '
            f'({len(envelopes)} earlier events are history only)'], sources, incomplete=True)

    kind_mix = dict(sorted(Counter(e.get('kind') or 'unknown' for e in season_events).items()))
    source_mix = dict(sorted(Counter(e.get('source_kind') or 'unknown' for e in season_events).items()))
    subjects = {rev.subject_key(e['subject']) for e in season_events}
    active = {rev.subject_key(e['subject']) for e in season_events if e.get('kind') in TRUST_BEARING}
    metrics.append(_metric('active_personas', 'Active personas with season events', len(subjects),
                           note=f'{len(active)} with a trust-bearing event'))
    metrics.append(_metric('events', 'Relationship events in the season', len(season_events)))
    metrics.append(_metric('kind_mix', 'Events by kind', kind_mix))
    metrics.append(_metric('source_kind_mix', 'Events by source kind', source_mix))

    try:
        config_ready = _ready(cur, 'personality_feature_modes')
        if config_ready:
            sources.append('personality_feature_modes')
        policy, policy_reason = _relationship_policy(cur, ctx, mode, config_ready)
    except Exception as exc:                      # noqa: BLE001 - a config read failure is a missing signal
        policy, policy_reason = None, f'{type(exc).__name__}: {exc}'
    if policy is None or policy.get('trust') is None:
        reason = policy_reason or ('shadow is evidence-only and needs an active feature config with a '
                                   'complete trust section')
        for key, label in (('trust_quantiles', 'Projected end-of-season _trust quantiles'),
                           ('capped_share', 'Edges capped at +/-cap'),
                           ('positive_share', 'Edges with positive _trust'),
                           ('negative_share', 'Edges with negative _trust')):
            _not_measured(metrics, reasons, key, label, f'no numeric relationships trust policy ({reason})')
    else:
        values, projected, failed = _project_trusts(envelopes, season_events, season, policy, reasons)
        if projected == 0:
            _not_measured(metrics, reasons, 'trust_quantiles', 'Projected end-of-season _trust quantiles',
                          f'no projected edge carries a numeric _trust ({failed} subjects failed)')
        else:
            for key, pct in TRUST_QUANTILES:
                metrics.append(_metric(f'trust_{key}', f'Projected _trust {key}', _quantile(values, pct),
                                       note=f'{len(values)} projected edges'))
            cap = float(policy['trust']['cap'])
            capped = sum(1 for value in values if abs(abs(value) - cap) <= 1e-9)
            capped_pct = round(100.0 * capped / len(values), 1)
            target, status = _bounded(capped_pct, targets, 'relationships', 'max_capped_pct', fmt='{}%')
            metrics.append(_metric('capped_share', 'Edges capped at +/-cap (%)', capped_pct,
                                   target=target, status=status,
                                   note=f'cap {cap}; {capped} of {len(values)} edges at a cap'))
            positive = sum(1 for value in values if value > 0)
            negative = sum(1 for value in values if value < 0)
            metrics.append(_metric('positive_share', 'Edges with positive _trust (%)',
                                   round(100.0 * positive / len(values), 1)))
            metrics.append(_metric('negative_share', 'Edges with negative _trust (%)',
                                   round(100.0 * negative / len(values), 1)))
            metrics.append(_metric('trust_edges', 'Projected edges with numeric _trust', len(values),
                                   note=f'{failed} of {failed + len(active)} subjects failed to project'))
    return _section('relationships', ctx, metrics, reasons, sources)


# ------------------------------------------------------------------------------------------------- profiles ---

def read_profiles(cur, ctx):
    """Seeded core profiles, lifecycle coverage and the unbound-roster share (§2.2)."""
    targets = ctx.get('targets') or {}
    metrics, reasons, sources = [], [], []
    required = ('persona_core_profiles', 'persona_lifecycle_people', 'persona_lifecycle_bindings',
                'players', 'coaches')
    for table in required:
        if not _ready(cur, table):
            return _section('profiles', ctx, [], [f'not measured: {table} is missing'], sources, incomplete=True)
        sources.append(table)

    by_type_rows = _fetchall(cur, '/* q:profile_types */ SELECT persona_type, COUNT(*) '
                                  'FROM persona_core_profiles GROUP BY persona_type ORDER BY persona_type')
    by_type = {str(row[0]): int(row[1]) for row in by_type_rows}
    total = sum(by_type.values())
    if total == 0:
        return _section('profiles', ctx, [], [f'not measured: no persona_core_profiles rows (the lifecycle has '
                                              f'not seeded here)'], sources, incomplete=True)
    metrics.append(_metric('profiles_by_type', 'Seeded core profiles by persona type', by_type,
                           note=f'{total} profiles'))

    trait_rows = _fetchall(cur, "/* q:profile_traits */ SELECT jsonb_array_length(metadata->'traits'), COUNT(*) "
                                'FROM persona_core_profiles GROUP BY 1 ORDER BY 1')
    trait_distribution = {}
    for count, people in trait_rows:
        key = 'unknown' if count is None else str(int(count))
        trait_distribution[key] = int(people)
    metrics.append(_metric('trait_distribution', 'Profiles by trait count', trait_distribution))

    people_rows = _fetchall(cur, '/* q:lifecycle_people */ SELECT role, state, COUNT(*) '
                                 'FROM persona_lifecycle_people GROUP BY role, state ORDER BY role, state')
    lifecycle_people = {f'{row[0]}:{row[1]}': int(row[2]) for row in people_rows}
    metrics.append(_metric('lifecycle_people', 'Lifecycle people by role and state', lifecycle_people))

    players = _scalar(cur, '/* q:roster_players */ SELECT COUNT(*) FROM players')
    bound_players = _scalar(cur, '/* q:bound_players */ SELECT COUNT(*) FROM players p WHERE EXISTS '
                                 "(SELECT 1 FROM persona_lifecycle_bindings b WHERE b.namespace = 'db-player' "
                                 'AND b.external_id = p.id::text AND b.valid_to IS NULL)')
    coaches = _scalar(cur, '/* q:roster_coaches */ SELECT COUNT(*) FROM coaches')
    bound_coaches = _scalar(cur, '/* q:bound_coaches */ SELECT COUNT(*) FROM coaches c WHERE EXISTS '
                                 "(SELECT 1 FROM persona_lifecycle_bindings b WHERE b.namespace = 'db-coach' "
                                 'AND b.external_id = c.id::text AND b.valid_to IS NULL)')
    roster = players + coaches
    unbound = (players - bound_players) + (coaches - bound_coaches)
    metrics.append(_metric('roster_binding', 'Roster rows with a lifecycle binding',
                           {'players': {'roster': players, 'bound': bound_players,
                                        'unbound': players - bound_players},
                            'coaches': {'roster': coaches, 'bound': bound_coaches,
                                        'unbound': coaches - bound_coaches}},
                           note=f'{unbound} of {roster} rows unbound'))
    if roster == 0:
        _not_measured(metrics, reasons, 'unbound_pct', 'Unbound roster share (%)',
                      'players and coaches are both empty (no roster to bind)')
    else:
        unbound_pct = round(100.0 * unbound / roster, 1)
        target, status = _bounded(unbound_pct, targets, 'profiles', 'max_unbound_pct', fmt='{}%')
        metrics.append(_metric('unbound_pct', 'Unbound roster share (%)', unbound_pct,
                               target=target, status=status,
                               note=f'{unbound} of {roster} player/coach rows have no lifecycle binding'))
    return _section('profiles', ctx, metrics, reasons, sources)


# ------------------------------------------------------------------------------------------------ evolution ---

def _find_report(root, subdir, prefix, season):
    pattern = os.path.join(root, subdir, f'{prefix}_*_{season}.md')
    return sorted(glob.glob(pattern))


def _read_text(path):
    try:
        with open(path, 'r') as handle:
            return handle.read()
    except OSError:
        return None


def _md_tables(text):
    """[[cells]] for each contiguous markdown table (a header row, its rule row, then data rows)."""
    tables, rows = [], []
    for line in (text or '').splitlines():
        stripped = line.strip()
        if stripped.startswith('|') and stripped.endswith('|'):
            rows.append([cell.strip() for cell in stripped[1:-1].split('|')])
            continue
        if rows:
            tables.append(rows)
            rows = []
    if rows:
        tables.append(rows)
    return tables


def _classify_change(text):
    value = (text or '').strip()
    if '->' in value:
        return 'trait'
    if value.startswith('add ') or value.startswith('drop '):
        return 'trait'
    if _SLIDER_CHANGE.match(value):
        return 'slider'
    return 'other'


def parse_evolution_report(text):
    """Counts and change detail from evolution_run.render_report's markdown (counts only when no row exists)."""
    header = None
    for line in (text or '').splitlines():
        match = _EVOLUTION_HEADER.search(line)
        if match:
            header = [int(part) for part in match.groups()]
            break
    if header is None:
        raise ValueError('no evolution summary line')
    changed, drawn_out, blocked, superseded, candidates, people = header
    changes, blocked_reasons = [], []
    current = None
    for line in (text or '').splitlines():
        if line.strip().startswith('## '):
            current = line.strip()[3:].strip().lower()
            continue
        if current == 'blocked':
            match = _MD_BLOCKED.match(line.strip())
            if match:
                blocked_reasons.append(match.group(1))
    for table in _md_tables(text):
        if not table or not table[0] or table[0][0].lower() != 'person':
            continue
        for row in table[1:]:
            if len(row) < 3 or set(''.join(row)) <= {'-', ' '}:
                continue
            changes.append({'persona': row[0], 'change': row[2]})
    per_persona = Counter(change['persona'] for change in changes)
    mix = Counter(_classify_change(change['change']) for change in changes)
    return {'counts': {'people': people, 'candidates': candidates, 'drawn_out': drawn_out,
                       'blocked': blocked, 'superseded': superseded, 'changed': changed},
            'changes': changes, 'mix': dict(sorted(mix.items())), 'blocked_reasons': blocked_reasons,
            'max_changes_per_persona': (max(per_persona.values()) if per_persona else 0)}


def _evolution_detail_from_rows(candidates):
    per_persona, mix, blocked = Counter(), Counter(), Counter()
    for row in candidates:
        persona_type, persona_id, status, _source, _rule, change, reason = row[:7]
        change = _dict(_loads(change))
        if status in ('applied', 'reverted'):
            per_persona[(persona_type, persona_id)] += 1
            kind = change.get('kind')
            if kind == 'slider':
                mix['slider'] += 1
            elif change.get('add'):
                mix['trait'] += 1
            elif change.get('remove'):
                mix['trait'] += 1
            else:
                mix['other'] += 1
        if status == 'blocked':
            blocked[reason or 'no reason'] += 1
    return {'max_changes_per_persona': (max(per_persona.values()) if per_persona else 0),
            'mix': dict(sorted(mix.items())), 'blocked_reasons': dict(sorted(blocked.items())),
            'candidates': len(candidates)}


def _summary_row(cur, feature, season):
    rows = _fetchall(cur, '/* q:shadow_summary */ SELECT universe_id, mode, summary, report_path '
                          'FROM personality_shadow_summaries WHERE feature = %s AND season = %s '
                          'ORDER BY universe_id', (feature, season))
    return rows


def read_evolution(cur, ctx):
    """Evolution candidates and their changes (§2.2): DB rows, then the shadow summary row, then the .md."""
    season = _season(ctx)
    mode = ctx.get('mode') or 'shadow'
    metrics, reasons, sources = [], [], []
    db_ready = _ready(cur, 'persona_evolution_runs')
    summary_ready = _ready(cur, 'personality_shadow_summaries')
    order = ('summary', 'db', 'report') if mode == 'shadow' else ('db', 'summary', 'report')

    counts, source, universe, report_path, run_status, candidates, md = None, None, None, None, None, None, None
    for step in order:
        if step == 'db':
            if not db_ready:
                continue
            rows = _fetchall(cur, '/* q:evolution_runs */ SELECT universe_id, rules_version, counts, status, error '
                                  'FROM persona_evolution_runs WHERE season = %s ORDER BY created_at DESC', (season,))
            if not rows:
                continue
            row = rows[0]
            loaded = _loads(row[2])
            if not _dict(loaded):
                reasons.append('not measured: persona_evolution_runs.counts is empty for the newest run')
                continue
            counts, universe, run_status = _dict(loaded), row[0], row[3]
            source = 'persona_evolution_runs'
            sources.append('persona_evolution_runs')
            if _ready(cur, 'persona_evolution_candidates'):
                sources.append('persona_evolution_candidates')
                candidates = _fetchall(cur, '/* q:evolution_candidates */ SELECT persona_type, persona_id, status, '
                                            'source, rule_id, change, reason '
                                            'FROM persona_evolution_candidates '
                                            'WHERE universe_id = %s AND season = %s '
                                            'ORDER BY persona_type, persona_id, rule_id', (universe, season))
            break
        if step == 'summary':
            if not summary_ready:
                continue
            rows = _summary_row(cur, 'evolution', season)
            if not rows:
                continue
            if len(rows) > 1:
                return _incomplete('evolution', ctx,
                                   f'{len(rows)} universes have an evolution summary row for season {season} '
                                   f'({", ".join(str(r[0]) for r in rows)}); refusing to pick one')
            loaded = _loads(rows[0][2])
            if not _dict(loaded):
                reasons.append('not measured: personality_shadow_summaries.summary is empty for '
                               f'evolution season {season}')
                continue
            # `watch_save` stores {"status", "counts"} (P5 §2.2a keeps the counts flat in spirit); a row written
            # with the counts at the top level is still readable, so unwrap both shapes (audit F2).
            counts, universe, report_path = _dict(loaded), rows[0][0], rows[0][3]
            nested = _dict(counts.get('counts'))
            if nested:
                counts = nested
            source = 'personality_shadow_summaries'
            sources.append('personality_shadow_summaries')
            break
        if step == 'report':
            paths = _find_report(ctx['outputs_root'], EVOLUTION_DIR, 'evolution', season)
            if not paths:
                continue
            if len(paths) > 1:
                return _incomplete('evolution', ctx,
                                   f'{len(paths)} evolution reports match season {season} '
                                   f'({", ".join(os.path.basename(p) for p in paths)}); refusing to pick one')
            text = _read_text(paths[0])
            if text is None:
                return _incomplete('evolution', ctx, f'{paths[0]} is not readable')
            try:
                md = parse_evolution_report(text)
            except ValueError as exc:
                return _incomplete('evolution', ctx, f'{paths[0]} could not be parsed ({exc})')
            counts, source, report_path = md['counts'], paths[0], paths[0]
            sources.append(paths[0])
            break

    if counts is None:
        reasons.append(f'not measured: no evolution run row, shadow summary row or .md report for season '
                       f'{season} (under {ctx["outputs_root"]}/{EVOLUTION_DIR})')
        return _section('evolution', ctx, metrics, reasons, sources, incomplete=True)

    if md is None and report_path:
        text = _read_text(report_path)
        if text is not None:
            try:
                md = parse_evolution_report(text)
                if report_path not in sources:
                    sources.append(report_path)
            except ValueError:
                reasons.append(f'not measured: {report_path} could not be parsed for change detail')

    if run_status is not None:
        metrics.append(_metric('run_status', 'Evolution run status', str(run_status),
                               target='APPLIED', status=(PASS if run_status == 'APPLIED' else FAIL),
                               note=(None if run_status == 'APPLIED' else 'a FAILED or PREVIEW run is not a '
                                     'season of applied evolution')))
    people = _count(counts, 'people')
    candidate_count = _count(counts, 'candidates')
    applied = _count(counts, 'applied')
    applied_key = 'applied'
    if applied is None:
        applied, applied_key = _count(counts, 'would_apply'), 'would_apply'
    if applied is None:
        applied, applied_key = _count(counts, 'changed'), 'changed'
    if people is not None:
        metrics.append(_metric('people', 'Personas checked', people))
    if candidate_count is not None:
        metrics.append(_metric('candidates', 'Candidates evaluated', candidate_count))
    if applied is None:
        _not_measured(metrics, reasons, 'applied', 'Candidates applied / would apply',
                      f'{source} carries no "applied", "would_apply" or "changed" count')
    else:
        metrics.append(_metric('applied', 'Candidates applied / would apply', applied,
                               note=f'counts key "{applied_key}"'))
        if candidate_count:
            metrics.append(_metric('apply_rate', 'Share of candidates applied (%)',
                                   round(100.0 * applied / candidate_count, 1)))
    for key, label in (('drawn_out', 'Candidates drawn out'), ('blocked', 'Candidates blocked'),
                       ('superseded', 'Candidates superseded')):
        value = _count(counts, key)
        if value is not None:
            metrics.append(_metric(key, label, value))

    detail = None
    if candidates is not None:
        detail = _evolution_detail_from_rows(candidates)
    elif md is not None:
        detail = {'max_changes_per_persona': md['max_changes_per_persona'], 'mix': md['mix'],
                  'blocked_reasons': dict(Counter(md['blocked_reasons'])), 'candidates': None}
    if detail is None:
        _not_measured(metrics, reasons, 'max_changes_per_persona', 'Max changes per persona',
                      'the summary counts do not carry per-persona changes and no report is readable')
        _not_measured(metrics, reasons, 'change_mix', 'Slider steps vs trait changes',
                      'the summary counts do not carry the change kinds')
        _not_measured(metrics, reasons, 'blocked_reasons', 'Blocked reasons',
                      'the summary counts do not carry blocked reasons')
    else:
        maximum = detail['max_changes_per_persona']
        metrics.append(_metric('max_changes_per_persona', 'Max changes per persona', maximum, target='1',
                               status=(PASS if maximum <= 1 else FAIL),
                               note=(None if maximum <= 1 else 'a persona changed more than once in a season')))
        metrics.append(_metric('change_mix', 'Slider steps vs trait changes', detail['mix']))
        if detail['blocked_reasons']:
            metrics.append(_metric('blocked_reasons', 'Blocked reasons', detail['blocked_reasons']))
        else:
            metrics.append(_metric('blocked_reasons', 'Blocked reasons', {}, note='no blocked candidates'))
    # A season with no applied/would-apply count has no counterfactual evidence, so it is INCOMPLETE, never a
    # telemetry-only REPORT_ONLY that the verdict could read as complete (audit F3).
    return _section('evolution', ctx, metrics, reasons, sources, incomplete=(applied is None))


# --------------------------------------------------------------------------------------------- focus_refresh ---

def parse_focus_report(text):
    """Counts and change detail from focus_run.render_report's markdown (counts only when no row exists)."""
    header = None
    for line in (text or '').splitlines():
        match = _FOCUS_HEADER.search(line)
        if match:
            header = [int(part) for part in match.groups()]
            break
    if header is None:
        raise ValueError('no focus summary line')
    changed, kept, jr_stale, rows, people = header
    slots, by_cause = Counter(), {}
    for table in _md_tables(text):
        if not table or not table[0]:
            continue
        head = [cell.lower() for cell in table[0]]
        if head[0] == 'person' and 'slot' in head:
            index = head.index('slot')
            for row in table[1:]:
                if len(row) > index and set(''.join(row)) - {'-', ' '}:
                    slots[row[index]] += 1
        if head[0] == 'cause' and len(head) > 1 and head[1] == 'count':
            for row in table[1:]:
                if len(row) > 1 and set(''.join(row)) - {'-', ' '}:
                    try:
                        by_cause[row[0]] = int(row[1])
                    except ValueError:
                        continue
    return {'counts': {'people': people, 'rows': rows, 'kept': kept, 'changed': changed, 'jr_stale': jr_stale,
                       'by_cause': by_cause},
            'changed_slots': dict(sorted(slots.items()))}


def read_focus_refresh(cur, ctx):
    """Focus refresh counts and stale causes (§2.2): DB rows, then the shadow summary row, then the .md."""
    season = _season(ctx)
    mode = ctx.get('mode') or 'shadow'
    metrics, reasons, sources = [], [], []
    db_ready = _ready(cur, 'persona_focus_runs')
    summary_ready = _ready(cur, 'personality_shadow_summaries')
    order = ('summary', 'db', 'report') if mode == 'shadow' else ('db', 'summary', 'report')

    counts, source, universe, report_path, run_status, md = None, None, None, None, None, None
    for step in order:
        if step == 'db':
            if not db_ready:
                continue
            rows = _fetchall(cur, '/* q:focus_runs */ SELECT universe_id, rules_version, counts, status, error '
                                  'FROM persona_focus_runs WHERE season = %s ORDER BY created_at DESC', (season,))
            if not rows:
                continue
            loaded = _loads(rows[0][2])
            if not _dict(loaded):
                reasons.append('not measured: persona_focus_runs.counts is empty for the newest run')
                continue
            counts, universe, run_status = _dict(loaded), rows[0][0], rows[0][3]
            source = 'persona_focus_runs'
            sources.append('persona_focus_runs')
            break
        if step == 'summary':
            if not summary_ready:
                continue
            rows = _summary_row(cur, 'focus_refresh', season)
            if not rows:
                continue
            if len(rows) > 1:
                return _incomplete('focus_refresh', ctx,
                                   f'{len(rows)} universes have a focus_refresh summary row for season '
                                   f'{season} ({", ".join(str(r[0]) for r in rows)}); refusing to pick one')
            loaded = _loads(rows[0][2])
            if not _dict(loaded):
                reasons.append('not measured: personality_shadow_summaries.summary is empty for '
                               f'focus_refresh season {season}')
                continue
            # Both shapes: {"status", "counts"} as the writer stores it, or a flat counts object (audit F2).
            counts, universe, report_path = _dict(loaded), rows[0][0], rows[0][3]
            nested = _dict(counts.get('counts'))
            if nested:
                counts = nested
            source = 'personality_shadow_summaries'
            sources.append('personality_shadow_summaries')
            break
        if step == 'report':
            paths = _find_report(ctx['outputs_root'], FOCUS_DIR, 'focus', season)
            if not paths:
                continue
            if len(paths) > 1:
                return _incomplete('focus_refresh', ctx,
                                   f'{len(paths)} focus reports match season {season} '
                                   f'({", ".join(os.path.basename(p) for p in paths)}); refusing to pick one')
            text = _read_text(paths[0])
            if text is None:
                return _incomplete('focus_refresh', ctx, f'{paths[0]} is not readable')
            try:
                md = parse_focus_report(text)
            except ValueError as exc:
                return _incomplete('focus_refresh', ctx, f'{paths[0]} could not be parsed ({exc})')
            counts, source, report_path = md['counts'], paths[0], paths[0]
            sources.append(paths[0])
            break

    if counts is None:
        reasons.append(f'not measured: no focus run row, shadow summary row or .md report for season '
                       f'{season} (under {ctx["outputs_root"]}/{FOCUS_DIR})')
        return _section('focus_refresh', ctx, metrics, reasons, sources, incomplete=True)

    if md is None and report_path:
        text = _read_text(report_path)
        if text is not None:
            try:
                md = parse_focus_report(text)
                if report_path not in sources:
                    sources.append(report_path)
            except ValueError:
                reasons.append(f'not measured: {report_path} could not be parsed for change detail')

    if run_status is not None:
        metrics.append(_metric('run_status', 'Focus refresh run status', str(run_status),
                               target='APPLIED', status=(PASS if run_status == 'APPLIED' else FAIL),
                               note=(None if run_status == 'APPLIED' else 'a FAILED or PREVIEW run is not a '
                                     'season of applied focus')))
    for key, label, count_key in (('checked_personas', 'Personas checked', 'people'),
                                  ('focus_rows', 'Active focus rows read', 'rows'),
                                  ('kept', 'Focus rows kept', 'kept'),
                                  ('jr_stale', 'JR rows stale and kept', 'jr_stale')):
        value = _count(counts, count_key)
        if value is not None:
            metrics.append(_metric(key, label, value))
    refreshed = _count(counts, 'replaced')
    refreshed_key = 'replaced'
    if refreshed is None:
        refreshed, refreshed_key = _count(counts, 'would_replace'), 'would_replace'
    if refreshed is None:
        refreshed, refreshed_key = _count(counts, 'changed'), 'changed'
    if refreshed is None:
        _not_measured(metrics, reasons, 'refreshed', 'Focus rows refreshed',
                      f'{source} carries no "replaced", "would_replace" or "changed" count')
    else:
        metrics.append(_metric('refreshed', 'Focus rows refreshed', refreshed,
                               note=f'counts key "{refreshed_key}"'))

    slots = None
    if source == 'persona_focus_runs' and _ready(cur, 'persona_focus'):
        sources.append('persona_focus')
        slot_rows = _fetchall(cur, '/* q:focus_slots */ SELECT slot, COUNT(*) FROM persona_focus '
                                   "WHERE status = 'active' AND (%s::text IS NULL OR universe_id = %s) "
                                   'GROUP BY slot ORDER BY slot', (universe, universe))
        slots = {str(row[0]): int(row[1]) for row in slot_rows}
    elif md is not None:
        slots = {'changed:' + key: value for key, value in md['changed_slots'].items()}
    if slots is None:
        _not_measured(metrics, reasons, 'slots', 'Want vs fear slot counts',
                      'the summary counts do not carry slot totals and no report is readable')
    elif any(key.startswith('changed:') for key in slots):
        metrics.append(_metric('slots', 'Want vs fear slots among refreshed rows', slots,
                               note='from the .md changes (refreshed rows, not active totals)'))
    else:
        metrics.append(_metric('slots', 'Want vs fear slot counts', slots))

    by_cause = _dict(_loads(counts.get('by_cause')))
    if by_cause:
        total = sum(int(value) for value in by_cause.values() if isinstance(value, (int, float)))
        top = max(sorted(by_cause.items()), key=lambda item: item[1])
        metrics.append(_metric('stale_causes', 'Stale causes', {str(k): int(v) for k, v in sorted(by_cause.items())}))
        metrics.append(_metric('stale_cause_top_share', 'Top stale cause share (%)',
                               (round(100.0 * int(top[1]) / total, 1) if total else None),
                               note=f'top cause "{top[0]}"'))
    else:
        metrics.append(_metric('stale_causes', 'Stale causes', {}, note='no stale causes recorded'))
    # No refreshed/replaced count means the section carries no counterfactual evidence: INCOMPLETE (audit F3).
    return _section('focus_refresh', ctx, metrics, reasons, sources, incomplete=(refreshed is None))


# ----------------------------------------------------------------------------------------------------- entry ---

READERS = {'producers': read_producers, 'relationships': read_relationships, 'profiles': read_profiles,
           'evolution': read_evolution, 'focus_refresh': read_focus_refresh}
FEATURES = tuple(READERS)


def read(cur, feature, ctx):
    """The section for one feature (see the module docstring). An unknown feature raises KeyError; anything
    else a reader raises comes back as an INCOMPLETE section naming what could not be read."""
    reader = READERS[feature]                      # KeyError for an unknown feature, by design
    try:
        context = _context(ctx)
    except Exception:                              # noqa: BLE001 - a malformed ctx must not escape either
        context = _context({})
    try:
        return reader(cur, context)
    except Exception as exc:                       # noqa: BLE001 - read-only, fail-soft by contract
        return _incomplete(feature, context, f'{type(exc).__name__}: {exc}')
