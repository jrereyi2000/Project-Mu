"""A registered lifecycle universe drains the held producers queue (P5-02's blocker; JR's 2026-11-16 ruling).

The tuning databases had `persona_lifecycle_universes` = 0, so every relationship envelope was held
`universe_unregistered` and a shadow season measured the held queue instead of the trust distribution. This proves
the two halves of the fix on a real PostgreSQL: `lifecycle_store.import_universe` registers the snapshot's universe
(idempotent, refusing a disagreeing league stamp or fingerprint), and the producers' drain step then appends what
the missing universe was holding.

The second case is the rest of the tuning path: registering a universe only moves the queue to
`subject_unresolved`, because a tuning database is ingested before its reviewed identities exist. It applies a
reviewed manifest through `import_identities` (the league, previewed-snapshot and league-stamp checks `register`
makes) and binds `db-player` for the players the ingest already wrote (`bind_db_players`) — then the same drain
appends.

Opt-in: set `PERSONALITY_UNIVERSE_TEST_DSN` to `madden_test` or a `mu_scratch_*` database built from
`db/init_db.sql` (`host=localhost dbname=mu_scratch_builder_26_test user=postgres password=postgres`). Everything
runs inside one transaction that is rolled back, on a synthetic league ID of this test's own, so the database's
rows are never changed. Skipped without the DSN.
"""
import os
import uuid

import pytest

from personality import lifecycle as L, lifecycle_store as S

DSN = os.environ.get('PERSONALITY_UNIVERSE_TEST_DSN')
LEAGUE = 987654321                       # a league ID no Madden save carries: the test's own, rolled back
UNIVERSE_UUID = uuid.UUID('99999999-8888-7777-6666-555555555555')
SNAPSHOT_SHA = 'f' * 64                  # the fingerprint `universe --snapshot` would have written
FORBIDDEN = ('madden', 'madden_2036', 'madden_mu2026', 'postgres', 'template0', 'template1')


def _dsn_name(dsn):
    from psycopg.conninfo import conninfo_to_dict
    return conninfo_to_dict(dsn).get('dbname')


def _scratch(dsn):
    name = _dsn_name(dsn)
    if name in FORBIDDEN or not (name == 'madden_test' or str(name).startswith('mu_scratch_')):
        pytest.fail(f'PERSONALITY_UNIVERSE_TEST_DSN names {name!r}; use madden_test or a mu_scratch_* database')


