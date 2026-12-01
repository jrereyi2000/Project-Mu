"""The arrival hook on real PostgreSQL: the offseason stop order and the cutoff-season guard (M-3188 H3/M3).

The auditor's H3 repro on the server it was measured on: a prospect allocated at OFFSEASON_START was dated
`post_draft`, so `bind_db_players` raised at DRAFT ("joined pgid 99999001 at post_draft 2027/24, after this
manifest's cutoff draft 2027/29") and the whole hook rolled back at DRAFT, UDFA, PRESEASON and CUTDOWN. Here the
staff stop binds at `resign` week 24, the DRAFT ingest applies, and the UDFA signing from the same snapshot gets
his `db-player` alias. M3 is proved beside it: a newcomer whose `player_seasons` history starts a season earlier is
left pending instead of being keyed to the wrong season, and is a `no_new_pgids` early return when he is the only
unbound pgid (M-3230 N3). A snapshot holding him *beside* a genuinely new pgid must still apply and bind the
newcomer, which is what keeps the pre-check's backlog exclusion from swallowing a real arrival.

Opt-in: set `PERSONALITY_BIND_TEST_DSN` to a `mu_scratch_*` database built from `db/init_db.sql` (the hook commits,
so `madden_test` is refused here). Every case uses a league, universe and pgids of its own and deletes its rows at
the end; the scratch database is dropped by the operator. Skipped without the DSN.
"""
import os
import uuid

import pytest

from personality import lifecycle as L, lifecycle_store as S
from personality import store

DSN = os.environ.get('PERSONALITY_BIND_TEST_DSN')
FORBIDDEN = ('madden', 'madden_2034', 'madden_2036', 'madden_mu2026', 'madden_tune_p5_shadow',
             'madden_tune_p5_02', 'postgres', 'template0', 'template1')
STAFF_STOP = {'season': 2027, 'phase': 'resign', 'sequence': 24}
DRAFT_STOP = {'season': 2027, 'phase': 'draft', 'sequence': 29}
RESIGN_STOP = {'season': 2027, 'phase': 'resign', 'sequence': 25}
START = dict(season=2026, phase='league_start', sequence=0)


def _dsn_name(dsn):
    from psycopg.conninfo import conninfo_to_dict
    return conninfo_to_dict(dsn).get('dbname')


def _scratch(dsn):
    name = _dsn_name(dsn)
    if name in FORBIDDEN or not str(name).startswith('mu_scratch_'):
        pytest.fail(f'PERSONALITY_BIND_TEST_DSN names {name!r}; the hook commits, so use a mu_scratch_* database')


def snapshot(players, *, year, stage=None, offseason_stage=None, week_index=0, draft_class=()):
    season = {'calendar_year': year, 'stage': stage, 'offseason_stage': offseason_stage, 'week_index': week_index}
    snap = {'meta': {'game_year': 27, 'reader_version': 5, 'read_at': '2026-11-30T00:00:00Z',
                     'source': '/captures/pg-test/save.json'},
            'franchise': {'league_id': None}, 'season': season, 'players': players}
    if draft_class:
        snap['draft_class'] = [{'pgid': p, 'initial_draft_rank': i + 1} for i, p in enumerate(draft_class)]
    return snap


def _stamp(cur, league):
    cur.execute('INSERT INTO league_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING')
    cur.execute('UPDATE league_state SET madden_league_id = %s WHERE id = 1', (league,))


def _next_player_id(cur):
    cur.execute('SELECT coalesce(max(id), 0) + 1000 FROM players')
    return cur.fetchone()[0]


