"""Person lifecycle inventory CLI (docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.6).

Offline (no database import or connection, no model calls; writes only --out):

  python -m tools.personality_inventory preview --snapshot save.json --universe universe.json
        --classifications classifications.json --cutoff cutoff.json [--staff staff.json] [--existing export.json]
        --out manifest.json
  python -m tools.personality_inventory validate --manifest manifest.json [--rehash --out manifest.json]
  python -m tools.personality_inventory compare --before manifest.json --after replay.json [--out diff.json]
  python -m tools.personality_inventory universe --snapshot save.json [--start-season 2026] --out universe.json

Database (an explicit --dsn is required: never DATABASE_URL or the active franchise; refuses madden_2036 and
postgres; personality/lifecycle_store.py is imported only here; --dry-run rolls back):

  python -m tools.personality_inventory export --universe ID --dsn DSN --out export.json
  python -m tools.personality_inventory register --universe universe.json --snapshot save.json --dsn DSN [--dry-run]
  python -m tools.personality_inventory staff --dsn DSN --out staff.json [--coaches|--owners|--gms]
        [--receipts-out receipts.json] [--season 2026] [--universe ID] [--dry-run] [--allow-unresolved]
  python -m tools.personality_inventory owners --dsn DSN [--season 2026] [--dry-run]
  python -m tools.personality_inventory apply --manifest PATH --review PATH --expect-hash HASH --dsn DSN
        [--snapshot save.json] [--dry-run]
  python -m tools.personality_inventory bind-players --manifest PATH --dsn DSN [--dry-run]
  python -m tools.personality_inventory revert --batch ID --expect-after-hash HASH --review PATH --dsn DSN [--dry-run]
  python -m tools.personality_inventory arrivals --dsn DSN [--universe ID] [--season S] [--out report.json]

`arrivals` is the coverage measurement the arrival rule exists for (docs/in_progress/PLAYER_IDENTITY_ARRIVALS_PLAN.md
§2.4): read-only, it lists every rostered player the universe has no identity for, per season, with each missing
player's first season (the season the arrival rule keys on, risk R2), and counts **identified** (`save-pgid`),
**resolvable** (`db-player`) and **unrostered newcomers** (plan D3) separately — they are different questions and
used to differ by about 600 player-seasons (M-3188 M2). It exits 3 while any rostered player is missing, so a
season of missed identity cannot pass silently.

A tuning database takes the reviewed import in four commands: `export` its current state (the preview's
`--existing` input), `preview` a manifest from the same save snapshot and have JR review it, `apply --snapshot`
(the manifest's league, the snapshot it was previewed from and this database's league stamp are re-checked the way
`register` checks them) and `bind-players` (the loaded players' `db-player` ids, which a tuning load never had a
manifest to bind). `bind-players --manifest` takes the reviewed manifest itself: it binds only from that
manifest's own applied batch (its cutoff and universe are read back from the batch, never from the file), so an
unapplied, fabricated or reverted manifest writes nothing. Nothing here generates an identity: a person the
reviewed manifest does not classify stays pending.

Staff (JR 2026-11-19, personality/staff_registry.py) are the same intake for coaches, owners and GMs: `owners`
seeds the 32 `team_owners` rows from OWNERS_DATA (Project Mu's own owner data — never a save), then `staff`
resolves each reviewed profile's `seed_ref` to its database row, writes the `--staff` entries and their
classification receipts, and prints a per-role resolved/unresolved table. It exits 3 when anything is unresolved,
so a half-resolved staff file cannot be shipped silently (`--allow-unresolved` says so on purpose).

Exit codes: 0 valid/applied; 2 invalid input or version; 3 unresolved classification/identity (preview still
writes the reviewable manifest); 4 stale/conflict/schema/profile failure.
"""
import argparse
import json
import sys
from pathlib import Path

from personality import coach_profiles as cp, core, lifecycle as L, owner_profiles as op, staff_registry as SR

