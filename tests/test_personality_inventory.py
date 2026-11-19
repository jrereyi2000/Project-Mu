"""Offline lifecycle inventory CLI (docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.6, §4)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from personality import lifecycle as L
from tests.test_personality_lifecycle import START, classes, snapshot, universe
from tools import personality_inventory as cli

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def files(tmp_path):
    snap = snapshot()
    paths = {}
    for name, value in (('snapshot', snap), ('universe', universe(snap)), ('classifications', classes()),
                        ('cutoff', START)):
        paths[name] = tmp_path / f'{name}.json'
        paths[name].write_text(json.dumps(value))
    paths['out'] = tmp_path / 'manifest.json'
    return paths


def preview_args(f, **extra):
    args = ['preview']
    for name in ('snapshot', 'universe', 'classifications', 'cutoff', 'out'):
        args += ['--' + name, str(f[name])]
    for k, v in extra.items():
        args += ['--' + k, str(v)]
    return args


@pytest.fixture
def no_db(monkeypatch):
    """Offline commands must not import a database driver or the store."""
    import builtins
    real = builtins.__import__

    def guarded(name, *a, **k):
        if name in ('psycopg', 'psycopg2') or name.endswith('lifecycle_store') or name == 'db.db_handler':
            raise AssertionError(f'offline command imported {name}')
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, '__import__', guarded)


def test_preview_writes_golden_manifest_offline(files, no_db):
    assert cli.main(preview_args(files)) == L.EXIT_OK
    manifest = json.loads(files['out'].read_text())
    assert manifest['schema'] == 'personality-lifecycle-v1'
    assert manifest['counts']['by_action'] == {'initialize': 5}
    assert L.validate_manifest(manifest)['valid']
    again = files['out'].with_name('again.json')
    files2 = dict(files, out=again)
    assert cli.main(preview_args(files2)) == L.EXIT_OK
    assert again.read_text() == files['out'].read_text()      # byte-identical replay


def test_unresolved_exit_3_still_writes_manifest(files, no_db):
    files['classifications'].write_text(json.dumps(dict(receipts=[])))
    assert cli.main(preview_args(files)) == L.EXIT_UNRESOLVED
    manifest = json.loads(files['out'].read_text())
    assert manifest['counts']['by_action'] == {'pending': 5}


def test_invalid_input_exit_2(files, no_db):
    files['cutoff'].write_text(json.dumps(dict(season=2026, phase='lunch', sequence=0)))
    assert cli.main(preview_args(files)) == L.EXIT_INVALID
    files['cutoff'].write_text(json.dumps(START))
    uni = json.loads(files['universe'].read_text())
    uni['league_id'] = 'OTHER'
    files['universe'].write_text(json.dumps(uni))
    assert cli.main(preview_args(files)) == L.EXIT_INVALID


def test_changed_version_or_input_invalidates_manifest(files, no_db, capsys):
    cli.main(preview_args(files))
    manifest = json.loads(files['out'].read_text())
    stale = dict(manifest, core_version='personality-core-v0')
    path = files['out'].with_name('stale.json')
    path.write_text(json.dumps(stale))
    assert cli.main(['validate', '--manifest', str(path)]) == L.EXIT_INVALID
    manifest['people'][0]['proposed_profile']['sliders']['drive'] = 10
    path.write_text(json.dumps(manifest))
    assert cli.main(['validate', '--manifest', str(path)]) == L.EXIT_INVALID      # hash no longer matches


def test_validate_rehash_and_compare(files, no_db):
    cli.main(preview_args(files))
    rehashed = files['out'].with_name('rehashed.json')
    assert cli.main(['validate', '--manifest', str(files['out']), '--rehash', '--out', str(rehashed)]) == 0
    diff = files['out'].with_name('diff.json')
    assert cli.main(['compare', '--before', str(files['out']), '--after', str(rehashed), '--out', str(diff)]) == 0
    assert json.loads(diff.read_text())['same']


def test_universe_command(files, no_db, tmp_path):
    out = tmp_path / 'u.json'
    assert cli.main(['universe', '--snapshot', str(files['snapshot']), '--out', str(out)]) == 0
    u = json.loads(out.read_text())
    assert u['league_id'] == 'LEAGUE-1' and u['universe_id'].startswith('mu:')
    assert u['initial_snapshot_sha256'] == L.snapshot_sha256(snapshot())


def test_exports_contain_no_dsn(files, no_db):
    cli.main(preview_args(files))
    text = files['out'].read_text()
    assert 'dsn' not in text.lower() and 'password' not in text.lower() and 'host=' not in text


def test_database_commands_require_explicit_dsn():
    with pytest.raises(SystemExit):
        cli.parser().parse_args(['export', '--universe', 'mu:x', '--out', 'x.json'])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(['apply', '--manifest', 'm', '--review', 'r', '--expect-hash', 'h'])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(['register', '--universe', 'u.json', '--snapshot', 's.json'])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(['bind-players', '--manifest', 'm'])       # no --dsn: never the active franchise


# ---------- register (database, from this snapshot) ----------

class FakeConn:
    """The psycopg connection surface tools.personality_inventory._db uses, over the SQLite cursor."""
    def __init__(self, cur):
        self.cur, self.commits, self.rollbacks, self.closed = cur, 0, 0, False

    class _Ctx:
        def __init__(self, cur):
            self.cur = cur

        def __enter__(self):
            return self.cur

        def __exit__(self, *exc):
            return False

    def cursor(self):
        return FakeConn._Ctx(self.cur)

    def commit(self):
        self.commits += 1
        self.cur.conn.commit()

    def rollback(self):
        self.rollbacks += 1
        self.cur.conn.rollback()

    def close(self):
        self.closed = True


@pytest.fixture
def database(monkeypatch, request):
    """A SQLite build of the real migrations whose league_state stamp is `mark.stamp` (default LEAGUE-1)."""
    from personality import lifecycle_store as S
    from tests.test_personality_lifecycle_store import Cursor, build_db
    stamp = getattr(request, 'param', 'LEAGUE-1')
    cur = Cursor(build_db(stamp=stamp))
    cur.conn.execute('BEGIN')          # sqlite autocommit: an explicit transaction so a dry run's rollback undoes
    monkeypatch.setattr(S, '_columns',
                        lambda cursor, table: {r[1] for r in cursor.conn.execute(f'PRAGMA table_info({table})')})
    conn = FakeConn(cur)
    monkeypatch.setattr(cli, '_connect', lambda dsn: conn)
    return conn


def register_args(files, **extra):
    args = ['register', '--universe', str(files['universe']), '--snapshot', str(files['snapshot']),
            '--dsn', 'host=localhost dbname=fixture user=postgres']
    for k, v in extra.items():
        args += ['--' + k] + ([] if v is True else [str(v)])
    return args


def universes(conn):
    return conn.cur.conn.execute('SELECT count(*) FROM persona_lifecycle_universes').fetchone()[0]


def test_register_imports_the_snapshot_universe_once(files, database, capsys):
    assert cli.main(register_args(files)) == L.EXIT_OK
    first = json.loads(capsys.readouterr().out)
    assert first == dict(universe_id=json.loads(files['universe'].read_text())['universe_id'],
                         league_id='LEAGUE-1', initial_snapshot_sha256=L.snapshot_sha256(snapshot()),
                         reused=False, dry_run=False)
    assert universes(database) == 1 and database.commits == 1
    assert cli.main(register_args(files)) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['reused'] is True
    assert universes(database) == 1


def test_register_dry_run_writes_nothing(files, database, capsys):
    assert cli.main(register_args(files, **{'dry-run': True})) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['dry_run'] is True
    assert database.rollbacks == 1 and database.commits == 0 and universes(database) == 0


def test_register_refuses_a_universe_from_another_snapshot(files, database, capsys):
    other = L.new_universe('LEAGUE-2', L.snapshot_sha256(snapshot()), 2026)
    files['universe'].write_text(json.dumps(other))
    assert cli.main(register_args(files)) == L.EXIT_CONFLICT
    err = capsys.readouterr().err
    assert 'universe is for league LEAGUE-2, the snapshot is for league LEAGUE-1' in err
    assert universes(database) == 0


def test_register_refuses_a_snapshot_fingerprint_mismatch(files, database, capsys):
    u = json.loads(files['universe'].read_text())
    u['initial_snapshot_sha256'] = 'e' * 64
    files['universe'].write_text(json.dumps(u))
    assert cli.main(register_args(files)) == L.EXIT_CONFLICT
    assert 'fingerprint' in capsys.readouterr().err
    assert universes(database) == 0


@pytest.mark.parametrize('database', ['OTHER-LEAGUE'], indirect=True)
def test_register_refuses_a_database_stamped_for_another_league(files, database, capsys):
    assert cli.main(register_args(files)) == L.EXIT_CONFLICT
    assert 'stamped for league OTHER-LEAGUE' in capsys.readouterr().err
    assert universes(database) == 0


@pytest.mark.parametrize('database', [None], indirect=True)
def test_register_refuses_a_database_with_no_league_stamp(files, database, capsys):
    assert cli.main(register_args(files)) == L.EXIT_CONFLICT
    assert 'madden_league_id is not set' in capsys.readouterr().err
    assert universes(database) == 0


def test_help_runs_without_database():
    out = subprocess.run([sys.executable, '-m', 'tools.personality_inventory', '--help'], cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and 'preview' in out.stdout
    assert 'psycopg' not in subprocess.run(
        [sys.executable, '-c', 'import sys, tools.personality_inventory; print(sorted(sys.modules))'],
        cwd=ROOT, capture_output=True, text=True, timeout=60).stdout


# ---------- apply --snapshot / bind-players (the reviewed import a tuning database takes) ----------

DSN = 'host=localhost dbname=fixture user=postgres'


def reviewed(files, tmp_path):
    """A previewed manifest from `files`, and JR's review receipt naming its hash."""
    assert cli.main(preview_args(files)) == L.EXIT_OK
    manifest = json.loads(files['out'].read_text())
    path = tmp_path / 'review.json'
    path.write_text(json.dumps(dict(reviewer='JR', reviewed_manifest_sha256=manifest['manifest_sha256'],
                                    decision='approve', reason='fixture review', reviewed_at='2026-11-04')))
    return manifest, path


