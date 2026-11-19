"""`bind_db_players` on a real PostgreSQL: only a manifest's own applied batch may write an alias.

The SQLite suite proves the refusals against the fake cursor; this case proves the transaction-level promise on
the server the bug was reproduced on. The auditor's MED (`91b7e834`): a fabricated three-field document and a
2027 `save-pgid` binding dated by a 2026 league-start manifest each wrote a `db-player` alias with no reviewed
batch behind it. Here a backdating candidate and a conflicting pair must leave **zero** aliases in both ledgers,
and a valid pass must bind, report `already` on a re-run, and disappear when the caller's transaction rolls back.

Opt-in: set `PERSONALITY_BIND_TEST_DSN` to `madden_test` or a `mu_scratch_*` database built from `db/init_db.sql`
(`host=localhost dbname=mu_scratch_builder_69_test user=postgres password=postgres`). Every test runs inside one
transaction that is rolled back on a synthetic league ID of its own, so no committed row changes. Skipped without
the DSN.
"""
import os
import uuid

import pytest

from personality import lifecycle as L, lifecycle_store as S

DSN = os.environ.get('PERSONALITY_BIND_TEST_DSN')
FORBIDDEN = ('madden', 'madden_2036', 'madden_mu2026', 'postgres', 'template0', 'template1')
START = dict(season=2026, phase='league_start', sequence=0)
LATE = dict(START, season=2027)


def _dsn_name(dsn):
    from psycopg.conninfo import conninfo_to_dict
    return conninfo_to_dict(dsn).get('dbname')


def _scratch(dsn):
    name = _dsn_name(dsn)
    if name in FORBIDDEN or not (name == 'madden_test' or str(name).startswith('mu_scratch_')):
        pytest.fail(f'PERSONALITY_BIND_TEST_DSN names {name!r}; use madden_test or a mu_scratch_* database')


def _scratch_only(dsn):
    """The CLI case commits (the CLI owns its connection), so it is limited to a database we drop."""
    name = _dsn_name(dsn)
    if name in FORBIDDEN or not str(name).startswith('mu_scratch_'):
        pytest.fail(f'PERSONALITY_BIND_TEST_DSN names {name!r}; the CLI case needs a mu_scratch_* database')


def _count(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()[0]


def _aliases(cur, uid):
    """(lifecycle bindings, core aliases) for `db-player` in one universe — never left partially behind."""
    return (_count(cur, "SELECT count(*) FROM persona_lifecycle_bindings "
                        "WHERE universe_id = %s AND namespace = 'db-player'", (uid,)),
            _count(cur, "SELECT count(*) FROM persona_core_aliases "
                        "WHERE universe_id = %s AND namespace = 'db-player'", (uid,)))


def _stamp(cur, league):
    # The singleton is not seeded by the DDL (audit LOW, older-personality.md): create it in this transaction.
    cur.execute('INSERT INTO league_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING')
    cur.execute('UPDATE league_state SET madden_league_id = %s WHERE id = 1', (league,))


def _fixture(cur, tag):
    """A league of this test's own, its stamp, and one applied reviewed manifest for the starting roster."""
    from tests.test_personality_lifecycle import manifest_for, snapshot
    league = 987600000 + tag
    snap = snapshot(league=str(league))
    universe = L.new_universe(str(league), L.snapshot_sha256(snap), 2026,
                              universe_uuid=uuid.uuid5(uuid.NAMESPACE_URL, f'mu-bind-pg-{tag}'))
    _stamp(cur, league)
    manifest = manifest_for(snap, uni=universe, existing=S.export_state(cur, universe['universe_id']))
    review = dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'], decision='approve',
                  reason='bind-players pg test', reviewed_at='2026-11-18')
    applied = S.import_identities(cur, manifest, league_id=str(league), snapshot_sha256=L.snapshot_sha256(snap),
                                  expected_hash=manifest['manifest_sha256'], review_receipt=review)
    assert applied['counts']['initialized'] == 5
    return manifest, review, universe


def _player(cur, name, pgid):
    cur.execute('SELECT coalesce(max(id), 0) + 1000 FROM players')
    player_id = cur.fetchone()[0]
    cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)', (player_id, name, pgid))
    return player_id