REFUSED_DATABASES = ('madden_2036', 'postgres', 'template0', 'template1')
STAFF_ROLES = ('coach', 'owner', 'gm')


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _write(path, value):
    text = json.dumps(value, sort_keys=True, indent=1, ensure_ascii=False) + '\n'
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text, encoding='utf-8')
    else:
        sys.stdout.write(text)


def _summary(manifest):
    return dict(manifest_sha256=manifest['manifest_sha256'], counts=manifest['counts'],
                issues=len(manifest['issues']), unresolved=len(L.unresolved(manifest)))


def cmd_preview(a):
    existing = _load(a.existing) if a.existing else None
    inventory = L.validate_inventory(_load(a.snapshot), _load(a.classifications), universe=_load(a.universe),
                                     cutoff=_load(a.cutoff), staff=_load(a.staff) if a.staff else None,
                                     existing=existing)
    catalogue = core.legacy.load_traits()
    manifest = L.plan_lifecycle(inventory, existing or {}, core_version=core.CORE_VERSION,
                                catalogue_version=core.catalogue_version(catalogue), catalogue=catalogue)
    _write(a.out, manifest)
    print(json.dumps(_summary(manifest), sort_keys=True), file=sys.stderr)
    return L.EXIT_UNRESOLVED if L.unresolved(manifest) else L.EXIT_OK


def cmd_validate(a):
    manifest = _load(a.manifest)
    if a.rehash:
        manifest = L.finalize_manifest(manifest)
        if a.out:
            _write(a.out, manifest)
    result = L.validate_manifest(manifest)
    print(json.dumps(result, sort_keys=True, indent=1))
    return L.EXIT_OK if result['valid'] else L.EXIT_INVALID


def cmd_compare(a):
    diff = L.compare_manifests(_load(a.before), _load(a.after))
    _write(a.out, diff)
    return L.EXIT_OK if diff['same'] else L.EXIT_CONFLICT


def _snapshot_league(snapshot):
    league = (snapshot.get('franchise') or {}).get('league_id')
    if league is None:
        raise L.LifecycleError('snapshot has no franchise.league_id (reader too old)')
    return str(league)


def cmd_universe(a):
    snapshot = _load(a.snapshot)
    _write(a.out, L.new_universe(_snapshot_league(snapshot), L.snapshot_sha256(snapshot), a.start_season))
    return L.EXIT_OK


def _connect(dsn):
    import psycopg                                   # lazy: offline commands never import a driver
    conn = psycopg.connect(dsn, autocommit=False)
    if conn.info.dbname in REFUSED_DATABASES:
        conn.close()
        raise L.LifecycleError(f'refusing database {conn.info.dbname!r}')
    return conn


def _db(a, work):
    from personality import lifecycle_store         # lazy: only database subcommands need the store
    conn = _connect(a.dsn)
    try:
        with conn.cursor() as cur:
            result = work(lifecycle_store, cur)
        if getattr(a, 'dry_run', False):
            conn.rollback()
        else:
            conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return result


def cmd_export(a):
    _write(a.out, _db(a, lambda store, cur: store.export_state(cur, a.universe)))
    return L.EXIT_OK


def cmd_register(a):
    universe, snapshot = _load(a.universe), _load(a.snapshot)
    league = _snapshot_league(snapshot)
    receipt = _db(a, lambda store, cur: store.import_universe(cur, universe, league_id=league,
                                                               snapshot_sha256=L.snapshot_sha256(snapshot)))
    print(json.dumps(dict(receipt, dry_run=a.dry_run), sort_keys=True, indent=1, default=str))
    return L.EXIT_OK