def apply_args(files, review, **extra):
    args = ['apply', '--manifest', str(files['out']), '--review', str(review),
            '--expect-hash', json.loads(files['out'].read_text())['manifest_sha256'], '--dsn', DSN]
    for k, v in extra.items():
        args += ['--' + k] + ([] if v is True else [str(v)])
    return args


def bind_args(files, **extra):
    args = ['bind-players', '--manifest', str(files['out']), '--dsn', DSN]
    for k, v in extra.items():
        args += ['--' + k] + ([] if v is True else [str(v)])
    return args


def loaded_players(database, rows):
    """The game schema's players rows a tuning ingest wrote (id, madden_pgid)."""
    database.cur.conn.execute('CREATE TABLE players (id INTEGER PRIMARY KEY, player_name TEXT, madden_pgid INTEGER)')
    for player_id, pgid in rows:
        database.cur.conn.execute('INSERT INTO players VALUES (?, ?, ?)', (player_id, 'Player %s' % player_id, pgid))


def test_apply_with_the_snapshot_imports_the_reviewed_manifest(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out['counts']['initialized'] == 5 and out['dry_run'] is False
    assert database.commits == 1 and universes(database) == 1
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['replay'] is True


def test_apply_without_the_snapshot_is_the_plain_reviewed_apply(files, database, tmp_path, capsys):
    """The real franchise's load path passes no snapshot; the CLI keeps that route and only adds `--snapshot`."""
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review)) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['counts']['initialized'] == 5


