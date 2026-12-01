"""The ingest's arrival-identity hook (PLAYER_IDENTITY_ARRIVALS_PLAN §2.3, U2; M-3188 H2/H3/M1/M3/LOW 2).

Offline and synthetic: a fake lifecycle store (available / universe_for_league / export_state / import_identities /
bind_db_players) on a scripted cursor that answers the hook's one SQL pre-check, with the real `validate_inventory`
and `plan_lifecycle` running on a synthetic snapshot and universe.

The hook is opt-in (`MU_PERSONALITY_ARRIVALS=1`), needs an anchored roster (a player person), returns before the full
work when no snapshot pgid is new, leaves a backlog arrival pending for the reviewed path, and maps the league office
stages onto phases that rise monotonically through an offseason. Two M-3230 (audit-c3) items ride here: the two
new-year stages are ordered PRESEASON then CUTDOWN, as Madden plays them (N2), and an unbound pgid that is merely
backlog does not defeat the fast path (N3).
"""
import json
import uuid
from unittest import mock

import pytest

from personality import lifecycle as L
from pipeline import league_office as lo
from pipeline import watch_save as ws

UNIVERSE_UUID = uuid.UUID('11111111-2222-3333-4444-555555555555')
LEAGUE = 'LEAGUE-1'
CUTOFF = {'season': 2027, 'phase': 'regular_season', 'sequence': 3}


@pytest.fixture(autouse=True)
def opt_in(monkeypatch):
    """The step is opt-in (M-3188 H2); every test that expects work turns it on through its own fixture."""
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', '1')
    return '1'


class ScriptedCursor:
    """One `fetchone` answer per execute (the pre-check) and one `fetchall` answer per execute (first seasons)."""

    def __init__(self, one=(), rows=()):
        self.one, self.rows, self.sql = list(one), list(rows), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql.append((' '.join(sql.split()), params))

    def fetchone(self):
        return self.one.pop(0) if self.one else None

    def fetchall(self):
        return self.rows.pop(0) if self.rows else []


class FakeConn:
    def __init__(self, cursor):
        self.cursor_ = cursor
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class BacklogCursor(ScriptedCursor):
    """The hook's one pre-check statement, answered from the database fixture instead of running PostgreSQL SQL.

    `_arrivals_precheck` is a single PostgreSQL-only statement (`unnest(%s::text[])`), so the offline suite cannot
    execute it. This cursor stands in for the statement at its seam: it reads the pgid list and the cutoff season
    the hook hands it and counts a pgid `new` when it has no open binding in `bound` and no `player_seasons` row
    before the cutoff season (a pgid with no history at all is new). A caller that passes no cutoff season cannot
    exclude backlog, which is exactly the old statement's behaviour (M-3230 N3)."""

    def __init__(self, *, bound=(), first_seasons=None, anchored=True):
        super().__init__()
        self.bound, self.first, self.anchored = set(bound), dict(first_seasons or {}), anchored
        self.seen = []

    def execute(self, sql, params=None):
        self.seen.append((sql, params))

    def fetchone(self):
        _sql, params = self.seen[-1]
        pgids = [int(p) for p in (params[1] if params else [])]
        cutoff_season = params[4] if params and len(params) > 4 else None
        new = [p for p in pgids if p not in self.bound
               and (cutoff_season is None or self.first.get(p) is None or self.first[p] >= cutoff_season)]
        return self.anchored, len(new)

    def fetchall(self):
        """`_arrival_first_seasons`' rows: (pgid, earliest season) for the pgids the database has history for."""
        _sql, params = self.seen[-1]
        pgids = [int(p) for p in (params[0] if params else [])]
        return [(p, self.first[p]) for p in pgids if p in self.first]


class FailingPrecheckCursor(ScriptedCursor):
    """A database without `players`/`player_seasons`: the pre-check's statement raises, the anchor query does not."""

    def execute(self, sql, params=None):
        super().execute(sql, params)
        if 'unnest' in ' '.join(sql.split()):
            raise RuntimeError('relation "player_seasons" does not exist')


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