def cmd_apply(a):
    manifest, review = _load(a.manifest), _load(a.review)
    if a.snapshot:
        snapshot = _load(a.snapshot)
        league, fingerprint = _snapshot_league(snapshot), L.snapshot_sha256(snapshot)
        receipt = _db(a, lambda store, cur: store.import_identities(
            cur, manifest, league_id=league, snapshot_sha256=fingerprint, expected_hash=a.expect_hash,
            review_receipt=review))
    else:
        receipt = _db(a, lambda store, cur: store.apply_lifecycle(cur, manifest, expected_hash=a.expect_hash,
                                                                  review_receipt=review))
    print(json.dumps(dict(receipt, dry_run=a.dry_run), sort_keys=True, indent=1, default=str))
    return L.EXIT_OK


def cmd_bind_players(a):
    manifest = _load(a.manifest)
    result = _db(a, lambda store, cur: store.bind_db_players(cur, manifest))
    print(json.dumps(dict(result, dry_run=a.dry_run), sort_keys=True, indent=1, default=str))
    return L.EXIT_OK


def cmd_revert(a):
    review = _load(a.review)
    receipt = _db(a, lambda store, cur: store.revert_batch(cur, a.batch, expected_after_hash=a.expect_after_hash,
                                                            review_receipt=review))
    print(json.dumps(dict(receipt, dry_run=a.dry_run), sort_keys=True, indent=1, default=str))
    return L.EXIT_OK


# ------------------------------------------------------------------------------------ staff intake ---

def _staff_sources(cur, season):
    """Every database row a staff intake resolves against, read once: the team abbreviations, the head coaches and
    coordinators **in place in `season`** (a tenure that started by then and has not ended), each team's active
    owner (KIND: team_owners, which Project Mu maintains — never a save) and the GM tenure rows, plus the
    registered lifecycle universes."""
    season = int(season)
    window = (season, season)
    cur.execute('SELECT id, abbreviation FROM teams')
    teams = {str(abbr).strip().upper(): tid for tid, abbr in cur.fetchall()}
    cur.execute('''SELECT c.id, c.coach_name, t.abbreviation
                   FROM coaches c JOIN coach_tenures ct ON ct.coach_id = c.id JOIN teams t ON t.id = ct.team_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY c.id''', window)
    coaches = {}
    for cid, name, abbr in cur.fetchall():
        coaches.setdefault((str(abbr).strip().upper(), name), cid)
    cur.execute('''SELECT co.id, co.coordinator_name, t.abbreviation, ct.role
                   FROM coordinators co JOIN coordinator_tenures ct ON ct.coordinator_id = co.id
                   JOIN teams t ON t.id = ct.team_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY co.id''', window)
    coordinators = {}
    for cid, name, abbr, role in cur.fetchall():
        coordinators.setdefault((str(abbr).strip().upper(), role, name), cid)
    cur.execute('''SELECT o.id, o.owner_name, t.abbreviation
                   FROM team_owners o JOIN teams t ON t.id = o.team_id
                   WHERE o.start_season <= %s AND (o.end_season IS NULL OR o.end_season >= %s)
                   ORDER BY o.start_season, o.id''', window)
    owners = {}
    for oid, name, abbr in cur.fetchall():
        owners[str(abbr).strip().upper()] = (oid, name)
    cur.execute('''SELECT g.id, g.gm_name, g.bio_source, g.start_season, t.abbreviation
                   FROM gm_profiles g JOIN teams t ON t.id = g.team_id
                   WHERE g.start_season <= %s AND (g.end_season IS NULL OR g.end_season >= %s)
                   ORDER BY g.id''', window)
    gms = [dict(id=r[0], gm_name=r[1], bio_source=r[2], start_season=r[3], team=r[4]) for r in cur.fetchall()]
    cur.execute('SELECT universe_id FROM persona_lifecycle_universes ORDER BY universe_id')
    return dict(season=season, teams=len(teams), coaches=coaches, coordinators=coordinators, owners=owners,
                gms=gms, universes=[str(r[0]) for r in cur.fetchall()])


