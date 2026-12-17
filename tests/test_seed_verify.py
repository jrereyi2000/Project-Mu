"""P7-05 seed verification pre-flight (tools/seed_verify.py).

The offline half drives a fake cursor built from the real approved owner/coach profile files, pins the
DSN refusal rules and the SQL guard/predicate contract each query sends, and covers every failure class.
The integration half builds a scratch PostgreSQL database from db/init_db.sql, seeds a passing fixture,
checks verification is read-only, and runs one committed row mutation per section (restored afterwards).
"""
import copy
import json
import os
import pathlib
import re
import uuid

import pytest

from personality import coach_profiles as cp
from personality import features as pf
from personality import owner_profiles as op
from tools import seed_verify as sv


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self._rows = None
        self.queries = db.queries

    def execute(self, sql, params=()):
        m = re.search(r'/\* sv:(\w+) \*/', sql)
        tag = m.group(1) if m else None
        self.queries.append((tag, sql, params))
        self._rows = self.db.answer(tag, sql, params)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows or [])


class FakeDB:
    """Passing state built from the repository's real approved owner/coach profile files."""

    def __init__(self):
        self.queries = []
        self.owner_docs = op.load_profiles()
        self.coach_docs = cp.load_profiles()
        self.teams = sorted(op.owner_index())
        self.owners = [(t, i + 1, d['name'], d['key'], 2018)
                       for i, (t, d) in enumerate(sorted((d['team'], d) for d in self.owner_docs))]
        self.hc = [(d['team'], i + 1, d['name'])
                   for i, d in enumerate(d for d in self.coach_docs if d['role'] == 'HC')]
        self.coords = [(d['team'], i + 101, d['name'], d['role'])
                       for i, d in enumerate(d for d in self.coach_docs if d['role'] in ('OC', 'DC'))]
        self.gms = [(t, i + 1, f'GM {t}', 2026) for i, t in enumerate(self.teams)]
        self.gm_seasons = [(t, i + 1, i + 1) for i, t in enumerate(self.teams)]
        self.league_id = 1287775425
        self.universes = [('mu:test', str(self.league_id))]
        self.counts = {
            'players_count': 2847, 'players_bound': 2847, 'players_bound_ready': 2847,
            'coaches_count': 32, 'coaches_bound': 32,
            'coordinators_count': 64, 'coordinators_bound': 64,
        }
        self.people = [('player', 'ready', 2847), ('coach', 'ready', 32), ('coordinator', 'ready', 64)]
        self.missing_tables = set()
        self.nfl_ranges = {t: (1999, 2025, 27) for t in sv.NFL_RANGE_TABLES}
        self.nfl_counts = {t: 100 for t in sv.NFL_COUNT_TABLES}
        self.nfl_kinds = list(sv.NFL_LOAD_KINDS)
        self.feature_table = True
        self.feature_modes = [(f, 'active', 'v1') for f in pf.FEATURES]

    def answer(self, tag, sql, params):
        if tag == 'teams':
            return [(t,) for t in self.teams]
        if tag == 'league':
            return [(self.league_id,)]
        if tag == 'owners':
            season = params[0]
            return list(self.owners) if season == 2026 else []
        if tag == 'hc':
            return list(self.hc)
        if tag == 'coords':
            return list(self.coords)
        if tag == 'gms':
            return list(self.gms)
        if tag == 'gm_seasons':
            season = params[0]
            return list(self.gm_seasons) if season == 2026 else []
        if tag == 'universes':
            return list(self.universes)
        if tag in self.counts:
            return [(self.counts[tag],)]
        if tag == 'lifecycle_people':
            return list(self.people)
        if tag == 'nfl_table':
            return [(params[0] not in self.missing_tables,)]
        if tag in ('nfl_range_' + t for t in sv.NFL_RANGE_TABLES):
            return [self.nfl_ranges[tag[len('nfl_range_'):]]]
        if tag in ('nfl_count_' + t for t in sv.NFL_COUNT_TABLES):
            return [(self.nfl_counts[tag[len('nfl_count_'):]],)]
        if tag == 'nfl_loads':
            return [(k,) for k in self.nfl_kinds]
        if tag == 'feature_table':
            return [(self.feature_table,)]
        if tag == 'feature_modes':
            return list(self.feature_modes)
        raise AssertionError(f'unknown query tag {tag!r} in {sql}')


class FakeConn:
    def __init__(self, db):
        self.db = db
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return FakeCursor(self.db)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def run(db=None, **kwargs):
    db = db or FakeDB()
    return sv.verify(FakeCursor(db), owner_docs=db.owner_docs, coach_docs=db.coach_docs, **kwargs), db


def section(report, sid):
    return next(s for s in report['sections'] if s['id'] == sid)


def test_verify_passes_on_a_full_seed_and_never_writes():
    report, db = run()
    assert report['ok'] is True
    assert [s['id'] for s in report['sections']] == ['owners', 'coaches', 'gms', 'lifecycle', 'nfl_history', 'features']
    assert all(s['ok'] for s in report['sections'])
    assert section(report, 'owners')['checks'][1]['actual']['approved'] == 32
    assert section(report, 'coaches')['checks'][0]['actual']['approved'] == 96
    sql_all = ' '.join(sql for _, sql, _ in db.queries).upper()
    for word in ('INSERT', 'UPDATE', 'DELETE', 'CREATE', 'ALTER', 'DROP', 'TRUNCATE'):
        assert word not in sql_all
    assert 'P7-05 seed verification' in sv.format_text(report)
    assert 'PASS' in sv.format_text(report)