def wire(monkeypatch, *, universe_=None, export=None, apply_error=None, bound=None, available=True,
         precheck=(True, 1), first_seasons=((),), cursor=None):
    """Fake the lifecycle store on a scripted connection; returns (conn, export_state, apply, bind).

    `precheck` is the (anchored, unbound_pgids) row the real `_arrivals_precheck` reads; `first_seasons` the
    (pgid, first season) rows the real `_arrival_first_seasons` reads. Everything after them is the faked store.
    `cursor` replaces the scripted cursor (the backlog and fail-open cases answer the statement themselves)."""
    import personality.lifecycle_store as LS
    cur = cursor if cursor is not None else ScriptedCursor(one=[precheck], rows=list(first_seasons))
    conn = FakeConn(cur)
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
    assert apply.call_args.kwargs['review_receipt']['reviewer'] == ws.ARRIVAL_STANDING_RULE
    assert apply.call_args.kwargs['review_receipt']['approved_by'] == 'JR'
    assert apply.call_args.kwargs['review_receipt']['approval_ref'] == ws.ARRIVAL_APPROVAL_REF
    assert apply.call_args.kwargs['review_receipt']['scopes'] == ['arrival:2027']
    assert apply.call_args.kwargs['expected_hash'] == manifest['manifest_sha256']
    assert apply.call_args.kwargs['league_id'] == LEAGUE
    assert apply.call_args.kwargs['snapshot_sha256'] == L.snapshot_sha256(snap)
    assert [p['action'] for p in manifest['people']] == ['initialize']
    # the standing receipt rides in the applied batch's classifications (plan §2.2)
    receipt = manifest['classifications']['receipts'][0]
    assert receipt['scope'] == 'arrival:2027'
    assert receipt['origin'] == 'generated' and receipt['reviewer'] == ws.ARRIVAL_STANDING_RULE
    assert receipt['approved_by'] == 'JR' and receipt['approval_ref'] == ws.ARRIVAL_APPROVAL_REF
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


def test_the_step_is_off_unless_the_environment_opts_in(monkeypatch):
    """Plan R5 (M-3188 H2): unset is off, and the hook must not even open a connection."""
    monkeypatch.delenv('MU_PERSONALITY_ARRIVALS', raising=False)
    monkeypatch.setattr('psycopg.connect', lambda *a, **k: pytest.fail('opt-in must not connect'))
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  log_fn=lambda *_: None)
    assert res == {'applied': False, 'reason': 'disabled'}


@pytest.mark.parametrize('switch', ['0', 'off', 'false', 'no', 'FALSE', 'No', '', '  '])
def test_every_non_enabling_value_disables_the_step(monkeypatch, switch):
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', switch)
    monkeypatch.setattr('psycopg.connect', lambda *a, **k: pytest.fail('a disabled step must not connect'))
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  log_fn=lambda *_: None)
    assert res == {'applied': False, 'reason': 'disabled'}


@pytest.mark.parametrize('switch', ['1', 'true', 'on', 'yes', 'TRUE', ' On '])
def test_every_enabling_value_runs_the_step(monkeypatch, switch):
    monkeypatch.setenv('MU_PERSONALITY_ARRIVALS', switch)
    _, _, apply, _ = wire(monkeypatch, universe_=universe())
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=lambda *_: None)
    assert res['applied'] is True
    apply.assert_called_once()


def test_a_staff_only_universe_is_left_unchanged(monkeypatch):
    """H2: no player person on record means no anchor roster, so the hook applies nothing at all."""
    conn, export_state, apply, bind = wire(monkeypatch, universe_=universe(), precheck=(False, 3))
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=logs.append)
    assert res['applied'] is False and res['reason'] == 'no_anchor_roster'
    export_state.assert_not_called()
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.commits == 0
    assert any('no anchored starting roster' in line for line in logs)