def _coach_resolve(sources, why):
    """resolve(seed_ref) for a coach profile file: the `coaches` row (HC) or `coordinators` row (OC/DC) in place."""
    season = sources['season']

    def resolve(ref):
        team, role, name = (ref.get('team') or '').upper(), ref.get('role'), ref.get('name')
        if not team or not role or not name:
            return None
        key = f'coach:{team}:{role}'
        if role == 'HC':
            cid = sources['coaches'].get((team, name))
            reason = f'no coaches row for {name} with a head-coach tenure at {team} in {season}'
            namespace = 'db-coach'
        else:
            cid = sources['coordinators'].get((team, role, name))
            reason = f'no coordinators row for {name} as {role} at {team} in {season}'
            namespace = 'db-coordinator'
        if cid is None:
            why[key] = reason
            return None
        return dict(namespace=namespace, external_id=str(cid))
    return resolve


def _owner_resolve(sources, why):
    """resolve(seed_ref) for an owner profile file: the team's active `team_owners` row."""
    season = sources['season']

    def resolve(ref):
        team = (ref.get('team') or '').upper()
        key = f'owner:{team}'
        hit = sources['owners'].get(team)
        if hit is None:
            why[key] = (f'no team_owners row for {team} in {season} '
                        f'(run `personality_inventory owners` to seed the 32 owners from OWNERS_DATA)')
            return None
        owner_id, owner_name = hit
        if ref.get('name') and owner_name != ref['name']:
            why[key] = f'team_owners row {owner_id} names {owner_name}, the reviewed profile names {ref["name"]}'
            return None
        return dict(namespace='db-owner', external_id=str(owner_id))
    return resolve


def _single_universe(universes, explicit=None):
    """The lifecycle universe a staff intake belongs to: `--universe`, or the one the database registers."""
    if explicit:
        return explicit
    if len(universes) == 1:
        return universes[0]
    if not universes:
        raise L.LifecycleError('no personality lifecycle universe is registered in this database '
                               '(register one, or pass --universe)')
    raise L.LifecycleError(f'{len(universes)} universes are registered; pass --universe to choose one')


def _staff_report(wanted, entries, unresolved, why, extra):
    counts = {role: dict(entries=sum(1 for e in entries if e['role'] == role),
                         unresolved=sum(1 for u in unresolved if u['role'] == role)) for role in wanted}
    lines = []
    for role in wanted:
        c = counts[role]
        lines.append(f"staff {role}: {c['entries']} resolved, {c['unresolved']} unresolved")
    for u in unresolved:
        lines.append(f"  UNRESOLVED {u['role']} {u['key']} {u['name']}: {why.get(u['key'], u.get('reason'))}")
    print('\n'.join(lines))
    summary = dict(counts=counts, unresolved=len(unresolved), **extra)
    print(json.dumps(summary, sort_keys=True), file=sys.stderr)
    return summary


def cmd_staff(a):
    if not a.dry_run and not a.out:
        raise L.LifecycleError('--out is required to write the staff file (or pass --dry-run)')
    sources = _db(a, lambda store, cur: _staff_sources(cur, a.season))
    universe = _single_universe(sources['universes'], a.universe)
    wanted = [r for r in STAFF_ROLES if {'coach': a.coaches, 'owner': a.owners, 'gm': a.gms}[r]] or list(STAFF_ROLES)
    coach_docs = cp.load_profiles(a.coach_profiles) if a.coach_profiles else cp.load_profiles()
    owner_docs = op.load_profiles(a.owner_profiles) if a.owner_profiles else op.load_profiles()
    why, entries, unresolved = {}, [], []
    if 'coach' in wanted:
        e, u = SR.coach_entries(coach_docs, universe, _coach_resolve(sources, why))
        entries += e
        unresolved += u
    if 'owner' in wanted:
        e, u = SR.owner_entries(owner_docs, universe, _owner_resolve(sources, why))
        entries += e
        unresolved += u
    if 'gm' in wanted:
        entries += SR.gm_entries(sources['gms'], universe)
    receipts = SR.staff_receipts(coach_docs, owner_docs, universe, effective_at=a.effective_at)
    extra = dict(universe=universe, season=sources['season'], dry_run=bool(a.dry_run), **SR.fingerprint(entries, receipts))
    summary = _staff_report(wanted, entries, unresolved, why, extra)
    if summary['unresolved'] and not a.allow_unresolved:
        print(f"personality_inventory: {summary['unresolved']} staff unresolved, nothing written "
              f"(pass --allow-unresolved to write the file without them)", file=sys.stderr)
        return L.EXIT_UNRESOLVED
    if not a.dry_run:
        _write(a.out, entries)
        if a.receipts_out:
            _write(a.receipts_out, dict(receipts=receipts))
    return L.EXIT_OK