def test_owner_failures_are_reported_with_the_missing_team():
    db = FakeDB()
    db.owners = [r for r in db.owners if r[0] != 'CAR']
    report, _ = run(db)
    assert report['ok'] is False
    owners = section(report, 'owners')
    assert owners['ok'] is False
    active = next(c for c in owners['checks'] if c['name'] == 'active_owner_rows')
    assert active['ok'] is False and active['actual']['missing'] == ['CAR']

    db = FakeDB()
    db.owners = [(t, i, 'Wrong Owner' if t == 'BUF' else n, k, s) for t, i, n, k, s in db.owners]
    report, _ = run(db)
    names = next(c for c in section(report, 'owners')['checks'] if c['name'] == 'owner_names')
    assert names['ok'] is False and names['actual'][0]['team'] == 'BUF'


def test_coach_profile_unresolved_and_missing_seat_fail():
    db = FakeDB()
    db.hc = [r for r in db.hc if r[0] != 'DAL']
    report, _ = run(db)
    coaches = section(report, 'coaches')
    assert coaches['ok'] is False
    resolved = next(c for c in coaches['checks'] if c['name'] == 'profiles_resolved')
    assert resolved['ok'] is False and resolved['actual']['resolved'] == 95
    assert any(u.get('team') == 'DAL' for u in resolved['actual']['unresolved'])
    assert next(c for c in coaches['checks'] if c['name'] == 'head_coaches')['ok'] is False


def test_gm_failures_cover_open_tenures_and_season_rows():
    db = FakeDB()
    db.gms = [r for r in db.gms if r[0] != 'PHI']
    report, _ = run(db)
    gms = section(report, 'gms')
    assert gms['ok'] is False
    tenures = next(c for c in gms['checks'] if c['name'] == 'open_gm_tenures')
    assert tenures['actual']['missing'] == ['PHI']

    db = FakeDB()
    db.gm_seasons = [(t, i, None if t == 'NYG' else g) for t, i, g in db.gm_seasons]
    report, _ = run(db)
    seasons = next(c for c in section(report, 'gms')['checks'] if c['name'] == 'gm_team_seasons')
    assert seasons['ok'] is False and seasons['actual']['invalid'][0]['team'] == 'NYG'


def test_lifecycle_failures_cover_universe_bindings_and_pending_people():
    db = FakeDB()
    db.universes = []
    report, _ = run(db)
    assert section(report, 'lifecycle')['ok'] is False
    assert next(c for c in section(report, 'lifecycle')['checks'] if c['name'] == 'universe')['ok'] is False

    db = FakeDB()
    db.counts['players_bound'] = 2846
    db.counts['players_bound_ready'] = 2846
    report, _ = run(db)
    lc = section(report, 'lifecycle')
    bound = next(c for c in lc['checks'] if c['name'] == 'player_bindings')
    assert bound['ok'] is False and bound['actual']['unbound'] == 1
    assert next(c for c in lc['checks'] if c['name'] == 'player_bindings_ready')['ok'] is False

    db = FakeDB()
    db.people.append(('player', 'pending', 1))
    report, _ = run(db)
    people = next(c for c in section(report, 'lifecycle')['checks'] if c['name'] == 'player_people')
    assert people['ok'] is False and people['actual']['pending_or_quarantined'] == 1

    db = FakeDB()
    db.counts['coordinators_bound'] = 63
    report, _ = run(db)
    assert next(c for c in section(report, 'lifecycle')['checks']
                if c['name'] == 'coordinator_bindings')['ok'] is False


def test_nfl_history_range_missing_table_and_load_kinds():
    db = FakeDB()
    db.nfl_ranges['nfl_games'] = (1999, 2024, 26)
    report, _ = run(db)
    history = section(report, 'nfl_history')
    assert history['ok'] is False
    rng = next(c for c in history['checks'] if c['name'] == 'season_range')
    assert rng['ok'] is False and rng['actual']['nfl_games'] == {'min': 1999, 'max': 2024, 'distinct': 26}

    db = FakeDB()
    db.missing_tables.add('nfl_awards')
    report, db2 = run(db)
    history = section(report, 'nfl_history')
    assert history['ok'] is False
    assert next(c for c in history['checks'] if c['name'] == 'tables')['actual']['missing'] == ['nfl_awards']
    assert not any(tag == 'nfl_range_nfl_games' for tag, _, _ in db.queries)

    db = FakeDB()
    db.nfl_kinds = ['players', 'stats']
    report, _ = run(db)
    loads = next(c for c in section(report, 'nfl_history')['checks'] if c['name'] == 'history_loads')
    assert loads['ok'] is False and 'games' in loads['actual']['missing']


def test_features_not_all_active_or_missing_table():
    db = FakeDB()
    db.feature_modes = [(f, 'shadow' if f == 'profiles' else 'active', 'v1') for f in pf.FEATURES]
    report, _ = run(db)
    feats = section(report, 'features')
    assert feats['ok'] is False
    active = next(c for c in feats['checks'] if c['name'] == 'all_active')
    assert active['actual']['active'] == 19
    assert active['actual']['not_active'] == [{'feature': 'profiles', 'mode': 'shadow'}]

    db = FakeDB()
    db.feature_modes = [(f, 'active', 'v1') for f in pf.FEATURES if f != 'media_voters']
    report, _ = run(db)
    assert next(c for c in section(report, 'features')['checks']
                if c['name'] == 'all_active')['actual']['not_active'] == [{'feature': 'media_voters', 'mode': 'off'}]

    db = FakeDB()
    db.feature_table = False
    report, _ = run(db)
    assert section(report, 'features')['ok'] is False


