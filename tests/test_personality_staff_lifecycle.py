"""Staff person lifecycle (docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.5, §4; U4).

Offline: the in-memory SQLite build of the persona/core/lifecycle migrations from the store tests, plus a small staff
schema for engines/fire_coordinator.fire/undo. coaching_carousel.hiring_cycle itself needs PostgreSQL (DISTINCT ON,
= ANY); its events are exercised here through staff_lifecycle with the same event shapes, and its draws are pure and
unchanged (coordinator_candidacy, opening_appeal, pick).
"""
import os
import uuid

import pytest

from engines import coaching_carousel as cc, fire_coordinator as fc
from personality import lifecycle as L, lifecycle_store as S, store
from tests.test_personality_lifecycle import START, manifest_for, receipt, universe
from tests.test_personality_lifecycle_store import Cursor, build_db, count

STAFF_DDL = """
CREATE TABLE teams (id INTEGER PRIMARY KEY, city TEXT, name TEXT, abbreviation TEXT);
CREATE TABLE gm_team_settings (team_id INTEGER, user_controlled BOOLEAN);
CREATE TABLE coordinators (id INTEGER PRIMARY KEY AUTOINCREMENT, coordinator_name TEXT, side TEXT, scheme TEXT,
    playbook TEXT, pass_lean TEXT, blitz_rate TEXT, man_coverage TEXT, origin_notes TEXT);
CREATE TABLE coordinator_tenures (coordinator_id INTEGER, team_id INTEGER, role TEXT, start_season INTEGER,
    end_season INTEGER);
CREATE TABLE coordinator_hot_seat (season INTEGER, team_id INTEGER, role TEXT, coordinator_id INTEGER, score REAL,
    fired BOOLEAN, phase TEXT, inputs TEXT);
CREATE TABLE staff_moves (season INTEGER, team_id INTEGER, role TEXT, action TEXT, person TEXT, coordinator_id INTEGER,
    coach_id INTEGER, source TEXT, notes TEXT, inputs TEXT);
INSERT INTO teams VALUES (1, 'Carolina', 'Panthers', 'CAR');
INSERT INTO gm_team_settings VALUES (1, 1);
INSERT INTO coordinators VALUES (1, 'Old Coordinator', 'OFFENSIVE', 'West Coast', 'Panthers', 'Medium', NULL, NULL, NULL);
INSERT INTO coordinators VALUES (2, 'Free Agent Coach', 'OFFENSIVE', 'Air Raid', 'X', 'High', NULL, NULL, NULL);
INSERT INTO coordinator_tenures VALUES (1, 1, 'OC', 2024, NULL);
"""
SEASON = 2026
CUTOFF = dict(season=2026, phase='resign', sequence=0)


@pytest.fixture
def cur(monkeypatch):
    conn = build_db()
    conn.executescript(STAFF_DDL)
    c = Cursor(conn)
    monkeypatch.setattr(S, '_columns',
                        lambda cursor, table: {r[1] for r in cursor.conn.execute(f'PRAGMA table_info({table})')})
    monkeypatch.setattr(fc, 'phase_for', lambda cur, season, team_id: 'BLACK_MONDAY')
    S.register_universe(c, universe())
    return c


UID = universe()['universe_id']


def ctx():
    return dict(universe_id=UID, cutoff=CUTOFF, receipt=receipt('staff:coach'))


def created(event, namespace, external_id, **kw):
    return dict(kind='created', event=event, creator='coaching_carousel:OUTSIDE', namespace=namespace,
                external_id=external_id, **kw)


def coach(cur, namespace, external_id):
    return S.resolve_person(cur, UID, 'coach', namespace, str(external_id), cutoff=CUTOFF, feature='x', current=True)


def test_observe_touches_nothing():
    info = cc.staff_lifecycle(None, [created('carousel:2026:CAR:OC', 'db-coordinator', 5)])
    assert info == dict(mode='observe', events=1, created=1, initialized=0, pending=[], quarantined=[])