def cmd_owners(a):
    report = _db(a, lambda store, cur: op.ensure_owners(cur, a.season, dry_run=a.dry_run))
    print(json.dumps(report, sort_keys=True, indent=1, default=str))
    return L.EXIT_OK


# -------------------------------------------------------------------------- arrivals measurement ---

def _arrivals_rows(cur, universe, season):
    """Read everything the arrivals report needs in one transaction (read-only: the caller never commits).

    `players` + `player_seasons` are authoritative for who was rostered in a season (`team_id IS NOT NULL`, the
    plan's definition, §2.4) and for a player's first season (`MIN(player_seasons.season)` over **every** row, so
    a first appearance before he was signed still dates him — JR 2026-11-30 D3). `persona_core_aliases` and
    `persona_lifecycle_bindings` are authoritative for who the universe has an identity for: the `save-pgid:`
    namespace in both tables is **identified** (the identity the arrival rule allocates), and the `db-player`
    namespace the save load and `bind-players` write is **resolvable** (what a relationship envelope's subject
    needs), which is how a tuning database's loaded players are already identified. They are not the same set
    (M-3188 M2): a player can be identified and not resolvable. Identity external ids are TEXT, so a pgid
    compares as a string.

    The third set M2 asked for is **unrostered newcomers** (plan D3): players whose first season is `season` and
    who were never on a roster that season, with no identity. The hook allocates them at first appearance, so they
    are coverage too, but they are not a rostered player-season and U3 used to miss them."""
    cur.execute('SELECT universe_id, registration FROM persona_lifecycle_universes ORDER BY universe_id')
    registrations = {str(uid): reg for uid, reg in cur.fetchall()}
    universe_id = _single_universe(sorted(registrations), universe)
    registration = registrations.get(universe_id)
    if not isinstance(registration, dict):
        raise L.LifecycleError(f'universe {universe_id} is not registered in this database')
    namespace = L.pgid_namespace(registration)
    sql = '''SELECT ps.season, ps.player_id, p.player_name, p.full_name, p.madden_pgid,
                    (SELECT MIN(s2.season) FROM player_seasons s2 WHERE s2.player_id = ps.player_id)
             FROM player_seasons ps JOIN players p ON p.id = ps.player_id
             WHERE ps.team_id IS NOT NULL'''
    params = ()
    if season is not None:
        sql += ' AND ps.season = %s'
        params = (int(season),)
    cur.execute(sql + ' ORDER BY ps.season, ps.player_id', params or None)
    rostered = cur.fetchall()
    cur.execute('''SELECT external_id FROM persona_core_aliases
                   WHERE universe_id = %s AND persona_type = 'player' AND namespace = %s''',
                (universe_id, namespace))
    pgids = {str(r[0]) for r in cur.fetchall()}
    cur.execute('''SELECT external_id FROM persona_lifecycle_bindings
                   WHERE universe_id = %s AND role = 'player' AND namespace = %s AND valid_to IS NULL''',
                (universe_id, namespace))
    pgids |= {str(r[0]) for r in cur.fetchall()}
    cur.execute('''SELECT external_id FROM persona_lifecycle_bindings
                   WHERE universe_id = %s AND role = 'player' AND namespace = 'db-player' AND valid_to IS NULL''',
                (universe_id,))
    player_ids = {str(r[0]) for r in cur.fetchall()}
    # Newcomers of the season who were never rostered in it: first season of every player with player_seasons
    # history, kept only where that first season has no rostered row (plan D3; M-3188 M2).
    sql = '''SELECT f.first_season, p.id, p.player_name, p.full_name, p.madden_pgid
             FROM players p
             JOIN (SELECT player_id, MIN(season) AS first_season FROM player_seasons GROUP BY player_id) f
               ON f.player_id = p.id
             WHERE NOT EXISTS (SELECT 1 FROM player_seasons ps WHERE ps.player_id = p.id
                               AND ps.season = f.first_season AND ps.team_id IS NOT NULL)'''
    params = ()
    if season is not None:
        sql += ' AND f.first_season = %s'
        params = (int(season),)
    cur.execute(sql + ' ORDER BY f.first_season, p.id', params or None)
    unrostered = cur.fetchall()
    return dict(universe_id=universe_id, namespace=namespace, rostered=rostered, pgids=pgids,
                player_ids=player_ids, unrostered=unrostered)