def test_cli_exit_codes_json_out_and_refused_database(tmp_path, monkeypatch):
    db = FakeDB()
    conn = FakeConn(db)
    monkeypatch.setattr(sv, 'connect', lambda dsn: conn)
    lines = []
    assert sv.main(['--dsn', 'host=localhost dbname=canon user=postgres'], out=lines.append) == 0
    assert any('P7-05 seed verification' in line for line in lines)
    assert conn.rolled_back and conn.closed

    out = tmp_path / 'report.json'
    calls = []
    assert sv.main(['--dsn', 'host=localhost dbname=canon user=postgres', '--json', '--out', str(out)],
                   out=calls.append) == 0
    doc = json.loads(calls[0])
    assert doc['ok'] is True and doc['database'] == 'canon'
    assert json.loads(out.read_text()) == doc

    fail_db = FakeDB()
    fail_db.counts['players_bound'] = 0
    monkeypatch.setattr(sv, 'connect', lambda dsn: FakeConn(fail_db))
    assert sv.main(['--dsn', 'host=localhost dbname=canon user=postgres'], out=lambda s: None) == 1

    errors = []
    for dsn in ('host=localhost dbname=postgres user=postgres',
                'host=localhost dbname=madden_2036 user=postgres',
                'host=localhost dbname=madden user=postgres'):
        assert sv.main(['--dsn', dsn], out=lambda s: None, err=errors.append) == 2
    assert len(errors) == 3 and all('refusing database' in e for e in errors)

    assert sv.database_name('postgresql://u:p@localhost:5432/canon') == 'canon'
    assert sv.database_name('host=localhost dbname=canon user=postgres') == 'canon'


def test_cli_connection_error_exits_2(monkeypatch):
    def boom(dsn):
        raise RuntimeError('connection refused')
    monkeypatch.setattr(sv, 'connect', boom)
    errs = []
    assert sv.main(['--dsn', 'host=localhost dbname=canon user=postgres'],
                   out=lambda s: None, err=errs.append) == 2
    assert 'connection refused' in errs[0]


# --------------------------------------------------------- offline DSN contract, guards and predicates ---

def test_connect_sets_read_only_and_passes_the_dsn(monkeypatch):
    import psycopg

    seen = []

    class Conn:
        read_only = False

    conn = Conn()

    def fake_connect(dsn, *args, **kwargs):
        seen.append((dsn, args, kwargs))
        return conn

    monkeypatch.setattr(psycopg, 'connect', fake_connect)
    assert sv.connect('host=localhost dbname=canon user=u') is conn
    assert conn.read_only is True
    assert seen == [('host=localhost dbname=canon user=u', (), {})]


@pytest.mark.parametrize('dsn, expected', [
    ('postgresql://u@h/madden', 'madden'),
    ('postgresql://u:p@localhost:5432/madden_2036', 'madden_2036'),
    ('postgresql://u@h/postgres', 'postgres'),
    ('postgresql://u@h/%6Dadden', 'madden'),
    ('postgresql://u@h/madden%5F2036', 'madden_2036'),
    ('postgresql://u@h/canon?dbname=madden', 'madden'),
    ('host=h dbname=canon user=u', 'canon'),
    ('host=h user=u dbname=madden', 'madden'),
    ('host=h dbname=postgres dbname=madden', 'madden'),
    ('host=h dbname=madden dbname=postgres', 'postgres'),
    ('postgresql://u@h/canon?dbname=canon', 'canon'),
    ('host=h user=u', None),
    ('postgresql://u@h/', None),
    ('postgresql://u@h', None),
    ('postgresql://postgres@localhost', None),
    ('postgresql://madden@localhost:5432', None),
    ('postgresql://localhost', None),
    ('', None),
])
def test_database_name_forms(dsn, expected):
    assert sv.database_name(dsn) == expected


@pytest.mark.parametrize('dsn', [
    'host=localhost user=postgres',
    'postgresql://postgres@localhost/',
    'postgresql://u@h',
    'postgresql://postgres@localhost',
    'postgresql://madden@localhost:5432',
    'postgresql://localhost',
    'postgresql://u@h/madden',
    'postgresql://u@h/madden_2036',
    'postgresql://u@h/postgres',
    'postgresql://u@h/%6Dadden',
    'postgresql://u@h/madden%5F2036',
    'postgresql://u@h/canon?dbname=madden',
    'host=h dbname=postgres dbname=madden',
    'host=h dbname=madden dbname=postgres',
])
def test_refused_or_missing_database_exits_2_before_connect(dsn, monkeypatch):
    calls = []

    def must_not_connect(got_dsn):
        calls.append(got_dsn)
        raise AssertionError('connect must not be called for a refused DSN')

    monkeypatch.setattr(sv, 'connect', must_not_connect)
    errors = []
    assert sv.main(['--dsn', dsn], out=lambda s: None, err=errors.append) == 2
    assert len(errors) == 1 and 'refusing database' in errors[0]
    assert calls == []


def _one_query(db, tag):
    rows = [(sql, params) for t, sql, params in db.queries if t == tag]
    assert len(rows) == 1, (tag, len(rows))
    sql, params = rows[0]
    return ' '.join(sql.split()), params


