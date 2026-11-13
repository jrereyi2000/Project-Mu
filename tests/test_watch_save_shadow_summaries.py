"""Shadow summary rows for the rollback steps (P5_FEATURE_REPORTS_PLAN §2.2a, U1).

Offline: fake connections and cursors keep `personality_shadow_summaries` in memory (the migration itself is U0's,
tested in tests/test_p5_shadow_migration.py); nothing connects to a database. The tests cover the helper's upsert
shape (one row per feature-season, overwrite on a rerun, per-tick merge), the unmigrated-table skip, the swallowed
error, and each watcher step's rollback-then-record order with its .md/JSON outputs unchanged.
"""
import json
import os

from unittest import mock

import pytest

from personality import shadow_summary as ss
from pipeline import watch_save as ws

UNIVERSE = 'mu:00000000-0000-4000-8000-000000000001'


# ------------------------------------------------------------------------------------------- fake database ---
class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        text = ' '.join(sql.split())
        self.conn.sql.append(text)
        self.conn.events.append(('sql', text))
        self._row = None
        if text.startswith("SELECT to_regclass('personality_shadow_summaries') IS NULL"):
            self._row = (not self.conn.migrated,)
        elif text.startswith('SELECT to_regclass(%s)'):
            self._row = (True, True)
        elif text.startswith('INSERT INTO personality_shadow_summaries'):
            if self.conn.fail_on_insert:
                raise RuntimeError('insert failed')
            self.conn.upsert(text, [getattr(v, 'obj', v) for v in (params or [])])

    def fetchone(self):
        return self._row


class FakeConn:
    """personality_shadow_summaries in memory: PK (feature, universe_id, season), one row per season."""

    def __init__(self, migrated=True, fail_on_insert=False):
        self.migrated, self.fail_on_insert = migrated, fail_on_insert
        self.rows, self.sql, self.events = {}, [], []
        self.commits = self.rollbacks = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1
        self.events.append(('commit',))

    def rollback(self):
        self.rollbacks += 1
        self.events.append(('rollback',))

    def upsert(self, text, params):
        feature, universe, season, mode, summary, report_path = params
        key = (feature, universe, season)
        row = self.rows.get(key)
        if row is None:
            self.rows[key] = {'feature': feature, 'universe_id': universe, 'season': season, 'mode': mode,
                              'summary': summary, 'report_path': report_path}
            return
        row['mode'], row['report_path'] = mode, report_path
        if "jsonb_set(" in text:
            merged = dict(row['summary'])
            ticks = dict(merged.get('ticks') or {})
            ticks.update(summary['ticks'])
            merged['ticks'] = ticks
            row['summary'] = merged
        else:
            row['summary'] = summary

    def index(self, event):
        return self.events.index(event)


def only_row(conn):
    assert len(conn.rows) == 1, conn.rows
    return next(iter(conn.rows.values()))


def first_sql(conn, needle):
    return next(i for i, e in enumerate(conn.events) if e[0] == 'sql' and needle in e[1])


# ------------------------------------------------------------------------------------------------ helper ---
def test_record_writes_one_row_per_feature_season():
    conn = FakeConn()
    assert ss.record(conn, 'evolution', UNIVERSE, 2030, 'shadow',
                     {'status': 'dry_run', 'counts': {'candidates': 2}}, report_path='r.md') is True
    row = only_row(conn)
    assert (row['feature'], row['universe_id'], row['season'], row['mode']) == ('evolution', UNIVERSE, 2030, 'shadow')
    assert row['summary'] == {'status': 'dry_run', 'counts': {'candidates': 2}}
    assert row['report_path'] == 'r.md'
    assert conn.commits == 1
    assert any('ON CONFLICT (feature, universe_id, season) DO UPDATE SET' in s for s in conn.sql)
    assert any('summary = EXCLUDED.summary' in s for s in conn.sql)
    assert any('updated_at = now()' in s for s in conn.sql)