def arrivals_report(rows, season=None):
    """The report: per season, how many rostered players the universe has an identity for, and who it does not.

    `identified` (a `save-pgid` identity) and `resolvable` (a `db-player` alias) are counted separately, because
    M-3164 counted `db-player` and U3 counted either alias and the two numbers differ by about 600 player-seasons
    (M-3188 M2). `missing` is rostered minus either, so the exit code keeps its meaning. `unrostered` counts the
    season's newcomers who were never rostered in it and have no identity (plan D3)."""
    seasons, missing, unrostered = {}, [], []
    for ssn, player_id, name, full_name, pgid, first in rows['rostered']:
        bucket = seasons.setdefault(int(ssn), dict(season=int(ssn), rostered=set(), identified=set(),
                                                   resolvable=set(), missing=[], unrostered=[]))
        player_id = int(player_id)
        bucket['rostered'].add(player_id)
        identified = pgid is not None and str(pgid) in rows['pgids']
        resolvable = str(player_id) in rows['player_ids']
        if identified:
            bucket['identified'].add(player_id)
        if resolvable:
            bucket['resolvable'].add(player_id)
        if identified or resolvable:
            continue
        entry = dict(season=int(ssn), player_id=player_id, madden_pgid=None if pgid is None else int(pgid),
                     name=name, full_name=full_name, first_season=None if first is None else int(first))
        bucket['missing'].append(entry)
        missing.append(entry)
    for first, player_id, name, full_name, pgid in rows.get('unrostered') or []:
        first = int(first)
        bucket = seasons.setdefault(first, dict(season=first, rostered=set(), identified=set(),
                                                resolvable=set(), missing=[], unrostered=[]))
        player_id = int(player_id)
        if (pgid is not None and str(pgid) in rows['pgids']) or str(player_id) in rows['player_ids']:
            continue                       # already identified, so not a gap (still not a rostered player-season)
        entry = dict(season=first, player_id=player_id,
                     madden_pgid=None if pgid is None else int(pgid), name=name, full_name=full_name,
                     first_season=first)
        bucket['unrostered'].append(entry)
        unrostered.append(entry)
    table = {}
    for ssn in sorted(seasons):
        bucket = seasons[ssn]
        table[str(ssn)] = dict(season=ssn, rostered=len(bucket['rostered']),
                               identified=len(bucket['identified']), resolvable=len(bucket['resolvable']),
                               missing=len(bucket['missing']), unrostered=len(bucket['unrostered']),
                               missing_players=sorted(bucket['missing'], key=lambda e: e['player_id']),
                               unrostered_players=sorted(bucket['unrostered'], key=lambda e: e['player_id']))
    missing.sort(key=lambda e: (e['first_season'] if e['first_season'] is not None else 0, e['season'],
                                e['player_id']))
    unrostered.sort(key=lambda e: (e['first_season'] if e['first_season'] is not None else 0, e['player_id']))
    totals = dict(rostered=sum(s['rostered'] for s in table.values()),
                  identified=sum(s['identified'] for s in table.values()),
                  resolvable=sum(s['resolvable'] for s in table.values()),
                  missing=len(missing), unrostered=len(unrostered))
    return dict(universe_id=rows['universe_id'], namespace=rows['namespace'],
                season=None if season is None else int(season), seasons=table, totals=totals, missing=missing,
                unrostered=unrostered)