def test_sql_predicates_joins_and_parameters_are_sent():
    db = FakeDB()
    report, _ = run(db)
    assert report['ok'] is True

    sql, params = _one_query(db, 'teams')
    assert 'FROM teams' in sql and params == ()
    sql, params = _one_query(db, 'league')
    assert 'FROM league_state WHERE id = 1' in sql and params == ()

    sql, params = _one_query(db, 'owners')
    assert 'FROM team_owners o JOIN teams t ON t.id = o.team_id' in sql
    assert 'WHERE o.start_season <= %s AND (o.end_season IS NULL OR o.end_season >= %s)' in sql
    assert params == (2026, 2026)

    sql, params = _one_query(db, 'hc')
    assert 'FROM coaches c JOIN coach_tenures ct ON ct.coach_id = c.id' in sql
    assert 'JOIN teams t ON t.id = ct.team_id' in sql
    assert 'WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)' in sql
    assert params == (2026, 2026)

    sql, params = _one_query(db, 'coords')
    assert 'FROM coordinators co JOIN coordinator_tenures ct ON ct.coordinator_id = co.id' in sql
    assert 'JOIN teams t ON t.id = ct.team_id' in sql
    assert 'WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)' in sql
    assert params == (2026, 2026)

    sql, params = _one_query(db, 'gms')
    assert 'FROM gm_profiles g JOIN teams t ON t.id = g.team_id' in sql
    assert 'WHERE g.end_season IS NULL' in sql and params == ()

    sql, params = _one_query(db, 'gm_seasons')
    assert ('LEFT JOIN gm_profiles g ON g.id = s.gm_id AND g.team_id = s.team_id '
            'AND g.end_season IS NULL') in sql
    assert 'WHERE s.season = %s' in sql and params == (2026,)

    sql, params = _one_query(db, 'universes')
    assert 'SELECT universe_id, league_id FROM persona_lifecycle_universes' in sql and params == ()

    sql, params = _one_query(db, 'players_count')
    assert sql.endswith('SELECT COUNT(*) FROM players') and params == ()
    sql, params = _one_query(db, 'players_bound')
    assert "b.namespace = 'db-player'" in sql
    assert 'b.external_id = p.id::text AND b.valid_to IS NULL' in sql and params == ()
    sql, params = _one_query(db, 'players_bound_ready')
    assert ('JOIN persona_lifecycle_people lp ON lp.universe_id = b.universe_id '
            'AND lp.role = b.role AND lp.source_person_id = b.source_person_id') in sql
    assert ("b.namespace = 'db-player' AND b.external_id = p.id::text AND "
            'b.valid_to IS NULL AND lp.state = \'ready\'') in sql and params == ()

    sql, params = _one_query(db, 'coaches_count')
    assert sql.endswith('SELECT COUNT(*) FROM coaches') and params == ()
    sql, params = _one_query(db, 'coaches_bound')
    assert "b.namespace = 'db-coach'" in sql
    assert 'b.external_id = c.id::text AND b.valid_to IS NULL' in sql and params == ()
    sql, params = _one_query(db, 'coordinators_count')
    assert sql.endswith('SELECT COUNT(*) FROM coordinators') and params == ()
    sql, params = _one_query(db, 'coordinators_bound')
    assert "b.namespace = 'db-coordinator'" in sql
    assert 'b.external_id = c.id::text AND b.valid_to IS NULL' in sql and params == ()
    sql, params = _one_query(db, 'lifecycle_people')
    assert 'FROM persona_lifecycle_people GROUP BY role, state' in sql and params == ()

    table_queries = [(sql, params) for t, sql, params in db.queries if t == 'nfl_table']
    assert [params for _, params in table_queries] == [(t,) for t in sv.NFL_TABLES]
    assert all('SELECT to_regclass(%s) IS NOT NULL' in sql for sql, _ in table_queries)

    for table in sv.NFL_RANGE_TABLES:
        sql, params = _one_query(db, f'nfl_range_{table}')
        assert f'SELECT MIN(season), MAX(season), COUNT(DISTINCT season) FROM {table}' in sql
        assert params == ()
    for table in sv.NFL_COUNT_TABLES:
        sql, params = _one_query(db, f'nfl_count_{table}')
        assert sql.endswith(f'SELECT COUNT(*) FROM {table}') and params == ()
    sql, params = _one_query(db, 'nfl_loads')
    assert 'SELECT DISTINCT kind FROM nfl_history_loads' in sql and params == ()

    sql, params = _one_query(db, 'feature_table')
    assert 'SELECT to_regclass(%s) IS NOT NULL' in sql and params == ('personality_feature_modes',)
    sql, params = _one_query(db, 'feature_modes')
    assert 'FROM personality_feature_modes WHERE league_id = %s' in sql
    assert params == (db.league_id,)


@pytest.mark.parametrize('table', sv.NFL_RANGE_TABLES)
def test_season_range_requires_27_distinct_seasons_even_when_min_max_match(table):
    db = FakeDB()
    db.nfl_ranges[table] = (1999, 2025, 26)
    report, _ = run(db)
    history = section(report, 'nfl_history')
    assert history['ok'] is False
    rng = next(c for c in history['checks'] if c['name'] == 'season_range')
    assert rng['ok'] is False
    assert rng['actual'][table] == {'min': 1999, 'max': 2025, 'distinct': 26}


def test_coordinator_rows_with_an_unexpected_role_fail_coordinators():
    db = FakeDB()
    db.coords.append(('CAR', 999, 'Unexpected Role', 'HC'))
    report, _ = run(db)
    coaches = section(report, 'coaches')
    assert coaches['ok'] is False
    coordinators = next(c for c in coaches['checks'] if c['name'] == 'coordinators')
    assert coordinators['ok'] is False
    assert coordinators['actual']['rows'] == 65
    assert coordinators['actual']['OC'] == 32 and coordinators['actual']['DC'] == 32


@pytest.mark.parametrize('state', ['pending', 'quarantined'])
def test_player_people_pending_and_quarantined_are_counted(state):
    db = FakeDB()
    db.people.append(('player', state, 1))
    report, _ = run(db)
    lifecycle = section(report, 'lifecycle')
    people = next(c for c in lifecycle['checks'] if c['name'] == 'player_people')
    assert lifecycle['ok'] is False
    assert people['ok'] is False and people['actual']['pending_or_quarantined'] == 1