def test_no_new_pgids_returns_before_the_full_work(monkeypatch):
    """M1: export_state is never called when the snapshot has no pgid without an open save-pgid binding."""
    conn, export_state, apply, bind = wire(monkeypatch, universe_=universe(), precheck=(True, 0))
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=lambda *_: None)
    assert res['applied'] is False and res['initialised'] == 0 and res['reason'] == 'no_new_pgids'
    export_state.assert_not_called()
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.commits == 0


def test_the_precheck_is_one_statement_over_the_snapshot_pgids():
    """H2 + M1: the anchored-roster test and the new-pgid count are one round trip (M1's measurement).

    M-3230 N3: the count excludes a pgid whose `player_seasons` history starts before the cutoff season (backlog
    the reviewed path owns), so it must carry the cutoff season and read `players`/`player_seasons`."""
    cur = ScriptedCursor(one=[(True, 2)])
    uni = universe()
    got = ws._arrivals_precheck(cur, uni['universe_id'], L.pgid_namespace(uni), [101, 777, 778], 2027)
    assert got == (True, 2)
    assert len(cur.sql) == 1
    sql, params = cur.sql[0]
    assert 'persona_lifecycle_people' in sql and 'unnest' in sql and 'valid_to IS NULL' in sql
    assert 'player_seasons' in sql and 'season <' in sql            # the backlog exclusion (N3)
    assert params == (uni['universe_id'], ['101', '777', '778'], uni['universe_id'], 'save-pgid:1', 2027)


def test_first_seasons_reach_the_inventory_and_leave_a_backlog_arrival_pending(monkeypatch):
    """M3/R2: an arrival whose player_seasons history starts before the cutoff season is never keyed to it."""
    snap = snapshot([newcomer()], draft_class=False)
    seen = {}
    real = L.validate_inventory

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(L, 'validate_inventory', spy)
    conn, _, apply, bind = wire(monkeypatch, universe_=universe(), first_seasons=([(777, 2026)],))
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snap, season=2027, cutoff=CUTOFF, log_fn=logs.append)
    assert seen['first_seasons'] == {777: 2026}
    assert res['applied'] is False and res['initialised'] == 0
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.commits == 0
    assert any('first appeared before season 2027' in line for line in logs)


def test_an_arrival_matching_its_first_season_is_still_allocated(monkeypatch):
    snap = snapshot([newcomer()], draft_class=False)
    _, _, apply, _ = wire(monkeypatch, universe_=universe(), first_seasons=([(777, 2027)],))
    res = ws.bootstrap_new_people('dbname=madden_car', snap, season=2027, cutoff=CUTOFF, log_fn=lambda *_: None)
    assert res['applied'] is True and res['initialised'] == 1
    apply.assert_called_once()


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


# The stops in the order Madden plays them (pipeline/league_office.OFFSEASON_STOPS), each as (week, stage).
OFFSEASON_IN_ORDER = ((0, 1, lo.OFFSEASON_START), (1, 1, lo.RESIGN), (2, 1, lo.FREE_AGENCY),
                      (3, 2, lo.FREE_AGENCY), (5, 4, lo.COMBINE), (7, 6, lo.PRO_DAY), (11, 9, lo.DRAFT),
                      (15, 10, lo.UDFA))


def _cutoff_for(stage, *, year, week=None, offseason_stage=None):
    season = {'calendar_year': year}
    if stage in (lo.REGULAR_WEEK,):
        season.update(week_type='RegularSeason', week_index=week)
    elif stage == lo.PLAYOFF_WEEK:
        season.update(week_type='WildcardPlayoff', week_index=19)
    elif stage in (lo.PRESEASON, lo.CUTDOWN):
        season.update(stage='preseason', week_index=week)
    else:
        season.update(stage='offseason', offseason_stage=offseason_stage, week_index=week)
    return ws.arrival_cutoff(snapshot([newcomer()], season=season, draft_class=False), year,
                             log_fn=lambda *_: None)


