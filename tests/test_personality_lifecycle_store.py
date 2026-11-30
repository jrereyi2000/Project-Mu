"""Lifecycle persistence (docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.2-§2.6, §4).

Offline: an in-memory SQLite database built from the real migrations (persona tables from 2027_01_09, core
sidecars from 2027_01_16, the core-extension event columns, and 2027_01_24), driven through the psycopg-like
FakeCursor from the inbox tests, so personality.store and lifecycle_store run their real SQL. PostgreSQL-only
pieces (advisory locks, information_schema) are stubbed. The opt-in scratch-schema case at the end needs
PERSONALITY_LIFECYCLE_TEST_DSN naming a scratch database.
"""
from copy import deepcopy
import os
import pathlib
import re
import sqlite3
import uuid

import pytest

from personality import core, lifecycle as L, lifecycle_store as S, store
from tests.test_inbox_store import FakeCursor, sqlite_ddl
from tests.test_personality_lifecycle import START, classes, manifest_for, snapshot, universe, by_pgid

ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / 'db' / 'migrations'
LIFECYCLE = MIGRATIONS / '2027_01_24_personality_lifecycle.sql'


def _blocks(sql, *tables):
    return '\n'.join(re.search(rf'CREATE TABLE IF NOT EXISTS {t} \(.*?\n\);', sql, re.S).group(0) for t in tables)


def lifecycle_ddl():
    return sqlite_ddl(re.sub(r'DO \$\$.*?END \$\$;', '', LIFECYCLE.read_text(), flags=re.S))


def build_db(stamp=None):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.create_function('hashtextextended', 2, lambda text, seed: hash(text) & 0xFFFF)
    conn.create_function('pg_advisory_xact_lock', 1, lambda key: None)
    personas = (MIGRATIONS / '2027_01_09_personas.sql').read_text()
    conn.executescript(sqlite_ddl(_blocks(personas, 'persona_sliders', 'persona_traits', 'persona_trait_history')))
    conn.executescript(sqlite_ddl((MIGRATIONS / '2027_01_16_personality_core.sql').read_text()))
    for column in ("kind TEXT NOT NULL DEFAULT 'evolution'", 'effective_tick INTEGER', 'actor TEXT', 'seq INTEGER',
                   'recorded_at TEXT'):
        conn.execute(f'ALTER TABLE persona_core_events ADD COLUMN {column}')
    conn.execute('''CREATE TABLE persona_core_links (universe_id TEXT, from_type TEXT, from_id TEXT, to_type TEXT,
                    to_id TEXT, link_kind TEXT, effective_season INTEGER, effective_tick INTEGER, receipt TEXT)''')
    conn.executescript(lifecycle_ddl())
    conn.execute('CREATE TABLE league_state (id INTEGER PRIMARY KEY, madden_league_id INTEGER)')
    conn.execute('INSERT INTO league_state VALUES (1, ?)', (stamp,))
    return conn


class Cursor(FakeCursor):
    def __init__(self, conn):
        super().__init__(conn)
        self.conn = conn


@pytest.fixture
def cur(monkeypatch):
    c = Cursor(build_db())

    def columns(cursor, table):
        return {r[1] for r in cursor.conn.execute(f'PRAGMA table_info({table})').fetchall()}
    monkeypatch.setattr(S, '_columns', columns)
    return c


def review(manifest, **kw):
    r = dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'], decision='approve',
             reason='fixture review', reviewed_at='2026-11-04')
    r.update(kw)
    return r


def apply(cur, manifest):
    return S.apply_lifecycle(cur, manifest, expected_hash=manifest['manifest_sha256'], review_receipt=review(manifest))


def count(cur, table):
    cur.execute(f'SELECT count(*) FROM {table}')
    return cur.fetchone()[0]


# ---------- migration ----------

def test_migration_requires_core_verifies_fingerprint_and_seeds_nothing():
    sql = LIFECYCLE.read_text()
    assert 'INSERT INTO' not in sql
    assert "2027_01_16_personality_core.sql" in sql and 'RAISE EXCEPTION' in sql
    fingerprint = re.search(r"IS DISTINCT FROM '([^']+)'", sql).group(1)
    assert tuple(fingerprint.split(',')) == S.FINGERPRINT
    conn = build_db()
    conn.executescript(lifecycle_ddl())                     # rerun is harmless; the DO block checks the columns
    got = sorted(f'{t}.{r[1]}' for t in S.TABLES for r in conn.execute(f'PRAGMA table_info({t})'))
    assert tuple(got) == S.FINGERPRINT


