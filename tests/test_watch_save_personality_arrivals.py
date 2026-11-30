"""The ingest's arrival-identity hook (PLAYER_IDENTITY_ARRIVALS_PLAN §2.3, U2).

Offline and synthetic: a fake lifecycle store (available / universe_for_league / export_state / import_identities /
bind_db_players) on a fake psycopg connection, with the real `validate_inventory` and `plan_lifecycle` running on a
synthetic snapshot and universe. The hook allocates once for a newcomer, is a no-op on a second ingest of the same
snapshot, warns instead of failing when the apply raises, and does nothing when the league has no universe.
"""
import json
import uuid
from unittest import mock

import pytest

from personality import lifecycle as L
from pipeline import watch_save as ws

UNIVERSE_UUID = uuid.UUID('11111111-2222-3333-4444-555555555555')
LEAGUE = 'LEAGUE-1'
CUTOFF = {'season': 2027, 'phase': 'regular_season', 'sequence': 3}


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def snapshot(players, *, season=None, draft_class=True, source='/captures/run/save.json'):
    snap = {'meta': {'game_year': 27, 'reader_version': 5, 'read_at': '2026-11-30T00:00:00Z', 'source': source},
            'franchise': {'league_id': LEAGUE},
            'season': season or {'calendar_year': 2027, 'week_type': 'RegularSeason', 'week_index': 3},
            'players': players}
    if draft_class:
        snap['draft_class'] = [{'pgid': p['pgid'], 'initial_draft_rank': i + 1}
                               for i, p in enumerate(players) if p.get('status') == 'Draft']
    return snap


def universe():
    return L.new_universe(LEAGUE, L.snapshot_sha256(snapshot([{'pgid': 101, 'status': 'Signed'}])), 2026,
                          universe_uuid=UNIVERSE_UUID)


def newcomer(pgid=777):
    return {'pgid': pgid, 'status': 'Signed', 'first_name': 'New', 'last_name': 'Guy'}


def wire(monkeypatch, *, universe_=None, export=None, apply_error=None, bound=None, available=True):
    """Fake the lifecycle store on a fake connection; returns (conn, export_state, apply, bind)."""
    import personality.lifecycle_store as LS
    conn = FakeConn()
    monkeypatch.setattr('psycopg.connect', lambda dsn, **kw: conn)
    monkeypatch.setattr(LS, 'available', lambda cur: available)
    monkeypatch.setattr(LS, 'universe_for_league', lambda cur, league_id: universe_)
    export_state = mock.Mock(return_value=export if export is not None else {})
    monkeypatch.setattr(LS, 'export_state', export_state)
    apply = mock.Mock(return_value={'batch_id': 'b' * 64, 'counts': {'initialized': 1}})
    if apply_error is not None:
        apply.side_effect = apply_error
    monkeypatch.setattr(LS, 'import_identities', apply)
    bind = mock.Mock(return_value=bound or {'bound': 0, 'already': 0, 'no_binding': 0, 'no_pgid': 0})
    monkeypatch.setattr(LS, 'bind_db_players', bind)
    return conn, export_state, apply, bind