def test_fictional_outsider_seeds_once_from_its_creation_event(cur):
    ev = [created('carousel:2026:CAR:HC', 'db-coach', 40)]
    info = cc.staff_lifecycle(cur, ev, ctx())
    assert not info['pending'] and not info['quarantined']
    r = coach(cur, 'db-coach', 40)
    spid = cc.staff_person_id(UID, 'carousel:2026:CAR:HC')
    assert r['status'] == 'ready' and r['identity']['source_person_id'] == spid
    first = store.read(cur, L.identity(UID, 'coach', spid))
    cc.staff_lifecycle(cur, ev, ctx())                                  # a second run changes nothing
    assert count(cur, 'persona_core_profiles') == 1
    assert store.read(cur, L.identity(UID, 'coach', spid)) == first
    # the identity comes from the event, not the name/team/job: another event is another person
    assert cc.staff_person_id(UID, 'carousel:2027:CAR:HC') != spid


def test_coordinator_promoted_to_head_coach_keeps_one_identity(cur):
    cc.staff_lifecycle(cur, [created('carousel:2026:1:OC:promo', 'db-coordinator', 7)], ctx())
    before = coach(cur, 'db-coordinator', 7)
    info = cc.staff_lifecycle(cur, [dict(kind='promoted', event='carousel:2027:ATL:HC', coordinator_id=7,
                                         namespace='db-coach', external_id=55)], ctx())
    assert not info['pending']
    after = coach(cur, 'db-coach', 55)
    assert after['identity'] == before['identity'] and count(cur, 'persona_core_profiles') == 1


def test_real_coach_is_pending_until_reviewed_manifest_and_retread_keeps_identity(cur):
    info = cc.staff_lifecycle(cur, [dict(kind='promoted', event='e', coordinator_id=99, namespace='db-coach',
                                         external_id=12),
                                    dict(kind='retained', event='r', namespace='db-coach', external_id=13)], ctx())
    assert [p['reason'] for p in info['pending']] == ['coordinator identity unresolved', 'identity unresolved']
    assert count(cur, 'persona_core_profiles') == 0                    # never seeded without a reviewed profile
    spid = str(uuid.UUID(int=5))
    profile = dict(sliders=dict(temperament=6, sociability=5, confidence=5, openness=5, warmth=5, drive=4), traits=[])
    S.initialize_person(cur, UID, 'coach', spid, 'real', 2026, cutoff=START, receipt=receipt(f'person:coach:{spid}',
                                                                                              'real'),
                        aliases=[dict(namespace='db-coach', external_id='13')], profile=profile)
    info = cc.staff_lifecycle(cur, [dict(kind='retained', event='carousel:2027:NYG:HC', namespace='db-coach',
                                         external_id=13)], ctx())
    assert not info['pending'] and coach(cur, 'db-coach', 13)['view']['origin'] == 'real'


def test_same_cycle_stand_in_is_archived_not_deleted(cur):
    cc.staff_lifecycle(cur, [created('carousel:2026:1:OC:promo', 'db-coordinator', 8),
                             dict(kind='deleted', event='carousel:2026:CAR:OC:undone', namespace='db-coordinator',
                                  external_id=8)], ctx())
    spid = cc.staff_person_id(UID, 'carousel:2026:1:OC:promo')
    cur.execute('SELECT state FROM persona_lifecycle_people WHERE source_person_id = %s', (spid,))
    assert cur.fetchone()[0] == 'archived'
    assert count(cur, 'persona_core_profiles') == 1                    # profile and receipt history kept
    later = dict(season=2027, phase='preseason', sequence=0)
    assert S.resolve_person(cur, UID, 'coach', 'db-coordinator', '8', cutoff=later, feature='x')['status'] == 'missing'