def _print_arrivals(report):
    header = f"{'season':>7} {'rostered':>9} {'identified':>11} {'resolvable':>11} {'missing':>8} {'unrostered':>11}"
    lines = [f"universe {report['universe_id']} ({report['namespace']})", header, '-' * len(header)]
    for key in sorted(report['seasons']):
        s = report['seasons'][key]
        lines.append(f"{s['season']:>7} {s['rostered']:>9} {s['identified']:>11} {s['resolvable']:>11} "
                     f"{s['missing']:>8} {s['unrostered']:>11}")
    t = report['totals']
    lines.append(f"{'total':>7} {t['rostered']:>9} {t['identified']:>11} {t['resolvable']:>11} "
                 f"{t['missing']:>8} {t['unrostered']:>11}")
    if report['missing']:
        lines.append('')
        for m in report['missing']:
            lines.append(f"missing {m['season']} player {m['player_id']} pgid {m['madden_pgid']} {m['name']}"
                         f" (first season {m['first_season']})")
    if report.get('unrostered'):
        lines.append('')
        for u in report['unrostered']:
            lines.append(f"unrostered newcomer {u['first_season']} player {u['player_id']} pgid {u['madden_pgid']} "
                         f"{u['name']}")
    print('\n'.join(lines))


def cmd_arrivals(a):
    """Read-only coverage measurement (plan §2.4): never writes, so the transaction is always rolled back."""
    conn = _connect(a.dsn)
    try:
        with conn.cursor() as cur:
            report = arrivals_report(_arrivals_rows(cur, a.universe, a.season), a.season)
    finally:
        conn.rollback()
        conn.close()
    if a.out:
        _write(a.out, report)
    _print_arrivals(report)
    print(json.dumps(dict(universe=report['universe_id'], season=report['season'], **report['totals']),
                     sort_keys=True), file=sys.stderr)
    return L.EXIT_UNRESOLVED if report['totals']['missing'] else L.EXIT_OK


