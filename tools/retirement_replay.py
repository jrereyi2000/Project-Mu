"""Replay Madden retirees through LiveFeatures.retirement and verify keep-only or combined P3-03 calibration.

  python3 -m tools.retirement_replay --dsn <dsn> [--season 2026] [--targets PATH]
                                     [--include-active] [--snapshot PATH]
                                     [--pool auto|snapshot|roster_image|db]
                                     [--universes u1,u2,...]
                                     [--max-keep-share 0.10] [--max-mean-shift 1.0]
                                     [--min-combined-retired 180] [--max-combined-retired 260]
                                     [--max-signed-retired 80]
                                     [--json verify_output/retirement_replay.json]

Read-only: connects, replays the season's recorded `feature='retirement'` receipts from `league_office_runs`
through `pipeline.league_office_personality.LiveFeatures.retirement`, compares the baseline vs post-keep
(or combined `native_retired - kept + active_retired` after `step_retirements` guards when `--include-active`
is set, using `--snapshot <pc_save_reader json>` or the decision run's `roster_image`, with `player_seasons`
DB-pool retained only as a labelled secondary report) retirement-age distributions against
`data/tuning/decision_targets.json` (`retirement_age.drafted`).
Refuses `madden_2036` and `postgres` and rolls back on close.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys

from engines import retirement_context as rc
from engines import retirement_policy as rp
from personality import features as pf
from pipeline.league_office import ActiveRetirementGuards, Deps as LeagueOfficeDeps
from pipeline.league_office_personality import LiveFeatures

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = ROOT / 'data' / 'tuning' / 'decision_targets.json'
REFUSED_DBS = ('madden_2036', 'postgres')
EXIT_OK, EXIT_INVALID, EXIT_CAP_FAIL = 0, 2, 4
DEFAULT_MIN_COMBINED_RETIRED = 180
DEFAULT_MAX_COMBINED_RETIRED = 260
DEFAULT_MAX_SIGNED_RETIRED = 80

# Madden 27 save positions -> P3-03 drafted retirement-age groups in decision_targets.json
_MADDEN_GROUP_ALIASES = {
    'HB': 'RB',
    'LT': 'OL', 'LG': 'OL', 'RG': 'OL', 'RT': 'OL',
    'LE': 'DL', 'RE': 'DL', 'LEDG': 'DL', 'REDG': 'DL',
    'LOLB': 'LB', 'ROLB': 'LB', 'MIKE': 'LB', 'SAM': 'LB', 'WILL': 'LB',
}


def load_targets(path=DEFAULT_TARGETS):
    target_path = Path(path)
    if not target_path.exists():
        raise FileNotFoundError(
            f'targets file not found: {target_path} '
            f'(pass --targets or generate with python3 -m engines.tuning.decision_targets)'
        )
    doc = json.loads(target_path.read_text(encoding='utf-8'))
    pos_map = dict(_MADDEN_GROUP_ALIASES)
    for grp, codes in (doc.get('meta') or {}).get('positions', {}).items():
        for code in codes:
            pos_map[str(code).upper()] = grp
    drafted = (doc.get('retirement_age') or {}).get('drafted') or {}
    return pos_map, drafted


def _quantile(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return float(s[0])
    idx = q * (len(s) - 1)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    frac = idx - lo
    return round(float(s[lo] + (s[hi] - s[lo]) * frac), 2)


def _age_stats(ages):
    if not ages:
        return {'n': 0, 'mean': None, 'median': None, 'p25': None, 'p75': None}
    return {
        'n': len(ages),
        'mean': round(float(statistics.mean(ages)), 2),
        'median': round(float(statistics.median(ages)), 2),
        'p25': _quantile(ages, 0.25),
        'p75': _quantile(ages, 0.75),
    }


def _group_for(pos, pos_map):
    key = str(pos or '').upper()
    return pos_map.get(key, key or 'UNKNOWN')


def _int_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ovr_of(player):
    for key in ('overall', 'overall_rating', 'ovr'):
        val = _int_or_none(player.get(key))
        if val is not None:
            return val
    return None


def _pgid_of(player):
    val = _int_or_none(player.get('pgid'))
    if val is not None:
        return val
    return _int_or_none(player.get('madden_pgid'))


def score_combined_pool(
    native_retired,
    active_retired=(),
    *,
    kept=(),
    targets_path=DEFAULT_TARGETS,
    pos_map=None,
    drafted_targets=None,
):
    """Score `(native_retired - kept + active_retired)` per position group against P3-03 `retirement_age.drafted`
    (`mean`, `median`, `p25`, `p75`) without requiring a database connection."""
    if pos_map is None or drafted_targets is None:
        pos_map, drafted_targets = load_targets(targets_path)

    kept_pgids = set()
    kept_unmatched = []
    for k in kept or ():
        if isinstance(k, dict):
            pg = _pgid_of(k)
            if pg is not None:
                kept_pgids.add(pg)
            else:
                kept_unmatched.append((_group_for(k.get('position'), pos_map), _int_or_none(k.get('age'))))
        else:
            pg = _int_or_none(k)
            if pg is not None:
                kept_pgids.add(pg)

    native_by_grp, kept_by_grp, active_by_grp, combined_by_grp = {}, {}, {}, {}
    native_n = kept_n = active_n = 0
    all_native_ages, all_active_ages, all_combined_ages = [], [], []

    for rec in native_retired or ():
        grp = _group_for(rec.get('position'), pos_map)
        age = _int_or_none(rec.get('age'))
        pg = _pgid_of(rec)
        native_n += 1
        if age is not None:
            native_by_grp.setdefault(grp, []).append(age)
            all_native_ages.append(age)
        is_kept = bool(rec.get('kept') or rec.get('keep')) or (pg is not None and pg in kept_pgids)
        if not is_kept and (grp, age) in kept_unmatched:
            kept_unmatched.remove((grp, age))
            is_kept = True
        if is_kept:
            kept_n += 1
            kept_by_grp[grp] = kept_by_grp.get(grp, 0) + 1
        elif age is not None:
            combined_by_grp.setdefault(grp, []).append(age)
            all_combined_ages.append(age)

    for rec in active_retired or ():
        grp = _group_for(rec.get('position'), pos_map)
        age = _int_or_none(rec.get('age'))
        active_n += 1
        if age is not None:
            active_by_grp.setdefault(grp, []).append(age)
            combined_by_grp.setdefault(grp, []).append(age)
            all_active_ages.append(age)
            all_combined_ages.append(age)

    groups = sorted(set(native_by_grp) | set(active_by_grp) | set(combined_by_grp) | set(kept_by_grp))
    by_group = {}
    native_gaps_all, combined_gaps_all = [], []
    improved_groups, worsened_groups = [], []

    for grp in groups:
        n_stats = _age_stats(native_by_grp.get(grp, []))
        a_stats = _age_stats(active_by_grp.get(grp, []))
        c_stats = _age_stats(combined_by_grp.get(grp, []))
        tgt = drafted_targets.get(grp)
        quantiles = {}
        n_gaps, c_gaps = [], []
        for q in ('mean', 'median', 'p25', 'p75'):
            n_val, c_val = n_stats[q], c_stats[q]
            t_val = tgt.get(q) if tgt else None
            n_gap = round(abs(n_val - t_val), 2) if n_val is not None and t_val is not None else None
            c_gap = round(abs(c_val - t_val), 2) if c_val is not None and t_val is not None else None
            delta = round(c_val - t_val, 2) if c_val is not None and t_val is not None else None
            imp = round(n_gap - c_gap, 2) if n_gap is not None and c_gap is not None else None
            if n_gap is not None:
                n_gaps.append(n_gap)
                native_gaps_all.append(n_gap)
            if c_gap is not None:
                c_gaps.append(c_gap)
                combined_gaps_all.append(c_gap)
            quantiles[q] = {
                'native': n_val,
                'combined': c_val,
                'target': t_val,
                'native_gap': n_gap,
                'combined_gap': c_gap,
                'delta_vs_target': delta,
                'improvement': imp,
            }
        native_mae = round(sum(n_gaps) / len(n_gaps), 3) if n_gaps else None
        combined_mae = round(sum(c_gaps) / len(c_gaps), 3) if c_gaps else None
        closer = bool(native_mae is not None and combined_mae is not None and combined_mae < native_mae)
        if native_mae is not None and combined_mae is not None:
            if combined_mae < native_mae:
                improved_groups.append(grp)
            elif combined_mae > native_mae:
                worsened_groups.append(grp)
        by_group[grp] = {
            'native': n_stats,
            'kept': kept_by_grp.get(grp, 0),
            'active_retired': a_stats,
            'combined': c_stats,
            'target': tgt,
            'quantiles': quantiles,
            'native_mae': native_mae,
            'combined_mae': combined_mae,
            'closer_to_target': closer,
        }

    native_mean_abs_error = round(sum(native_gaps_all) / len(native_gaps_all), 3) if native_gaps_all else None
    combined_mean_abs_error = round(sum(combined_gaps_all) / len(combined_gaps_all), 3) if combined_gaps_all else None
    closer_to_target = bool(
        native_mean_abs_error is not None
        and combined_mean_abs_error is not None
        and combined_mean_abs_error < native_mean_abs_error
    )
    combined_n = native_n - kept_n + active_n
    return {
        'native_retired': native_n,
        'kept': kept_n,
        'active_retired': active_n,
        'combined_retired': combined_n,
        'counts': {
            'native_retired': native_n,
            'kept': kept_n,
            'active_retired': active_n,
            'combined_retired': combined_n,
        },
        'overall': {
            'native': _age_stats(all_native_ages),
            'active_retired': _age_stats(all_active_ages),
            'combined': _age_stats(all_combined_ages),
        },
        'by_group': by_group,
        'summary': {
            'groups_scored': sum(1 for v in by_group.values() if v['combined_mae'] is not None),
            'native_mean_abs_error': native_mean_abs_error,
            'combined_mean_abs_error': combined_mean_abs_error,
            'improved_groups': improved_groups,
            'worsened_groups': worsened_groups,
            'closer_to_target': closer_to_target,
        },
    }


def _player_to_context(player, *, universe_id, season):
    pgid = _pgid_of(player) or 0
    pid = _int_or_none(player.get('player_id')) or pgid
    person_key = str(player.get('person_key') or f'pgid:{pgid}')
    ovr = _ovr_of(player)
    emp = player.get('employability')
    if emp is None and ovr is not None:
        lo, hi = rc.EMPLOYABILITY_OVR
        emp = max(0.0, min(1.0, (ovr - lo) / (hi - lo)))
    ability = {'coverage': 'partial', 'employability': emp} if emp is not None else {'coverage': 'unknown'}

    if 'has_contract' in player and player.get('has_contract') is not None:
        opportunity = {
            'coverage': 'complete',
            'has_contract': bool(player['has_contract']),
            'offer_ids': list(player.get('offer_ids') or ()),
            'market_open': bool(player.get('market_open', False)),
        }
    elif player.get('status') in ('Signed', 'PracticeSquad', 'Expiring'):
        opportunity = {'coverage': 'complete', 'has_contract': True, 'offer_ids': [], 'market_open': False}
    elif player.get('status') == 'FreeAgent':
        opportunity = {'coverage': 'complete', 'has_contract': False, 'offer_ids': [],
                       'market_open': bool(player.get('market_open', False))}
    else:
        opportunity = {'coverage': 'unknown'}

    return rp.RetirementContext(
        universe_id=str(universe_id),
        person_key=person_key,
        player_id=int(pid),
        pgid=int(pgid),
        earned_season=int(season),
        decision_season=int(season),
        age=_int_or_none(player.get('age')),
        position=str(player.get('position') or ''),
        ability=ability,
        health=dict(player['health']) if isinstance(player.get('health'), dict) else {'coverage': 'unknown'},
        opportunity=opportunity,
        career=dict(player['career']) if isinstance(player.get('career'), dict) else {},
        earnings=dict(player['earnings']) if isinstance(player.get('earnings'), dict) else {
            'coverage': 'unknown', 'secure': None
        },
        goals=tuple(player.get('goals') or ()),
        attachment=dict(player['attachment']) if isinstance(player.get('attachment'), dict) else {},
        feature_view=player.get('feature_view'),
        evidence={'coverage': 'partial'},
    )


def _evaluate_and_guard_active(
    candidates,
    *,
    decide_fn,
    guards,
    native_pgids=(),
    pos_map=None,
):
    """Evaluate active candidates with `decide_fn` and filter retire picks through `ActiveRetirementGuards`."""
    active_evaluated = 0
    active_blocked_pgids = []
    raw_picks = []
    guarded_picks = []
    active_skipped = Counter()
    guard_blocked_players = []

    ordered = sorted(candidates or (), key=lambda c: (_pgid_of(c) is None, _pgid_of(c) or 0))
    for cand in ordered:
        status = cand.get('status')
        if status not in ('Signed', 'PracticeSquad', 'FreeAgent', 'Expiring'):
            continue
        pgid = _pgid_of(cand)
        if pgid is not None and pgid in native_pgids:
            continue
        res = decide_fn(cand)
        if res is None:
            active_blocked_pgids.append(pgid)
            continue
        active_evaluated += 1
        if not res.get('retire'):
            continue
        grp = _group_for(cand.get('position'), pos_map) if pos_map is not None else cand.get('group')
        rec = {
            'pgid': pgid,
            'position': cand.get('position'),
            'group': grp,
            'age': _int_or_none(cand.get('age')),
            'overall': _ovr_of(cand),
            'status': status,
            'team_index': _int_or_none(cand.get('team_index')),
            'final_p': round(float(res.get('final_p') or 0.0), 4),
            'draw': round(float(res.get('draw') or 0.0), 4),
        }
        raw_picks.append(rec)
        is_ir = bool((cand.get('injury') or {}).get('injured_reserve') or cand.get('injured_reserve'))
        block_reason = (guards.check(pgid, cand, status=status, team=rec['team_index'], is_ir=is_ir)
                        if guards is not None and pgid is not None else None)
        if block_reason is not None:
            active_skipped[block_reason] += 1
            guard_blocked_players.append({**rec, 'guard_reason': block_reason})
            continue
        if guards is not None and pgid is not None:
            guards.record_retire(pgid, cand, status=status, team=rec['team_index'], is_ir=is_ir)
        guarded_picks.append(rec)

    return (
        active_evaluated,
        active_blocked_pgids,
        raw_picks,
        guarded_picks,
        dict(active_skipped),
        guard_blocked_players,
    )


def _combined_pass_flags(
    scored,
    guarded_picks,
    *,
    native_evaluated,
    active_evaluated,
    min_combined_retired,
    max_combined_retired,
    max_signed_retired,
):
    signed_retired = sum(1 for p in guarded_picks if p.get('status') == 'Signed')
    volume_ok = bool(min_combined_retired <= scored['combined_retired'] <= max_combined_retired)
    no_group_worsened = len(scored['summary']['worsened_groups']) == 0
    signed_ok = bool(signed_retired <= max_signed_retired)
    passed = bool(
        native_evaluated > 0
        and active_evaluated > 0
        and scored['summary']['closer_to_target']
        and no_group_worsened
        and signed_ok
        and volume_ok
    )
    return {
        'signed_retired': signed_retired,
        'signed_ok': signed_ok,
        'no_group_worsened': no_group_worsened,
        'worsened_groups': list(scored['summary']['worsened_groups']),
        'volume_ok': volume_ok,
        'pass': passed,
    }


def replay_combined_offline(
    native_players,
    active_players,
    *,
    keep_policy=None,
    active_policy=None,
    universe_id='u-replay',
    season=2026,
    features_enabled=False,
    targets_path=DEFAULT_TARGETS,
    min_combined_retired=DEFAULT_MIN_COMBINED_RETIRED,
    max_combined_retired=DEFAULT_MAX_COMBINED_RETIRED,
    max_signed_retired=DEFAULT_MAX_SIGNED_RETIRED,
    snapshot=None,
    user_team_indexes=(),
    tagged_pgids=(),
    locked_pgids=(),
):
    """Evaluate synthetic/fixture native retirees and active players offline through `ActiveRetirementGuards`
    and score the combined pool against P3-03 `retirement_age.drafted` without a database."""
    keep_pol = keep_policy or rp.calibrated_policy()
    act_pol = active_policy or rp.calibrated_active_policy()
    pos_map, drafted_targets = load_targets(targets_path)

    native_records, kept_players = [], []
    native_evaluated = native_blocked = 0
    native_pgids = set()
    for p in native_players or ():
        pg = _pgid_of(p)
        if pg is not None:
            native_pgids.add(pg)
        ctx = _player_to_context(p, universe_id=universe_id, season=season)
        d = rp.evaluate_annual(ctx, keep_pol, features_enabled=features_enabled, production=not keep_pol.review_only)
        if d.intent == 'BLOCKED_DATA':
            native_blocked += 1
            continue
        native_evaluated += 1
        kept = d.intent == 'AVAILABLE'
        rec = {
            'pgid': pg,
            'position': p.get('position'),
            'age': _int_or_none(p.get('age')),
            'overall': _ovr_of(p),
            'kept': kept,
            'final_p': round(float(d.final_p or 0.0), 4),
            'draw': round(float(d.draw or 0.0), 4),
        }
        native_records.append(rec)
        if kept:
            kept_players.append(rec)

    pool_players = list(snapshot.get('players') or ()) if snapshot is not None else list(active_players or ())
    if snapshot is not None:
        guards = ActiveRetirementGuards.from_snapshot(snapshot, user_team_indexes=user_team_indexes)
    else:
        guards = ActiveRetirementGuards(
            pool_players,
            tagged_pgids=tagged_pgids,
            locked_pgids=locked_pgids,
            user_team_indexes=user_team_indexes,
        )

    def _decide_offline(cand):
        ctx = _player_to_context(cand, universe_id=universe_id, season=season)
        d = rp.evaluate_active_retirement(
            ctx, act_pol, features_enabled=features_enabled, production=not act_pol.review_only,
            native_status=cand.get('status'),
        )
        if d.intent == 'BLOCKED_DATA':
            return None
        return {'retire': d.intent == 'RETIRE_INTENT', 'final_p': d.final_p, 'draw': d.draw}

    (
        active_evaluated,
        active_blocked_pgids,
        raw_picks,
        guarded_picks,
        active_skipped,
        guard_blocked_players,
    ) = _evaluate_and_guard_active(
        pool_players,
        decide_fn=_decide_offline,
        guards=guards,
        native_pgids=native_pgids,
        pos_map=pos_map,
    )

    scored = score_combined_pool(native_records, guarded_picks, pos_map=pos_map, drafted_targets=drafted_targets)
    flags = _combined_pass_flags(
        scored,
        guarded_picks,
        native_evaluated=native_evaluated,
        active_evaluated=active_evaluated,
        min_combined_retired=min_combined_retired,
        max_combined_retired=max_combined_retired,
        max_signed_retired=max_signed_retired,
    )
    return {
        **scored,
        'season': int(season),
        'include_active': True,
        'pool_source': 'save_snapshot' if snapshot is not None else 'active_players',
        'keep_policy_version': keep_pol.version,
        'active_policy_version': act_pol.version,
        'native_evaluated': native_evaluated,
        'native_blocked': native_blocked,
        'active_evaluated': active_evaluated,
        'active_blocked': len(active_blocked_pgids),
        'active_retired_raw': len(raw_picks),
        'active_guard_blocked': len(guard_blocked_players),
        'active_skipped': active_skipped,
        'kept_players': kept_players,
        'active_retired_players': guarded_picks,
        'active_guard_blocked_players': guard_blocked_players,
        'combined_thresholds': {
            'min_combined_retired': int(min_combined_retired),
            'max_combined_retired': int(max_combined_retired),
            'max_signed_retired': int(max_signed_retired),
        },
        **flags,
    }


def _parse_baseline(receipt):
    base = receipt.get('baseline')
    base_keep = bool(base[0]) if isinstance(base, (list, tuple)) and base else False
    text = str(base[1]) if isinstance(base, (list, tuple)) and len(base) > 1 else ''
    am = re.search(r'age\s+(\d+)', text)
    om = re.search(r'OVR\s+(\d+)', text)
    return base_keep, (int(am.group(1)) if am else None), (int(om.group(1)) if om else None)


def _pgid_from_what(what):
    text = str(what or '')
    if ':' not in text:
        return None
    try:
        return int(text.rsplit(':', 1)[1])
    except ValueError:
        return None


def _select_receipts(cur, season):
    cur.execute(
        "SELECT id, stage, status, summary->'personality' FROM league_office_runs "
        "WHERE season = %s AND summary->'personality' IS NOT NULL "
        "ORDER BY (status = 'WRITTEN') DESC, id DESC",
        (int(season),),
    )
    for run_id, stage, status, pers in cur.fetchall():
        recs = pers.get('receipts') if isinstance(pers, dict) else pers
        ret = [r for r in (recs or []) if isinstance(r, dict) and r.get('feature') == 'retirement']
        if ret:
            return {'run_id': int(run_id), 'stage': stage, 'status': status}, ret
    return None, []


def _load_active_players(cur, season, native_pgids, active_receipts):
    cur.execute(
        'SELECT p.madden_pgid, ps.position, ps.age, ps.overall_rating, ps.team_id, ps.released_week '
        'FROM player_seasons ps '
        'JOIN players p ON p.id = ps.player_id '
        'WHERE ps.season = %s AND p.madden_pgid IS NOT NULL '
        'ORDER BY p.madden_pgid',
        (int(season),),
    )
    rows = cur.fetchall()
    cur.execute("SELECT to_regclass('player_contracts') IS NOT NULL")
    rc_row = cur.fetchone()
    has_contracts = bool(rc_row and rc_row[0])
    active_contracts = {}
    if has_contracts:
        cur.execute(
            'SELECT p.madden_pgid, c.years_remaining '
            'FROM player_contracts c '
            'JOIN players p ON p.id = c.player_id '
            "WHERE c.season = %s AND c.status = 'ACTIVE' AND p.madden_pgid IS NOT NULL",
            (int(season),),
        )
        for c_pgid, yr in cur.fetchall():
            active_contracts[int(c_pgid)] = int(yr) if yr is not None else 1

    def _status_for(pg, team_id, released_week):
        if team_id is None or released_week is not None:
            return 'FreeAgent', False
        if not has_contracts:
            return 'Signed', True
        if pg not in active_contracts:
            return 'PracticeSquad', True
        if active_contracts[pg] <= 0:
            return 'Expiring', True
        return 'Signed', True

    players = []
    seen = set()
    for pgid, pos, age, ovr, team_id, released_week in rows:
        pg = int(pgid)
        if pg in native_pgids or pg in seen:
            continue
        seen.add(pg)
        status, has_contract = _status_for(pg, team_id, released_week)
        players.append({
            'pgid': pg,
            'position': pos,
            'age': age,
            'overall': ovr,
            'has_contract': has_contract,
            'status': status,
        })
    if players or not active_receipts:
        return players
    for rec in active_receipts:
        pg = _pgid_from_what(rec.get('what'))
        if pg is None or pg in native_pgids or pg in seen:
            continue
        seen.add(pg)
        _, age, ovr = _parse_baseline(rec)
        cur.execute(
            'SELECT ps.position, ps.team_id, ps.released_week FROM player_seasons ps '
            'JOIN players p ON p.id = ps.player_id '
            'WHERE p.madden_pgid = %s AND ps.season = %s',
            (pg, int(season)),
        )
        pr = cur.fetchone()
        pos = pr[0] if pr else None
        if not pr:
            status, has_contract = 'FreeAgent', False
        else:
            status, has_contract = _status_for(pg, pr[1], pr[2])
        players.append({
            'pgid': pg,
            'position': pos,
            'age': age,
            'overall': ovr,
            'has_contract': has_contract,
            'status': status,
        })
    return players


def _load_snapshot_doc(snapshot=None, snapshot_path=None):
    if snapshot is not None:
        return snapshot
    if snapshot_path is None:
        return None
    p = Path(snapshot_path)
    if not p.exists():
        raise FileNotFoundError(f'snapshot file not found: {p}')
    return json.loads(p.read_text(encoding='utf-8'))


def _load_roster_image_pool(cur, season):
    """Build active-pool rows from the season's decision run `roster_image` joined with `player_seasons`."""
    cur.execute(
        "SELECT id, stage, summary->'retirement_window'->'roster_image' "
        "FROM league_office_runs "
        "WHERE season = %s AND status = 'WRITTEN' "
        "AND summary->'retirement_window'->'roster_image' IS NOT NULL "
        "ORDER BY (stage = 'OFFSEASON_START') DESC, "
        "(summary->'retirement_window'->>'role' = 'decision') DESC, id DESC LIMIT 1",
        (int(season),),
    )
    row = cur.fetchone()
    if not row or len(row) != 3 or not isinstance(row[2], dict) or not row[2]:
        return None, None
    run_id, stage, roster_image = int(row[0]), row[1], row[2]
    cur.execute(
        'SELECT p.madden_pgid, ps.position, ps.age, ps.overall_rating '
        'FROM player_seasons ps '
        'JOIN players p ON p.id = ps.player_id '
        'WHERE ps.season = %s AND p.madden_pgid IS NOT NULL',
        (int(season),),
    )
    ps_map = {int(pg): (pos, age, ovr) for pg, pos, age, ovr in cur.fetchall()}
    players = []
    for pg_key, pair in sorted(roster_image.items(), key=lambda kv: int(kv[0])):
        try:
            pg = int(pg_key)
        except (TypeError, ValueError):
            continue
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        status, team_index = pair[0], _int_or_none(pair[1])
        pos, age, ovr = ps_map.get(pg, (None, None, None))
        players.append({
            'pgid': pg,
            'position': pos,
            'age': age,
            'overall': ovr,
            'status': status,
            'team_index': team_index,
            'has_contract': status in ('Signed', 'PracticeSquad', 'Expiring'),
        })
    return players, {'run_id': run_id, 'stage': stage}