def test_name_matched_existing_row_and_missing_provenance_quarantine(cur):
    info = cc.staff_lifecycle(cur, [created('carousel:2026:CAR:HC', 'db-coach', 41, reused_row=True)], ctx())
    assert info['quarantined'][0]['reason'].startswith('invented name matched')
    assert count(cur, 'persona_core_profiles') == 0
    with pytest.raises(L.LifecycleError):
        cc.staff_lifecycle(cur, [], dict(ctx(), receipt=receipt('staff:coach', 'real')))
    with pytest.raises(L.LifecycleError):
        cc.staff_lifecycle(cur, [], dict(ctx(), receipt=receipt('class:2027')))
    cc.staff_lifecycle(cur, [created('a', 'db-coach', 42)], ctx())
    info = cc.staff_lifecycle(cur, [created('b', 'db-coach', 42)], ctx())   # alias already someone else's
    assert info['quarantined'] and count(cur, 'persona_core_profiles') == 1     # atomic: the second never lands


def test_jr_named_replacement_is_created_and_undo_archives(cur):
    out = fc.fire(cur, SEASON, 'CAR', 'OC', replacement='Brand New', log=lambda m: None, personality=ctx())
    assert out['personality']['created'] == 1 and not out['personality']['quarantined']
    cid = out['replacement']['coordinator_id']
    r = coach(cur, 'db-coordinator', cid)
    assert r['identity']['source_person_id'] == cc.staff_person_id(UID, 'jr-fire:2026:CAR:OC')
    undone = fc.undo(cur, SEASON, 'CAR', 'OC', log=lambda m: None, personality=ctx())
    assert undone['personality']['events'] == 1
    cur.execute('SELECT state FROM persona_lifecycle_people')
    assert cur.fetchone()[0] == 'archived'


def test_jr_rehire_keeps_identity_and_observe_default(cur):
    S.initialize_person(cur, UID, 'coach', cc.staff_person_id(UID, 'old'), 'generated', 2026, cutoff=START,
                        receipt={'creator': 'x'}, aliases=[dict(namespace='db-coordinator', external_id='2')])
    out = fc.fire(cur, SEASON, 'CAR', 'OC', replacement='Free Agent Coach', log=lambda m: None, personality=ctx())
    assert out['replacement']['source'] == 'REHIRED' and not out['personality']['pending']
    assert count(cur, 'persona_core_profiles') == 1


def test_fire_without_personality_is_observe_only(cur):
    before = [count(cur, t) for t in ('persona_core_profiles', 'persona_lifecycle_people')]
    out = fc.fire(cur, SEASON, 'CAR', 'OC', replacement='Another', log=lambda m: None)
    assert out['personality']['mode'] == 'observe' and out['replacement']['source'] == 'OUTSIDE'
    assert [count(cur, t) for t in ('persona_core_profiles', 'persona_lifecycle_people')] == before


def test_gm_owner_scout_inventory_and_cross_role_block():
    spid = str(uuid.UUID(int=77))
    staff = [dict(role=r, source_person_id=None, aliases=[dict(namespace=f'db-{r}', external_id='1')])
             for r in ('gm', 'owner', 'scout')]
    staff.append(dict(role='coach', source_person_id=spid, creation_receipt={'creator': 'x'},
                      aliases=[dict(namespace='db-coach', external_id='3')]))
    staff.append(dict(role='scout', source_person_id=spid, creation_receipt={'creator': 'x'},
                      aliases=[dict(namespace='db-scout', external_id='9')]))
    m = manifest_for(staff=staff, cls=dict(receipts=[receipt('roster:2026'), receipt('class:2027'),
                                                     receipt('staff:coach'), receipt('staff:scout')]))
    by_role = {}
    for p in m['people']:
        if p['role'] != 'player':
            by_role.setdefault(p['role'], []).append(p)
    assert all(p['action'] == 'pending' for r in ('gm', 'owner') for p in by_role[r])
    assert {p['reason'] for p in by_role['scout']} == {'identity_unresolved', 'cross_role_review'}
    assert by_role['coach'][0]['reason'] == 'cross_role_review'


def test_neutral_draws_unchanged():
    assert cc.coordinator_candidacy(1, 1, 2, True, 3) == cc.coordinator_candidacy(1, 1, 2, True, 3)
    pool = [dict(key='a', score=0.5), dict(key='b', score=0.2)]
    assert cc.pick(pool, '2026:CAR:HC') is cc.pick(pool, '2026:CAR:HC')


