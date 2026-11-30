"""python -m tools.personality_inventory arrivals (docs/in_progress/PLAYER_IDENTITY_ARRIVALS_PLAN.md §2.4).

Offline: the database commands run against a scripted fake cursor injected through the CLI's `_connect`, so no
driver, no connection and no live `madden*` database is touched. The cursor answers by query and records every
statement, which is how the read-only guarantee is checked.
"""
import json

import pytest

from personality import lifecycle as L
from tools import personality_inventory as cli

DSN = 'host=localhost dbname=fixture user=postgres'
UNIVERSE = L.new_universe('LEAGUE-1', 'a' * 64, 2026)


class Cursor:
    """A scripted psycopg cursor: one answer per query the arrivals command issues, every statement recorded."""

    def __init__(self, universes=((UNIVERSE['universe_id'], UNIVERSE),), rostered=(), aliases=(), bindings=(),
                 db_players=(), unrostered=()):
        self.universes, self.rostered = list(universes), list(rostered)
        self.aliases, self.bindings, self.db_players = list(aliases), list(bindings), list(db_players)
        self.unrostered = list(unrostered)
        self.sql, self._rows = [], []

    def execute(self, sql, params=None):
        self.sql.append((' '.join(sql.split()), params))
        text = ' '.join(sql.split())
        if text.startswith('SELECT universe_id, registration FROM persona_lifecycle_universes'):
            self._rows = list(self.universes)
        elif 'MIN(season) AS first_season' in text:
            self._rows = [r for r in self.unrostered if params is None or r[0] == params[0]]
        elif 'FROM player_seasons ps JOIN players p' in text:
            self._rows = [r for r in self.rostered if params is None or r[0] == params[0]]
        elif 'persona_core_aliases' in text:
            self._rows = [(a,) for a in self.aliases]
        elif "namespace = 'db-player'" in text:
            self._rows = [(p,) for p in self.db_players]
        elif 'persona_lifecycle_bindings' in text:
            self._rows = [(b,) for b in self.bindings]
        else:
            raise AssertionError('unexpected query: ' + text)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class Conn:
    """The psycopg connection surface cmd_arrivals uses (cursor context manager, rollback, close)."""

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
        return Conn._Ctx(self.cur)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def row(season, player_id, name, pgid, first):
    """One rostered row in the query's column order: season, player_id, name, full_name, pgid, first season."""
    return (season, player_id, name, name + ' Full', pgid, first)


# 2026: 1 and 2 have an alias, 3 does not. 2027: 3 (first season 2026) and 4 (first season 2027), neither aliased.
ROSTERED = [row(2026, 1, 'Alpha', 101, 2026), row(2026, 2, 'Beta', 102, 2026), row(2026, 3, 'Gamma', 103, 2026),
            row(2027, 3, 'Gamma', 103, 2026), row(2027, 4, 'Delta', 104, 2027)]
ALIASES = ['101', '102']


@pytest.fixture
def database(monkeypatch):
    fake = Conn(Cursor(rostered=ROSTERED, aliases=ALIASES))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    return fake


def args(*extra):
    return ['arrivals', '--dsn', DSN] + [str(e) for e in extra]


def test_reports_identified_resolvable_and_missing_per_season(database, tmp_path, capsys):
    out = tmp_path / 'report.json'
    assert cli.main(args('--out', out)) == L.EXIT_UNRESOLVED
    report = json.loads(out.read_text())
    assert report['universe_id'] == UNIVERSE['universe_id']
    assert report['namespace'] == 'save-pgid:1' and report['season'] is None
    assert report['seasons']['2026'] == dict(season=2026, rostered=3, identified=2, resolvable=0, missing=1,
                                             unrostered=0,
                                             missing_players=[dict(season=2026, player_id=3, madden_pgid=103,
                                                                   name='Gamma', full_name='Gamma Full',
                                                                   first_season=2026)],
                                             unrostered_players=[])
    assert report['seasons']['2027'] == dict(season=2027, rostered=2, identified=0, resolvable=0, missing=2,
                                             unrostered=0,
                                             missing_players=[dict(season=2027, player_id=3, madden_pgid=103,
                                                                   name='Gamma', full_name='Gamma Full',
                                                                   first_season=2026),
                                                              dict(season=2027, player_id=4, madden_pgid=104,
                                                                   name='Delta', full_name='Delta Full',
                                                                   first_season=2027)],
                                             unrostered_players=[])
    assert report['totals'] == dict(rostered=5, identified=2, resolvable=0, missing=3, unrostered=0)
    assert report['unrostered'] == []
    assert [(m['player_id'], m['season'], m['first_season']) for m in report['missing']] == [
        (3, 2026, 2026), (3, 2027, 2026), (4, 2027, 2027)]
    table = capsys.readouterr().out
    assert 'season' in table and 'rostered' in table and 'missing' in table
    assert 'identified' in table and 'resolvable' in table and 'unrostered' in table
    assert 'missing 2026 player 3 pgid 103 Gamma (first season 2026)' in table