def test_the_hook_allocates_for_a_newcomer(monkeypatch):
    snap = snapshot([newcomer()], draft_class=False)
    uni = universe()
    conn, export_state, apply, bind = wire(monkeypatch, universe_=uni, bound={'bound': 1})
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snap, season=2027, cutoff=CUTOFF, log_fn=logs.append)

    assert res['applied'] is True
    assert res['initialised'] == 1
    assert res['bound'] == 1
    assert res['scopes'] == ['arrival:2027']
    apply.assert_called_once()
    manifest = apply.call_args.args[1]
    assert apply.call_args.kwargs['review_receipt']['reviewed_manifest_sha256'] == manifest['manifest_sha256']
    assert apply.call_args.kwargs['review_receipt']['decision'] == 'approve'
    assert apply.call_args.kwargs['review_receipt']['reviewer'] == 'JR'
    assert apply.call_args.kwargs['expected_hash'] == manifest['manifest_sha256']
    assert apply.call_args.kwargs['league_id'] == LEAGUE
    assert apply.call_args.kwargs['snapshot_sha256'] == L.snapshot_sha256(snap)
    assert [p['action'] for p in manifest['people']] == ['initialize']
    # the standing receipt rides in the applied batch's classifications (plan §2.2)
    receipt = manifest['classifications']['receipts'][0]
    assert receipt['scope'] == 'arrival:2027'
    assert receipt['origin'] == 'generated' and receipt['reviewer'] == 'JR'
    assert '§2.2' in receipt['reason'] and '2026-11-30' in receipt['reason']
    assert receipt['source_ref'] == '/captures/run/save.json'
    assert receipt['source_sha256'] == L.snapshot_sha256(snap)
    # the just-created rows are bound in the same transaction, committed once
    assert bind.call_args.args[1] is manifest
    assert conn.commits == 1
    assert any('arrival identities for 1 newcomers' in line and 'b' * 64 in line for line in logs)


def test_a_draft_player_also_gets_a_standing_class_receipt(monkeypatch):
    snap = snapshot([newcomer(), {'pgid': 303, 'status': 'Draft'}])
    _, _, apply, _ = wire(monkeypatch, universe_=universe())
    ws.bootstrap_new_people('dbname=madden_car', snap, season=2027, cutoff=CUTOFF, log_fn=lambda *_: None)
    manifest = apply.call_args.args[1]
    assert [r['scope'] for r in manifest['classifications']['receipts']] == ['arrival:2027', 'class:2028']
    assert {p['action'] for p in manifest['people']} == {'initialize'}


def test_a_second_ingest_with_the_same_snapshot_writes_nothing(monkeypatch):
    """The export now carries the newcomer's binding and person: no initialize, no apply, a quiet no-op."""
    uni = universe()
    spid = L.roster_person_id(uni['universe_id'], 2027, 777)
    export = {'universe_id': uni['universe_id'],
              'people': [{'role': 'player', 'source_person_id': spid, 'classification': 'generated',
                          'state': 'ready', 'revision': 0, 'profile_hash': 'x' * 64}],
              'bindings': [{'role': 'player', 'namespace': 'save-pgid:1', 'external_id': '777',
                            'source_person_id': spid, 'valid_from': CUTOFF, 'valid_to': None}]}
    conn, _, apply, bind = wire(monkeypatch, universe_=uni, export=export)
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=lambda *_: None)
    assert res == {'applied': False, 'initialised': 0, 'scopes': ['arrival:2027']}
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.commits == 0


def test_a_failed_apply_warns_and_returns(monkeypatch):
    conn, _, apply, _ = wire(monkeypatch, universe_=universe(), apply_error=L.StaleError('boom'))
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=logs.append)
    assert res['applied'] is False and 'boom' in res['error']
    apply.assert_called_once()
    assert conn.commits == 0
    assert any(line.startswith('[WARN]') and 'boom' in line for line in logs)


def test_a_league_without_a_universe_does_nothing(monkeypatch):
    _, export_state, apply, bind = wire(monkeypatch, universe_=None)
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  log_fn=logs.append)
    assert res['applied'] is False and res['reason'] == 'no_universe'
    export_state.assert_not_called()
    apply.assert_not_called()
    bind.assert_not_called()
    assert any('no universe is registered' in line for line in logs)


def test_a_database_without_the_universe_table_does_nothing(monkeypatch):
    import personality.lifecycle_store as LS
    conn, export_state, apply, bind = wire(monkeypatch, universe_=universe())

    def missing(cur, league_id):
        raise RuntimeError('relation "persona_lifecycle_universes" does not exist')

    monkeypatch.setattr(LS, 'universe_for_league', missing)
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  log_fn=lambda *_: None)
    assert res['applied'] is False and res['reason'] == 'no_universe'
    export_state.assert_not_called()
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.rollbacks == 1