def test_universe_league_id_must_match_the_league_state_id():
    db = FakeDB()
    db.universes = [('mu:test', str(db.league_id + 1))]
    report, _ = run(db)
    lifecycle = section(report, 'lifecycle')
    universe = next(c for c in lifecycle['checks'] if c['name'] == 'universe')
    assert lifecycle['ok'] is False and universe['ok'] is False
    assert universe['actual']['universes'] == [('mu:test', str(db.league_id + 1))]


@pytest.mark.parametrize('field, wrong', [('name', 'Somebody Else'), ('team', 'XXX'), ('role', 'OC')])
def test_seed_ref_disagreeing_with_the_profile_identity_is_unresolved(field, wrong):
    db = FakeDB()
    docs = [copy.deepcopy(d) for d in db.coach_docs]
    target = next(d for d in docs if d.get('role') == 'HC'
                  and (d.get('review') or {}).get('status') in cp.REVIEWED)
    target['seed_ref'] = dict(target['seed_ref'], **{field: wrong})
    db.coach_docs = docs
    report, _ = run(db)
    coaches = section(report, 'coaches')
    assert coaches['ok'] is False
    resolved = next(c for c in coaches['checks'] if c['name'] == 'profiles_resolved')
    assert resolved['ok'] is False and resolved['actual']['resolved'] == 95
    assert any(u.get('key') == target['key'] and 'seed_ref disagrees' in u.get('reason', '')
               for u in resolved['actual']['unresolved'])


# ----------------------------------------------------- real PostgreSQL scratch fixture and mutations ---

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADMIN_DSN = os.environ.get(
    'ADMIN_DATABASE_URL',
    'host=localhost dbname=postgres user=postgres password=postgres connect_timeout=3')
SEASON = sv.DEFAULT_SEASON
LEAGUE_ID = 1287775425
CUTOFF = {'season': SEASON, 'phase': 'league_start', 'sequence': 0}

_SNAPSHOT_TABLES = (
    'league_state', 'teams', 'team_owners', 'coaches', 'coach_tenures', 'coordinators',
    'coordinator_tenures', 'gm_profiles', 'gm_team_seasons', 'players',
    'persona_lifecycle_universes', 'persona_lifecycle_people', 'persona_lifecycle_bindings',
    'personality_feature_modes', 'nfl_players', 'nfl_player_seasons', 'nfl_games', 'nfl_team_seasons',
    'nfl_coach_seasons', 'nfl_awards', 'nfl_draft_picks', 'nfl_player_links', 'nfl_history_loads',
)


def _scratch_dsn(name):
    return f'host=localhost dbname={name} user=postgres password=postgres connect_timeout=5'


def _drop_scratch(name):
    import psycopg
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _admin_connect():
    import psycopg
    try:
        return psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3)
    except Exception as e:   # noqa: BLE001 - unreachable Postgres means skip, not fail
        pytest.skip(f'Postgres unreachable for seed_verify integration tests: {e}')