def parser():
    ap = argparse.ArgumentParser(prog='python -m tools.personality_inventory', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('preview', help='offline inventory + manifest from a snapshot')
    for name in ('snapshot', 'universe', 'classifications', 'cutoff'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--staff')
    p.add_argument('--existing', help='export.json from the export command (default: nothing stored yet)')
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_preview)
    p = sub.add_parser('validate', help='offline manifest check')
    p.add_argument('--manifest', required=True)
    p.add_argument('--rehash', action='store_true', help='recompute hashes after editing a proposed profile')
    p.add_argument('--out')
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser('compare', help='offline replay comparison')
    p.add_argument('--before', required=True)
    p.add_argument('--after', required=True)
    p.add_argument('--out')
    p.set_defaults(func=cmd_compare)
    p = sub.add_parser('universe', help='offline universe registration record from the starting snapshot')
    p.add_argument('--snapshot', required=True)
    p.add_argument('--start-season', type=int, default=2026)
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_universe)
    p = sub.add_parser('export', help='database: export a universe lifecycle state')
    p.add_argument('--universe', required=True)
    p.add_argument('--dsn', required=True)
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_export)
    p = sub.add_parser('staff', help='database: resolve the reviewed coach/owner/GM registry into the --staff '
                                     'entries the preview takes, with their classification receipts')
    p.add_argument('--dsn', required=True)
    p.add_argument('--out', help='staff.json for preview --staff (omit with --dry-run)')
    p.add_argument('--receipts-out', help='receipts.json for preview --classifications')
    p.add_argument('--coaches', action='store_true', help='only the reviewed coaches')
    p.add_argument('--owners', action='store_true', help='only the reviewed owners')
    p.add_argument('--gms', action='store_true', help='only the GM tenure rows')
    p.add_argument('--season', type=int, default=2026, help='the season whose staff is in place (default 2026)')
    p.add_argument('--universe', help='the lifecycle universe (default: the one this database registers)')
    p.add_argument('--coach-profiles', help='coach profile directory (default: %s)' % cp.PROFILE_DIR)
    p.add_argument('--owner-profiles', help='owner profile directory (default: %s)' % op.PROFILE_DIR)
    p.add_argument('--effective-at', default=SR.LEAGUE_START,
                   help='the receipts\' effective_at (default: the 2026 league start, %s)' % SR.LEAGUE_START)
    p.add_argument('--allow-unresolved', action='store_true',
                   help='write the file even when a seed_ref does not resolve (exit 0)')
    p.add_argument('--dry-run', action='store_true', help='resolve and report, write nothing')
    p.set_defaults(func=cmd_staff)
    p = sub.add_parser('owners', help='database: seed the 32 team_owners rows from OWNERS_DATA (idempotent; Project '
                                     'Mu\'s own owner data, never a save)')
    p.add_argument('--dsn', required=True)
    p.add_argument('--season', type=int, default=2026, help='the season the owners are in place for (default 2026)')
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(func=cmd_owners)
    p = sub.add_parser('arrivals', help='database: list the rostered players the universe has no identity for, by '
                                        'season, with each one\'s first season (read-only; exits 3 while any is '
                                        'missing)')
    p.add_argument('--dsn', required=True)
    p.add_argument('--universe', help='the lifecycle universe (default: the one this database registers)')
    p.add_argument('--season', type=int, help='only this season\'s rows (a player\'s first season is still shown)')
    p.add_argument('--out', help='write the JSON report here (stdout stays the short table)')
    p.set_defaults(func=cmd_arrivals)
    p = sub.add_parser('register', help='database: register this snapshot\'s universe (idempotent)')
    p.add_argument('--universe', required=True)
    p.add_argument('--snapshot', required=True)
    p.add_argument('--dsn', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(func=cmd_register)
    p = sub.add_parser('apply', help='database: apply a reviewed manifest')
    p.add_argument('--manifest', required=True)
    p.add_argument('--review', required=True)
    p.add_argument('--expect-hash', required=True)
    p.add_argument('--snapshot', help='the save snapshot the manifest was previewed from: its league is checked '
                                      'against the manifest universe, the manifest against that fingerprint, and '
                                      'the database against that league stamp')
    p.add_argument('--dsn', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(func=cmd_apply)
    p = sub.add_parser('bind-players', help='database: bind db-player for the loaded players the reviewed, applied '
                                            'manifest has a save-pgid identity for (a tuning load had no manifest)')
    p.add_argument('--manifest', required=True)
    p.add_argument('--dsn', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(func=cmd_bind_players)
    p = sub.add_parser('revert', help='database: revert an applied batch')
    p.add_argument('--batch', required=True)
    p.add_argument('--expect-after-hash', required=True)
    p.add_argument('--review', required=True)
    p.add_argument('--dsn', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(func=cmd_revert)
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except L.LifecycleError as e:
        print(f'personality_inventory: {e}', file=sys.stderr)
        return e.code
    except core.ConflictError as e:
        print(f'personality_inventory: conflict: {e}', file=sys.stderr)
        return L.EXIT_CONFLICT
    except (core.PersonalityError, ValueError, KeyError, OSError) as e:
        print(f'personality_inventory: invalid input: {e}', file=sys.stderr)
        return L.EXIT_INVALID


if __name__ == '__main__':
    sys.exit(main())