@pytest.mark.parametrize('switch', ['0', 'off'])
def test_the_kill_switch_disables_the_step(monkeypatch, switch):
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', switch)
    monkeypatch.setattr('psycopg.connect', lambda *a, **k: pytest.fail('the switch must not connect'))
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  log_fn=lambda *_: None)
    assert res == {'applied': False, 'reason': 'disabled'}


def test_the_derived_cutoff_maps_a_regular_season_snapshot():
    snap = snapshot([newcomer()], season={'calendar_year': 2027, 'week_type': 'RegularSeason', 'week_index': 4})
    assert ws.arrival_cutoff(snap, 2027, log_fn=lambda *_: None) == {
        'season': 2027, 'phase': 'regular_season', 'sequence': 5}


def test_the_derived_cutoff_maps_a_draft_snapshot():
    snap = snapshot([{'pgid': 303, 'status': 'Draft'}],
                    season={'calendar_year': 2027, 'stage': 'offseason', 'offseason_stage': 9, 'week_index': 11})
    cut = ws.arrival_cutoff(snap, 2027, log_fn=lambda *_: None)
    assert cut['phase'] == 'draft' and cut['season'] == 2027 and cut['sequence'] == 29


def test_an_unreadable_stage_falls_back_to_the_callers_season():
    snap = {'meta': {'game_year': 27}, 'franchise': {'league_id': LEAGUE}, 'players': [newcomer()],
            'season': {'week_index': 6}}
    assert ws.arrival_cutoff(snap, 2028, log_fn=lambda *_: None) == {
        'season': 2028, 'phase': 'regular_season', 'sequence': 6}


def test_the_ingest_records_personality_identities(tmp_path, monkeypatch):
    path = tmp_path / 'save.json'
    path.write_text(json.dumps({'season': {'calendar_year': 2036, 'week_type': 'RegularSeason', 'week_index': 5}}))
    monkeypatch.setenv('DATABASE_URL', 'host=localhost dbname=madden_test user=postgres')
    order = []
    monkeypatch.setattr('pipeline.load_save.load',
                        lambda *a, **k: order.append('load') or {'league_state': 'x', 'players': 1,
                                                                 'games_completed': 1, 'players_created_ids': {}})
    monkeypatch.setattr(ws, 'personality_modes', lambda *a, **k: None)
    monkeypatch.setattr(ws, 'mirror_week_active', lambda *a, **k: (None, False))
    monkeypatch.setattr(ws, 'bootstrap_new_players', lambda *a, **k: order.append('new_players') or 0)
    identities = {'applied': True, 'batch_id': 'b' * 64, 'initialised': 2, 'bound': 2,
                  'scopes': ['arrival:2036'], 'manifest_sha256': 'm' * 64}
    hook = mock.Mock(side_effect=lambda *a, **k: order.append('identities') or identities)
    monkeypatch.setattr(ws, 'bootstrap_new_people', hook)
    monkeypatch.setattr(ws, 'run_weekly_engines', lambda *a, **k: order.append('engines'))
    monkeypatch.setattr(ws, 'queue_nightly_jobs', lambda *a, **k: None)
    monkeypatch.setattr(ws, 'step_articles', lambda *a, **k: {'status': 'published', 'week': 6})
    monkeypatch.setattr(ws, 'prepare_next_week_mod_pack', lambda *a, **k: [])
    monkeypatch.setattr(ws, 'send_notify', lambda *a, **k: None)

    res = ws.ingest_snapshot(str(path), 2036, 6, save_name='CAREER-A')

    assert res['personality_identities'] is identities
    assert order[:3] == ['load', 'new_players', 'identities']      # beside bootstrap_new_players, before engines
    hook.assert_called_once()
    args, kw = hook.call_args
    assert args[0] == 'host=localhost dbname=madden_test user=postgres'
    assert 'season' in args[1]                        # the same snapshot the load wrote
    assert kw['season'] == 2036