def test_the_cutoff_rises_monotonically_across_a_whole_season_and_the_next():
    """M-3188 H3: REGULAR -> PLAYOFF -> the 8 offseason stops -> PRESEASON -> CUTDOWN -> next REGULAR.

    M-3230 N2: Madden plays PRESEASON (weeks 0-2) before CUTDOWN (week 3 on), so the hook must order them that
    way; the league office's stored week numbers (CUTDOWN 31, PRESEASON 32) are the other way round."""
    stops = [_cutoff_for(lo.REGULAR_WEEK, year=2027, week=17), _cutoff_for(lo.PLAYOFF_WEEK, year=2027)]
    for week, number, stage in OFFSEASON_IN_ORDER:
        stops.append(_cutoff_for(stage, year=2027, week=week, offseason_stage=number))
    stops.append(_cutoff_for(lo.PRESEASON, year=2028, week=1))
    stops.append(_cutoff_for(lo.CUTDOWN, year=2028, week=3))
    stops.append(_cutoff_for(lo.REGULAR_WEEK, year=2028, week=1))
    keys = [L.cutoff_key(c) for c in stops]
    assert keys == sorted(keys), keys                       # non-decreasing: the two FA stops share league week 26
    assert [k for k in keys if keys.count(k) > 1] == [(2027, 5, 26)] * 2
    # PRESEASON is the earlier of the two new-year stages (N2), in the order the saves arrive.
    preseason = _cutoff_for(lo.PRESEASON, year=2028, week=1)
    cutdown = _cutoff_for(lo.CUTDOWN, year=2028, week=3)
    assert L.cutoff_key(preseason) < L.cutoff_key(cutdown)
    assert L.cutoff_key(_cutoff_for(lo.UDFA, year=2027, week=15, offseason_stage=10)) < L.cutoff_key(preseason)
    # The staff stop is before re-sign, free agency and the draft, not after them (the old post_draft bug).
    staff = _cutoff_for(lo.OFFSEASON_START, year=2027, week=0, offseason_stage=1)
    assert staff == {'season': 2027, 'phase': 'resign', 'sequence': 24}
    assert L.cutoff_key(staff) < L.cutoff_key(_cutoff_for(lo.DRAFT, year=2027, week=11, offseason_stage=9))
    # A prospect allocated at the staff stop can be bound at the draft and at the UDFA recap.
    udfa = _cutoff_for(lo.UDFA, year=2027, week=15, offseason_stage=10)
    assert L.cutoff_key(staff) < L.cutoff_key(udfa)


def test_preseason_and_cutdown_take_the_snapshot_calendar_year():
    """M-3188 H3 + M-3230 N2: the new league year, and PRESEASON sorts before CUTDOWN.

    The sequences are the hook's own (ARRIVAL_NEW_YEAR_SEQUENCES), deliberately not `league_office_runs.week`, which
    stores CUTDOWN 31 / PRESEASON 32 the wrong way round for ordering."""
    assert _cutoff_for(lo.PRESEASON, year=2028, week=1) == {'season': 2028, 'phase': 'preseason', 'sequence': 31}
    assert _cutoff_for(lo.CUTDOWN, year=2028, week=3) == {'season': 2028, 'phase': 'preseason', 'sequence': 32}
    # The old mapping gave the league office's year - 1, which belonged inside the previous season.
    assert _cutoff_for(lo.PRESEASON, year=2028, week=1)['season'] != lo.league_season(
        {'season': {'calendar_year': 2028}}, lo.PRESEASON)
    # The league office's stored week numbers are untouched: they are a contract other code and rows depend on.
    assert lo.STAGE_WEEKS[lo.CUTDOWN] == 31 and lo.STAGE_WEEKS[lo.PRESEASON] == 32