def _seed_scratch(conn):
    from db import seed_clean_db as seed_db
    from psycopg.types.json import Jsonb

    with conn.cursor() as cur:
        team_ids = seed_db.seed_teams(cur)
        assert len(team_ids) == 32

        owner_report = op.ensure_owners(cur, SEASON)
        assert owner_report['counts'] == {'seeded': 32, 'reused': 0, 'skipped': 0}

        seed_rows = cp.seed_index()
        for doc in sorted(cp.load_profiles(), key=lambda d: d.get('key', '')):
            if (doc.get('review') or {}).get('status') not in cp.REVIEWED:
                continue
            team = str(doc['team']).upper()
            role = str(doc['role']).upper()
            name = doc['name']
            ref = doc['seed_ref']
            start = int(seed_rows[(ref['table'], team, role)]['start_season'])
            team_id = team_ids[team]
            if role == 'HC':
                cur.execute(
                    "INSERT INTO coaches (coach_name, slant, offensive_scheme, defensive_scheme) "
                    "VALUES (%s, 'OFFENSIVE', 'West Coast', '4-3') RETURNING id", (name,))
                coach_id = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO coach_tenures (coach_id, team_id, start_season, end_season) "
                    "VALUES (%s, %s, %s, NULL)", (coach_id, team_id, start))
            else:
                side = 'OFFENSIVE' if role == 'OC' else 'DEFENSIVE'
                cur.execute(
                    "INSERT INTO coordinators (coordinator_name, side, scheme) "
                    "VALUES (%s, %s, 'West Coast') RETURNING id", (name, side))
                coordinator_id = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO coordinator_tenures (coordinator_id, team_id, role, start_season, end_season) "
                    "VALUES (%s, %s, %s, %s, NULL)", (coordinator_id, team_id, role, start))

        for abbr in sorted(team_ids):
            team_id = team_ids[abbr]
            cur.execute(
                "INSERT INTO gm_profiles (team_id, gm_name, start_season, end_season, risk_appetite, "
                "aggressiveness, pick_affinity, youth_bias, seed) "
                "VALUES (%s, %s, %s, NULL, 0.5, 0.5, 1.0, 0.0, %s) RETURNING id",
                (team_id, f'GM {abbr}', SEASON, f'seed-{abbr}'))
            gm_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO gm_team_seasons (team_id, season, gm_id) VALUES (%s, %s, %s)",
                (team_id, SEASON, gm_id))

        cur.execute(
            "INSERT INTO players (player_name, full_name) "
            "VALUES ('Seed Verify Player', 'Seed Verify Player') RETURNING id")
        player_id = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO league_state (id, current_season, current_week, madden_league_id) "
            "VALUES (1, %s, 1, %s) ON CONFLICT (id) DO UPDATE SET current_season = EXCLUDED.current_season, "
            "current_week = EXCLUDED.current_week, madden_league_id = EXCLUDED.madden_league_id",
            (SEASON, LEAGUE_ID))
        universe_id = f'mu:{uuid.uuid5(uuid.NAMESPACE_URL, "mu-seedverify-" + uuid.uuid4().hex)}'
        registration = dict(universe_id=universe_id, league_id=str(LEAGUE_ID),
                            initial_snapshot_sha256='0' * 64, start_season=SEASON, start_cutoff=CUTOFF,
                            manifest_version='personality-lifecycle-v1')
        cur.execute(
            "INSERT INTO persona_lifecycle_universes (universe_id, league_id, initial_snapshot_sha256, "
            "start_season, start_cutoff, manifest_version, registration) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (universe_id, str(LEAGUE_ID), '0' * 64, SEASON, Jsonb(CUTOFF), 'personality-lifecycle-v1',
             Jsonb(registration)))

        def add_person(role, source_person_id, birth_key):
            cur.execute(
                "INSERT INTO persona_lifecycle_people (universe_id, source_person_id, role, birth_key, "
                "classification, classification_receipt, first_seen, state) "
                "VALUES (%s,%s,%s,%s,'real',%s,%s,'ready')",
                (universe_id, source_person_id, role, birth_key, Jsonb({'reviewer': 'fixture'}),
                 Jsonb(CUTOFF)))

        def add_binding(role, namespace, external_id, source_person_id):
            cur.execute(
                "INSERT INTO persona_lifecycle_bindings (universe_id, role, namespace, external_id, "
                "source_person_id, valid_from, valid_to, receipt) "
                "VALUES (%s,%s,%s,%s,%s,%s,NULL,%s)",
                (universe_id, role, namespace, str(external_id), source_person_id, Jsonb(CUTOFF),
                 Jsonb({'evidence': 'fixture'})))

        player_person = str(uuid.uuid5(uuid.NAMESPACE_URL, f'mu-seedverify:{universe_id}:player:{player_id}'))
        add_person('player', player_person, f'player:{player_id}')
        add_binding('player', 'db-player', player_id, player_person)

        cur.execute('SELECT id FROM coaches ORDER BY id')
        coach_ids = [r[0] for r in cur.fetchall()]
        assert len(coach_ids) == 32
        for coach_id in coach_ids:
            person = str(uuid.uuid5(uuid.NAMESPACE_URL, f'mu-seedverify:{universe_id}:coach:{coach_id}'))
            add_person('coach', person, f'coach:{coach_id}')
            add_binding('coach', 'db-coach', coach_id, person)

        cur.execute('SELECT id FROM coordinators ORDER BY id')
        coordinator_ids = [r[0] for r in cur.fetchall()]
        assert len(coordinator_ids) == 64
        for coordinator_id in coordinator_ids:
            person = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                    f'mu-seedverify:{universe_id}:coordinator:{coordinator_id}'))
            add_person('coach', person, f'coordinator:{coordinator_id}')
            add_binding('coach', 'db-coordinator', coordinator_id, person)

        cur.execute("INSERT INTO nfl_players (gsis_id, display_name) VALUES ('fixture-gsis-1', 'Fixture Player')")
        for season in range(sv.NFL_FIRST, sv.NFL_LAST + 1):
            cur.execute(
                "INSERT INTO nfl_player_seasons (gsis_id, season, season_type, team_abbr) "
                "VALUES ('fixture-gsis-1', %s, 'REG', 'BUF')", (season,))
            cur.execute(
                "INSERT INTO nfl_games (game_id, season, week, game_type, home_abbr, away_abbr) "
                "VALUES (%s, %s, 1, 'REG', 'BUF', 'MIA')", (f'fixture-{season}', season))
            cur.execute(
                "INSERT INTO nfl_team_seasons (season, team_id, team_abbr, wins, losses, ties, points_for, "
                "points_against, playoff_result, standings_source) "
                "VALUES (%s, %s, 'BUF', 8, 8, 0, 300, 300, 'MISSED', 'NFLDATA')",
                (season, team_ids['BUF']))
            cur.execute(
                "INSERT INTO nfl_coach_seasons (coach_name, season, team_id, wins, losses, ties, games, "
                "full_season, playoff_result) VALUES ('Fixture Coach', %s, %s, 8, 8, 0, 16, TRUE, 'MISSED')",
                (season, team_ids['BUF']))
        cur.execute(
            "INSERT INTO nfl_awards (season, award_type, player_name, team_abbr) "
            "VALUES (2025, 'MVP', 'Fixture Player', 'BUF')")
        cur.execute(
            "INSERT INTO nfl_draft_picks (season, overall, round, pick, team_id, team_abbr, player_name) "
            "VALUES (2025, 1, 1, 1, %s, 'BUF', 'Fixture Pick')", (team_ids['BUF'],))
        cur.execute(
            "INSERT INTO nfl_player_links (player_id, gsis_id, method, score) "
            "VALUES (%s, 'fixture-gsis-1', 'EXACT', 100.00)", (player_id,))
        for kind in sv.NFL_LOAD_KINDS:
            cur.execute("INSERT INTO nfl_history_loads (kind) VALUES (%s)", (kind,))

        for feature in pf.FEATURES:
            cur.execute(
                "INSERT INTO personality_feature_modes (league_id, feature, mode, version, set_by) "
                "VALUES (%s, %s, 'active', 'v1', 'fixture')", (LEAGUE_ID, feature))

    return {'league_id': LEAGUE_ID, 'universe_id': universe_id, 'player_id': player_id}