def test_re_running_a_season_overwrites_the_same_row():
    conn = FakeConn()
    ss.record(conn, 'focus_refresh', UNIVERSE, 2030, 'shadow', {'status': 'dry_run', 'counts': {'kept': 1}})
    ss.record(conn, 'focus_refresh', UNIVERSE, 2030, 'active', {'status': 'applied', 'counts': {'replaced': 2}})
    row = only_row(conn)
    assert row['mode'] == 'active'
    assert row['summary'] == {'status': 'applied', 'counts': {'replaced': 2}}


def test_one_row_per_season():
    conn = FakeConn()
    ss.record(conn, 'evolution', UNIVERSE, 2030, 'shadow', {'counts': {}})
    ss.record(conn, 'evolution', UNIVERSE, 2031, 'shadow', {'counts': {}})
    assert sorted(k[2] for k in conn.rows) == [2030, 2031]


def test_ticks_merge_across_two_ticks_into_one_row():
    conn = FakeConn()
    assert ss.record(conn, 'trade_requests', UNIVERSE, 2030, 'shadow', {'NO_REQUEST': 2}, tick=5) is True
    assert ss.record(conn, 'trade_requests', UNIVERSE, 2030, 'shadow', {'REQUEST': 1, 'DEFERRED': 1}, tick=9) is True
    row = only_row(conn)
    assert row['summary'] == {'ticks': {'5': {'NO_REQUEST': 2}, '9': {'REQUEST': 1, 'DEFERRED': 1}}}
    assert row['mode'] == 'shadow'
    assert any('jsonb_set(' in s and "'{ticks}'" in s and 'EXCLUDED.summary ->' in s for s in conn.sql)


def test_unmigrated_table_is_skipped_silently(capsys):
    conn = FakeConn(migrated=False)
    assert ss.record(conn, 'evolution', UNIVERSE, 2030, 'shadow', {'counts': {}}) is False
    assert conn.rows == {} and conn.commits == 0
    assert capsys.readouterr().out == ''


def test_a_helper_error_is_rolled_back_and_swallowed(capsys):
    conn = FakeConn(fail_on_insert=True)
    assert ss.record(conn, 'trade_requests', UNIVERSE, 2030, 'shadow', {'REQUEST': 1}, tick=5) is False
    assert conn.rows == {} and conn.rollbacks >= 1
    out = capsys.readouterr().out
    assert 'shadow summary not recorded for trade_requests' in out and 'insert failed' in out


# ------------------------------------------------------------------------------------------ watcher steps ---
def snapshot_file(tmp):
    path = os.path.join(str(tmp), 'save.json')
    with open(path, 'w') as fh:
        json.dump({'season': {'calendar_year': 2030}}, fh)
    return path


def snapshot_mode(_modes, feature):
    return {'evolution': 'shadow', 'focus_refresh': 'shadow', 'trade_requests': 'shadow'}.get(feature, 'off')


MUTED = {'features': {}}


def evolution_report():
    return {'universe_id': UNIVERSE, 'season': 2030, 'rules_version': 'evolution-v1', 'input_hash': 'a' * 64,
            'status': 'dry_run', 'counts': {'people': 4, 'candidates': 3, 'drawn_out': 1, 'blocked': 0,
                                            'would_apply': 2, 'by_rule': {}, 'missing_sources': []},
            'candidates': []}


def focus_report():
    return {'universe_id': UNIVERSE, 'season': 2030, 'rules_version': 'focus-v1', 'input_hash': 'b' * 64,
            'status': 'dry_run', 'counts': {'people': 3, 'rows': 5, 'kept': 3, 'would_replace': 2,
                                            'jr_stale': 1, 'by_cause': {}, 'missing_sources': []},
            'changes': [], 'jr_stale': [], 'unresolved': []}