def test_staff_lifecycle_context_reads_applied_staff_coach_receipt():
    class FakeCur:
        def __init__(self, ready=(True, True, True), league_id=123, universes=None, manifests=()):
            self.ready = ready
            self.league_id = league_id
            self.universes = universes if universes is not None else {}
            self.manifests = list(manifests)
            self._rows = []

        def execute(self, sql, params=None):
            if 'persona_lifecycle_batches' in sql and 'to_regclass' in sql:
                self._rows = [(self.ready[0],)]
            elif 'to_regclass' in sql:
                self._rows = [(self.ready[0], self.ready[1], self.ready[2])]
            elif 'FROM league_state' in sql:
                self._rows = [] if self.league_id is None else [(self.league_id,)]
            elif 'FROM persona_lifecycle_universes' in sql:
                lid = str(params[0]) if params else ''
                uid = self.universes.get(lid)
                self._rows = [] if uid is None else [(uid,)]
            elif 'FROM persona_lifecycle_batches' in sql:
                self._rows = [(m,) for m in self.manifests]
            else:
                self._rows = []

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return list(self._rows)

    assert cc.staff_lifecycle_context(FakeCur(ready=(False, False, False)), 2028) is None
    assert cc.staff_lifecycle_context(FakeCur(league_id=None), 2028) is None
    assert cc.staff_lifecycle_context(FakeCur(universes={}), 2028) is None
    assert cc.staff_lifecycle_context(FakeCur(universes={'123': 'mu:u1'}, manifests=[{}]), 2028) is None
    gen_receipt = {
        'scope': 'staff:coach', 'origin': 'generated', 'reviewer': 'JR',
        'reviewed_at': '2026-11-19', 'effective_at': '2026-09-09',
        'reason': 'Carousel-created coaches', 'source_ref': 'engines/coaching_carousel.py',
        'source_sha256': 'a' * 64,
    }
    real_receipt = dict(gen_receipt, origin='real', reason='Reviewed coaches')
    # L1(a): picks the universe for league_state.madden_league_id even when multiple universes exist
    ctx = cc.staff_lifecycle_context(
        FakeCur(league_id=123, universes={'123': 'mu:u1', '999': 'mu:u2'},
                manifests=[{'classifications': {'receipts': [gen_receipt]}}]), 2028)
    assert ctx is not None
    assert ctx['universe_id'] == 'mu:u1'
    assert ctx['cutoff'] == {'season': 2028, 'phase': 'resign', 'sequence': 24}
    assert ctx['receipt']['scope'] == 'staff:coach' and ctx['receipt']['origin'] == 'generated'
    # L1(b): stops at the newest batch that has any staff:coach receipt
    assert cc.staff_lifecycle_context(
        FakeCur(universes={'123': 'mu:u1'},
                manifests=[{'classifications': {'receipts': [real_receipt]}},
                           {'classifications': {'receipts': [gen_receipt]}}]), 2028) is None


def test_staff_lifecycle_savepoint_quarantines_non_lifecycle_error(cur, monkeypatch, caplog):
    """L2 / N3: a non-LifecycleError on one event rolls back, quarantines, logs, and reports initialized."""
    savepoints = []
    real_execute = cur.execute

    def spy_execute(sql, params=None):
        if sql.startswith(('SAVEPOINT ', 'ROLLBACK TO SAVEPOINT ', 'RELEASE SAVEPOINT ')):
            savepoints.append(sql.split()[0])
            return None
        return real_execute(sql, params)

    monkeypatch.setattr(cur, 'execute', spy_execute)
    real_init = S.initialize_person
    calls = []

    def flaky_init(*a, **kw):
        calls.append(a[3])
        if len(calls) == 1:
            raise RuntimeError('unexpected db error')
        return real_init(*a, **kw)

    monkeypatch.setattr(S, 'initialize_person', flaky_init)
    events = [
        created('carousel:1', 'db-coordinator', '101'),
        created('carousel:2', 'db-coordinator', '102'),
    ]
    logs = []
    info = cc.staff_lifecycle(cur, events, context=ctx(), log=logs.append)
    assert info['created'] == 2
    assert info['initialized'] == 1
    assert len(info['quarantined']) == 1
    assert info['quarantined'][0]['external_id'] == '101'
    assert 'unexpected db error' in info['quarantined'][0]['reason']
    assert len(logs) == 1 and 'quarantined' in logs[0]
    assert 'quarantined' in caplog.text
    assert 'ROLLBACK' in savepoints and 'RELEASE' in savepoints
    assert coach(cur, 'db-coordinator', '102')['status'] == 'ready'