def _count(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()[0]


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_UNIVERSE_TEST_DSN to madden_test or a mu_scratch_* database')
def test_a_registered_universe_drains_the_held_queue():
    import psycopg
    from engines.relationship_producers import run as runner, store, sources

    _scratch(DSN)
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            universe = L.new_universe(LEAGUE, SNAPSHOT_SHA, 2026, universe_uuid=UNIVERSE_UUID)
            uid = universe['universe_id']
            # A league of this test's own, built the way the tuning ingest leaves one: the stamp in league_state.
            cur.execute('UPDATE league_state SET madden_league_id = %s WHERE id = 1', (LEAGUE,))
            assert _count(cur, 'SELECT count(*) FROM league_state WHERE id = 1 AND madden_league_id = %s',
                          (LEAGUE,)) == 1
            envs = runner.build_events({'season': 2026, 'tick': 1, 'source': 'SAVE', 'roster': {'1': 5},
                                        'window': [[2026, 1]]})
            assert len(envs) == 1 and envs[0]['subject_alias'] == {'role': 'player', 'namespace': 'db-player',
                                                                   'external_id': '1'}
            team_id = int(envs[0]['target']['team_key'].split(':')[1])
            cur.execute("INSERT INTO teams (id, name, abbreviation) VALUES (%s, 'Mu Drain Test', 'MUD') "
                        'ON CONFLICT DO NOTHING', (team_id,))

            # Before: no universe, so the tick's hold step keeps the envelope and nothing is appended.
            assert sources.universe_id(cur, LEAGUE) is None
            registry = sources.team_registry(cur)
            held = store.append_or_hold(cur, envs, league_id=LEAGUE, universe_id=None, team_registry=registry)
            assert (held['appended'], held['held']) == (0, 1)
            assert held['hold_reasons'] == {'universe_unregistered': 1}
            assert _count(cur, 'SELECT count(*) FROM relationship_pending_events '
                               "WHERE league_id = %s AND status = 'PENDING' AND reason = 'universe_unregistered'",
                          (LEAGUE,)) == 1
            assert _count(cur, 'SELECT count(*) FROM persona_relationship_events WHERE universe_id = %s',
                          (uid,)) == 0

            # Registration: from this snapshot, for this league, once, then again (a no-op that reports reused).
            first = S.import_universe(cur, universe, league_id=LEAGUE, snapshot_sha256=SNAPSHOT_SHA)
            assert first == dict(universe_id=uid, league_id=str(LEAGUE), initial_snapshot_sha256=SNAPSHOT_SHA,
                                 reused=False)
            assert S.import_universe(cur, universe, league_id=LEAGUE, snapshot_sha256=SNAPSHOT_SHA)['reused'] is True
            assert _count(cur, 'SELECT count(*) FROM persona_lifecycle_universes WHERE universe_id = %s', (uid,)) == 1
            assert sources.universe_id(cur, LEAGUE) == uid

            # The identity the queue was waiting on (imported by a reviewed manifest in a real tuning run; seeded
            # here), then one producers drain — the same store.flush_pending call run_tick makes after its batch.
            S.initialize_person(cur, uid, 'player', str(uuid.uuid4()), 'generated', 2026, cutoff=universe['start_cutoff'],
                                receipt={'evidence': 'test seed'}, aliases=[dict(namespace='db-player',
                                                                                external_id='1')])
            drained = runner.flush(cur)
            assert drained['universe_id'] == uid
            assert (drained['appended'], drained['hold_reasons']) == (1, {})
            assert _count(cur, 'SELECT count(*) FROM relationship_pending_events '
                               "WHERE league_id = %s AND status = 'PENDING'", (LEAGUE,)) == 0
            assert _count(cur, 'SELECT count(*) FROM relationship_pending_events '
                               "WHERE league_id = %s AND status = 'APPENDED' AND reason IS NULL", (LEAGUE,)) == 1
            assert _count(cur, 'SELECT count(*) FROM persona_relationship_events WHERE universe_id = %s',
                          (uid,)) == 1
            # A second drain finds nothing new.
            assert runner.flush(cur)['appended'] == 0
    finally:
        conn.rollback()                  # the test's league, universe, identities and events never persist
        conn.close()


def test_the_scratch_guard_refuses_the_live_databases():
    """The guard itself, without a connection: a DSN naming a real database can never run the drain."""
    for name in ('madden', 'madden_2036', 'madden_mu2026', 'postgres'):
        with pytest.raises(BaseException):
            _scratch(f'host=localhost dbname={name} user=postgres password=postgres')


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_UNIVERSE_TEST_DSN to madden_test or a mu_scratch_* database')
def test_the_reviewed_identities_import_and_the_db_player_binding_drain_the_queue():
    """The tuning database's own path: a reviewed manifest, then the db-player binding its ingest never made.

    A tuning database is ingested before its identities exist, so its load never applied a manifest and never
    bound `db-player`. This runs the four steps a tuning run takes (export the state, preview, the reviewed apply
    with the snapshot's league and fingerprint re-checked, bind the loaded players) on a real PostgreSQL, and
    shows the held queue appending instead of moving to `subject_unresolved`.
    """
    import psycopg
    from engines.relationship_producers import run as runner, store, sources
    from personality import store as core_store
    from tests.test_personality_lifecycle import START, manifest_for, snapshot

    _scratch(DSN)
    snap = snapshot(league=str(LEAGUE))
    universe = L.new_universe(str(LEAGUE), L.snapshot_sha256(snap), 2026, universe_uuid=UNIVERSE_UUID)
    uid = universe['universe_id']
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute('UPDATE league_state SET madden_league_id = %s WHERE id = 1', (LEAGUE,))
            # One player this database has loaded, with the pgid the reviewed manifest also classifies (101).
            cur.execute('SELECT coalesce(max(id), 0) + 1000 FROM players')
            player_id = cur.fetchone()[0]
            cur.execute("INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, 'Mu Drain Player', 101)",
                        (player_id,))
            envs = runner.build_events({'season': 2026, 'tick': 1, 'source': 'SAVE',
                                        'roster': {str(player_id): 5}, 'window': [[2026, 1]]})
            assert envs[0]['subject_alias'] == {'role': 'player', 'namespace': 'db-player',
                                                'external_id': str(player_id)}
            team_id = int(envs[0]['target']['team_key'].split(':')[1])
            cur.execute("INSERT INTO teams (id, name, abbreviation) VALUES (%s, 'Mu Drain Test', 'MUD') "
                        'ON CONFLICT DO NOTHING', (team_id,))
            held = store.append_or_hold(cur, envs, league_id=LEAGUE, universe_id=None,
                                        team_registry=sources.team_registry(cur))
            assert held['hold_reasons'] == {'universe_unregistered': 1}

            # The reviewed import: previewed against this database's own exported state, applied with the
            # snapshot evidence `register` insists on (its league, the manifest's previewed fingerprint, the stamp).
            manifest = manifest_for(snap, uni=universe, existing=S.export_state(cur, uid))
            review = dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'], decision='approve',
                          reason='drain test', reviewed_at='2026-11-16')
            applied = S.import_identities(cur, manifest, league_id=str(LEAGUE),
                                          snapshot_sha256=L.snapshot_sha256(snap),
                                          expected_hash=manifest['manifest_sha256'], review_receipt=review)
            assert applied['counts']['initialized'] == 5 and not applied['replay']
            # Identities alone are not enough: the subject is a db-player id and nothing has bound one yet.
            unresolved = runner.flush(cur)
            assert unresolved['appended'] == 0 and unresolved['hold_reasons'] == {'subject_unresolved': 1}

            bound = S.bind_db_players(cur, uid, cutoff=START,
                                      receipt=dict(evidence='drain test join', batch_id=applied['batch_id']))
            assert bound['bound'] == 1 and bound['already'] == 0
            starter = [p for p in manifest['people'] if p['source'].get('pgid') == 101][0]
            assert core_store.resolve_alias(cur, uid, 'player', 'db-player', str(player_id)).persona_id == \
                starter['persona_id']
            drained = runner.flush(cur)
            assert (drained['appended'], drained['hold_reasons']) == (1, {})
            assert _count(cur, 'SELECT count(*) FROM persona_relationship_events WHERE universe_id = %s',
                          (uid,)) >= 1
            # A second binding pass and a second drain find nothing new.
            assert S.bind_db_players(cur, uid, cutoff=START, receipt=dict(x=1))['bound'] == 0
            assert runner.flush(cur)['appended'] == 0
    finally:
        conn.rollback()                  # the test's league, universe, identities and events never persist
        conn.close()