def _lifecycle_db(monkeypatch):
    """A real SQLite build of the lifecycle migrations, driven through the store's own SQL (offline)."""
    from personality import lifecycle_store as LS
    from tests.test_personality_lifecycle_store import Cursor, build_db
    cur = Cursor(build_db(stamp=LEAGUE))
    monkeypatch.setattr(LS, '_columns',
                        lambda cursor, table: {r[1] for r in cursor.conn.execute(f'PRAGMA table_info({table})')})
    return cur


def _anchored_universe(cur):
    from personality import lifecycle_store as LS
    uni = L.new_universe(LEAGUE, '1' * 64, 2026, universe_uuid=UNIVERSE_UUID)
    LS.register_universe(cur, uni)
    LS.initialize_person(cur, uni['universe_id'], 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, 'anchor-9000')),
                         'generated', 2026, cutoff=uni['start_cutoff'], receipt={'evidence': 'anchor'},
                         aliases=[dict(namespace=L.pgid_namespace(uni), external_id='9000')])
    return uni


def test_a_preseason_arrival_is_not_after_the_next_cutdown_cutoff(monkeypatch):
    """M-3230 N2: a PRESEASON binding must not read `future/binding_after_cutoff` at the next CUTDOWN ingest.

    The auditor's PG repro (`test_probe_preseason_cutdown_pg.py`) on the offline fixtures: the hook writes a
    newcomer's binding at the PRESEASON cutoff, and the following week's CUTDOWN ingest resolves him."""
    from personality import lifecycle_store as LS
    cur = _lifecycle_db(monkeypatch)
    uni = _anchored_universe(cur)
    uid = uni['universe_id']
    preseason = _cutoff_for(lo.PRESEASON, year=2028, week=1)
    cutdown = _cutoff_for(lo.CUTDOWN, year=2028, week=3)
    LS.initialize_person(cur, uid, 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, 'preseason-arrival')), 'generated',
                         2028, cutoff=preseason, receipt={'evidence': 'arrival'},
                         aliases=[dict(namespace=L.pgid_namespace(uni), external_id='9001')])
    at_cutdown = LS.resolve_person(cur, uid, 'player', L.pgid_namespace(uni), '9001', cutoff=cutdown,
                                   feature='relationships')
    assert at_cutdown['status'] == 'ready', at_cutdown
    assert at_cutdown['reason'] != 'binding_after_cutoff'
    # The reverse order still sorts correctly: a CUTDOWN binding is after an earlier PRESEASON cutoff.
    LS.initialize_person(cur, uid, 'player', str(uuid.uuid5(uuid.NAMESPACE_URL, 'cutdown-arrival')), 'generated',
                         2028, cutoff=cutdown, receipt={'evidence': 'arrival'},
                         aliases=[dict(namespace=L.pgid_namespace(uni), external_id='9002')])
    at_preseason = LS.resolve_person(cur, uid, 'player', L.pgid_namespace(uni), '9002', cutoff=preseason,
                                     feature='relationships')
    assert at_preseason['status'] == 'future' and at_preseason['reason'] == 'binding_after_cutoff'