def test_evolution_shadow_rolls_back_then_records_its_counts(tmp, monkeypatch):
    conn = FakeConn()
    path = os.path.join(str(tmp), 'evolution.md')
    monkeypatch.setattr(ws, 'development_evolution_candidates', lambda *a, **k: [])
    with mock.patch('personality.features.snapshot_mode', side_effect=snapshot_mode), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'), \
            mock.patch('personality.evolution_run.tables_ready', return_value=True), \
            mock.patch('personality.evolution_run.resolve_universe', return_value=UNIVERSE), \
            mock.patch('personality.evolution_run.report_path', return_value=path), \
            mock.patch('personality.evolution_run.run_season', return_value=evolution_report()), \
            mock.patch('pipeline.watch_save.send_notify'):
        res = ws.step_personality_evolution(snapshot_file(tmp), 2030, connect=lambda dsn: conn,
                                            log_fn=lambda m: None, modes=MUTED)
    assert res['status'] == 'dry_run' and res['report'] == path
    text = open(path).read()
    assert 'would change' in text and '1 drawn out, 0 blocked' in text
    row = only_row(conn)
    assert row['feature'] == 'evolution' and row['summary'] == {'status': 'dry_run',
                                                                'counts': evolution_report()['counts']}
    assert row['report_path'] == path
    assert conn.events.index(('rollback',)) < first_sql(conn, 'INSERT INTO personality_shadow_summaries')
    assert conn.commits == 1                                   # only the summary's own short transaction
    assert not any('persona_evolution_' in s for s in conn.sql)


def test_focus_shadow_rolls_back_then_records_its_counts(tmp):
    conn = FakeConn()
    path = os.path.join(str(tmp), 'focus.md')
    with mock.patch('personality.features.snapshot_mode', side_effect=snapshot_mode), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'), \
            mock.patch('personality.focus_run.tables_ready', return_value=True), \
            mock.patch('personality.focus_run.resolve_universe', return_value=UNIVERSE), \
            mock.patch('personality.focus_run.report_path', return_value=path), \
            mock.patch('personality.focus_run.run_season', return_value=focus_report()), \
            mock.patch('pipeline.watch_save.send_notify'):
        res = ws.step_focus_refresh(snapshot_file(tmp), 2030, connect=lambda dsn: conn, log_fn=lambda m: None,
                                    modes=MUTED)
    assert res['status'] == 'dry_run' and res['report'] == path
    text = open(path).read()
    assert 'would change' in text and '3 kept, 1 set by JR and stale' in text
    row = only_row(conn)
    assert row['feature'] == 'focus_refresh'
    assert row['summary'] == {'status': 'dry_run', 'counts': focus_report()['counts']}
    assert row['summary']['counts']['would_replace'] == 2
    assert row['summary']['counts']['jr_stale'] == 1
    assert conn.events.index(('rollback',)) < first_sql(conn, 'INSERT INTO personality_shadow_summaries')
    assert not any('persona_focus' in s for s in conn.sql)


def trade_step(tmp, conn, counts, tick, mode='shadow', decisions=(), monkeypatch=None):
    monkeypatch.setattr(ws, 'TRADE_REQUEST_REPORTS', os.path.join(str(tmp), 'trade'))
    monkeypatch.setattr('personality.lifecycle_store.universe_for_league',
                        lambda cur, league: {'universe_id': UNIVERSE})
    monkeypatch.setattr('engines.relationship_producers.sources.league_id', lambda cur: 7)
    monkeypatch.setattr(ws, 'registry_user_team_ids', lambda cur: set())
    monkeypatch.setattr('engines.relationship_producers.calendar.tick_for', lambda snapshot, week: tick)
    review = lambda *a, **k: {'status': mode, 'counts': counts, 'decisions': list(decisions)}
    monkeypatch.setattr(ws, 'review_trade_requests', review)
    return ws.step_trade_requests(snapshot_file(tmp), 2030, connect=lambda dsn: conn, log_fn=lambda m: None,
                                  modes=MUTED)