def _cleanup(dsn, uid, pgids):
    """Delete this case's rows (the hook commits, so the caller's transaction cannot roll them back)."""
    import psycopg
    try:
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute('SELECT persona_type, persona_id FROM persona_core_profiles WHERE universe_id = %s', (uid,))
            personas = cur.fetchall()
            cur.execute('DELETE FROM persona_lifecycle_bindings WHERE universe_id = %s', (uid,))
            cur.execute('DELETE FROM persona_lifecycle_batches WHERE universe_id = %s', (uid,))
            cur.execute('DELETE FROM persona_lifecycle_people WHERE universe_id = %s', (uid,))
            for role, persona_id in personas:
                pair = (role, persona_id)
                cur.execute('DELETE FROM persona_core_aliases WHERE persona_type = %s AND persona_id = %s', pair)
                cur.execute('DELETE FROM persona_core_events WHERE persona_type = %s AND persona_id = %s', pair)
                cur.execute('DELETE FROM persona_trait_history WHERE persona_type = %s AND persona_id = %s', pair)
                cur.execute('DELETE FROM persona_traits WHERE persona_type = %s AND persona_id = %s', pair)
                cur.execute('DELETE FROM persona_core_profiles WHERE persona_type = %s AND persona_id = %s', pair)
                cur.execute('DELETE FROM persona_sliders WHERE persona_type = %s AND persona_id = %s', pair)
            cur.execute('DELETE FROM persona_lifecycle_universes WHERE universe_id = %s', (uid,))
            cur.execute('DELETE FROM players WHERE madden_pgid = ANY(%s)', (list(pgids),))
            conn.commit()
    except Exception:      # noqa: BLE001 - cleanup never decides a test (the database is a scratch one)
        pass


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to a mu_scratch_* database')
def test_an_offseason_start_allocation_survives_the_draft_and_binds_the_udfa(monkeypatch):
    import psycopg

    _scratch(DSN)
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', '1')
    from pipeline import watch_save as ws

    tag = uuid.uuid4()
    league = str(970000000 + (tag.int % 10000000))
    starter_pgid, prospect_pgid, udfa_pgid = 910000001 + (tag.int % 9000), 920000001 + (tag.int % 9000), \
        930000001 + (tag.int % 9000)
    anchor = snapshot([{'pgid': starter_pgid, 'status': 'Signed', 'first_name': 'Anchor', 'last_name': 'One'}],
                      year=2026, stage='nflseason', week_index=1)
    anchor['franchise']['league_id'] = league
    universe = L.new_universe(league, L.snapshot_sha256(anchor), 2026, universe_uuid=tag)
    uid = universe['universe_id']
    try:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _stamp(cur, league)
            S.register_universe(cur, universe)
            # The anchor roster: one player person, which is the H2 anchor the hook now insists on.
            S.initialize_person(cur, uid, 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, f'anchor-{tag}')), 'generated',
                                2026, cutoff=START, receipt={'evidence': 'pg arrivals anchor'},
                                aliases=[dict(namespace=L.pgid_namespace(universe), external_id=str(starter_pgid))])
            conn.commit()

        # 1) The staff stop: a Draft prospect arrives and is allocated (class:2028 at the coming class's cutoff).
        staff = snapshot([{'pgid': starter_pgid, 'status': 'Signed'},
                          {'pgid': prospect_pgid, 'status': 'Draft'}],
                         year=2027, stage='offseason', offseason_stage=1, week_index=0, draft_class=[prospect_pgid])
        staff['franchise']['league_id'] = league
        first = ws.bootstrap_new_people(DSN, staff, season=2027, log_fn=lambda *_: None)
        assert first['applied'] is True, first
        assert first['initialised'] == 1 and first['scopes'] == ['arrival:2027', 'class:2028']

        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute('''SELECT valid_from FROM persona_lifecycle_bindings
                           WHERE universe_id = %s AND namespace = %s AND external_id = %s''',
                        (uid, L.pgid_namespace(universe), str(prospect_pgid)))
            assert cur.fetchone()[0] == STAFF_STOP       # the staff stop, not post_draft (H3)
            # The load writes the two players rows between the stops, as the ingest does.
            starter_id = _next_player_id(cur)
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (starter_id, 'Mu Pg Starter', starter_pgid))
            prospect_id = starter_id + 1
            udfa_id = starter_id + 2
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (prospect_id, 'Mu Pg Prospect', prospect_pgid))
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (udfa_id, 'Mu Pg Udfa', udfa_pgid))
            for player_id in (starter_id, prospect_id, udfa_id):   # first season 2027: no M3 backlog
                cur.execute('INSERT INTO player_seasons (player_id, season) VALUES (%s, %s)', (player_id, 2027))
            conn.commit()

        # 2) The draft: the prospect signs, an UDFA arrives, and the hook applies instead of rolling back.
        draft = snapshot([{'pgid': starter_pgid, 'status': 'Signed'},
                          {'pgid': prospect_pgid, 'status': 'Signed'},
                          {'pgid': udfa_pgid, 'status': 'FreeAgent'}],
                         year=2027, stage='offseason', offseason_stage=9, week_index=11)
        draft['franchise']['league_id'] = league
        second = ws.bootstrap_new_people(DSN, draft, season=2027, log_fn=lambda *_: None)
        assert second['applied'] is True, second
        assert second['initialised'] == 1 and second['scopes'] == ['arrival:2027']   # the UDFA
        # Every loaded player with a pgid binding is bound: the anchor starter, the drafted prospect, the UDFA.
        assert second['bound'] == 3, second
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute('''SELECT source_person_id, valid_from FROM persona_lifecycle_bindings
                           WHERE universe_id = %s AND namespace = 'db-player' AND external_id = %s''',
                        (uid, str(udfa_id)))
            row = cur.fetchone()
            assert row is not None and row[1] == DRAFT_STOP                        # the UDFA is bound
            assert str(row[0]) == L.roster_person_id(uid, 2027, udfa_pgid)         # arrival:2027, keyed once
            # The features read the prospect at the staff stop now, not `future / binding_after_cutoff` (H3):
            # his save-pgid identity is dated at the staff stop, before re-sign and the draft.
            prospect = S.resolve_person(cur, uid, 'player', L.pgid_namespace(universe), str(prospect_pgid),
                                        cutoff=RESIGN_STOP, feature='relationships')
            assert prospect['status'] == 'ready', prospect
            assert S.resolve_person(cur, uid, 'player', 'db-player', str(udfa_id),
                                    cutoff=DRAFT_STOP, feature='relationships')['status'] == 'ready'
    finally:
        _cleanup(DSN, uid, [starter_pgid, prospect_pgid, udfa_pgid])


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to a mu_scratch_* database')
def test_a_backlog_arrival_is_left_pending_not_keyed_to_the_cutoff_season(monkeypatch):
    """M3 + M-3230 N3: a player whose player_seasons history starts in 2026 is never allocated at the 2027 cutoff.

    He is the snapshot's only unbound pgid, so the pre-check excludes him as backlog and the hook returns
    `no_new_pgids` before `export_state` instead of logging the old weekly "first appeared before season" line
    (M-3230 N3). The behaviour under test is unchanged: nothing is applied, nothing is initialised, and no
    binding keys him to 2027. The other half of the rule — the exclusion must not also drop a new pgid — is
    `test_a_backlog_pgid_beside_a_new_one_...` below.
    """
    import psycopg

    _scratch(DSN)
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', '1')
    from pipeline import watch_save as ws

    tag = uuid.uuid4()
    league = str(980000000 + (tag.int % 10000000))
    starter_pgid, backlog_pgid = 940000001 + (tag.int % 9000), 950000001 + (tag.int % 9000)
    anchor = snapshot([{'pgid': starter_pgid, 'status': 'Signed'}], year=2026, stage='nflseason', week_index=1)
    anchor['franchise']['league_id'] = league
    universe = L.new_universe(league, L.snapshot_sha256(anchor), 2026, universe_uuid=tag)
    uid = universe['universe_id']
    try:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _stamp(cur, league)
            S.register_universe(cur, universe)
            S.initialize_person(cur, uid, 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, f'backlog-{tag}')), 'generated',
                                2026, cutoff=START, receipt={'evidence': 'pg arrivals anchor'},
                                aliases=[dict(namespace=L.pgid_namespace(universe), external_id=str(starter_pgid))])
            player_id = _next_player_id(cur)
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (player_id, 'Mu Pg Backlog', backlog_pgid))
            cur.execute('INSERT INTO player_seasons (player_id, season) VALUES (%s, 2026)', (player_id,))
            conn.commit()

        snap = snapshot([{'pgid': starter_pgid, 'status': 'Signed'},
                         {'pgid': backlog_pgid, 'status': 'Signed'}],
                        year=2027, stage='offseason', offseason_stage=1, week_index=0)
        snap['franchise']['league_id'] = league
        logs = []
        res = ws.bootstrap_new_people(DSN, snap, season=2027, log_fn=logs.append)
        assert res['applied'] is False and res['initialised'] == 0, res
        assert res.get('reason') == 'no_new_pgids', res    # the backlog is excluded before the full pass (N3)
        assert not any('first appeared before season' in line for line in logs)   # the weekly line is retired
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute('''SELECT count(*) FROM persona_lifecycle_bindings
                           WHERE universe_id = %s AND namespace = %s AND external_id = %s''',
                        (uid, L.pgid_namespace(universe), str(backlog_pgid)))
            assert cur.fetchone()[0] == 0                      # nothing keyed to the wrong season
            cur.execute('SELECT count(*) FROM persona_lifecycle_people WHERE universe_id = %s', (uid,))
            assert cur.fetchone()[0] == 1                      # only the anchor: nothing initialised
    finally:
        _cleanup(DSN, uid, [starter_pgid, backlog_pgid])