def test_a_genuinely_new_arrival_at_cutdown_still_classifies(monkeypatch):
    """M-3230 N2/N3: the guard the ordering and backlog fixes must not break.

    A newcomer whose first season is the CUTDOWN cutoff season is an arrival at that cutoff, not backlog (R2
    uses `<`), so he is planned `initialize` under the CUTDOWN cutoff."""
    from personality import core, lifecycle_store as LS
    cur = _lifecycle_db(monkeypatch)
    uni = _anchored_universe(cur)
    cutdown = _cutoff_for(lo.CUTDOWN, year=2028, week=3)
    export = LS.export_state(cur, uni['universe_id'])
    snap = snapshot([{'pgid': 9000, 'status': 'Signed'}, newcomer(9100)],
                    season={'calendar_year': 2028, 'stage': 'preseason', 'week_index': 3}, draft_class=False)
    receipts = {'receipts': [ws._arrival_receipt('arrival:2028', 'fixture', L.snapshot_sha256(snap))]}
    inventory = L.validate_inventory(snap, receipts, universe=uni, cutoff=cutdown, existing=export,
                                     first_seasons={9100: 2028})
    assert not [i for i in inventory['issues'] if i.get('kind') == 'arrival_before_cutoff']
    catalogue = core.legacy.load_traits()
    manifest = L.plan_lifecycle(inventory, export, core_version=core.CORE_VERSION,
                                catalogue_version=core.catalogue_version(catalogue), catalogue=catalogue)
    planned = [p for p in manifest['people'] if (p.get('source') or {}).get('pgid') == 9100]
    assert [p['action'] for p in planned] == ['initialize'], planned
    assert planned[0]['source_person_id'] == L.roster_person_id(uni['universe_id'], 2028, 9100)


def test_a_backlog_pgid_alone_does_not_rerun_the_full_pass(monkeypatch):
    """M-3230 N3: an unbound pgid that is merely backlog must not defeat the fast path.

    Three ingests with one backlog newcomer (first season before the cutoff): after the first, every ingest must
    return before `export_state`, like a no-op ingest does (M1)."""
    backlog, newcomer_pgid = 777, 778
    cur = BacklogCursor(first_seasons={backlog: 2026})
    conn, export_state, apply, bind = wire(monkeypatch, universe_=universe(), cursor=cur)
    for _ in range(3):
        res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer(backlog)], draft_class=False),
                                      season=2027, cutoff=CUTOFF, log_fn=lambda *_: None)
        assert res['applied'] is False and res.get('reason') == 'no_new_pgids', res
    export_state.assert_not_called()
    apply.assert_not_called()
    bind.assert_not_called()
    assert conn.commits == 0
    # A genuinely new arrival beside the backlog one is still work: the guard against over-excluding (N3).
    cur2 = BacklogCursor(first_seasons={backlog: 2026})
    _, export_state2, apply2, _ = wire(monkeypatch, universe_=universe(), cursor=cur2)
    res = ws.bootstrap_new_people('dbname=madden_car',
                                  snapshot([newcomer(backlog), newcomer(newcomer_pgid)], draft_class=False),
                                  season=2027, cutoff=CUTOFF, log_fn=lambda *_: None)
    assert res['applied'] is True and res['initialised'] == 1, res
    export_state2.assert_called_once()
    apply2.assert_called_once()
    manifest = apply2.call_args.args[1]
    actions = {(p['source']['pgid'], p['action']) for p in manifest['people']}
    assert (newcomer_pgid, 'initialize') in actions, actions
    assert (backlog, 'pending') in actions, actions


def test_a_failing_precheck_runs_the_full_pass(monkeypatch):
    """M-3230 N3: a pre-check that cannot run is not evidence that nothing is new — never a silent skip.

    It now reads `players`/`player_seasons`, which a personality-only database may not have; the hook must fall
    back to the full path (and keep the anchored-roster gate with its own statement)."""
    cur = FailingPrecheckCursor(one=[(True,)])
    conn, export_state, apply, bind = wire(monkeypatch, universe_=universe(), cursor=cur)
    logs = []
    res = ws.bootstrap_new_people('dbname=madden_car', snapshot([newcomer()], draft_class=False), season=2027,
                                  cutoff=CUTOFF, log_fn=logs.append)
    assert any('unnest' in ' '.join(sql.split()) for sql, _ in cur.sql)    # the pre-check was attempted
    assert conn.rollbacks >= 1                                             # and abandoned cleanly
    assert res['applied'] is True and res['initialised'] == 1, res
    export_state.assert_called_once()
    apply.assert_called_once()
    bind.assert_called_once()
    assert any('pre-check' in line for line in logs)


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