def _resolve_user_team_indexes(cur, snapshot=None, user_team_indexes=None):
    if user_team_indexes is not None:
        return frozenset(int(ti) for ti in user_team_indexes if ti is not None)
    if cur is None:
        return frozenset()
    try:
        lo_deps = LeagueOfficeDeps()
        user_ids = lo_deps.user_team_ids(cur) or set()
        if not user_ids:
            return frozenset()
        teams = lo_deps.team_ids(cur, snapshot or {'teams': []})
        return frozenset(int(i) for i, tid in teams.items() if tid in user_ids)
    except Exception:  # noqa: BLE001 - mock/fake cursors without teams table
        return frozenset()


def _active_policy_from_config(cfg, *, version=None, mode='shadow'):
    if isinstance(cfg, dict) and cfg.get('active_policy') is not None:
        policy_dict = dict(cfg['active_policy'])
        if version:
            policy_dict['version'] = version
        elif 'version' not in policy_dict:
            policy_dict['version'] = rp.CALIBRATED_ACTIVE_POLICY_VERSION
        return rp.policy_from_dict(policy_dict)
    if mode == 'active':
        raise ValueError('retirement replay in active mode requires active_policy in switchboard config')
    return rp.calibrated_active_policy(version=version or rp.CALIBRATED_ACTIVE_POLICY_VERSION)