def test_schema_check_rejects_a_different_schema(cur, monkeypatch):
    S.check_schema(cur)
    monkeypatch.setattr(S, '_columns', lambda c, t: {'universe_id'})
    with pytest.raises(L.StaleError, match='fingerprint'):
        S.check_schema(cur)


# ---------- apply / replay ----------

def test_apply_initializes_every_person_once_with_aliases_and_receipt(cur):
    m = manifest_for()
    receipt = apply(cur, m)
    assert receipt['counts']['initialized'] == 5 and not receipt['replay']
    assert count(cur, 'persona_core_profiles') == 5 and count(cur, 'persona_lifecycle_people') == 5
    assert count(cur, 'persona_lifecycle_bindings') == 10 and count(cur, 'persona_core_aliases') == 10
    starter = by_pgid(m, 101)[0]
    ident = store.resolve_alias(cur, m['universe']['universe_id'], 'player', 'save-pgid:1', '101')
    assert ident.persona_id == starter['persona_id']
    assert L.profile_hash(store.read(cur, ident)) == starter['proposed_profile_hash']
    again = apply(cur, m)                                   # exact replay returns the stored receipt
    assert again['replay'] and again['after_sha256'] == receipt['after_sha256']
    assert count(cur, 'persona_core_profiles') == 5
    assert count(cur, 'persona_lifecycle_batches') == 1


def test_a_standing_rule_review_applies_an_arrival_manifest(cur):
    """The hook's own receipt shape (M-3212): the rule, not a person, and only arrival/class scopes."""
    from tests import test_personality_lifecycle_arrivals as ARR
    inv = ARR.inventory(ARR.snapshot([dict(pgid=777, status='Signed')], draft_class=False), ARR.LATER, {},
                        'arrival:2027')
    m = ARR.manifest(inv)
    assert L.receipt_scopes(m) == ['arrival:2027']
    receipt = S.apply_lifecycle(cur, m, expected_hash=m['manifest_sha256'],
                                review_receipt=review(m, reviewer=L.STANDING_ARRIVAL_RULE, approved_by='JR',
                                                      approval_ref='M-3164 D1–D4', scopes=['arrival:2027']))
    assert receipt['counts']['initialized'] == 1
    cur.execute('SELECT review_receipt FROM persona_lifecycle_batches')
    assert L.STANDING_ARRIVAL_RULE in str(cur.fetchone()[0])


def test_a_standing_rule_review_is_refused_for_a_starting_roster_manifest(cur):
    """`manifest_for()` classifies the anchor roster, so its scopes are roster:2026/person: — not a standing rule."""
    m = manifest_for()
    with pytest.raises(L.LifecycleError, match='only arrival:/class: scopes'):
        S.apply_lifecycle(cur, m, expected_hash=m['manifest_sha256'],
                          review_receipt=review(m, reviewer=L.STANDING_ARRIVAL_RULE, approved_by='JR',
                                                approval_ref='M-3164 D1–D4'))
    assert count(cur, 'persona_lifecycle_batches') == 0 and count(cur, 'persona_lifecycle_people') == 0


def test_apply_rejects_wrong_hash_review_and_stale_state(cur):
    m = manifest_for()
    with pytest.raises(L.StaleError):
        S.apply_lifecycle(cur, m, expected_hash='0' * 64, review_receipt=review(m))
    with pytest.raises(L.StaleError):
        S.apply_lifecycle(cur, m, expected_hash=m['manifest_sha256'],
                          review_receipt=review(m, reviewed_manifest_sha256='f' * 64))
    with pytest.raises(L.LifecycleError):
        S.apply_lifecycle(cur, m, expected_hash=m['manifest_sha256'], review_receipt=review(m, decision='reject'))
    apply(cur, m)
    later = manifest_for(snapshot([dict(pgid=777, status='Draft')]), cutoff=dict(season=2027, phase='draft',
                                                                                    sequence=0), uni=universe())
    with pytest.raises(L.StaleError, match='changed since preview'):    # previewed against an empty state
        apply(cur, later)
    assert count(cur, 'persona_lifecycle_batches') == 1


def test_conflicting_batch_same_hash_different_payload(cur):
    m = manifest_for()
    apply(cur, m)
    cur.execute('UPDATE persona_lifecycle_batches SET manifest = ?', ('{"x": 1}',))
    with pytest.raises(L.StaleError, match='different payload'):
        apply(cur, m)