def _make_scratch():
    import psycopg
    name = f'mu_scratch_seedverify_{uuid.uuid4().hex[:10]}'
    admin = _admin_connect()
    try:
        admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        admin.close()
    try:
        with psycopg.connect(_scratch_dsn(name), autocommit=True) as conn:
            conn.execute((ROOT / 'db' / 'init_db.sql').read_text())
            meta = _seed_scratch(conn)
    except Exception:
        _drop_scratch(name)
        raise
    return {'name': name, 'dsn': _scratch_dsn(name), **meta}


@pytest.fixture(scope='module')
def scratch_seed():
    scratch = _make_scratch()
    try:
        yield scratch
    finally:
        _drop_scratch(scratch['name'])


def _run_cli(dsn, *args):
    out, err = [], []
    rc = sv.main(['--dsn', dsn, '--json', *args], out=out.append, err=err.append)
    report = json.loads(out[0]) if out else None
    return rc, report, err


def _exec(dsn, sql, params=()):
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        if params:
            conn.execute(sql, params)
        else:
            conn.execute(sql)


def _check(report, section_id, name):
    return next(c for c in section(report, section_id)['checks'] if c['name'] == name)


def _snapshot(dsn):
    import psycopg
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            rows = {}
            for table in _SNAPSHOT_TABLES:
                cur.execute(
                    f"SELECT COUNT(*), md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) "
                    f"FROM {table} t")
                rows[table] = tuple(cur.fetchone())
            return rows


@pytest.mark.integration
def test_real_scratch_fixture_passes_and_verification_is_read_only(scratch_seed):
    dsn = scratch_seed['dsn']
    before = _snapshot(dsn)
    rc, report, err = _run_cli(dsn)
    assert rc == 0, (err, report)
    assert report['ok'] is True
    assert report['database'] == scratch_seed['name']
    assert [s['id'] for s in report['sections']] == [
        'owners', 'coaches', 'gms', 'lifecycle', 'nfl_history', 'features']
    assert all(s['ok'] for s in report['sections'])

    assert _check(report, 'owners', 'teams')['actual'] == 32
    assert _check(report, 'owners', 'owner_profiles')['actual']['approved'] == 32
    assert _check(report, 'owners', 'active_owner_rows')['actual'] == {
        'rows': 32, 'teams_covered': 32, 'missing': [], 'duplicate_teams': [], 'extra': []}
    assert _check(report, 'coaches', 'coach_profiles')['actual']['approved'] == 96
    assert _check(report, 'coaches', 'profiles_resolved')['actual']['resolved'] == 96
    assert _check(report, 'coaches', 'head_coaches')['actual'] == {'rows': 32, 'teams_covered': 32}
    assert _check(report, 'coaches', 'coordinators')['actual'] == {
        'rows': 64, 'OC': 32, 'DC': 32, 'OC_teams': 32, 'DC_teams': 32}
    assert _check(report, 'gms', 'open_gm_tenures')['actual']['rows'] == 32
    assert _check(report, 'gms', 'gm_team_seasons')['actual']['rows'] == 32
    assert _check(report, 'lifecycle', 'universe')['ok'] is True
    assert _check(report, 'lifecycle', 'player_bindings')['actual'] == {
        'players': 1, 'bound': 1, 'unbound': 0}
    assert _check(report, 'lifecycle', 'player_bindings_ready')['actual'] == {
        'players': 1, 'bound_ready': 1, 'not_ready': 0}
    assert _check(report, 'lifecycle', 'player_people')['actual'] == {
        'ready': 1, 'pending_or_quarantined': 0}
    assert _check(report, 'lifecycle', 'coach_bindings')['actual'] == {
        'coaches': 32, 'bound': 32, 'unbound': 0}
    assert _check(report, 'lifecycle', 'coordinator_bindings')['actual'] == {
        'coordinators': 64, 'bound': 64, 'unbound': 0}
    assert _check(report, 'nfl_history', 'tables')['actual']['missing'] == []
    assert _check(report, 'nfl_history', 'season_range')['actual'] == {
        t: {'min': 1999, 'max': 2025, 'distinct': 27} for t in sv.NFL_RANGE_TABLES}
    assert all(n > 0 for n in _check(report, 'nfl_history', 'row_counts')['actual'].values())
    assert _check(report, 'nfl_history', 'history_loads')['actual']['missing'] == []
    assert _check(report, 'features', 'all_active')['actual'] == {'active': 20, 'not_active': []}

    assert _snapshot(dsn) == before   # verification left every table untouched

    conn = sv.connect(dsn)
    try:
        assert conn.read_only is True
        with conn.cursor() as cur:
            cur.execute('SHOW transaction_read_only')
            assert cur.fetchone()[0] == 'on'
    finally:
        conn.close()


@pytest.mark.integration
def test_owner_end_season_mutation_fails_owners(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, "UPDATE team_owners SET end_season = 2025 WHERE profile_key = 'owner:CAR'")
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        owners = section(report, 'owners')
        assert owners['ok'] is False
        active = next(c for c in owners['checks'] if c['name'] == 'active_owner_rows')
        assert active['ok'] is False and active['actual']['missing'] == ['CAR']
    finally:
        _exec(dsn, "UPDATE team_owners SET end_season = NULL WHERE profile_key = 'owner:CAR'")


@pytest.mark.integration
def test_head_coach_end_season_mutation_fails_coaches(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, "UPDATE coach_tenures SET end_season = 2025 "
                   "WHERE team_id = (SELECT id FROM teams WHERE abbreviation = 'DAL')")
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        coaches = section(report, 'coaches')
        assert coaches['ok'] is False
        head = next(c for c in coaches['checks'] if c['name'] == 'head_coaches')
        assert head['ok'] is False and head['actual']['rows'] == 31
        resolved = next(c for c in coaches['checks'] if c['name'] == 'profiles_resolved')
        assert resolved['ok'] is False and resolved['actual']['resolved'] == 95
        assert any(u.get('team') == 'DAL' for u in resolved['actual']['unresolved'])
    finally:
        _exec(dsn, "UPDATE coach_tenures SET end_season = NULL "
                   "WHERE team_id = (SELECT id FROM teams WHERE abbreviation = 'DAL')")