def replay_retirement(
    cur,
    *,
    season=2026,
    mode='shadow',
    use_default_config=True,
    targets_path=DEFAULT_TARGETS,
    max_keep_share=0.10,
    max_mean_shift=1.0,
    seed='retirement-replay',
    include_active=False,
    active_players=None,
    snapshot=None,
    snapshot_path=None,
    pool_mode='auto',
    user_team_indexes=None,
    min_combined_retired=DEFAULT_MIN_COMBINED_RETIRED,
    max_combined_retired=DEFAULT_MAX_COMBINED_RETIRED,
    max_signed_retired=DEFAULT_MAX_SIGNED_RETIRED,
    universes=None,
):
    """Replay recorded Madden retirees through LiveFeatures.retirement and evaluate keep-only distortion or
    (when `include_active=True`) the combined retirement pool after `step_retirements` guards against P3-03
    drafted targets."""
    cur.execute('SELECT madden_league_id FROM league_state WHERE id = 1')
    ls_row = cur.fetchone()
    if not ls_row or ls_row[0] is None:
        raise ValueError('league_state.madden_league_id is not set')
    league_id = int(ls_row[0])

    run_meta, receipts = _select_receipts(cur, season)
    if not receipts:
        raise ValueError(f'no retirement receipts found in league_office_runs for season {season}')

    native_receipts = [r for r in receipts if not str(r.get('what') or '').startswith('active:')]
    active_receipts = [r for r in receipts if str(r.get('what') or '').startswith('active:')]

    sb_row = pf.config(cur, league_id, 'retirement')
    version = sb_row.get('version') or rp.CALIBRATED_POLICY_VERSION
    cfg = sb_row.get('config') or {}
    if use_default_config and (not cfg or pf.is_legacy_placeholder(cfg)):
        cfg = pf.DEFAULT_CONFIGS['retirement']
    row = {'feature': 'retirement', 'mode': mode, 'version': version, 'config': cfg}

    pos_map, drafted_targets = load_targets(targets_path)
    lf = LiveFeatures()

    evaluated, blocked_pgids = 0, []
    kept_players, native_records = [], []
    native_pgids = set()
    flips_vs_baseline = {'retire->keep': 0, 'keep->retire': 0}
    flips_vs_recorded = {'retire->keep': 0, 'keep->retire': 0}
    base_by_grp, after_by_grp = {}, {}
    policy_version = None

    for rec in native_receipts:
        pgid = _pgid_from_what(rec.get('what'))
        if pgid is not None:
            native_pgids.add(pgid)
        base_keep, age, ovr = _parse_baseline(rec)
        cur.execute(
            'SELECT ps.position FROM player_seasons ps '
            'JOIN players p ON p.id = ps.player_id '
            'WHERE p.madden_pgid = %s AND ps.season = %s',
            (pgid, int(season)),
        )
        pr = cur.fetchone()
        pos = pr[0] if pr else None
        player = {'pgid': pgid, 'age': age, 'position': pos, 'overall': ovr}
        res = lf.retirement(cur, league_id, row, mode, player=player, season=int(season), seed=seed)
        if res is None:
            blocked_pgids.append(pgid)
            continue

        evaluated += 1
        decision = res.get('decision') or {}
        policy_version = policy_version or decision.get('policy_version')
        new_keep = bool(res['keep'])
        if new_keep != base_keep:
            flips_vs_baseline['keep->retire' if base_keep else 'retire->keep'] += 1
        rec_adj = rec.get('adjusted') if isinstance(rec.get('adjusted'), dict) else {}
        if 'keep' in rec_adj:
            old_keep = bool(rec_adj['keep'])
            if new_keep != old_keep:
                flips_vs_recorded['keep->retire' if old_keep else 'retire->keep'] += 1

        grp = _group_for(pos, pos_map)
        if age is not None:
            base_by_grp.setdefault(grp, []).append(age)
        native_records.append({'pgid': pgid, 'position': pos, 'age': age, 'overall': ovr, 'kept': new_keep})
        if new_keep:
            kept_players.append({
                'pgid': pgid,
                'position': pos,
                'group': grp,
                'age': age,
                'overall': ovr,
                'final_p': round(float(decision.get('final_p') or 0.0), 4),
                'draw': round(float(decision.get('draw') or 0.0), 4),
            })
        elif age is not None:
            after_by_grp.setdefault(grp, []).append(age)

    by_group = {}
    max_abs_mean_shift = 0.0
    median_moved_further = []
    for grp in sorted(base_by_grp):
        b_stats = _age_stats(base_by_grp[grp])
        a_stats = _age_stats(after_by_grp.get(grp, []))
        mean_shift = (round(a_stats['mean'] - b_stats['mean'], 2)
                      if b_stats['mean'] is not None and a_stats['mean'] is not None else None)
        median_shift = (round(a_stats['median'] - b_stats['median'], 2)
                        if b_stats['median'] is not None and a_stats['median'] is not None else None)
        if mean_shift is not None:
            max_abs_mean_shift = max(max_abs_mean_shift, abs(mean_shift))
        tgt = drafted_targets.get(grp)
        b_gap = round(abs(b_stats['median'] - tgt['median']), 2) if tgt and b_stats['median'] is not None else None
        a_gap = round(abs(a_stats['median'] - tgt['median']), 2) if tgt and a_stats['median'] is not None else None
        further = bool(b_gap is not None and a_gap is not None and a_gap > b_gap)
        if further:
            median_moved_further.append(grp)
        by_group[grp] = {
            'baseline': b_stats,
            'after': a_stats,
            'mean_shift': mean_shift,
            'median_shift': median_shift,
            'target': tgt,
            'baseline_median_gap': b_gap,
            'after_median_gap': a_gap,
            'median_moved_further': further,
        }

    total = len(native_receipts)
    kept_n = len(kept_players)
    keep_share_total = round(kept_n / total, 4) if total else 0.0
    keep_share_evaluated = round(kept_n / evaluated, 4) if evaluated else 0.0
    passed = (
        evaluated > 0
        and keep_share_total <= max_keep_share
        and keep_share_evaluated <= max_keep_share
        and max_abs_mean_shift <= max_mean_shift
        and not median_moved_further
    )
    report = {
        'season': int(season),
        'mode': mode,
        'run': run_meta,
        'switchboard_version': version,
        'policy_version': policy_version,
        'total_receipts': total,
        'evaluated': evaluated,
        'blocked': len(blocked_pgids),
        'blocked_pgids': blocked_pgids,
        'kept': kept_n,
        'retired': evaluated - kept_n,
        'keep_share_total': keep_share_total,
        'keep_share_evaluated': keep_share_evaluated,
        'max_abs_mean_shift': round(max_abs_mean_shift, 2),
        'median_moved_further': median_moved_further,
        'flips_vs_baseline': flips_vs_baseline,
        'flips_vs_recorded': flips_vs_recorded,
        'kept_players': kept_players,
        'by_group': by_group,
        'thresholds': {'max_keep_share': max_keep_share, 'max_mean_shift': max_mean_shift},
        'pass': passed,
    }
    if not include_active:
        return report

    active_policy = _active_policy_from_config(cfg, mode=mode)
    keep_cfg = cfg.get('policy') if isinstance(cfg, dict) and isinstance(cfg.get('policy'), dict) else None
    if keep_cfg is None:
        keep_cfg = rp.policy_to_dict(rp.calibrated_policy())
    active_row = {
        'feature': 'retirement',
        'mode': mode,
        'version': active_policy.version,
        'config': {'policy': dict(keep_cfg), 'active_policy': rp.policy_to_dict(active_policy)},
    }
    snap_doc = _load_snapshot_doc(snapshot=snapshot, snapshot_path=snapshot_path)
    resolved_user_idx = _resolve_user_team_indexes(cur, snapshot=snap_doc, user_team_indexes=user_team_indexes)

    roster_img_meta = None
    if pool_mode == 'snapshot':
        if snap_doc is None:
            raise ValueError('--pool snapshot requires --snapshot')
        pool_source = 'save_snapshot'
        candidates = list(snap_doc.get('players') or ())
        guards = ActiveRetirementGuards.from_snapshot(snap_doc, user_team_indexes=resolved_user_idx)
    elif pool_mode == 'roster_image':
        img_players, roster_img_meta = _load_roster_image_pool(cur, season)
        if not img_players:
            raise ValueError(f'no decision roster_image found in league_office_runs for season {season}')
        pool_source = 'decision_roster_image'
        candidates = img_players
        guards = ActiveRetirementGuards(candidates, user_team_indexes=resolved_user_idx)
    elif pool_mode == 'db':
        pool_source = 'db_player_seasons (secondary)'
        candidates = _load_active_players(cur, season, native_pgids, active_receipts)
        guards = ActiveRetirementGuards(candidates, user_team_indexes=resolved_user_idx)
    elif snap_doc is not None:
        pool_source = 'save_snapshot'
        candidates = list(snap_doc.get('players') or ())
        guards = ActiveRetirementGuards.from_snapshot(snap_doc, user_team_indexes=resolved_user_idx)
    elif active_players is not None:
        pool_source = 'active_players'
        candidates = list(active_players)
        guards = ActiveRetirementGuards(candidates, user_team_indexes=resolved_user_idx)
    else:
        img_players, roster_img_meta = _load_roster_image_pool(cur, season)
        if img_players:
            pool_source = 'decision_roster_image'
            candidates = img_players
            guards = ActiveRetirementGuards(candidates, user_team_indexes=resolved_user_idx)
        else:
            pool_source = 'db_player_seasons (secondary)'
            candidates = _load_active_players(cur, season, native_pgids, active_receipts)
            guards = ActiveRetirementGuards(candidates, user_team_indexes=resolved_user_idx)

    def _decide_live(cand):
        player = {
            'pgid': _pgid_of(cand),
            'age': _int_or_none(cand.get('age')),
            'position': cand.get('position'),
            'overall': _ovr_of(cand),
            'has_contract': cand.get('has_contract'),
            'status': cand.get('status'),
        }
        res = lf.active_retirement(cur, league_id, active_row, mode, player=player, season=int(season), seed=seed)
        if res is None:
            return None
        dec = res.get('decision') or {}
        return {'retire': bool(res['retire']), 'final_p': dec.get('final_p') or 0.0, 'draw': dec.get('draw') or 0.0}

    (
        active_evaluated,
        active_blocked_pgids,
        raw_picks,
        active_retired_players,
        active_skipped,
        guard_blocked_players,
    ) = _evaluate_and_guard_active(
        candidates,
        decide_fn=_decide_live,
        guards=guards,
        native_pgids=native_pgids,
        pos_map=pos_map,
    )

    combined = score_combined_pool(
        native_records, active_retired_players, pos_map=pos_map, drafted_targets=drafted_targets
    )
    flags = _combined_pass_flags(
        combined,
        active_retired_players,
        native_evaluated=evaluated,
        active_evaluated=active_evaluated,
        min_combined_retired=min_combined_retired,
        max_combined_retired=max_combined_retired,
        max_signed_retired=max_signed_retired,
    )

    secondary_db_pool = None
    if pool_source in ('save_snapshot', 'decision_roster_image') and active_players is None:
        db_candidates = _load_active_players(cur, season, native_pgids, active_receipts)
        db_guards = ActiveRetirementGuards(db_candidates, user_team_indexes=resolved_user_idx)
        db_eval, db_blk, db_raw, db_grd, db_skp, _ = _evaluate_and_guard_active(
            db_candidates,
            decide_fn=_decide_live,
            guards=db_guards,
            native_pgids=native_pgids,
            pos_map=pos_map,
        )
        db_comb = score_combined_pool(native_records, db_grd, pos_map=pos_map, drafted_targets=drafted_targets)
        db_flags = _combined_pass_flags(
            db_comb,
            db_grd,
            native_evaluated=evaluated,
            active_evaluated=db_eval,
            min_combined_retired=min_combined_retired,
            max_combined_retired=max_combined_retired,
            max_signed_retired=max_signed_retired,
        )
        secondary_db_pool = {
            'label': 'secondary_db_player_seasons',
            'active_evaluated': db_eval,
            'active_blocked': len(db_blk),
            'active_retired_raw': len(db_raw),
            'active_retired': db_comb['active_retired'],
            'combined_retired': db_comb['combined_retired'],
            'active_skipped': db_skp,
            'native_mean_abs_error': db_comb['summary']['native_mean_abs_error'],
            'combined_mean_abs_error': db_comb['summary']['combined_mean_abs_error'],
            **db_flags,
        }

    universe_spread = None
    if universes:
        spread_rows = []
        keep_pol = rp.policy_from_dict(dict(keep_cfg, version=version))
        for uid in universes:
            u_rep = replay_combined_offline(
                native_records,
                candidates,
                keep_policy=keep_pol,
                active_policy=active_policy,
                universe_id=str(uid),
                season=season,
                targets_path=targets_path,
                min_combined_retired=min_combined_retired,
                max_combined_retired=max_combined_retired,
                max_signed_retired=max_signed_retired,
                snapshot=snap_doc,
                user_team_indexes=resolved_user_idx,
            )
            spread_rows.append({
                'universe_id': str(uid),
                'active_retired_raw': u_rep['active_retired_raw'],
                'active_retired': u_rep['active_retired'],
                'combined_retired': u_rep['combined_retired'],
                'signed_retired': u_rep['signed_retired'],
                'combined_mean_abs_error': u_rep['summary']['combined_mean_abs_error'],
                'worsened_groups': u_rep['worsened_groups'],
                'pass': u_rep['pass'],
            })
        universe_spread = {
            'runs': spread_rows,
            'min_combined': min(r['combined_retired'] for r in spread_rows),
            'max_combined': max(r['combined_retired'] for r in spread_rows),
            'all_pass': all(r['pass'] for r in spread_rows),
        }

    report.update({
        'include_active': True,
        'pool_source': pool_source,
        'roster_image_run': roster_img_meta,
        'active_policy_version': active_policy.version,
        'active_evaluated': active_evaluated,
        'active_blocked': len(active_blocked_pgids),
        'active_blocked_pgids': active_blocked_pgids,
        'active_retired_raw': len(raw_picks),
        'active_guard_blocked': len(guard_blocked_players),
        'active_skipped': active_skipped,
        'native_retired': combined['native_retired'],
        'active_retired': combined['active_retired'],
        'combined_retired': combined['combined_retired'],
        'active_retired_players': active_retired_players,
        'active_guard_blocked_players': guard_blocked_players,
        'combined': combined,
        'secondary_db_pool': secondary_db_pool,
        'universe_spread': universe_spread,
        'combined_thresholds': {
            'min_combined_retired': int(min_combined_retired),
            'max_combined_retired': int(max_combined_retired),
            'max_signed_retired': int(max_signed_retired),
        },
        **flags,
    })
    return report