def test_trade_requests_shadow_two_ticks_keep_one_row_and_both_json_reports(tmp, monkeypatch):
    conn = FakeConn()
    with mock.patch('personality.features.snapshot_mode', side_effect=snapshot_mode), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'):
        first = trade_step(tmp, conn, {'NO_REQUEST': 2}, 5, decisions=[{'outcome': 'NO_REQUEST'}],
                           monkeypatch=monkeypatch)
        second = trade_step(tmp, conn, {'REQUEST': 1}, 9, decisions=[{'outcome': 'REQUEST'}],
                            monkeypatch=monkeypatch)
    row = only_row(conn)
    assert row['feature'] == 'trade_requests'
    assert row['summary'] == {'ticks': {'5': {'NO_REQUEST': 2}, '9': {'REQUEST': 1}}}
    assert row['report_path'] == second['report'] and first['report'] != second['report']
    assert os.path.exists(first['report']) and os.path.exists(second['report'])
    assert json.load(open(second['report']))['counts'] == {'REQUEST': 1}
    assert not any('player_trade_request' in s for s in conn.sql)
    assert conn.rollbacks >= 2


def test_trade_requests_active_records_without_a_report_path(tmp, monkeypatch):
    conn = FakeConn()
    with mock.patch('personality.features.snapshot_mode', return_value='active'), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'):
        res = trade_step(tmp, conn, {'REQUEST': 1}, 5, mode='active', decisions=[{'outcome': 'REQUEST'}],
                         monkeypatch=monkeypatch)
    row = only_row(conn)
    assert row['mode'] == 'active' and row['report_path'] is None
    assert row['summary'] == {'ticks': {'5': {'REQUEST': 1}}}
    assert 'report' not in res and res['status'] == 'active'
    assert conn.commits == 2                      # the step's own commit, then the summary's short transaction
    assert conn.events.index(('commit',)) < first_sql(conn, 'INSERT INTO personality_shadow_summaries')


def test_an_unmigrated_summary_table_never_fails_the_ingest(tmp, monkeypatch):
    conn = FakeConn(migrated=False)
    path = os.path.join(str(tmp), 'evolution.md')
    monkeypatch.setattr(ws, 'development_evolution_candidates', lambda *a, **k: [])
    with mock.patch('personality.features.snapshot_mode', side_effect=snapshot_mode), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'), \
            mock.patch('personality.evolution_run.tables_ready', return_value=True), \
            mock.patch('personality.evolution_run.resolve_universe', return_value=UNIVERSE), \
            mock.patch('personality.evolution_run.report_path', return_value=path), \
            mock.patch('personality.evolution_run.run_season', return_value=evolution_report()), \
            mock.patch('pipeline.watch_save.send_notify'):
        res = ws.step_personality_evolution(snapshot_file(tmp), 2030, connect=lambda dsn: conn,
                                            log_fn=lambda m: None, modes=MUTED)
    assert res['status'] == 'dry_run' and os.path.exists(path)
    assert conn.rows == {} and conn.commits == 0


def test_a_summary_write_error_never_fails_the_ingest(tmp, monkeypatch):
    conn = FakeConn(fail_on_insert=True)
    path = os.path.join(str(tmp), 'evolution.md')
    monkeypatch.setattr(ws, 'development_evolution_candidates', lambda *a, **k: [])
    with mock.patch('personality.features.snapshot_mode', side_effect=snapshot_mode), \
            mock.patch('pipeline.league_office.detect_stage', return_value='OFFSEASON_START'), \
            mock.patch('personality.evolution_run.tables_ready', return_value=True), \
            mock.patch('personality.evolution_run.resolve_universe', return_value=UNIVERSE), \
            mock.patch('personality.evolution_run.report_path', return_value=path), \
            mock.patch('personality.evolution_run.run_season', return_value=evolution_report()), \
            mock.patch('pipeline.watch_save.send_notify'):
        res = ws.step_personality_evolution(snapshot_file(tmp), 2030, connect=lambda dsn: conn,
                                            log_fn=lambda m: None, modes=MUTED)
    assert res['status'] == 'dry_run' and os.path.exists(path)
    assert conn.rows == {}


@pytest.fixture
def tmp(tmp_path):
    return tmp_path