@pytest.mark.integration
def test_closed_player_binding_mutation_fails_lifecycle_player_bindings(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn,
              "UPDATE persona_lifecycle_bindings SET valid_to = "
              "'{\"season\": 2025, \"phase\": \"league_start\", \"sequence\": 0}'::jsonb "
              "WHERE namespace = 'db-player'")
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        lifecycle = section(report, 'lifecycle')
        assert lifecycle['ok'] is False
        bound = next(c for c in lifecycle['checks'] if c['name'] == 'player_bindings')
        assert bound['ok'] is False and bound['actual'] == {'players': 1, 'bound': 0, 'unbound': 1}
        ready = next(c for c in lifecycle['checks'] if c['name'] == 'player_bindings_ready')
        assert ready['ok'] is False
    finally:
        _exec(dsn, "UPDATE persona_lifecycle_bindings SET valid_to = NULL WHERE namespace = 'db-player'")


@pytest.mark.integration
def test_quarantined_player_person_mutation_fails_lifecycle_people(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, "UPDATE persona_lifecycle_people SET state = 'quarantined' WHERE role = 'player'")
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        lifecycle = section(report, 'lifecycle')
        assert lifecycle['ok'] is False
        people = next(c for c in lifecycle['checks'] if c['name'] == 'player_people')
        assert people['ok'] is False
        assert people['actual'] == {'ready': 0, 'pending_or_quarantined': 1}
        ready = next(c for c in lifecycle['checks'] if c['name'] == 'player_bindings_ready')
        assert ready['ok'] is False
    finally:
        _exec(dsn, "UPDATE persona_lifecycle_people SET state = 'ready' WHERE role = 'player'")


@pytest.mark.integration
def test_closed_gm_mutation_fails_gms(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, "UPDATE gm_profiles SET end_season = 2026 "
                   "WHERE team_id = (SELECT id FROM teams WHERE abbreviation = 'PHI')")
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        gms = section(report, 'gms')
        assert gms['ok'] is False
        tenures = next(c for c in gms['checks'] if c['name'] == 'open_gm_tenures')
        assert tenures['ok'] is False and tenures['actual']['missing'] == ['PHI']
        seasons = next(c for c in gms['checks'] if c['name'] == 'gm_team_seasons')
        assert seasons['ok'] is False
        assert any(i['team'] == 'PHI' for i in seasons['actual']['invalid'])
    finally:
        _exec(dsn, "UPDATE gm_profiles SET end_season = NULL "
                   "WHERE team_id = (SELECT id FROM teams WHERE abbreviation = 'PHI')")


@pytest.mark.integration
def test_missing_nfl_games_season_mutation_fails_nfl_history(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, 'DELETE FROM nfl_games WHERE season = 2010')
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        history = section(report, 'nfl_history')
        assert history['ok'] is False
        rng = next(c for c in history['checks'] if c['name'] == 'season_range')
        assert rng['ok'] is False
        assert rng['actual']['nfl_games'] == {'min': 1999, 'max': 2025, 'distinct': 26}
    finally:
        _exec(dsn,
              "INSERT INTO nfl_games (game_id, season, week, game_type, home_abbr, away_abbr) "
              "VALUES ('fixture-2010', 2010, 1, 'REG', 'BUF', 'MIA') "
              "ON CONFLICT (game_id) DO NOTHING")


@pytest.mark.integration
def test_wrong_universe_league_id_mutation_fails_lifecycle_universe(scratch_seed):
    dsn = scratch_seed['dsn']
    try:
        _exec(dsn, 'UPDATE persona_lifecycle_universes SET league_id = %s',
              (str(scratch_seed['league_id'] + 1),))
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        lifecycle = section(report, 'lifecycle')
        assert lifecycle['ok'] is False
        universe = next(c for c in lifecycle['checks'] if c['name'] == 'universe')
        assert universe['ok'] is False
    finally:
        _exec(dsn, 'UPDATE persona_lifecycle_universes SET league_id = %s',
              (str(scratch_seed['league_id']),))


@pytest.mark.integration
def test_extra_coordinator_tenure_mutation_fails_coaches(scratch_seed):
    import psycopg
    dsn = scratch_seed['dsn']
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ct.coordinator_id FROM coordinator_tenures ct JOIN teams t ON t.id = ct.team_id "
                "WHERE t.abbreviation = 'BUF' AND ct.role = 'OC' AND ct.end_season IS NULL")
            coordinator_id = cur.fetchone()[0]
    try:
        _exec(dsn,
              "INSERT INTO coordinator_tenures (coordinator_id, team_id, role, start_season, end_season) "
              "SELECT %s, id, 'OC', 2026, NULL FROM teams WHERE abbreviation = 'CAR'", (coordinator_id,))
        rc, report, _ = _run_cli(dsn)
        assert rc == 1 and report['ok'] is False
        coaches = section(report, 'coaches')
        assert coaches['ok'] is False
        coordinators = next(c for c in coaches['checks'] if c['name'] == 'coordinators')
        assert coordinators['ok'] is False
        assert coordinators['actual']['rows'] == 65
        assert coordinators['actual']['OC'] == 33 and coordinators['actual']['DC'] == 32
    finally:
        _exec(dsn,
              "DELETE FROM coordinator_tenures WHERE coordinator_id = %s "
              "AND team_id = (SELECT id FROM teams WHERE abbreviation = 'CAR') "
              "AND role = 'OC' AND start_season = 2026", (coordinator_id,))