def test_apply_dry_run_writes_nothing(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'], **{'dry-run': True})) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['dry_run'] is True
    assert database.rollbacks == 1 and database.commits == 0
    assert database.cur.conn.execute('SELECT count(*) FROM persona_core_profiles').fetchone()[0] == 0
    assert universes(database) == 0


def test_apply_refuses_a_snapshot_from_another_league(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    snap = json.loads(files['snapshot'].read_text())
    snap['franchise']['league_id'] = 'LEAGUE-2'
    other = tmp_path / 'other-league.json'
    other.write_text(json.dumps(snap))
    assert cli.main(apply_args(base, review, snapshot=other)) == L.EXIT_CONFLICT
    assert 'universe is for league LEAGUE-1, the snapshot is for league LEAGUE-2' in capsys.readouterr().err
    assert universes(database) == 0


def test_apply_refuses_a_snapshot_the_manifest_was_not_previewed_from(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    snap = json.loads(files['snapshot'].read_text())
    snap['players'] = snap['players'][:-1]                      # same league, a different save
    other = tmp_path / 'later-save.json'
    other.write_text(json.dumps(snap))
    assert cli.main(apply_args(base, review, snapshot=other)) == L.EXIT_CONFLICT
    assert 'previewed from a different snapshot' in capsys.readouterr().err
    assert universes(database) == 0


@pytest.mark.parametrize('database', ['OTHER-LEAGUE'], indirect=True)
def test_apply_refuses_a_database_stamped_for_another_league(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_CONFLICT
    assert 'stamped for league OTHER-LEAGUE' in capsys.readouterr().err
    assert universes(database) == 0


def test_bind_players_binds_the_loaded_players_and_replays(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    loaded_players(database, [(11, 101), (12, 102), (13, 4040)])   # 4040 is not in the reviewed manifest
    assert cli.main(bind_args(base)) == L.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert (out['bound'], out['already'], out['no_binding'], out['no_pgid']) == (2, 0, 1, 0)
    assert out['universe_id'] == manifest['universe']['universe_id']
    assert cli.main(bind_args(base)) == L.EXIT_OK
    assert json.loads(capsys.readouterr().out)['already'] == 2
    row = database.cur.conn.execute("SELECT count(*) FROM persona_lifecycle_bindings "
                                    "WHERE namespace='db-player'").fetchone()[0]
    assert row == 2


def test_bind_players_dry_run_reports_without_binding(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    loaded_players(database, [(11, 101)])
    assert cli.main(bind_args(base, **{'dry-run': True})) == L.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out['dry_run'] is True and out['bound'] == 1
    assert database.rollbacks == 1


def alias_count(database, namespace='db-player'):
    """The aliases a run wrote, in both ledgers (a core alias is what consumers resolve)."""
    return (database.cur.conn.execute('SELECT count(*) FROM persona_lifecycle_bindings WHERE namespace = ?',
                                      (namespace,)).fetchone()[0],
            database.cur.conn.execute('SELECT count(*) FROM persona_core_aliases WHERE namespace = ?',
                                      (namespace,)).fetchone()[0])


def test_bind_players_refuses_a_fabricated_evidence_file(files, database, tmp_path, capsys):
    """The auditor's repro: three fields and a made-up hash used to write an alias with no reviewed batch."""
    from personality import lifecycle_store as S
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    loaded_players(database, [(11, 101)])
    made_up = tmp_path / 'fabricated.json'
    made_up.write_text(json.dumps(dict(universe=manifest['universe'], cutoff=START,
                                       manifest_sha256='not-a-manifest-hash')))
    assert cli.main(bind_args({'out': made_up})) == L.EXIT_INVALID
    assert 'not a lifecycle manifest' in capsys.readouterr().err
    assert alias_count(database) == (0, 0)
    assert database.commits == 1                       # the apply, and nothing after it
    assert S.get_universe(database.cur, manifest['universe']['universe_id']) is not None


def test_bind_players_refuses_a_changed_manifest_that_keeps_its_hash(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    loaded_players(database, [(11, 101)])
    changed = json.loads(files['out'].read_text())
    changed['people'][0]['reason'] = 'edited after the review'
    assert changed['manifest_sha256'] == manifest['manifest_sha256']     # the old hash, a new payload
    files['out'].write_text(json.dumps(changed))
    assert cli.main(bind_args(base)) == L.EXIT_INVALID
    assert 'manifest_sha256 does not match its content' in capsys.readouterr().err
    assert alias_count(database) == (0, 0)


def test_bind_players_refuses_a_valid_manifest_that_was_never_applied(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)                          # previewed, valid, not applied
    loaded_players(database, [(11, 101)])
    assert cli.main(bind_args(base)) == L.EXIT_CONFLICT
    assert 'no applied batch' in capsys.readouterr().err
    assert alias_count(database) == (0, 0) and database.commits == 0


def test_bind_players_refuses_a_reverted_batch(files, database, tmp_path, capsys):
    from personality import lifecycle_store as S
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    applied = json.loads(capsys.readouterr().out)
    receipt = json.loads(review.read_text())
    S.revert_batch(database.cur, manifest['manifest_sha256'], expected_after_hash=applied['after_sha256'],
                   review_receipt=receipt)
    loaded_players(database, [(11, 101)])
    assert cli.main(bind_args(base)) == L.EXIT_CONFLICT
    assert 'reverted' in capsys.readouterr().err
    assert alias_count(database) == (0, 0)


def test_bind_players_refuses_a_registration_from_another_universe(files, database, tmp_path, capsys):
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    loaded_players(database, [(11, 101)])
    other = L.new_universe('LEAGUE-1', 'c' * 64, 2026)
    database.cur.conn.execute('UPDATE persona_lifecycle_universes SET registration = ? WHERE universe_id = ?',
                              (json.dumps(other), manifest['universe']['universe_id']))
    assert cli.main(bind_args(base)) == L.EXIT_CONFLICT
    assert 'not the one this database registered' in capsys.readouterr().err
    assert alias_count(database) == (0, 0)


def test_bind_players_refuses_to_backdate_a_later_pgid_binding(files, database, tmp_path, capsys):
    """The auditor's MED: a 2027 pgid binding cannot be dated by the 2026 league-start manifest."""
    from personality import lifecycle_store as S
    base = dict(files)
    manifest, review = reviewed(base, tmp_path)
    assert cli.main(apply_args(base, review, snapshot=files['snapshot'])) == L.EXIT_OK
    capsys.readouterr()
    uid = manifest['universe']['universe_id']
    S.initialize_person(database.cur, uid, 'player', 'a5bb6390-5968-44ef-bf10-fb08ab8a3075', 'generated', 2027,
                        cutoff=dict(START, season=2027), receipt={'evidence': 'scratch import'},
                        aliases=[dict(namespace=L.pgid_namespace(manifest['universe']), external_id='777')])
    loaded_players(database, [(11, 101), (10002, 777)])
    assert cli.main(bind_args(base)) == L.EXIT_CONFLICT
    assert 'after this manifest' in capsys.readouterr().err
    assert alias_count(database) == (0, 0)
    row = database.cur.conn.execute('SELECT count(*) FROM persona_lifecycle_bindings WHERE namespace = ?',
                                    (L.pgid_namespace(manifest['universe']),)).fetchone()[0]
    assert row >= 1                                                     # the 2027 evidence is untouched