def test_identified_resolvable_and_unrostered_newcomers_are_counted_separately(monkeypatch, tmp_path, capsys):
    """M-3188 M2: a `save-pgid` identity, a `db-player` alias and an unrostered newcomer are three different gaps."""
    fake = Conn(Cursor(
        rostered=[row(2027, 5, 'Identified', 105, 2027),      # save-pgid identity only
                  row(2027, 6, 'Resolvable', None, 2027),     # db-player only (the loaded player)
                  row(2027, 7, 'Neither', 107, 2027)],        # rostered, no identity: missing
        aliases=['105'], bindings=[], db_players=['6'],
        unrostered=[(2027, 8, 'Unrostered', 'Unrostered Full', 108)]))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    out = tmp_path / 'report.json'
    assert cli.main(args('--out', out)) == L.EXIT_UNRESOLVED
    report = json.loads(out.read_text())
    assert report['seasons']['2027']['rostered'] == 3
    assert report['seasons']['2027']['identified'] == 1
    assert report['seasons']['2027']['resolvable'] == 1
    assert report['seasons']['2027']['missing'] == 1
    assert [m['player_id'] for m in report['seasons']['2027']['missing_players']] == [7]
    assert report['seasons']['2027']['unrostered'] == 1
    assert [u['player_id'] for u in report['seasons']['2027']['unrostered_players']] == [8]
    assert report['totals'] == dict(rostered=3, identified=1, resolvable=1, missing=1, unrostered=1)
    assert [(u['player_id'], u['first_season'], u['madden_pgid']) for u in report['unrostered']] == [
        (8, 2027, 108)]
    text = capsys.readouterr().out
    assert 'unrostered newcomer 2027 player 8 pgid 108 Unrostered' in text


def test_every_rostered_player_identified_exits_zero(monkeypatch, capsys):
    fake = Conn(Cursor(rostered=[row(2026, 1, 'Alpha', 101, 2026), row(2026, 2, 'Beta', None, 2026)],
                       aliases=['101'], db_players=['2']))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    assert cli.main(args()) == L.EXIT_OK
    assert 'missing' in capsys.readouterr().out


def test_unknown_universe_exits_two(monkeypatch, capsys):
    fake = Conn(Cursor(rostered=ROSTERED, aliases=ALIASES))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    assert cli.main(args('--universe', 'mu:00000000-0000-0000-0000-000000000000')) == L.EXIT_INVALID
    assert 'is not registered in this database' in capsys.readouterr().err
    assert fake.rollbacks == 1 and fake.commits == 0


def test_no_registered_universe_exits_two(monkeypatch, capsys):
    fake = Conn(Cursor(universes=[], rostered=ROSTERED))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    assert cli.main(args()) == L.EXIT_INVALID
    assert 'no personality lifecycle universe is registered' in capsys.readouterr().err


def test_two_registered_universes_need_universe(monkeypatch, capsys):
    other = L.new_universe('LEAGUE-2', 'b' * 64, 2026)
    fake = Conn(Cursor(universes=[(UNIVERSE['universe_id'], UNIVERSE), (other['universe_id'], other)],
                       rostered=ROSTERED, aliases=ALIASES))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    assert cli.main(args()) == L.EXIT_INVALID
    assert '2 universes are registered' in capsys.readouterr().err
    assert cli.main(args('--universe', UNIVERSE['universe_id'])) == L.EXIT_UNRESOLVED


def test_season_narrows_the_table_but_keeps_first_seasons(database, tmp_path, capsys):
    out = tmp_path / 'report.json'
    assert cli.main(args('--season', 2027, '--out', out)) == L.EXIT_UNRESOLVED
    report = json.loads(out.read_text())
    assert list(report['seasons']) == ['2027'] and report['season'] == 2027
    assert report['totals'] == dict(rostered=2, identified=0, resolvable=0, missing=2, unrostered=0)
    assert [(m['player_id'], m['first_season']) for m in report['missing']] == [(3, 2026), (4, 2027)]
    numbers = [line.split() for line in capsys.readouterr().out.splitlines() if line.strip()[:1].isdigit()]
    assert ['2027', '2', '0', '0', '2', '0'] in numbers and not [n for n in numbers if n[0] == '2026']


def test_first_season_is_the_first_appearance_even_before_signing(monkeypatch, tmp_path):
    fake = Conn(Cursor(rostered=[row(2026, 7, 'Zeta', 107, 2025)], aliases=[]))
    monkeypatch.setattr(cli, '_connect', lambda dsn: fake)
    out = tmp_path / 'report.json'
    assert cli.main(args('--season', 2026, '--out', out)) == L.EXIT_UNRESOLVED
    entry = json.loads(out.read_text())['missing'][0]
    assert entry['first_season'] == 2025 and entry['season'] == 2026


def test_out_writes_json_and_stdout_stays_a_short_table(database, tmp_path, capsys):
    out = tmp_path / 'nested' / 'report.json'
    cli.main(args('--out', out))
    stdout = capsys.readouterr().out
    assert out.exists() and isinstance(json.loads(out.read_text()), dict)
    assert stdout.lstrip().startswith('universe ')
    assert '{' not in stdout and '"seasons"' not in stdout
    assert len(stdout.splitlines()) <= 12


def test_arrivals_never_writes(database, tmp_path, capsys):
    cli.main(args('--out', tmp_path / 'report.json'))
    statements = [sql for sql, _params in database.cur.sql]
    assert statements and not [s for s in statements if s.split()[0].upper() in ('INSERT', 'UPDATE', 'DELETE',
                                                                                  'CREATE', 'DROP', 'ALTER')]
    assert database.commits == 0 and database.rollbacks == 1 and database.closed is True


def test_help_lists_arrivals_without_a_database():
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    run = subprocess.run([sys.executable, '-m', 'tools.personality_inventory', '--help'], cwd=root,
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and 'arrivals' in run.stdout
    run = subprocess.run([sys.executable, '-m', 'tools.personality_inventory', 'arrivals', '--help'], cwd=root,
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and '--dsn' in run.stdout and '--season' in run.stdout