@pytest.mark.parametrize('exc_cls', [KeyError, TypeError, AttributeError])
def test_staff_lifecycle_propagates_programming_errors(cur, monkeypatch, exc_cls):
    """N3: KeyError, TypeError, and AttributeError propagate instead of being quarantined."""
    monkeypatch.setattr(S, 'initialize_person', lambda *a, **kw: (_ for _ in ()).throw(exc_cls('bug')))
    with pytest.raises(exc_cls):
        cc.staff_lifecycle(cur, [created('carousel:1', 'db-coordinator', '101')], context=ctx())


def _psql(*args, stdin=None):
    import subprocess
    try:
        return subprocess.run(['docker', 'exec', '-i', 'madden-db', 'psql', '-U', 'postgres', *args],
                              input=stdin, capture_output=True)
    except FileNotFoundError:
        return None


def _run_h1_carousel_pg(dbname, with_batch, fault=False):
    import psycopg
    from psycopg.types.json import Jsonb
    from tools.offseason_check import timelines as tl
    from personality import lifecycle as L, lifecycle_store as LS
    from pipeline import load_capture as lc, weekly_capture as wc
    from engines import gm_rollover

    _psql('-c', f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
    _psql('-c', f'CREATE DATABASE "{dbname}"')
    dsn = f'host=localhost dbname={dbname} user=postgres password=postgres'
    old_db_url = os.environ.get('DATABASE_URL')
    os.environ['DATABASE_URL'] = dsn
    old_lc_dsn = None
    real_init = LS.initialize_person
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        init_sql = open(os.path.join(root, 'db', 'init_db.sql'), 'rb').read()
        loaded = _psql('-v', 'ON_ERROR_STOP=1', '-d', dbname, stdin=init_sql)
        if loaded is None or loaded.returncode != 0:
            pytest.skip(f'db/init_db.sql did not load into {dbname}')
        old_lc_dsn = lc.DSN
        lc.DSN = dsn
        with psycopg.connect(dsn) as conn:
            cur = conn.cursor()
            ids = tl._repro_seed(cur, 'MIA')
            cur.execute("UPDATE league_state SET madden_league_id = 777 WHERE id = 1")
            if with_batch:
                uni = L.new_universe('777', '0' * 64, start_season=2026, universe_uuid=uuid.UUID(int=7))
                LS.register_universe(cur, uni)
                rec = {'scope': 'staff:coach', 'origin': 'generated', 'reviewer': 'JR',
                       'reviewed_at': '2026-11-19', 'effective_at': '2026-09-09',
                       'reason': 'Carousel-created coaches', 'source_ref': 'engines/coaching_carousel.py',
                       'source_sha256': 'a' * 64}
                cur.execute(
                    "INSERT INTO persona_lifecycle_batches (batch_id, universe_id, manifest, before_state, "
                    "after_state, status, review_receipt) VALUES (%s,%s,%s,%s,%s,'applied',%s)",
                    ('h1-batch-1', uni['universe_id'], Jsonb({'classifications': {'receipts': [rec]}}),
                     Jsonb({}), Jsonb({}), Jsonb({'reviewer': 'JR'})),
                )
            conn.commit()
        wc.step_coach_hot_seat(2030)
        with psycopg.connect(dsn) as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO games (season, week, home_team_id, away_team_id, home_score, away_score, "
                "status, game_type) VALUES (2030,22,%s,%s,17,31,'COMPLETED','SUPER_BOWL')",
                (ids['BUF'], ids['PHI']),
            )
            gm_rollover.hot_seat_only(cur, 2031, log=lambda *a, **k: None)
            conn.commit()
        if fault:
            state = {'n': 0}

            def flaky_init(cur, *a, **kw):
                state['n'] += 1
                if state['n'] == 1:
                    real_init(cur, *a, **kw)  # writes rows first; savepoint must roll them back
                    raise psycopg.errors.UniqueViolation('injected unique violation after write')
                return real_init(cur, *a, **kw)

            LS.initialize_person = flaky_init
        reps = wc.step_coach_hot_seat(2030)
        with psycopg.connect(dsn) as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM persona_core_profiles")
            profiles = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM persona_lifecycle_people")
            people = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM persona_lifecycle_bindings")
            bindings = cur.fetchone()[0]
            cur.execute("SELECT season, team_id, coach_id, fired FROM coach_hot_seat ORDER BY 1,2")
            hot_seat = cur.fetchall()
            cur.execute("SELECT season, team_id, role, action, person FROM staff_moves ORDER BY 1,2,3,4,5")
            moves = cur.fetchall()
        personality = next(((r.get('hires') or {}).get('personality') for r in (reps or [])
                            if (r.get('hires') or {}).get('personality')), None)
        return {'profiles': profiles, 'people': people, 'bindings': bindings,
                'hot_seat': hot_seat, 'moves': moves, 'personality': personality}
    finally:
        LS.initialize_person = real_init
        if old_lc_dsn is not None:
            lc.DSN = old_lc_dsn
        if old_db_url is None:
            os.environ.pop('DATABASE_URL', None)
        else:
            os.environ['DATABASE_URL'] = old_db_url
        _psql('-c', f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')


@pytest.mark.skipif(not os.environ.get('PERSONALITY_CAROUSEL_TEST_DSN'),
                    reason='set PERSONALITY_CAROUSEL_TEST_DSN=1 to run real-PG carousel tests')
def test_real_pg_h1_weekly_carousel_creates_personas_only_with_applied_batch():
    """M1 / H1 (M-3515): accepted behaviour — weekly_capture creates carousel personas only with applied batch."""
    pytest.importorskip('psycopg')
    probe = _psql('-c', 'SELECT 1')
    if probe is None or probe.returncode != 0:
        pytest.skip('madden-db container not available')
    tag = uuid.uuid4().hex[:8]
    no_batch = _run_h1_carousel_pg(f'mu_scratch_h1_nobatch_{tag}_test', with_batch=False)
    with_batch = _run_h1_carousel_pg(f'mu_scratch_h1_batch_{tag}_test', with_batch=True)
    assert (no_batch['profiles'], no_batch['people'], no_batch['bindings']) == (0, 0, 0)
    assert (with_batch['profiles'], with_batch['people'], with_batch['bindings']) == (6, 6, 12)
    assert with_batch['hot_seat'] == no_batch['hot_seat']
    assert with_batch['moves'] == no_batch['moves']


@pytest.mark.skipif(not os.environ.get('PERSONALITY_CAROUSEL_TEST_DSN'),
                    reason='set PERSONALITY_CAROUSEL_TEST_DSN=1 to run real-PG carousel tests')
def test_real_pg_l2_fault_rolls_back_savepoint_and_quarantines_one_event():
    """L2 / N3 (M-3523): real PG savepoint rolls back partial writes on fault, quarantines 1, initializes 5."""
    pytest.importorskip('psycopg')
    probe = _psql('-c', 'SELECT 1')
    if probe is None or probe.returncode != 0:
        pytest.skip('madden-db container not available')
    tag = uuid.uuid4().hex[:8]
    res = _run_h1_carousel_pg(f'mu_scratch_l2_fault_{tag}_test', with_batch=True, fault=True)
    assert (res['profiles'], res['people'], res['bindings']) == (5, 5, 10)
    p = res['personality']
    assert p['created'] == 6 and p['initialized'] == 5 and len(p['quarantined']) == 1
