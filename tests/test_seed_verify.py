"""P7-05 seed verification pre-flight (tools/seed_verify.py): offline, fake-cursor checks."""
import json
import re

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