def test_replay_preview_from_export_retains_and_applies_cleanly(cur):
    m = manifest_for()
    apply(cur, m)
    export = S.export_state(cur, m['universe']['universe_id'])
    assert len(export['people']) == 5 and export['universe']['league_id'] == 'LEAGUE-1'
    replay = manifest_for(existing=export)
    assert {p['action'] for p in replay['people'] if p['source'].get('pgid') != 901} == {'retain'}
    r = apply(cur, replay)
    assert r['counts']['retained'] == 5 and count(cur, 'persona_core_profiles') == 5


def test_later_class_entry_and_rookie_handoff_keep_one_profile(cur):
    m = manifest_for()
    apply(cur, m)
    uid = m['universe']['universe_id']
    export = S.export_state(cur, uid)
    later = snapshot([dict(pgid=201, status='Signed'), dict(pgid=301, status='Draft')])
    cutoff = dict(season=2027, phase='post_draft', sequence=0)
    nxt = manifest_for(later, cls=classes(L.validate_receipt(dict(
        origin='generated', source_ref='f', source_sha256='0' * 64, reviewer='JR', reason='class',
        reviewed_at='x', effective_at='x', scope='class:2028'))), existing=export, cutoff=cutoff, uni=universe())
    assert by_pgid(nxt, 201)[0]['action'] == 'retain' and by_pgid(nxt, 301)[0]['action'] == 'initialize'
    apply(cur, nxt)
    assert count(cur, 'persona_core_profiles') == 6
    rookie = by_pgid(m, 201)[0]
    S.bind_person(cur, uid, 'player', rookie['source_person_id'], [dict(namespace='db-player', external_id='55')],
                  cutoff=cutoff, receipt=dict(handoff='same_pgid_lifetime'))
    assert store.resolve_alias(cur, uid, 'player', 'db-player', '55').persona_id == rookie['persona_id']
    with pytest.raises(L.StaleError):
        S.bind_person(cur, uid, 'player', by_pgid(m, 101)[0]['source_person_id'],
                      [dict(namespace='db-player', external_id='55')], cutoff=cutoff, receipt={})


def test_jr_edit_before_first_use_is_stored_as_reviewed(cur):
    m = deepcopy(manifest_for())
    person = by_pgid(m, 101)[0]
    s = person['proposed_profile']['sliders']
    hi, lo = max(s, key=s.get), min(s, key=s.get)
    s[hi] -= 1
    s[lo] += 1
    m = L.finalize_manifest(m)
    apply(cur, m)
    ident = L.identity(m['universe']['universe_id'], 'player', person['source_person_id'])
    stored = store.read(cur, ident)
    assert stored['sliders'] == s and stored['revision'] == 0
    assert stored['traits'] == by_pgid(m, 101)[0]['proposed_profile']['traits']


def test_legacy_collision_and_league_stamp(cur, monkeypatch):
    m = manifest_for()
    cur.execute('UPDATE league_state SET madden_league_id = 999 WHERE id = 1')
    with pytest.raises(L.StaleError, match='stamped'):
        apply(cur, m)
    cur.execute('UPDATE league_state SET madden_league_id = NULL WHERE id = 1')
    pid = by_pgid(m, 101)[0]['persona_id']
    cur.execute('''INSERT INTO persona_sliders (persona_type, persona_id, temperament, sociability, confidence,
                   openness, warmth, drive) VALUES ('player', %s, 5, 5, 5, 5, 5, 5)''', (pid,))
    with pytest.raises(L.StaleError):                       # a legacy row the preview didn't see
        apply(cur, m)
    assert count(cur, 'persona_core_profiles') == 0          # atomic: nothing from the batch survived


def test_forced_failure_after_core_write_rolls_back_whole_batch(cur, monkeypatch):
    m = manifest_for()
    real = S._insert_person
    calls = []

    def boom(*a, **k):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError('injected')
        return real(*a, **k)
    monkeypatch.setattr(S, '_insert_person', boom)
    with pytest.raises(RuntimeError):
        apply(cur, m)
    for table in ('persona_core_profiles', 'persona_sliders', 'persona_lifecycle_people', 'persona_core_aliases',
                  'persona_lifecycle_universes', 'persona_lifecycle_batches'):
        assert count(cur, table) == 0, table


def test_universe_registration_is_immutable(cur):
    u = universe()
    S.register_universe(cur, u)
    S.register_universe(cur, u)
    with pytest.raises(L.StaleError):
        S.register_universe(cur, dict(u, initial_snapshot_sha256='a' * 64))
    other = L.new_universe('LEAGUE-1', 'b' * 64, 2026)
    with pytest.raises(L.StaleError, match='registered'):
        S.register_universe(cur, other)


