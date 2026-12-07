"""Replay Madden retirees through LiveFeatures.retirement and verify the P3-05 keep-only distortion cap.

  python3 -m tools.retirement_replay --dsn <dsn> [--season 2026] [--targets PATH]
                                     [--max-keep-share 0.10] [--max-mean-shift 1.0]
                                     [--json verify_output/retirement_replay.json]

Read-only: connects, replays the season's recorded `feature='retirement'` receipts from `league_office_runs`
through `pipeline.league_office_personality.LiveFeatures.retirement`, compares the baseline vs post-keep
retirement-age distributions against `data/tuning/decision_targets.json` (`retirement_age.drafted`), and checks
the keep-only distortion cap (`kept <= 10%`, bounded mean-age shift, no P3-03 median moved further from target).
Refuses `madden_2036` and `postgres` and rolls back on close.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys

from personality import features as pf
from pipeline.league_office_personality import LiveFeatures

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGETS = ROOT / 'data' / 'tuning' / 'decision_targets.json'
REFUSED_DBS = ('madden_2036', 'postgres')
EXIT_OK, EXIT_INVALID, EXIT_CAP_FAIL = 0, 2, 4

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
):
    """Replay recorded Madden retirees through LiveFeatures.retirement and evaluate keep-only distortion."""
    cur.execute('SELECT madden_league_id FROM league_state WHERE id = 1')
    ls_row = cur.fetchone()
    if not ls_row or ls_row[0] is None:
        raise ValueError('league_state.madden_league_id is not set')
    league_id = int(ls_row[0])

    run_meta, receipts = _select_receipts(cur, season)
    if not receipts:
        raise ValueError(f'no retirement receipts found in league_office_runs for season {season}')

    sb_row = pf.config(cur, league_id, 'retirement')
    version = sb_row.get('version') or 'p3-05-calibrated-v1'
    cfg = sb_row.get('config') or {}
    if use_default_config and (not cfg or pf.is_legacy_placeholder(cfg)):
        cfg = pf.DEFAULT_CONFIGS['retirement']
    row = {'feature': 'retirement', 'mode': mode, 'version': version, 'config': cfg}

    pos_map, drafted_targets = load_targets(targets_path)
    lf = LiveFeatures()

    evaluated, blocked_pgids = 0, []
    kept_players = []
    flips_vs_baseline = {'retire->keep': 0, 'keep->retire': 0}
    flips_vs_recorded = {'retire->keep': 0, 'keep->retire': 0}
    base_by_grp, after_by_grp = {}, {}
    policy_version = None

    for rec in receipts:
        pgid = _pgid_from_what(rec.get('what'))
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

        grp = pos_map.get(str(pos or '').upper(), str(pos or 'UNKNOWN').upper())
        if age is not None:
            base_by_grp.setdefault(grp, []).append(age)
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

    total = len(receipts)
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
    return {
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


def format_report(report):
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
    ap.add_argument('--max-keep-share', type=float, default=0.10)
    ap.add_argument('--max-mean-shift', type=float, default=1.0)
    ap.add_argument('--json', dest='json_out', help='optional JSON report output path')
    args = ap.parse_args(argv)

    db_name = pf.database_name(args.dsn)
    if db_name is None or db_name in REFUSED_DBS:
        print(f'retirement_replay: refusing database {db_name!r}', file=sys.stderr)
        return EXIT_INVALID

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