@pytest.mark.skipif(not DSN, reason='set PERSONALITY_BIND_TEST_DSN to a mu_scratch_* database')
def test_a_backlog_pgid_beside_a_new_one_binds_the_newcomer_and_leaves_the_backlog_pending(monkeypatch):
    """M-3230 N3: the pre-check's backlog exclusion must not swallow a genuinely new pgid in the same snapshot.

    One snapshot carries the backlog pgid (its `player_seasons` history starts in 2026, so it is before the 2027
    cutoff) beside a new pgid whose first season is 2027. `_arrivals_precheck` must count the new one and therefore
    return a non-zero `new_count`, so the hook takes the full path and applies: the newcomer is initialised and his
    `db-player` alias binds at the staff stop, while the backlog pgid is allocated nothing and stays unbound
    (`pending/arrival_before_cutoff`, M-3188 M3). A pre-check whose exclusion is too wide — one that drops the new
    pgid too — returns `no_new_pgids`, applies nothing and fails every assertion here; widening the exclusion to
    `< cutoff` → `<= cutoff` reproduces that and was used to check this case has teeth.
    """
    import psycopg

    _scratch(DSN)
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', '1')
    from pipeline import watch_save as ws

    tag = uuid.uuid4()
    league = str(990000000 + (tag.int % 10000000))
    starter_pgid = 960000001 + (tag.int % 9000)
    backlog_pgid = 965000001 + (tag.int % 9000)
    new_pgid = 975000001 + (tag.int % 9000)
    anchor = snapshot([{'pgid': starter_pgid, 'status': 'Signed'}], year=2026, stage='nflseason', week_index=1)
    anchor['franchise']['league_id'] = league
    universe = L.new_universe(league, L.snapshot_sha256(anchor), 2026, universe_uuid=tag)
    uid = universe['universe_id']
    try:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            _stamp(cur, league)
            S.register_universe(cur, universe)
            S.initialize_person(cur, uid, 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, f'mixed-{tag}')), 'generated',
                                2026, cutoff=START, receipt={'evidence': 'pg arrivals anchor'},
                                aliases=[dict(namespace=L.pgid_namespace(universe), external_id=str(starter_pgid))])
            # The load's rows, written before the hook as the ingest does: the backlog pgid has 2026 history, the
            # newcomer's first season is the cutoff season itself, so only the former is excluded by the pre-check.
            backlog_id = _next_player_id(cur)
            new_id = backlog_id + 1
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (backlog_id, 'Mu Pg Mixed Backlog', backlog_pgid))
            cur.execute('INSERT INTO player_seasons (player_id, season) VALUES (%s, 2026)', (backlog_id,))
            cur.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (%s, %s, %s)',
                        (new_id, 'Mu Pg Mixed Newcomer', new_pgid))
            cur.execute('INSERT INTO player_seasons (player_id, season) VALUES (%s, 2027)', (new_id,))
            conn.commit()

        snap = snapshot([{'pgid': starter_pgid, 'status': 'Signed'},
                         {'pgid': backlog_pgid, 'status': 'Signed'},
                         {'pgid': new_pgid, 'status': 'Signed'}],
                        year=2027, stage='offseason', offseason_stage=1, week_index=0)
        snap['franchise']['league_id'] = league
        res = ws.bootstrap_new_people(DSN, snap, season=2027, log_fn=lambda *_: None)
        # The newcomer is counted as new, so the hook applies instead of returning `no_new_pgids`.
        assert res['applied'] is True, res
        assert res['initialised'] == 1 and res['scopes'] == ['arrival:2027'], res
        assert res['bound'] == 1, res           # the newcomer's db-player alias; the backlog row stays unbound
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            cur.execute('''SELECT source_person_id, valid_from FROM persona_lifecycle_bindings
                           WHERE universe_id = %s AND namespace = %s AND external_id = %s''',
                        (uid, L.pgid_namespace(universe), str(new_pgid)))
            row = cur.fetchone()
            assert row is not None and row[1] == STAFF_STOP                       # keyed at this cutoff's stop
            assert str(row[0]) == L.roster_person_id(uid, 2027, new_pgid)         # arrival:2027, keyed once
            # The backlog pgid is left pending: no identity and no binding at all, in any namespace.
            cur.execute('SELECT count(*) FROM persona_lifecycle_bindings WHERE universe_id = %s AND external_id = %s',
                        (uid, str(backlog_pgid)))
            assert cur.fetchone()[0] == 0
            cur.execute('''SELECT count(*) FROM persona_lifecycle_bindings
                           WHERE universe_id = %s AND namespace = 'db-player' AND external_id = %s''',
                        (uid, str(backlog_id)))
            assert cur.fetchone()[0] == 0
            cur.execute('SELECT count(*) FROM persona_lifecycle_people WHERE universe_id = %s', (uid,))
            assert cur.fetchone()[0] == 2          # the anchor and the newcomer, never the backlog pgid
            cur.execute('SELECT count(*) FROM persona_lifecycle_people WHERE universe_id = %s AND birth_key = %s',
                        (uid, 'source:' + L.roster_person_id(uid, 2027, backlog_pgid)))
            assert cur.fetchone()[0] == 0
    finally:
        _cleanup(DSN, uid, [starter_pgid, backlog_pgid, new_pgid])