# ---------- import (register from this snapshot) ----------

def stamped(monkeypatch, stamp='LEAGUE-1'):
    """A cursor over a database whose league_state carries `stamp` (None: never loaded)."""
    c = Cursor(build_db(stamp=stamp))
    monkeypatch.setattr(S, '_columns',
                        lambda cursor, table: {r[1] for r in cursor.conn.execute(f'PRAGMA table_info({table})')})
    return c


def test_import_universe_registers_once_and_replays(monkeypatch):
    c = stamped(monkeypatch)
    u = universe()
    got = S.import_universe(c, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert got == dict(universe_id=u['universe_id'], league_id='LEAGUE-1',
                       initial_snapshot_sha256=u['initial_snapshot_sha256'], reused=False)
    assert count(c, 'persona_lifecycle_universes') == 1
    again = S.import_universe(c, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert again['reused'] is True
    assert count(c, 'persona_lifecycle_universes') == 1


def test_import_universe_registers_on_a_stamped_database(monkeypatch):
    c = stamped(monkeypatch, stamp='LEAGUE-1')
    u = universe()
    assert S.import_universe(c, u, league_id='LEAGUE-1',
                             snapshot_sha256=u['initial_snapshot_sha256'])['reused'] is False


def test_import_universe_refuses_a_snapshot_from_another_league(cur):
    u = universe()
    with pytest.raises(L.StaleError, match='snapshot is for league OTHER'):
        S.import_universe(cur, u, league_id='OTHER', snapshot_sha256=u['initial_snapshot_sha256'])
    assert count(cur, 'persona_lifecycle_universes') == 0


def test_import_universe_refuses_a_different_snapshot_fingerprint(cur):
    u = universe()
    with pytest.raises(L.StaleError, match='fingerprint'):
        S.import_universe(cur, u, league_id='LEAGUE-1', snapshot_sha256='c' * 64)
    assert count(cur, 'persona_lifecycle_universes') == 0


def test_import_universe_refuses_a_database_stamped_for_another_league(monkeypatch):
    c = stamped(monkeypatch, stamp='OTHER-LEAGUE')
    u = universe()
    with pytest.raises(L.StaleError, match='stamped for league OTHER-LEAGUE'):
        S.import_universe(c, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert count(c, 'persona_lifecycle_universes') == 0


def test_import_universe_refuses_a_database_with_no_league_stamp(cur):
    u = universe()
    with pytest.raises(L.StaleError, match='madden_league_id is not set'):
        S.import_universe(cur, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert count(cur, 'persona_lifecycle_universes') == 0


def test_import_universe_refuses_a_changed_record_for_the_same_universe(monkeypatch):
    c = stamped(monkeypatch)
    u = universe()
    S.import_universe(c, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    changed = dict(u, initial_snapshot_sha256='d' * 64)
    with pytest.raises(L.StaleError, match='immutable'):
        S.import_universe(c, changed, league_id='LEAGUE-1', snapshot_sha256='d' * 64)
    assert count(c, 'persona_lifecycle_universes') == 1


def test_import_universe_refuses_a_second_universe_for_the_league(monkeypatch):
    c = stamped(monkeypatch)
    u = universe()
    S.import_universe(c, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    other = L.new_universe('LEAGUE-1', u['initial_snapshot_sha256'], 2026)
    with pytest.raises(L.StaleError, match='registered to'):
        S.import_universe(c, other, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert count(c, 'persona_lifecycle_universes') == 1


# ---------- import identities (the reviewed manifest for a tuning database) ----------

def import_identities(cur, m, **kw):
    args = dict(league_id=str(m['universe']['league_id']), snapshot_sha256=L.snapshot_sha256(snapshot()),
                expected_hash=m['manifest_sha256'], review_receipt=review(m))
    args.update(kw)
    return S.import_identities(cur, m, **args)


def players_table(cur, rows):
    """The game schema's one table this store reads: players.id -> players.madden_pgid (as the ingest writes it)."""
    cur.conn.execute('CREATE TABLE players (id INTEGER PRIMARY KEY, player_name TEXT, madden_pgid INTEGER)')
    for player_id, pgid in rows:
        cur.conn.execute('INSERT INTO players (id, player_name, madden_pgid) VALUES (?, ?, ?)',
                         (player_id, 'Player %s' % player_id, pgid))


def test_import_identities_applies_a_reviewed_manifest_and_replays(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    r = import_identities(cur, m)
    assert r['counts']['initialized'] == 5 and not r['replay']
    assert count(cur, 'persona_core_profiles') == 5 and count(cur, 'persona_lifecycle_people') == 5
    assert count(cur, 'persona_lifecycle_universes') == 1          # the apply registers the universe itself
    assert import_identities(cur, m)['replay'] is True
    assert count(cur, 'persona_lifecycle_batches') == 1 and count(cur, 'persona_core_profiles') == 5


def test_import_identities_applies_after_register(monkeypatch):
    cur = stamped(monkeypatch)
    u = universe()
    S.import_universe(cur, u, league_id='LEAGUE-1', snapshot_sha256=u['initial_snapshot_sha256'])
    assert import_identities(cur, manifest_for())['counts']['initialized'] == 5
    assert count(cur, 'persona_lifecycle_universes') == 1


def test_import_identities_refuses_a_snapshot_from_another_league(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    with pytest.raises(L.StaleError, match='snapshot is for league OTHER'):
        import_identities(cur, m, league_id='OTHER')
    assert count(cur, 'persona_core_profiles') == 0 and count(cur, 'persona_lifecycle_universes') == 0


def test_import_identities_refuses_a_manifest_previewed_from_another_snapshot(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    with pytest.raises(L.StaleError, match='previewed from a different snapshot'):
        import_identities(cur, m, snapshot_sha256='e' * 64)
    assert count(cur, 'persona_core_profiles') == 0


def test_import_identities_refuses_a_database_stamped_for_another_league(monkeypatch):
    c = stamped(monkeypatch, stamp='OTHER-LEAGUE')
    with pytest.raises(L.StaleError, match='stamped for league OTHER-LEAGUE'):
        import_identities(c, manifest_for())
    assert count(c, 'persona_core_profiles') == 0 and count(c, 'persona_lifecycle_universes') == 0


def test_import_identities_refuses_a_database_with_no_league_stamp(monkeypatch):
    c = stamped(monkeypatch, stamp=None)
    with pytest.raises(L.StaleError, match='madden_league_id is not set'):
        import_identities(c, manifest_for())
    assert count(c, 'persona_core_profiles') == 0


def test_import_identities_refuses_a_league_registered_to_another_universe(monkeypatch):
    c = stamped(monkeypatch)
    other = L.new_universe('LEAGUE-1', L.snapshot_sha256(snapshot()), 2026)
    S.import_universe(c, other, league_id='LEAGUE-1', snapshot_sha256=other['initial_snapshot_sha256'])
    with pytest.raises(L.StaleError, match='registered to'):
        import_identities(c, manifest_for())
    assert count(c, 'persona_core_profiles') == 0


def test_bind_db_players_joins_the_loaded_players_to_their_save_pgid_identity(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    applied = import_identities(cur, m)
    uid = m['universe']['universe_id']
    players_table(cur, [(11, 101), (12, 102), (13, 103), (14, 999), (15, None)])
    got = S.bind_db_players(cur, m)
    assert got == dict(universe_id=uid, bound=3, already=0, no_binding=1, no_pgid=1)
    assert store.resolve_alias(cur, uid, 'player', 'db-player', '11').persona_id == by_pgid(m, 101)[0]['persona_id']
    assert S.resolve_person(cur, uid, 'player', 'db-player', '11', cutoff=START, feature='x')['status'] == 'ready'
    again = S.bind_db_players(cur, m)
    assert (again['bound'], again['already']) == (0, 3)
    assert count(cur, 'persona_lifecycle_bindings') == 13           # 10 from the manifest + 3 db-player
    assert count(cur, 'persona_core_aliases') == 13
    cur.execute("SELECT receipt FROM persona_lifecycle_bindings WHERE namespace='db-player' AND external_id='11'")
    receipt = cur.fetchone()[0]
    assert receipt['evidence'] == 'db-player join' and receipt['batch_id'] == applied['batch_id']
    assert receipt['status'] == 'applied' and receipt['after_sha256'] == applied['after_sha256']


def test_bind_db_players_is_atomic_and_never_overwrites_another_person(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    import_identities(cur, m)
    uid = m['universe']['universe_id']
    players_table(cur, [(11, 101), (12, 102)])
    S.bind_person(cur, uid, 'player', by_pgid(m, 101)[0]['source_person_id'],
                  [dict(namespace='db-player', external_id='12')], cutoff=START, receipt=dict(x=1))
    with pytest.raises(L.StaleError):                                # row 12's pgid belongs to another identity
        S.bind_db_players(cur, m)
    assert count(cur, 'persona_lifecycle_bindings') == 11            # the batch binding rolled back with it
    assert store.resolve_alias(cur, uid, 'player', 'db-player', '11') is None


def test_bind_db_players_requires_the_manifests_own_applied_batch(monkeypatch):
    """The evidence is the batch row, not a hash string: unapplied, reverted and changed manifests write nothing."""
    cur = stamped(monkeypatch)
    m = manifest_for()
    players_table(cur, [(11, 101)])
    with pytest.raises(L.StaleError, match='no applied batch'):
        S.bind_db_players(cur, m)                                    # valid, previewed, never applied
    assert count(cur, 'persona_lifecycle_bindings') == 0
    r = import_identities(cur, m)
    with pytest.raises(L.StaleError, match='players table is missing'):
        cur.conn.execute('DROP TABLE players')
        S.bind_db_players(cur, m)
    S.revert_batch(cur, m['manifest_sha256'], expected_after_hash=r['after_sha256'], review_receipt=review(m))
    with pytest.raises(L.StaleError, match='reverted'):
        S.bind_db_players(cur, m)
    assert count(cur, 'persona_lifecycle_bindings') == 0


def test_bind_db_players_refuses_a_changed_manifest_that_keeps_its_id(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    import_identities(cur, m)
    players_table(cur, [(11, 101)])
    changed = deepcopy(m)
    changed['note'] = 'edited after JR reviewed it'
    with pytest.raises(L.LifecycleError, match='invalid manifest'):
        S.bind_db_players(cur, changed)
    assert count(cur, 'persona_lifecycle_bindings') == 10


def test_bind_db_players_refuses_a_registration_from_another_universe(monkeypatch):
    cur = stamped(monkeypatch)
    m = manifest_for()
    import_identities(cur, m)
    other = L.new_universe('LEAGUE-1', 'c' * 64, 2026)
    cur.execute('UPDATE persona_lifecycle_universes SET registration = ? WHERE universe_id = ?',
                (other, m['universe']['universe_id']))
    players_table(cur, [(11, 101)])
    with pytest.raises(L.StaleError, match='not the one this database registered'):
        S.bind_db_players(cur, m)
    assert count(cur, 'persona_lifecycle_bindings') == 10


def test_bind_db_players_refuses_to_backdate_a_later_pgid_binding(monkeypatch):
    """A 2027 save-pgid binding cannot be dated by a 2026 manifest: the whole pass refuses, nothing is written."""
    cur = stamped(monkeypatch)
    m = manifest_for()
    import_identities(cur, m)
    uid = m['universe']['universe_id']
    late = dict(START, season=2027)
    S.initialize_person(cur, uid, 'player', 'a5bb6390-5968-44ef-bf10-fb08ab8a3075', 'generated', 2027,
                        cutoff=late, receipt={'evidence': 'fixture rookies'},
                        aliases=[dict(namespace=L.pgid_namespace(m['universe']), external_id='777')])
    players_table(cur, [(11, 101), (21, 777)])
    with pytest.raises(L.StaleError, match='after this manifest'):
        S.bind_db_players(cur, m)
    assert count(cur, 'persona_lifecycle_bindings') == 12            # 10 from the manifest + the 2027 pgid
    assert store.resolve_alias(cur, uid, 'player', 'db-player', '11') is None
    assert store.resolve_alias(cur, uid, 'player', 'db-player', '21') is None


# ---------- revert ----------

def test_revert_removes_exclusive_rows_and_keeps_receipt(cur):
    m = manifest_for()
    r = apply(cur, m)
    with pytest.raises(L.StaleError):
        S.revert_batch(cur, m['manifest_sha256'], expected_after_hash='0' * 64, review_receipt=review(m))
    out = S.revert_batch(cur, m['manifest_sha256'], expected_after_hash=r['after_sha256'], review_receipt=review(m))
    assert out['removed'] == dict(bindings=10, profiles=5)
    for table in ('persona_core_profiles', 'persona_sliders', 'persona_traits', 'persona_trait_history',
                  'persona_core_aliases', 'persona_lifecycle_people', 'persona_lifecycle_bindings'):
        assert count(cur, table) == 0, table
    assert count(cur, 'persona_core_catalogues') == 1 and count(cur, 'persona_lifecycle_universes') == 1
    cur.execute('SELECT status FROM persona_lifecycle_batches')
    assert cur.fetchone()[0] == 'reverted'
    with pytest.raises(L.StaleError, match='reverted'):
        apply(cur, m)


def test_revert_refused_after_downstream_use(cur):
    m = manifest_for()
    r = apply(cur, m)
    uid = m['universe']['universe_id']
    starter = by_pgid(m, 101)[0]
    S.bind_person(cur, uid, 'player', starter['source_person_id'], [dict(namespace='db-player', external_id='9')],
                  cutoff=START, receipt=dict(x=1))
    with pytest.raises(L.StaleError, match='gained'):
        S.revert_batch(cur, m['manifest_sha256'], expected_after_hash=r['after_sha256'], review_receipt=review(m))
    assert count(cur, 'persona_core_profiles') == 5


def test_revert_refused_after_evolution_receipt(cur):
    m = manifest_for()
    r = apply(cur, m)
    ident = L.identity(m['universe']['universe_id'], 'player', by_pgid(m, 101)[0]['source_person_id'])
    p = store.read(cur, ident)
    store.change(cur, ident, dict(event_id='e1', source_event_id='s1', season=2027, expected_revision=0, kind='trait',
                                  remove=p['traits'][0], reason='fixture', rule_version='v1'))
    with pytest.raises(L.StaleError):
        S.revert_batch(cur, m['manifest_sha256'], expected_after_hash=r['after_sha256'], review_receipt=review(m))


# ---------- resolution ----------

def test_resolve_ready_missing_future_quarantined_and_corrupt(cur):
    m = manifest_for()
    apply(cur, m)
    uid = m['universe']['universe_id']
    r = S.resolve_person(cur, uid, 'player', 'save-pgid:1', '101', cutoff=START, feature='contracts')
    assert r['status'] == 'ready' and r['view']['status'] == 'stored' and r['profile_revision'] == 0
    missing = S.resolve_person(cur, uid, 'player', 'save-pgid:1', '4040', cutoff=START, feature='contracts')
    assert missing['status'] == 'missing' and missing['view']['status'] == 'missing'
    assert set(missing['view']['sliders'].values()) == {5}
    early = dict(season=2025, phase='playoffs', sequence=0)
    assert S.resolve_person(cur, uid, 'player', 'save-pgid:1', '101', cutoff=early,
                            feature='contracts')['status'] == 'future'
    spid = by_pgid(m, 102)[0]['source_person_id']
    cur.execute("UPDATE persona_lifecycle_people SET state='quarantined' WHERE source_person_id=%s", (spid,))
    assert S.resolve_person(cur, uid, 'player', 'save-pgid:1', '102', cutoff=START,
                            feature='contracts')['status'] == 'quarantined'
    pid = by_pgid(m, 103)[0]['persona_id']
    cur.execute("UPDATE persona_core_profiles SET metadata='{\"broken\": true}' WHERE persona_id=%s", (pid,))
    with pytest.raises(Exception):
        S.resolve_person(cur, uid, 'player', 'save-pgid:1', '103', cutoff=START, feature='contracts')


def test_resolve_as_of_after_evolution(cur):
    m = manifest_for()
    apply(cur, m)
    uid = m['universe']['universe_id']
    ident = L.identity(uid, 'player', by_pgid(m, 101)[0]['source_person_id'])
    before = store.read(cur, ident)
    store.change(cur, ident, dict(event_id='e1', source_event_id='s1', season=2028, expected_revision=0, kind='trait',
                                  remove=before['traits'][0], reason='fixture', rule_version='v1'))
    then = S.resolve_person(cur, uid, 'player', 'save-pgid:1', '101', cutoff=dict(season=2027, phase='draft',
                                                                                  sequence=0), feature='x')
    assert then['view']['traits'] == before['traits']
    with pytest.raises(S.HistoricalResolutionError):
        S.resolve_person(cur, uid, 'player', 'save-pgid:1', '101', cutoff=dict(season=2028, phase='draft',
                                                                               sequence=0), feature='x')
    now = S.resolve_person(cur, uid, 'player', 'save-pgid:1', '101', cutoff=dict(season=2028, phase='draft',
                                                                                 sequence=0), feature='x', current=True)
    assert now['profile_revision'] == 1


def test_require_ready_observe_and_enforce(cur):
    m = manifest_for()
    apply(cur, m)
    uid = m['universe']['universe_id']
    refs = [dict(universe_id=uid, role='player', namespace='save-pgid:1', external_id='101'),
            dict(universe_id=uid, role='player', namespace='save-pgid:1', external_id='4040')]
    report = S.require_ready(cur, refs, cutoff=START, feature='contracts', mode='observe')
    assert report['ready'] == 1 and len(report['unresolved']) == 1 and not report['blocked']
    with pytest.raises(S.NotReadyError) as e:
        S.require_ready(cur, refs, cutoff=START, feature='contracts', mode='enforce')
    assert e.value.report['blocked'] and e.value.code == L.EXIT_UNRESOLVED
    refs[1]['required'] = False
    assert S.require_ready(cur, refs, cutoff=START, feature='contracts', mode='enforce')['ready'] == 1


# ---------- creator hooks ----------

def test_initialize_person_once_archive_and_close_binding(cur):
    u = universe()
    S.register_universe(cur, u)
    uid = u['universe_id']
    spid = str(uuid.UUID(int=7))
    first = S.initialize_person(cur, uid, 'coach', spid, 'generated', 2026, cutoff=START,
                                receipt=dict(creator='hiring_cycle', event='c1'),
                                aliases=[dict(namespace='db-coordinator', external_id='3')])
    again = S.initialize_person(cur, uid, 'coach', spid, 'generated', 2027, cutoff=START,
                                receipt=dict(creator='hiring_cycle', event='c1'),
                                aliases=[dict(namespace='db-coach', external_id='12')])
    assert first['created'] and not again['created'] and first['persona_id'] == again['persona_id']
    assert count(cur, 'persona_core_profiles') == 1
    with pytest.raises(L.StaleError):
        S.initialize_person(cur, uid, 'coach', spid, 'real', 2027, cutoff=START, receipt=dict(x=1),
                            profile=dict(traits=[]))
    with pytest.raises(L.LifecycleError):
        S.initialize_person(cur, uid, 'coach', str(uuid.UUID(int=8)), 'unknown', 2026, cutoff=START, receipt={'x': 1})
    assert S.archive_person(cur, uid, 'coach', spid, cutoff=START, reason='row deleted')
    assert not S.archive_person(cur, uid, 'coach', spid, cutoff=START, reason='row deleted')
    r = S.resolve_person(cur, uid, 'coach', 'db-coach', '12', cutoff=START, feature='x')
    assert r['status'] == 'ready' and r['reason'] == 'archived'
    board = dict(namespace='draft:2027:abc', external_id='77')
    S.bind_person(cur, uid, 'coach', spid, [board], cutoff=START, receipt={'x': 1})
    assert count(cur, 'persona_core_aliases') == 3           # board IDs stay lifecycle-only
    assert S.close_binding(cur, uid, 'coach', 'draft:2027:abc', '77', cutoff=dict(season=2026, phase='draft',
                                                                                 sequence=0)) == 1
    assert S.resolve_person(cur, uid, 'coach', 'draft:2027:abc', '77', cutoff=dict(season=2027, phase='draft',
                                                                                   sequence=0),
                            feature='x')['reason'] == 'binding_closed'


def test_initialize_person_needs_registered_universe(cur):
    with pytest.raises(L.StaleError, match='not registered'):
        S.initialize_person(cur, universe()['universe_id'], 'coach', str(uuid.UUID(int=7)), 'generated', 2026,
                            cutoff=START, receipt={'x': 1})


def test_store_never_commits(cur):
    with pytest.raises(AssertionError):
        cur.commit()
    apply(cur, manifest_for())                               # would raise if the store committed


# ---------- opt-in PostgreSQL scratch schema ----------

@pytest.mark.integration
def test_scratch_schema_migration_apply_replay_revert():
    dsn = os.environ.get('PERSONALITY_LIFECYCLE_TEST_DSN')
    if not dsn:
        pytest.skip('explicit scratch DSN required')
    import psycopg
    from psycopg import sql
    conn = psycopg.connect(dsn)
    if conn.info.dbname in ('madden', 'madden_2036', 'postgres', 'template0', 'template1'):
        conn.close()
        pytest.fail('refusing a live/archive/system database')
    c = conn.cursor()
    schema = 'lifecycle_test_' + uuid.uuid4().hex
    try:
        c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        c.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(schema)))
        for name in ('2027_01_09_personas.sql', '2027_01_16_personality_core.sql',
                     '2027_01_29_personality_core_extensions.sql', '2027_01_24_personality_lifecycle.sql'):
            c.execute((MIGRATIONS / name).read_text().replace('BEGIN;', '').replace('COMMIT;', ''))
        c.execute((MIGRATIONS / '2027_01_24_personality_lifecycle.sql').read_text()
                  .replace('BEGIN;', '').replace('COMMIT;', ''))      # rerun verifies the fingerprint
        m = manifest_for()
        r = apply(c, m)
        assert apply(c, m)['replay']
        S.revert_batch(c, m['manifest_sha256'], expected_after_hash=r['after_sha256'], review_receipt=review(m))
    finally:
        conn.rollback()
        conn.close()