def _fmt_stat(v):
    return f'{v:5.2f}' if v is not None else '  n/a'


def format_report(report):
    if report.get('include_active'):
        comb = report.get('combined') or report
        bounds = report.get('combined_thresholds') or {
            'min_combined_retired': DEFAULT_MIN_COMBINED_RETIRED,
            'max_combined_retired': DEFAULT_MAX_COMBINED_RETIRED,
            'max_signed_retired': DEFAULT_MAX_SIGNED_RETIRED,
        }
        raw_act = report.get('active_retired_raw', comb['active_retired'])
        guard_blk = report.get('active_guard_blocked', 0)
        skipped = report.get('active_skipped') or {}
        lines = [
            f"Combined retirement replay season={report.get('season')} "
            f"(active_policy={report.get('active_policy_version')}, pool={report.get('pool_source', 'unknown')})",
            f"Counts: native_retired={comb['native_retired']} kept={comb['kept']} "
            f"active_raw={raw_act} guard_blocked={guard_blk} {skipped} "
            f"active_retired={comb['active_retired']} combined_retired={comb['combined_retired']} "
            f"(band {bounds['min_combined_retired']}..{bounds['max_combined_retired']}, "
            f"volume_ok={report.get('volume_ok')})",
            f"Guards & quality: signed_retired={report.get('signed_retired', 0)}<={bounds.get('max_signed_retired', DEFAULT_MAX_SIGNED_RETIRED)} "
            f"(signed_ok={report.get('signed_ok')}), worsened_groups={report.get('worsened_groups', [])} "
            f"(no_group_worsened={report.get('no_group_worsened')})",
            f"P3-03 quantile MAE: native={comb['summary']['native_mean_abs_error']} -> "
            f"combined={comb['summary']['combined_mean_abs_error']} "
            f"-> {'PASS' if report.get('pass') else 'FAIL'}",
            '',
            'Group | Nat n/mean/med       | ActRet | Comb n/mean/med/p25/p75       | P3-03 mean/med/p25/p75       | MAE',
            '------+----------------------+--------+-------------------------------+------------------------------+----------',
        ]
        for grp, row in comb['by_group'].items():
            n_s, a_s, c_s, t = row['native'], row['active_retired'], row['combined'], row['target']
            n_str = f"{n_s['n']:2d}/{_fmt_stat(n_s['mean']).strip()}/{_fmt_stat(n_s['median']).strip()}"
            c_str = (f"{c_s['n']:3d}/{_fmt_stat(c_s['mean']).strip()}/{_fmt_stat(c_s['median']).strip()}/"
                     f"{_fmt_stat(c_s['p25']).strip()}/{_fmt_stat(c_s['p75']).strip()}")
            t_str = (f"{_fmt_stat(t.get('mean')).strip()}/{_fmt_stat(t.get('median')).strip()}/"
                     f"{_fmt_stat(t.get('p25')).strip()}/{_fmt_stat(t.get('p75')).strip()}") if t else 'no target'
            mae_str = (f"{row['native_mae']:.2f}->{row['combined_mae']:.2f}"
                       if row['native_mae'] is not None and row['combined_mae'] is not None else 'n/a')
            lines.append(f"{grp:5s} | {n_str:20s} | {a_s['n']:6d} | {c_str:29s} | {t_str:28s} | {mae_str}")
        sec = report.get('secondary_db_pool')
        if sec:
            lines.append('')
            lines.append(
                f"Secondary report (DB player_seasons pool): active_raw={sec['active_retired_raw']} "
                f"active_retired={sec['active_retired']} combined={sec['combined_retired']} "
                f"signed={sec['signed_retired']} mae={sec['native_mean_abs_error']}->{sec['combined_mean_abs_error']} "
                f"worsened={sec['worsened_groups']} -> {'PASS' if sec['pass'] else 'FAIL'}"
            )
        spread = report.get('universe_spread')
        if spread:
            lines.append('')
            lines.append(f"Universe spread (combined {spread['min_combined']}..{spread['max_combined']}, all_pass={spread['all_pass']}):")
            for r in spread['runs']:
                lines.append(
                    f"  {r['universe_id']}: combined={r['combined_retired']} active={r['active_retired']} "
                    f"signed={r['signed_retired']} mae={r['combined_mean_abs_error']} worsened={r['worsened_groups']} "
                    f"-> {'PASS' if r['pass'] else 'FAIL'}"
                )
        return '\n'.join(lines)

    lines = [
        f"Retirement replay season={report['season']} run=#{report['run']['run_id']} ({report['run']['stage']})",
        f"Policy: switchboard_version={report['switchboard_version']} policy_version={report['policy_version']} mode={report['mode']}",
        f"Counts: total={report['total_receipts']} evaluated={report['evaluated']} blocked={report['blocked']} "
        f"kept={report['kept']} retired={report['retired']} "
        f"keep_share_total={report['keep_share_total']:.4f} keep_share_eval={report['keep_share_evaluated']:.4f}",
        f"Flips vs baseline: {report['flips_vs_baseline']} | Flips vs recorded: {report['flips_vs_recorded']}",
        f"Distortion cap: max_abs_mean_shift={report['max_abs_mean_shift']:.2f} "
        f"(cap {report['thresholds']['max_mean_shift']:.2f}), "
        f"keep_share<={report['thresholds']['max_keep_share']:.2f}, "
        f"median_moved_further={report['median_moved_further']} -> {'PASS' if report['pass'] else 'FAIL'}",
        '',
        'Group | Base n/mean/med      | After n/mean/med     | Shift | P3-03 Target mean/med',
        '------+----------------------+----------------------+-------+----------------------',
    ]
    for grp, row in report['by_group'].items():
        b, a, t = row['baseline'], row['after'], row['target']
        b_str = f"{b['n']:2d} / {b['mean'] or 0:5.2f} / {b['median'] or 0:5.2f}"
        a_str = f"{a['n']:2d} / {a['mean'] or 0:5.2f} / {a['median'] or 0:5.2f}"
        s_str = f"{row['mean_shift']:+5.2f}" if row['mean_shift'] is not None else '  n/a'
        t_str = f"{t['mean']:5.2f} / {t['median']:5.2f}" if t else 'no target'
        lines.append(f"{grp:5s} | {b_str:20s} | {a_str:20s} | {s_str:5s} | {t_str}")
    if report['kept_players']:
        lines.append('')
        lines.append('Kept players:')
        for kp in report['kept_players']:
            lines.append(
                f"  pgid={kp['pgid']} pos={kp['position']} age={kp['age']} ovr={kp['overall']} "
                f"p={kp['final_p']:.4f} draw={kp['draw']:.4f}"
            )
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python3 -m tools.retirement_replay',
                                 description=__doc__.split('\n\n')[0])
    ap.add_argument('--dsn', required=True, help='PostgreSQL DSN (refuses madden_2036 and postgres)')
    ap.add_argument('--season', type=int, default=2026)
    ap.add_argument('--mode', choices=('shadow', 'active'), default='shadow')
    ap.add_argument('--use-stored-config', action='store_true',
                    help='use stored switchboard config as-is instead of upgrading legacy placeholder')
    ap.add_argument('--targets', default=str(DEFAULT_TARGETS))
    ap.add_argument('--include-active', action='store_true',
                    help='evaluate active players through step_retirements guards and score combined pool')
    ap.add_argument('--snapshot', help='pc_save_reader.mjs JSON snapshot for active pool + guards')
    ap.add_argument('--pool', choices=('auto', 'snapshot', 'roster_image', 'db'), default='auto',
                    help='active pool source (auto: --snapshot, else decision roster_image, else secondary DB)')
    ap.add_argument('--universes', help='optional comma-separated universe IDs to report multi-universe spread')
    ap.add_argument('--max-keep-share', type=float, default=0.10)
    ap.add_argument('--max-mean-shift', type=float, default=1.0)
    ap.add_argument('--min-combined-retired', type=int, default=DEFAULT_MIN_COMBINED_RETIRED)
    ap.add_argument('--max-combined-retired', type=int, default=DEFAULT_MAX_COMBINED_RETIRED)
    ap.add_argument('--max-signed-retired', type=int, default=DEFAULT_MAX_SIGNED_RETIRED)
    ap.add_argument('--json', dest='json_out', help='optional JSON report output path')
    args = ap.parse_args(argv)

    db_name = pf.database_name(args.dsn)
    if db_name is None or db_name in REFUSED_DBS:
        print(f'retirement_replay: refusing database {db_name!r}', file=sys.stderr)
        return EXIT_INVALID

    universes = [u.strip() for u in (args.universes or '').split(',') if u.strip()] or None

    import psycopg
    conn = psycopg.connect(args.dsn)
    try:
        cur = conn.cursor()
        report = replay_retirement(
            cur,
            season=args.season,
            mode=args.mode,
            use_default_config=not args.use_stored_config,
            targets_path=args.targets,
            max_keep_share=args.max_keep_share,
            max_mean_shift=args.max_mean_shift,
            include_active=args.include_active,
            snapshot_path=args.snapshot,
            pool_mode=args.pool,
            min_combined_retired=args.min_combined_retired,
            max_combined_retired=args.max_combined_retired,
            max_signed_retired=args.max_signed_retired,
            universes=universes,
        )
    except Exception as exc:  # noqa: BLE001
        print(f'retirement_replay: {exc}', file=sys.stderr)
        return EXIT_INVALID
    finally:
        conn.rollback()
        conn.close()

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(format_report(report))
    return EXIT_OK if report['pass'] else EXIT_CAP_FAIL


if __name__ == '__main__':
    sys.exit(main())