def _person(manifest, pgid):
    return [p for p in manifest['people'] if p['source'].get('pgid') == pgid][0]


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to madden_test or a mu_scratch_* database')
def test_a_valid_pass_binds_reports_already_and_rolls_back_with_the_caller():
    import psycopg
    from personality import store

    _scratch(DSN)
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            manifest, _, universe = _fixture(cur, 1)
            uid = universe['universe_id']
            player_id = _player(cur, 'Mu Bind Starter', 101)
            got = S.bind_db_players(cur, manifest)
            assert got == dict(universe_id=uid, bound=1, already=0, no_binding=0, no_pgid=0)
            resolved = store.resolve_alias(cur, uid, 'player', 'db-player', str(player_id))
            assert resolved is not None and resolved.persona_id == _person(manifest, 101)['persona_id']
            assert S.bind_db_players(cur, manifest) == dict(universe_id=uid, bound=0, already=1, no_binding=0,
                                                            no_pgid=0)
            cur.execute("SELECT receipt FROM persona_lifecycle_bindings WHERE universe_id = %s "
                        "AND namespace = 'db-player'", (uid,))
            receipt = cur.fetchone()[0]
            assert receipt['batch_id'] == manifest['manifest_sha256'] and receipt['status'] == 'applied'
            assert _aliases(cur, uid) == (1, 1)
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            assert _aliases(cur, uid) == (0, 0)   # the caller's transaction is the unit: nothing persisted
        conn.close()


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to madden_test or a mu_scratch_* database')
def test_a_2027_pgid_cannot_be_dated_by_the_2026_manifest_and_writes_nothing():
    import psycopg

    _scratch(DSN)
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            manifest, _, universe = _fixture(cur, 2)
            uid = universe['universe_id']
            _player(cur, 'Mu Bind Starter', 101)
            S.initialize_person(cur, uid, 'player', 'a5bb6390-5968-44ef-bf10-fb08ab8a3075', 'generated', 2027,
                                cutoff=LATE, receipt={'evidence': 'pg test rookies'},
                                aliases=[dict(namespace=L.pgid_namespace(universe), external_id='777')])
            _player(cur, 'Mu Bind Rookie', 777)
            with pytest.raises(L.StaleError, match='after this manifest'):
                S.bind_db_players(cur, manifest)
            assert _aliases(cur, uid) == (0, 0)   # the earlier candidate (pgid 101) rolled back with it
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to madden_test or a mu_scratch_* database')
def test_a_conflicting_pair_rolls_back_the_earlier_candidate_in_both_ledgers():
    import psycopg
    from personality import store

    _scratch(DSN)
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            manifest, _, universe = _fixture(cur, 3)
            uid = universe['universe_id']
            first = _player(cur, 'Mu Bind One', 101)
            second = _player(cur, 'Mu Bind Two', 102)
            # pgid 102's player id already belongs to pgid 101's person: the pass must refuse, not overwrite.
            S.bind_person(cur, uid, 'player', _person(manifest, 101)['source_person_id'],
                          [dict(namespace='db-player', external_id=str(second))], cutoff=START, receipt={'x': 1})
            with pytest.raises(L.StaleError):
                S.bind_db_players(cur, manifest)
            assert store.resolve_alias(cur, uid, 'player', 'db-player', str(first)) is None
            assert store.resolve_alias(cur, uid, 'player', 'db-player', str(second)) is not None
            assert _aliases(cur, uid) == (1, 1)   # only the pre-existing pair, nothing from the failed pass
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to madden_test or a mu_scratch_* database')
def test_an_unapplied_or_reverted_manifest_writes_nothing():
    import psycopg
    from tests.test_personality_lifecycle import manifest_for, snapshot

    _scratch(DSN)
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            league = 987600004
            snap = snapshot(league=str(league))
            universe = L.new_universe(str(league), L.snapshot_sha256(snap), 2026,
                                      universe_uuid=uuid.uuid5(uuid.NAMESPACE_URL, 'mu-bind-pg-4'))
            uid = universe['universe_id']
            _stamp(cur, league)
            manifest = manifest_for(snap, uni=universe)
            _player(cur, 'Mu Bind Never', 101)
            with pytest.raises(L.StaleError, match='no applied batch'):
                S.bind_db_players(cur, manifest)            # valid, canonical, never applied
            assert _aliases(cur, uid) == (0, 0)
            review = dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'], decision='approve',
                          reason='pg test', reviewed_at='2026-11-18')
            applied = S.import_identities(cur, manifest, league_id=str(league),
                                          snapshot_sha256=L.snapshot_sha256(snap),
                                          expected_hash=manifest['manifest_sha256'], review_receipt=review)
            S.revert_batch(cur, manifest['manifest_sha256'], expected_after_hash=applied['after_sha256'],
                           review_receipt=review)
            with pytest.raises(L.StaleError, match='reverted'):
                S.bind_db_players(cur, manifest)
            assert _aliases(cur, uid) == (0, 0)
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to madden_test or a mu_scratch_* database')
def test_the_cli_refuses_fabricated_unapplied_and_backdating_evidence(tmp_path, capsys):
    """The auditor's repro through the command itself: every refusal is nonzero and no alias is written.

    The store cases above prove the zero-alias rollback in a transaction; this one proves the entry point the
    auditor used. It commits its fixture on a league and universe of its own per run (the CLI owns the connection,
    so nothing it writes can be rolled back here) — the DSN names a scratch database the operator drops."""
    import json
    import psycopg
    from tests.test_personality_lifecycle import classes, snapshot
    from tools import personality_inventory as cli

    def aliases(uid):
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            return (_count(cur, 'SELECT count(*) FROM persona_lifecycle_bindings '
                                "WHERE universe_id = %s AND namespace = 'db-player'", (uid,)),
                    _count(cur, 'SELECT count(*) FROM persona_core_aliases '
                                "WHERE universe_id = %s AND namespace = 'db-player'", (uid,)))

    def bind(path):
        return cli.main(['bind-players', '--manifest', str(path), '--dsn', DSN])

    _scratch_only(DSN)
    tag = uuid.uuid4()
    league = 990000000 + (tag.int % 1000000)
    snap = snapshot(league=str(league))
    universe = L.new_universe(str(league), L.snapshot_sha256(snap), 2026, universe_uuid=tag)
    uid = universe['universe_id']
    paths = {name: tmp_path / f'{name}.json' for name in ('snapshot', 'universe', 'classifications', 'cutoff',
                                                          'manifest', 'review', 'fabricated', 'unapplied')}
    for name, value in (('snapshot', snap), ('universe', universe), ('classifications', classes()),
                        ('cutoff', START)):
        paths[name].write_text(json.dumps(value))
    conn = psycopg.connect(DSN, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute('INSERT INTO league_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING')
            cur.execute('UPDATE league_state SET madden_league_id = %s WHERE id = 1', (league,))
        conn.commit()
        assert cli.main(['register', '--universe', str(paths['universe']), '--snapshot', str(paths['snapshot']),
                         '--dsn', DSN]) == L.EXIT_OK
        assert cli.main(['preview', '--snapshot', str(paths['snapshot']), '--universe', str(paths['universe']),
                         '--classifications', str(paths['classifications']), '--cutoff', str(paths['cutoff']),
                         '--out', str(paths['manifest'])]) == L.EXIT_OK
        manifest = json.loads(paths['manifest'].read_text())
        paths['review'].write_text(json.dumps(dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'],
                                                   decision='approve', reason='pg cli test',
                                                   reviewed_at='2026-11-18')))
        assert cli.main(['apply', '--manifest', str(paths['manifest']), '--review', str(paths['review']),
                         '--expect-hash', manifest['manifest_sha256'], '--snapshot', str(paths['snapshot']),
                         '--dsn', DSN]) == L.EXIT_OK
        capsys.readouterr()
        with conn.cursor() as cur:                       # the loaded players an ingest would have written
            cur.execute('SELECT coalesce(max(id), 0) + 1000 FROM players')
            starter = cur.fetchone()[0]
            cur.execute("INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, 'Mu CLI Starter', 101)",
                        (starter,))
        conn.commit()
        assert bind(paths['manifest']) == L.EXIT_OK
        assert json.loads(capsys.readouterr().out)['bound'] == 1
        assert bind(paths['manifest']) == L.EXIT_OK
        assert json.loads(capsys.readouterr().out)['already'] == 1

        paths['fabricated'].write_text(json.dumps(dict(universe=universe, cutoff=START,
                                                       manifest_sha256='not-a-manifest-hash')))
        assert bind(paths['fabricated']) == L.EXIT_INVALID
        assert 'not a lifecycle manifest' in capsys.readouterr().err
        assert aliases(uid) == (1, 1)                    # the valid pair only

        unapplied = L.finalize_manifest(dict(manifest, note='preview only, never reviewed into the database'))
        paths['unapplied'].write_text(json.dumps(unapplied))
        assert unapplied['manifest_sha256'] != manifest['manifest_sha256']
        assert bind(paths['unapplied']) == L.EXIT_CONFLICT
        assert 'no applied batch' in capsys.readouterr().err
        assert aliases(uid) == (1, 1)

        with conn.cursor() as cur:                       # a 2027 identity the 2026 manifest cannot date
            S.initialize_person(cur, uid, 'player', 'a5bb6390-5968-44ef-bf10-fb08ab8a3075', 'generated', 2027,
                                cutoff=LATE, receipt={'evidence': 'pg cli test'},
                                aliases=[dict(namespace=L.pgid_namespace(universe), external_id='777')])
            cur.execute("INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, 'Mu CLI Rookie', 777)",
                        (starter + 1,))
            cur.execute("INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, 'Mu CLI Unbound', 4040)",
                        (starter + 2,))
        conn.commit()
        assert bind(paths['manifest']) == L.EXIT_CONFLICT
        assert 'after this manifest' in capsys.readouterr().err
        assert aliases(uid) == (1, 1)                    # nothing new, in either ledger
    finally:
        conn.rollback()
        with conn.cursor() as cur:                       # leave no `players` row behind for the other cases
            cur.execute("DELETE FROM players WHERE player_name LIKE 'Mu CLI %'")
        conn.commit()
        conn.close()
