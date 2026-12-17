"""P7-05 seed verification pre-flight — read-only check of a franchise database.

Verifies the six things CLOSE_OUT_CHECKLIST.md P7-05 asks for before the canonical 2026 franchise starts:

  owners     32 team owners            team_owners active in 2026, one per team, matching the 32 approved owner profiles
  coaches    96 coach profiles seated  96 approved coach-profile files all resolve to the 2026 HC/OC/DC seats
  gms        32 GMs                    one open gm_profiles tenure per team + gm_team_seasons for the season
  lifecycle  full player lifecycle     universe registered; every player, coach and coordinator bound and ready
  nfl_history nfl_history 1999-2025    nfl_* tables present, 1999-2025 seasons loaded, history_loads kinds recorded
  features   personality.features all  active (all 20 features in personality_feature_modes for the league)

Every statement is a SELECT and the connection is placed in a read-only transaction; nothing is written.
Usage and the written pre-flight checklist: docs/reference/P7_05_SEED_VERIFICATION.md.

  python3 -m tools.seed_verify --dsn "host=localhost dbname=<franchise_db> user=postgres password=postgres" \
      [--season 2026] [--json] [--out report.json]

Exit codes: 0 every check passes; 1 one or more checks failed; 2 bad request or refused database.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path

from personality import coach_profiles as cp
from personality import features as pf
from personality import owner_profiles as op

SCHEMA = 'mu-seed-verification-v1'
DEFAULT_SEASON = 2026
REFUSED_DATABASES = ('madden', 'madden_2036', 'postgres', 'template0', 'template1')
EXIT_OK, EXIT_FAIL, EXIT_INVALID = 0, 1, 2

OWNER_COUNT = 32
COACH_COUNTS = {'HC': 32, 'OC': 32, 'DC': 32}
GM_COUNT = 32
NFL_FIRST, NFL_LAST = 1999, 2025
NFL_TABLES = ('nfl_players', 'nfl_player_seasons', 'nfl_games', 'nfl_team_seasons', 'nfl_coach_seasons',
              'nfl_awards', 'nfl_draft_picks', 'nfl_player_links', 'nfl_history_loads')
NFL_RANGE_TABLES = ('nfl_player_seasons', 'nfl_games', 'nfl_team_seasons', 'nfl_coach_seasons')
NFL_COUNT_TABLES = ('nfl_players', 'nfl_awards', 'nfl_draft_picks', 'nfl_player_links')
NFL_LOAD_KINDS = ('players', 'stats', 'games', 'teams', 'awards', 'draft', 'link', 'coach_baseline')


# ----------------------------------------------------------------------------------------------- helpers ---

def database_name(dsn):
    """The explicit dbname of a DSN (psycopg conninfo), or None when it names no database.

    Only ``conninfo_to_dict`` is consulted: a URI with no path (``postgresql://u@h``) gives None,
    never a name regex-parsed out of the authority, so libpq cannot pick PGDATABASE or the user
    name for a report run (M-5254 F1).
    """
    try:
        from psycopg.conninfo import conninfo_to_dict
        name = conninfo_to_dict(dsn or '').get('dbname')
        return name or None
    except Exception:  # noqa: BLE001 - an unparsable DSN is refused by the caller
        return None


def connect(dsn):
    """A read-only connection (tests replace this with a fake)."""
    import psycopg
    conn = psycopg.connect(dsn)
    conn.read_only = True
    return conn


def _check(name, ok, expected, actual, detail=None):
    out = {'name': name, 'ok': bool(ok), 'expected': expected, 'actual': actual}
    if detail is not None:
        out['detail'] = detail
    return out


def _section(sid, title, checks, **detail):
    out = {'id': sid, 'title': title, 'ok': all(c['ok'] for c in checks), 'checks': checks}
    if detail:
        out['detail'] = detail
    return out


def _compact(value):
    text = json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= 240 else text[:237] + '...'


def _teams(cur):
    cur.execute('/* sv:teams */ SELECT abbreviation FROM teams ORDER BY abbreviation')
    return sorted(str(r[0]).strip().upper() for r in cur.fetchall() if r[0] is not None)


def _league_id(cur):
    cur.execute('/* sv:league */ SELECT madden_league_id FROM league_state WHERE id = 1')
    row = cur.fetchone()
    if not row or row[0] is None:
        return None
    return int(row[0])


# ------------------------------------------------------------------------------------------------ checks ---

def check_owners(cur, season, teams, docs):
    """32 team owners: the approved owner profiles and the active `team_owners` rows agree for every team."""
    index = op.owner_index()
    approved = [d for d in docs
                if str(d.get('role', '')).upper() == 'OWNER'
                and (d.get('review') or {}).get('status') in cp.REVIEWED]
    by_team, duplicate_docs = {}, []
    for d in approved:
        team = str(d.get('team', '')).upper()
        if team in by_team:
            duplicate_docs.append(team)
        by_team[team] = d
    missing_profiles = sorted(set(index) - set(by_team))
    extra_profiles = sorted(set(by_team) - set(index))
    name_mismatch = [t for t in sorted(index) if t in by_team and by_team[t].get('name') != index[t]['name']]
    key_mismatch = [t for t in sorted(by_team) if by_team[t].get('key') != f'owner:{t}']
    profiles_ok = (len(approved) == OWNER_COUNT and not duplicate_docs and not missing_profiles
                   and not extra_profiles and not name_mismatch and not key_mismatch)

    cur.execute(
        """/* sv:owners */ SELECT t.abbreviation, o.id, o.owner_name, o.profile_key, o.start_season
           FROM team_owners o JOIN teams t ON t.id = o.team_id
           WHERE o.start_season <= %s AND (o.end_season IS NULL OR o.end_season >= %s)
           ORDER BY t.abbreviation, o.id""", (season, season))
    rows = [(str(r[0]).strip().upper(), r[1], r[2], r[3], r[4]) for r in cur.fetchall()]
    seen, duplicate_rows = {}, []
    for r in rows:
        if r[0] in seen:
            duplicate_rows.append(r[0])
        else:
            seen[r[0]] = r
    missing_rows = sorted(set(teams) - set(seen))
    extra_rows = sorted(set(seen) - set(teams))
    row_mismatch = []
    for team, r in sorted(seen.items()):
        expected_name = (by_team.get(team) or {}).get('name') or (index.get(team) or {}).get('name')
        if r[2] != expected_name or r[3] != f'owner:{team}':
            row_mismatch.append({'team': team, 'owner_name': r[2], 'expected_name': expected_name,
                                 'profile_key': r[3]})
    checks = [
        _check('teams', len(teams) == OWNER_COUNT, f'{OWNER_COUNT} teams', len(teams)),
        _check('owner_profiles', profiles_ok, f'{OWNER_COUNT} approved owner-profile files matching the teams',
               {'approved': len(approved), 'missing': missing_profiles, 'extra': extra_profiles,
                'duplicate_teams': duplicate_docs, 'name_mismatch': name_mismatch,
                'key_mismatch': key_mismatch}),
        _check('active_owner_rows',
               len(rows) == OWNER_COUNT and not duplicate_rows and not missing_rows and not extra_rows,
               f'one active team_owners row per team ({OWNER_COUNT})',
               {'rows': len(rows), 'teams_covered': len(seen), 'missing': missing_rows,
                'duplicate_teams': duplicate_rows, 'extra': extra_rows}),
        _check('owner_names', not row_mismatch, 'rows match the approved profile name and profile_key',
               row_mismatch),
    ]
    return _section('owners', '32 team owners', checks, season=season)


def check_coaches(cur, season, teams, docs):
    """96 coach profiles re-seated to the 2026 staffs: every approved file resolves to a 2026 seat."""
    approved = [d for d in docs if (d.get('review') or {}).get('status') in cp.REVIEWED]
    role_counts = collections.Counter(str(d.get('role', '')).upper() for d in approved)
    seat_docs = collections.Counter((str(d.get('team', '')).upper(), str(d.get('role', '')).upper())
                                    for d in approved)
    duplicate_seats = sorted(f'{t}:{r}' for (t, r), n in seat_docs.items() if n > 1)
    bad_keys = [d.get('key') for d in approved
                if d.get('key') != f"coach:{str(d.get('team', '')).upper()}:{str(d.get('role', '')).upper()}"]
    profiles_ok = (len(approved) == sum(COACH_COUNTS.values())
                   and dict(role_counts) == COACH_COUNTS
                   and not duplicate_seats and not bad_keys)

    cur.execute(
        """/* sv:hc */ SELECT t.abbreviation, c.id, c.coach_name
           FROM coaches c JOIN coach_tenures ct ON ct.coach_id = c.id JOIN teams t ON t.id = ct.team_id
           WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
           ORDER BY c.id""", (season, season))
    hc_rows = [(str(r[0]).strip().upper(), r[1], r[2]) for r in cur.fetchall()]
    cur.execute(
        """/* sv:coords */ SELECT t.abbreviation, co.id, co.coordinator_name, ct.role
           FROM coordinators co JOIN coordinator_tenures ct ON ct.coordinator_id = co.id
           JOIN teams t ON t.id = ct.team_id
           WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
           ORDER BY co.id""", (season, season))
    coord_rows = [(str(r[0]).strip().upper(), r[1], r[2], r[3]) for r in cur.fetchall()]

    hc_map = {(r[0], r[2]): r[1] for r in hc_rows}
    coord_map = {(r[0], r[3], r[2]): r[1] for r in coord_rows}
    resolved = collections.Counter()
    unresolved = []
    for d in approved:
        team = str(d.get('team', '')).upper()
        role = str(d.get('role', '')).upper()
        name = d.get('name')
        ref = d.get('seed_ref') or {}
        if (str(ref.get('team', '')).upper(), str(ref.get('role', '')).upper(), ref.get('name')) != (team, role, name):
            unresolved.append({'key': d.get('key'), 'reason': 'seed_ref disagrees with the profile identity'})
            continue
        hit = hc_map.get((team, name)) if role == 'HC' else coord_map.get((team, role, name))
        if hit is None:
            unresolved.append({'key': d.get('key'), 'team': team, 'role': role, 'name': name,
                               'reason': f'no 2026 {role} seat for {name} at {team}'})
        else:
            resolved[role] += 1

    hc_teams = collections.Counter(r[0] for r in hc_rows)
    hc_ok = (len(hc_rows) == COACH_COUNTS['HC'] and set(hc_teams) == set(teams)
             and all(n == 1 for n in hc_teams.values()))
    oc_rows = [r for r in coord_rows if r[3] == 'OC']
    dc_rows = [r for r in coord_rows if r[3] == 'DC']
    oc_teams = collections.Counter(r[0] for r in oc_rows)
    dc_teams = collections.Counter(r[0] for r in dc_rows)
    coord_ok = (len(oc_rows) == COACH_COUNTS['OC'] and len(dc_rows) == COACH_COUNTS['DC']
                and set(oc_teams) == set(teams) and set(dc_teams) == set(teams)
                and all(n == 1 for n in oc_teams.values()) and all(n == 1 for n in dc_teams.values())
                and len(oc_rows) + len(dc_rows) == len(coord_rows))
    resolved_ok = (len(approved) == sum(COACH_COUNTS.values()) and not unresolved
                   and sum(resolved.values()) == len(approved))
    checks = [
        _check('coach_profiles', profiles_ok, '96 approved coach-profile files (HC 32, OC 32, DC 32)',
               {'approved': len(approved), 'by_role': dict(role_counts), 'duplicate_seats': duplicate_seats,
                'bad_keys': bad_keys}),
        _check('profiles_resolved', resolved_ok, '96/96 profiles resolve to their 2026 staff seats',
               {'resolved': sum(resolved.values()), 'by_role': dict(resolved), 'unresolved': unresolved}),
        _check('head_coaches', hc_ok, '32 head-coach seats, one per team',
               {'rows': len(hc_rows), 'teams_covered': len(hc_teams)}),
        _check('coordinators', coord_ok, '64 coordinator seats (32 OC + 32 DC), one per team and role',
               {'rows': len(coord_rows), 'OC': len(oc_rows), 'DC': len(dc_rows),
                'OC_teams': len(oc_teams), 'DC_teams': len(dc_teams)}),
    ]
    return _section('coaches', '96 coach profiles re-seated to the 2026 staffs', checks, season=season)


def check_gms(cur, season, teams):
    """32 GMs: one open gm_profiles tenure per team, plus matching gm_team_seasons rows for the season."""
    cur.execute(
        """/* sv:gms */ SELECT t.abbreviation, g.id, g.gm_name, g.start_season
           FROM gm_profiles g JOIN teams t ON t.id = g.team_id
           WHERE g.end_season IS NULL ORDER BY t.abbreviation, g.id""")
    rows = [(str(r[0]).strip().upper(), r[1], r[2], r[3]) for r in cur.fetchall()]
    gm_teams = collections.Counter(r[0] for r in rows)
    missing = sorted(set(teams) - set(gm_teams))
    extra = sorted(set(gm_teams) - set(teams))
    duplicate_teams = sorted(t for t, n in gm_teams.items() if n > 1)
    tenures_ok = (len(rows) == GM_COUNT and not missing and not extra and not duplicate_teams)
    cur.execute(
        """/* sv:gm_seasons */ SELECT t.abbreviation, s.gm_id, g.id
           FROM gm_team_seasons s JOIN teams t ON t.id = s.team_id
           LEFT JOIN gm_profiles g ON g.id = s.gm_id AND g.team_id = s.team_id AND g.end_season IS NULL
           WHERE s.season = %s ORDER BY t.abbreviation""", (season,))
    season_rows = [(str(r[0]).strip().upper(), r[1], r[2]) for r in cur.fetchall()]
    season_teams = collections.Counter(r[0] for r in season_rows)
    invalid = [{'team': r[0], 'gm_id': r[1]} for r in season_rows if r[2] is None]
    season_missing = sorted(set(teams) - set(season_teams))
    season_duplicate = sorted(t for t, n in season_teams.items() if n > 1)
    season_ok = (len(season_rows) == GM_COUNT and not invalid and not season_missing
                 and not season_duplicate)
    checks = [
        _check('open_gm_tenures', tenures_ok, f'one open gm_profiles tenure per team ({GM_COUNT})',
               {'rows': len(rows), 'teams_covered': len(gm_teams), 'missing': missing, 'extra': extra,
                'duplicate_teams': duplicate_teams}),
        _check('gm_team_seasons', season_ok,
               f'{GM_COUNT} gm_team_seasons rows for {season} pointing at each team\'s open GM',
               {'rows': len(season_rows), 'teams_covered': len(season_teams), 'missing': season_missing,
                'duplicate_teams': season_duplicate, 'invalid': invalid}),
    ]
    return _section('gms', '32 GMs', checks, season=season)


def check_lifecycle(cur, league_id):
    """Full player lifecycle inventory: the universe is registered and every roster row is bound and ready."""
    cur.execute('/* sv:universes */ SELECT universe_id, league_id FROM persona_lifecycle_universes '
                'ORDER BY universe_id')
    universes = [(str(r[0]), str(r[1])) for r in cur.fetchall()]
    universe_ok = league_id is not None and len(universes) == 1 and universes[0][1] == str(league_id)

    def scalar(sql):
        cur.execute(sql)
        row = cur.fetchone()
        return int(row[0] or 0) if row else 0

    players = scalar('/* sv:players_count */ SELECT COUNT(*) FROM players')
    bound_players = scalar(
        "/* sv:players_bound */ SELECT COUNT(*) FROM players p WHERE EXISTS ("
        "SELECT 1 FROM persona_lifecycle_bindings b WHERE b.namespace = 'db-player' "
        "AND b.external_id = p.id::text AND b.valid_to IS NULL)")
    bound_ready_players = scalar(
        "/* sv:players_bound_ready */ SELECT COUNT(*) FROM players p WHERE EXISTS ("
        "SELECT 1 FROM persona_lifecycle_bindings b JOIN persona_lifecycle_people lp "
        "ON lp.universe_id = b.universe_id AND lp.role = b.role AND lp.source_person_id = b.source_person_id "
        "WHERE b.namespace = 'db-player' AND b.external_id = p.id::text AND b.valid_to IS NULL "
        "AND lp.state = 'ready')")
    coaches = scalar('/* sv:coaches_count */ SELECT COUNT(*) FROM coaches')
    bound_coaches = scalar(
        "/* sv:coaches_bound */ SELECT COUNT(*) FROM coaches c WHERE EXISTS ("
        "SELECT 1 FROM persona_lifecycle_bindings b WHERE b.namespace = 'db-coach' "
        "AND b.external_id = c.id::text AND b.valid_to IS NULL)")
    coordinators = scalar('/* sv:coordinators_count */ SELECT COUNT(*) FROM coordinators')
    bound_coordinators = scalar(
        "/* sv:coordinators_bound */ SELECT COUNT(*) FROM coordinators c WHERE EXISTS ("
        "SELECT 1 FROM persona_lifecycle_bindings b WHERE b.namespace = 'db-coordinator' "
        "AND b.external_id = c.id::text AND b.valid_to IS NULL)")
    cur.execute('/* sv:lifecycle_people */ SELECT role, state, COUNT(*) FROM persona_lifecycle_people '
                'GROUP BY role, state ORDER BY role, state')
    people = {f'{r[0]}:{r[1]}': int(r[2]) for r in cur.fetchall()}
    player_pending = sum(n for k, n in people.items()
                         if k.startswith('player:') and k.split(':', 1)[1] in ('pending', 'quarantined'))
    player_ready = people.get('player:ready', 0)

    checks = [
        _check('universe', universe_ok, f'one persona_lifecycle_universes row for league {league_id}',
               {'universes': universes, 'league_id': league_id}),
        _check('player_bindings', players > 0 and bound_players == players,
               f'{players}/{players} players with an open db-player binding',
               {'players': players, 'bound': bound_players, 'unbound': players - bound_players}),
        _check('player_bindings_ready', players > 0 and bound_ready_players == players,
               f'{players}/{players} bound players on a ready lifecycle person',
               {'players': players, 'bound_ready': bound_ready_players,
                'not_ready': players - bound_ready_players}),
        _check('player_people', player_ready > 0 and player_pending == 0,
               'player lifecycle people ready, none pending or quarantined',
               {'ready': player_ready, 'pending_or_quarantined': player_pending}),
        _check('coach_bindings', coaches > 0 and bound_coaches == coaches,
               f'{coaches}/{coaches} coaches with an open db-coach binding',
               {'coaches': coaches, 'bound': bound_coaches, 'unbound': coaches - bound_coaches}),
        _check('coordinator_bindings', coordinators > 0 and bound_coordinators == coordinators,
               f'{coordinators}/{coordinators} coordinators with an open db-coordinator binding',
               {'coordinators': coordinators, 'bound': bound_coordinators,
                'unbound': coordinators - bound_coordinators}),
    ]
    return _section('lifecycle', 'full player lifecycle inventory', checks, people=people)


def check_history(cur):
    """nfl_history 1999-2025 loaded: tables, season ranges, row counts and recorded load kinds."""
    present = {}
    for table in NFL_TABLES:
        cur.execute('/* sv:nfl_table */ SELECT to_regclass(%s) IS NOT NULL', (table,))
        row = cur.fetchone()
        present[table] = bool(row and row[0])
    missing = [t for t in NFL_TABLES if not present[t]]
    checks = [
        _check('tables', not missing, f'all {len(NFL_TABLES)} nfl_* tables present',
               {'present': sorted(t for t, ok in present.items() if ok), 'missing': missing}),
    ]
    if missing:
        return _section('nfl_history', 'nfl_history 1999-2025 loaded', checks)

    ranges = {}
    for table in NFL_RANGE_TABLES:
        tag = f'nfl_range_{table}'
        cur.execute(f'/* sv:{tag} */ SELECT MIN(season), MAX(season), COUNT(DISTINCT season) FROM {table}')
        lo, hi, distinct = cur.fetchone()
        ranges[table] = {'min': lo, 'max': hi, 'distinct': distinct}
    range_ok = all(r['min'] == NFL_FIRST and r['max'] == NFL_LAST and r['distinct'] == NFL_LAST - NFL_FIRST + 1
                   for r in ranges.values())
    counts = {}
    for table in NFL_COUNT_TABLES:
        tag = f'nfl_count_{table}'
        cur.execute(f'/* sv:{tag} */ SELECT COUNT(*) FROM {table}')
        counts[table] = int(cur.fetchone()[0] or 0)
    cur.execute('/* sv:nfl_loads */ SELECT DISTINCT kind FROM nfl_history_loads')
    kinds = sorted(str(r[0]) for r in cur.fetchall() if r[0] is not None)
    missing_kinds = [k for k in NFL_LOAD_KINDS if k not in kinds]
    counts_ok = all(n > 0 for n in counts.values())
    checks += [
        _check('season_range', range_ok,
               f'{NFL_FIRST}-{NFL_LAST} ({NFL_LAST - NFL_FIRST + 1} distinct seasons) in '
               f'{", ".join(NFL_RANGE_TABLES)}', ranges),
        _check('row_counts', counts_ok, 'positive row counts in ' + ', '.join(NFL_COUNT_TABLES), counts),
        _check('history_loads', not missing_kinds,
               'nfl_history_loads records kinds ' + ', '.join(NFL_LOAD_KINDS),
               {'kinds': kinds, 'missing': missing_kinds}),
    ]
    return _section('nfl_history', 'nfl_history 1999-2025 loaded', checks)


def check_features(cur, league_id):
    """`personality.features show` all active: every one of the 20 features has mode active for the league."""
    cur.execute('/* sv:feature_table */ SELECT to_regclass(%s) IS NOT NULL', ('personality_feature_modes',))
    row = cur.fetchone()
    table_ready = bool(row and row[0])
    modes = {}
    if table_ready and league_id is not None:
        cur.execute('/* sv:feature_modes */ SELECT feature, mode, version FROM personality_feature_modes '
                    'WHERE league_id = %s', (league_id,))
        for feature, mode, version in cur.fetchall():
            if feature in pf.FEATURES:
                modes[feature] = {'mode': mode, 'version': version}
    not_active = [{'feature': f, 'mode': modes.get(f, {}).get('mode', 'off')}
                  for f in pf.FEATURES if modes.get(f, {}).get('mode') != 'active']
    active = [f for f in pf.FEATURES if modes.get(f, {}).get('mode') == 'active']
    checks = [
        _check('switchboard_table', table_ready and league_id is not None,
               'personality_feature_modes present and a league registered',
               {'table': table_ready, 'league_id': league_id}),
        _check('all_active', len(active) == len(pf.FEATURES) and not not_active,
               f'{len(pf.FEATURES)} features active', {'active': len(active), 'not_active': not_active}),
    ]
    return _section('features', 'personality.features all active', checks,
                    modes={f: modes.get(f, {'mode': 'off'}) for f in pf.FEATURES})


# ------------------------------------------------------------------------------------------------- driver ---

def verify(cur, *, season=DEFAULT_SEASON, owner_docs=None, coach_docs=None):
    """Run all six P7-05 checks read-only and return the report dict."""
    season = int(season)
    teams = _teams(cur)
    league_id = _league_id(cur)
    owner_docs = op.load_profiles() if owner_docs is None else owner_docs
    coach_docs = cp.load_profiles() if coach_docs is None else coach_docs
    sections = [
        check_owners(cur, season, teams, owner_docs),
        check_coaches(cur, season, teams, coach_docs),
        check_gms(cur, season, teams),
        check_lifecycle(cur, league_id),
        check_history(cur),
        check_features(cur, league_id),
    ]
    return {
        'schema': SCHEMA,
        'season': season,
        'league_id': league_id,
        'ok': all(s['ok'] for s in sections),
        'sections': sections,
    }


def format_text(report):
    lines = [f"P7-05 seed verification (season {report['season']}, league {report['league_id']}) — "
             f"{'PASS' if report['ok'] else 'FAIL'}"]
    for section in report['sections']:
        lines.append(f"{'PASS' if section['ok'] else 'FAIL'}  {section['id']:<12} {section['title']}")
        for c in section['checks']:
            mark = 'ok  ' if c['ok'] else 'FAIL'
            lines.append(f"  {mark} {c['name']}: expected {c['expected']}; actual {_compact(c['actual'])}")
    return '\n'.join(lines)


def parser():
    ap = argparse.ArgumentParser(
        prog='python3 -m tools.seed_verify',
        description='P7-05 seed verification pre-flight (read-only) for a franchise database.')
    ap.add_argument('--dsn', help='franchise database DSN (default DATABASE_URL); madden/madden_2036/postgres refused')
    ap.add_argument('--season', type=int, default=DEFAULT_SEASON, help=f'staff season to check (default {DEFAULT_SEASON})')
    ap.add_argument('--json', action='store_true', help='print the JSON report instead of the text table')
    ap.add_argument('--out', metavar='PATH', help='also write the JSON report to PATH')
    return ap


def main(argv=None, out=print, err=None):
    err = err or (lambda m: print(m, file=sys.stderr))
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return EXIT_INVALID if e.code not in (0, None) else EXIT_OK
    dsn = args.dsn or os.environ.get('DATABASE_URL')
    if not dsn:
        err('error: no database: pass --dsn or set DATABASE_URL')
        return EXIT_INVALID
    name = database_name(dsn)
    if name is None or name in REFUSED_DATABASES:
        err(f"error: refusing database {name!r} (madden, madden_2036 and postgres are refused)")
        return EXIT_INVALID
    try:
        conn = connect(dsn)
        try:
            cur = conn.cursor()
            report = verify(cur, season=args.season)
            conn.rollback()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - a connection or query failure is a bad request, not a verdict
        err(f'error: {e}')
        return EXIT_INVALID
    report['database'] = name
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + '\n')
    if args.json:
        out(json.dumps(report, indent=1, sort_keys=True, default=str))
    else:
        out(format_text(report))
    return EXIT_OK if report['ok'] else EXIT_FAIL


if __name__ == '__main__':
    sys.exit(main())
