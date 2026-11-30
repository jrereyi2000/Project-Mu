"""Staff into the person lifecycle: personality/staff_registry.py, owner_profiles.ensure_owners and the
`personality_inventory staff|owners` commands (JR 2026-11-19; docs/done/REAL_COACH_PROFILES_PLAN.md S6,
docs/done/OWNERS_SCOUTS_VOTERS_PLAN.md §2.1-§2.2).

Offline: the real reviewed profile files under newsroom/config (96 coach, 32 owner), synthetic `resolve`
callables, a SQLite fake for `ensure_owners`, and the lifecycle's pure inventory for the classification rules.
The end-to-end run against a real database is the builder's scratch check, not a test."""
import importlib
import json
import sqlite3

import pytest

from personality import coach_profiles as cp, lifecycle as L, owner_profiles as op, staff_registry as SR
from tests.test_inbox_store import FakeCursor
from tests.test_personality_lifecycle import START, classes, receipt, snapshot, universe
from tools import personality_inventory as PI

UID = universe()['universe_id']


# ----------------------------------------------------------------------------------------------- fixtures ---

def coach_docs():
    return cp.load_profiles()


def owner_docs():
    return op.load_profiles()


def all_coach_sources(season=2026):
    """A `_staff_sources`-shaped mapping in which every reviewed coach and owner resolves."""
    docs, owners = coach_docs(), owner_docs()
    coaches, coordinators = {}, {}
    for n, doc in enumerate(sorted(docs, key=lambda d: d['key']), 1):
        if doc['role'] == 'HC':
            coaches[(doc['team'], doc['name'])] = n
        else:
            coordinators[(doc['team'], doc['role'], doc['name'])] = n
    return dict(season=season, teams=32, coaches=coaches, coordinators=coordinators,
                owners={d['team']: (n, d['name']) for n, d in enumerate(sorted(owners, key=lambda d: d['team']), 1)},
                gms=[dict(id=1, gm_name='Beth Novak', bio_source='TEMPLATE', start_season=2019, team='ATL'),
                     dict(id=2, gm_name='Ulysses Dunmore', bio_source='LLM', start_season=2026, team='BAL')],
                universes=[UID])


def staff_entry(spid, role='coach', *, profile=None, creation_receipt=None, aliases=None):
    entry = dict(role=role, source_person_id=spid, aliases=list(aliases or []))
    if profile is not None:
        entry['profile'] = profile
    if creation_receipt is not None:
        entry['creation_receipt'] = creation_receipt
    return entry


def inventory(staff, *extra):
    return L.validate_inventory(snapshot(), classes(*extra), universe=universe(), cutoff=START, staff=staff)


def person(inv, spid):
    return next(p for p in inv['people'] if p.get('source_person_id') == spid)


# ------------------------------------------------------------------------------------------- identities ---

def test_source_person_id_is_deterministic_and_shared_with_the_carousel():
    from engines import coaching_carousel as cc
    key = 'coach:CAR:HC'
    spid = SR.staff_person_id(UID, key)
    assert spid == SR.staff_person_id(UID, key)
    assert spid == cc.staff_person_id(UID, key)               # one namespace for a reviewed and an invented coach
    assert spid != SR.staff_person_id(universe(snapshot())['universe_id'].replace('1', '2'), key)
    assert SR.staff_person_id(UID, 'owner:CAR') != SR.staff_person_id(UID, 'coach:CAR:HC')


def test_entry_source_ids_are_stable_across_runs():
    sources = all_coach_sources()
    first, _ = SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, {}))
    again, _ = SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, {}))
    assert [e['source_person_id'] for e in first] == [e['source_person_id'] for e in again]
    assert SR.canonical_hash(first) == SR.canonical_hash(again)
    owners, _ = SR.owner_entries(owner_docs(), UID, PI._owner_resolve(sources, {}))
    assert len({e['source_person_id'] for e in owners}) == len(owners) == 32
    assert len({e['source_person_id'] for e in first}) == len(first) == 96


# ---------------------------------------------------------------------------------------------- entries ---

def test_coach_and_owner_entries_carry_the_reviewed_profile_and_the_database_alias():
    sources = all_coach_sources()
    coaches, unresolved = SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, {}))
    assert not unresolved and len(coaches) == 96
    hc = next(e for e in coaches if e['source_person_id'] == SR.staff_person_id(UID, 'coach:CAR:HC'))
    assert set(hc) == {'role', 'source_person_id', 'aliases', 'profile'}
    assert hc['role'] == 'coach' and hc['aliases'][0]['namespace'] == 'db-coach'
    assert hc['profile']['sliders'] and hc['profile']['traits'] and hc['profile']['evidence']
    oc = next(e for e in coaches if e['source_person_id'] == SR.staff_person_id(UID, 'coach:CAR:OC'))
    assert oc['aliases'][0]['namespace'] == 'db-coordinator'
    owners, unresolved = SR.owner_entries(owner_docs(), UID, PI._owner_resolve(sources, {}))
    assert not unresolved and len(owners) == 32
    assert {e['aliases'][0]['namespace'] for e in owners} == {'db-owner'}
    assert all('creation_receipt' not in e for e in owners)          # a reviewed real person needs none


def test_gm_entries_are_generated_with_a_creation_receipt_and_no_profile():
    entries = SR.gm_entries(all_coach_sources()['gms'], UID)
    assert [e['role'] for e in entries] == ['gm', 'gm']
    first = entries[0]
    assert set(first) == {'role', 'source_person_id', 'aliases', 'creation_receipt'}
    assert first['source_person_id'] == SR.staff_person_id(UID, 'gm:1')
    assert first['aliases'] == [dict(namespace='db-gm', external_id='1')]
    cr = first['creation_receipt']
    assert set(cr) == {'creator', 'table', 'row_id', 'season', 'name', 'how'}
    assert cr['creator'] == 'engines.gm_personas' and cr['table'] == 'gm_profiles'
    assert cr['row_id'] == 1 and cr['season'] == 2019 and cr['name'] == 'Beth Novak'
    assert 'seeded name pool' in cr['how'] and 'model call' in entries[1]['creation_receipt']['how']


def test_unresolved_entries_are_reported_not_shipped():
    sources = all_coach_sources()
    sources['coaches'].pop(('CAR', 'Dave Canales'))
    why = {}
    entries, unresolved = SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, why))
    assert len(entries) == 95
    assert [u['key'] for u in unresolved] == ['coach:CAR:HC']
    assert 'no coaches row' in why['coach:CAR:HC']
    sources['owners'].pop('CAR')
    entries, unresolved = SR.owner_entries(owner_docs(), UID, PI._owner_resolve(sources, why))
    assert [u['key'] for u in unresolved] == ['owner:CAR'] and len(entries) == 31
    assert 'team_owners' in why['owner:CAR']


def test_an_owner_row_naming_someone_else_is_unresolved():
    sources = all_coach_sources()
    sources['owners'][sources['owners'].get('CAR', ('', '')) and 'CAR'] = (7, 'Someone Else')
    docs = [d for d in owner_docs() if d['team'] == 'CAR']
    why = {}
    entries, unresolved = SR.owner_entries(docs, UID, PI._owner_resolve(sources, why))
    assert not entries and unresolved[0]['key'] == 'owner:CAR'
    assert 'names Someone Else' in why['owner:CAR']


# --------------------------------------------------------------------------------------------- receipts ---

def test_receipt_split_three_blanket_scopes_and_one_per_reviewed_coach():
    receipts = SR.staff_receipts(coach_docs(), owner_docs(), UID)
    blanket = {r['scope']: r for r in receipts if r['scope'].startswith('staff:')}
    assert set(blanket) == {'staff:coach', 'staff:gm', 'staff:owner'}
    assert blanket['staff:coach']['origin'] == 'generated'      # carousel hires stay generated
    assert blanket['staff:gm']['origin'] == 'generated'
    assert blanket['staff:owner']['origin'] == 'real'           # 32 reviewed, approved owner files
    assert len(receipts) == 99                                  # + 96 person:coach
    for r in receipts:
        assert L.validate_receipt(r) is r                        # all eight fields, a legal scope
        assert r['reviewer'] == 'JR' and r['effective_at'] == SR.LEAGUE_START
        assert len(r['source_sha256']) == 64
    persons = [r for r in receipts if r['scope'].startswith('person:coach:')]
    assert len(persons) == 96 and {r['origin'] for r in persons} == {'real'}
    # the per-person scope names the same source id the staff entry carries
    spids = {e['source_person_id'] for e in SR.coach_entries(coach_docs(), UID,
                                                             PI._coach_resolve(all_coach_sources(), {}))[0]}
    assert {r['scope'].split(':', 2)[2] for r in persons} == spids
    assert {r['reviewed_at'] for r in persons} == {'2026-11-07'}     # each file's own review date
    assert {r['reviewed_at'] for r in blanket.values()} == {SR.REVIEWED_AT}


def test_staff_receipts_are_byte_identical_across_runs():
    first = SR.staff_receipts(coach_docs(), owner_docs(), UID)
    again = SR.staff_receipts(cp.load_profiles(), op.load_profiles(), UID)
    assert SR.canonical_hash(first) == SR.canonical_hash(again)


# ---------------------------------------------------------------------------------- the lifecycle rules ---

def test_person_scoped_real_receipt_makes_a_reviewed_coach_ready():
    sources = all_coach_sources()
    entry = next(e for e in SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, {}))[0]
                 if e['source_person_id'] == SR.staff_person_id(UID, 'coach:CAR:HC'))
    receipts = SR.staff_receipts(coach_docs(), owner_docs(), UID)
    person_receipt = next(r for r in receipts if r['scope'] == 'person:coach:' + entry['source_person_id'])
    inv = inventory([entry], person_receipt)                     # his own receipt alone
    got = person(inv, entry['source_person_id'])
    assert got['status'] == 'ready' and got['classification'] == 'real'
    assert got['reviewed_profile']['sliders'] == entry['profile']['sliders']


@pytest.mark.xfail(strict=True, reason='M-2168: lifecycle._classify quarantines the blanket staff:coach '
                                       'generated receipt against the person:coach:<spid> real one instead of '
                                       'letting the more specific scope win')
def test_blanket_generated_and_person_real_receipts_override_rather_than_conflict():
    sources = all_coach_sources()
    entry = next(e for e in SR.coach_entries(coach_docs(), UID, PI._coach_resolve(sources, {}))[0]
                 if e['source_person_id'] == SR.staff_person_id(UID, 'coach:CAR:HC'))
    receipts = SR.staff_receipts(coach_docs(), owner_docs(), UID)
    inv = inventory([entry], *receipts)                          # the real receipts.json
    got = person(inv, entry['source_person_id'])
    assert got['status'] == 'ready' and got['classification'] == 'real'


def test_conflicting_receipts_at_one_scope_quarantine():
    spid = SR.staff_person_id(UID, 'coach:CAR:HC')
    inv = inventory([staff_entry(spid, profile=dict(sliders={}, traits=[], evidence={}))],
                    receipt('person:coach:' + spid, 'real'), receipt('person:coach:' + spid, 'generated'))
    got = person(inv, spid)
    assert got['status'] == 'quarantined' and got['reason'] == 'classification_conflict'


def test_real_without_a_profile_is_pending_real_profile_missing():
    """A draft file that somehow got a `real` receipt cannot sneak in: no profile, no person, in either scope."""
    spid = SR.staff_person_id(UID, 'coach:CAR:HC')
    for scope in ('staff:coach', 'person:coach:' + spid):
        got = person(inventory([staff_entry(spid)], receipt(scope, 'real')), spid)
        assert got['status'] == 'pending' and got['reason'] == 'real_profile_missing'


def test_generated_needs_its_creation_receipt():
    spid = SR.staff_person_id(UID, 'gm:1')
    with_receipt = inventory([staff_entry(spid, 'gm', creation_receipt=dict(creator='x', table='gm_profiles',
                                                                           row_id=1, season=2026, name='B',
                                                                           how='seeded'))],
                             receipt('staff:gm'))
    got = person(with_receipt, spid)
    assert got['status'] == 'ready' and got['classification'] == 'generated'
    assert got['source']['creation_receipt']['table'] == 'gm_profiles'
    without = inventory([staff_entry(spid, 'gm')], receipt('staff:gm'))
    got = person(without, spid)
    assert got['status'] == 'pending' and got['reason'] == 'missing_creation_receipt'


def test_generated_with_a_supplied_profile_quarantines():
    spid = SR.staff_person_id(UID, 'gm:1')
    inv = inventory([staff_entry(spid, 'gm', profile=dict(sliders={}, traits=[], evidence={}),
                                 creation_receipt=dict(creator='x'))], receipt('staff:gm'))
    got = person(inv, spid)
    assert got['status'] == 'quarantined' and got['reason'] == 'generated_with_supplied_profile'


def test_a_carousel_created_coach_still_reaches_ready_on_the_blanket_receipt():
    spid = SR.staff_person_id(UID, 'carousel:2027:ATL:HC')
    inv = inventory([staff_entry(spid, creation_receipt=dict(creator='coaching_carousel:OUTSIDE',
                                                             table='coaches', row_id=41, season=2027,
                                                             name='Invented Name', how='staff_names.new_name'))],
                    receipt('staff:coach'))
    got = person(inv, spid)
    assert got['status'] == 'ready' and got['classification'] == 'generated'
    assert got['receipt']['scope'] == 'staff:coach'


def test_a_draft_coach_file_never_reaches_the_registry():
    docs = coach_docs()
    draft = dict(docs[0], review=dict(docs[0]['review'], status='draft'))
    entries, unresolved = SR.coach_entries([draft], UID, lambda ref: dict(namespace='db-coach', external_id='1'))
    assert entries == [] and unresolved == []
    receipts = SR.staff_receipts([draft], owner_docs(), UID)
    assert not [r for r in receipts if r['scope'].startswith('person:coach:')]


# ------------------------------------------------------------------------------------- ensure_owners ---

OWNERS_DDL = """
CREATE TABLE teams (id INTEGER PRIMARY KEY, abbreviation TEXT);
CREATE TABLE team_owners (id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER NOT NULL, owner_name TEXT NOT NULL,
    profile_key TEXT NOT NULL, start_season INTEGER NOT NULL, end_season INTEGER);
"""


def owners_db(teams=32):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(OWNERS_DDL)
    for n, (abbr, _, _) in enumerate(sorted(op.OWNERS_DATA), 1):
        if n <= teams:
            conn.execute('INSERT INTO teams VALUES (?, ?)', (n, abbr))
    return FakeCursor(conn)


def rows(cur):
    cur.execute('SELECT team_id, owner_name, profile_key, start_season, end_season FROM team_owners ORDER BY team_id')
    return cur.fetchall()


# ---------------------------------------------------- the producers' staff intake in one call (MED-1, M-3029)

class _SeatsCursor:
    """Answers the two `coach_tenures`/`coordinator_tenures` reads `_coach_seats` makes, and nothing else."""

    def __init__(self, coaches, coordinators):
        self.coaches, self.coordinators = list(coaches), list(coordinators)
        self._result = []

    def execute(self, sql, params=None):
        text = ' '.join(sql.split())
        if 'FROM coaches c JOIN coach_tenures' in text:
            self._result = list(self.coaches)
        elif 'FROM coordinators co JOIN coordinator_tenures' in text:
            self._result = list(self.coordinators)
        else:
            self._result = []
        return self

    def fetchall(self):
        return list(self._result)


def _seats(docs, skip=()):
    """(rows, coordinator rows) for every reviewed doc's seat, so each seed_ref resolves — minus `skip` keys."""
    coaches, coordinators = [], []
    for n, doc in enumerate(sorted(docs, key=lambda d: d['key']), 1):
        if doc['key'] in skip:
            continue
        if doc['role'] == 'HC':
            coaches.append((n, doc['name'], doc['team']))
        else:
            coordinators.append((n, doc['name'], doc['team'], doc['role']))
    return coaches, coordinators


def _fake_lifecycle(monkeypatch, created=True):
    from personality import lifecycle_store as LS
    calls = []

    def initialize_person(cur, universe_id, role, spid, origin, season, *, cutoff, receipt, aliases=(),
                          profile=None):
        calls.append(dict(universe_id=universe_id, role=role, spid=spid, origin=origin, season=season,
                          cutoff=cutoff, receipt=receipt, aliases=list(aliases), profile=profile))
        return {'persona_id': 'p-' + spid[:8], 'created': created, 'bound': [] if created else []}

    monkeypatch.setattr(LS, 'get_universe', lambda cur, uid: {'universe_id': uid, 'cutoff': START})
    monkeypatch.setattr(LS, 'initialize_person', initialize_person)
    return calls


def test_ensure_reviewed_coaches_binds_every_reviewed_seat(monkeypatch):
    """MED-1 on M-3029: the producers' coach half holds every envelope as `subject_unresolved` until a coach has a
    `db-coach`/`db-coordinator` alias, and a tuning database never sent its staff through the intake (the P5-02
    shadow season: 29 pending, all coaches, no coach fact in the ledger). This is the players' bind step's staff
    counterpart: each reviewed file's seat resolves by team, role and name and that person is initialized."""
    docs = coach_docs()
    coaches, coordinators = _seats(docs)
    calls = _fake_lifecycle(monkeypatch)
    report = SR.ensure_reviewed_coaches(_SeatsCursor(coaches, coordinators), UID, 2026, docs=docs)
    assert report['status'] == 'applied' and report['unresolved'] == 0 and report['errors'] == []
    assert report['created'] == len(calls) == len(docs)
    by_key = {doc['key']: doc for doc in docs}
    for call in calls:
        alias, = call['aliases']
        assert call['role'] == 'coach' and call['origin'] == 'real' and call['universe_id'] == UID
        assert alias['namespace'] == ('db-coach' if _doc_for(call, docs)['role'] == 'HC' else 'db-coordinator')
        assert alias['external_id'] == str(int(alias['external_id']))
        assert call['receipt']['scope'].startswith('person:coach:')
        assert call['profile']['sliders']
        assert call['spid'] == SR.staff_person_id(UID, _doc_for(call, docs)['key'])
    assert set(by_key) == {_doc_for(call, docs)['key'] for call in calls}


def _doc_for(call, docs):
    """The doc a recorded call was made for: its source_person_id is the uuid5 of the doc's key."""
    return next(d for d in docs if SR.staff_person_id(UID, d['key']) == call['spid'])


def test_ensure_reviewed_coaches_never_guesses_an_unresolved_seat(monkeypatch):
    """A seat whose name the database does not hold is reported and skipped — never matched to someone else. A
    replay of an already-created person is `already`, and one that only needed the alias is `bound`."""
    docs = coach_docs()
    skipped = sorted(docs, key=lambda d: d['key'])[0]['key']
    coaches, coordinators = _seats(docs, skip=(skipped,))
    calls = _fake_lifecycle(monkeypatch)
    report = SR.ensure_reviewed_coaches(_SeatsCursor(coaches, coordinators), UID, 2026, docs=docs)
    assert report['unresolved'] == 1 and report['unresolved_keys'] == [skipped]
    assert report['created'] == len(calls) == len(docs) - 1
    assert skipped not in {SR.staff_person_id(UID, skipped)} & {c['spid'] for c in calls}

    from personality import lifecycle_store as LS
    monkeypatch.setattr(LS, 'initialize_person',
                        lambda *a, **k: {'persona_id': 'p', 'created': False, 'bound': [{'namespace': 'db-coach'}]})
    again = SR.ensure_reviewed_coaches(_SeatsCursor(coaches, coordinators), UID, 2026, docs=docs)
    assert again['bound'] == len(docs) - 1 and again['created'] == 0


def test_ensure_reviewed_coaches_needs_a_registered_universe(monkeypatch):
    """Without a registered universe nothing is read or written (the run reports it)."""
    from personality import lifecycle_store as LS
    monkeypatch.setattr(LS, 'get_universe', lambda cur, uid: None)
    monkeypatch.setattr(LS, 'initialize_person', lambda *a, **k: pytest.fail('must not initialize'))
    report = SR.ensure_reviewed_coaches(_SeatsCursor([], []), UID, 2026, docs=coach_docs())
    assert report == {'status': 'universe_not_registered', 'universe_id': UID, 'season': 2026, 'created': 0,
                      'bound': 0, 'already': 0, 'unresolved': 0, 'unresolved_keys': [], 'errors': []}


def test_ensure_reviewed_coaches_reports_a_conflict_and_keeps_going(monkeypatch):
    """One person's lifecycle conflict is reported, never merged, and the other seats still bind."""
    from personality import lifecycle_store as LS
    docs = coach_docs()
    coaches, coordinators = _seats(docs)
    first = sorted(docs, key=lambda d: d['key'])[0]
    calls = []

    def initialize_person(cur, universe_id, role, spid, origin, season, *, cutoff, receipt, aliases=(), profile=None):
        if spid == SR.staff_person_id(UID, first['key']):
            raise L.StaleError('classification cannot change through initialization')
        calls.append(spid)
        return {'persona_id': 'p', 'created': True, 'bound': []}

    monkeypatch.setattr(LS, 'get_universe', lambda cur, uid: {'universe_id': uid, 'cutoff': START})
    monkeypatch.setattr(LS, 'initialize_person', initialize_person)
    report = SR.ensure_reviewed_coaches(_SeatsCursor(coaches, coordinators), UID, 2026, docs=docs)
    assert [e['key'] for e in report['errors']] == [first['key']]
    assert report['created'] == len(calls) == len(docs) - 1


def test_ensure_owners_seeds_the_32_and_is_idempotent():
    cur = owners_db()
    report = op.ensure_owners(cur, 2026)
    assert report['counts'] == dict(seeded=32, reused=0, skipped=0) and not report['dry_run']
    got = rows(cur)
    assert len(got) == 32
    abbrs = {r[0] for r in got}
    assert abbrs == set(range(1, 33))
    car = next(r for r in got if r[2] == 'owner:CAR')
    assert car[1] == 'David Tepper' and car[3] == 2018 and car[4] is None
    again = op.ensure_owners(cur, 2026)
    assert again['counts'] == dict(seeded=0, reused=32, skipped=0)
    assert rows(cur) == got                                       # never duplicated, never rewritten


def test_ensure_owners_reuses_an_active_row_and_skips_missing_teams():
    cur = owners_db(teams=31)                                      # one team has no teams row
    cur.execute("INSERT INTO team_owners (team_id, owner_name, profile_key, start_season) VALUES (1, 'Someone Else',"
                " 'owner:ATL', 1995)")
    report = op.ensure_owners(cur, 2026)
    assert report['counts']['seeded'] == 30 and report['counts']['reused'] == 1
    assert [s['reason'] for s in report['skipped']] == ['no teams row with this abbreviation']
    atl = [r for r in rows(cur) if r[0] == 1]
    assert len(atl) == 1 and atl[0][1] == 'Someone Else'           # the active row is reused, not overwritten


def test_ensure_owners_skips_an_owner_who_starts_later():
    cur = owners_db()
    report = op.ensure_owners(cur, 2013)
    assert report['season'] == 2013 and report['counts']['skipped'] > 0
    assert all(r[3] <= 2013 for r in rows(cur))


def test_ensure_owners_dry_run_is_reported_and_the_caller_rolls_back():
    cur = owners_db()
    report = op.ensure_owners(cur, 2026, dry_run=True)
    assert report['dry_run'] is True and report['counts']['seeded'] == 32


# ----------------------------------------------------------------------------------------------- CLI ---

def cli(monkeypatch, sources, *argv):
    monkeypatch.setattr(PI, '_db', lambda a, work: sources)
    return PI.main(['staff', '--dsn', 'fake', *argv])


def test_staff_cli_writes_both_files_with_every_role(tmp_path, monkeypatch, capsys):
    out, receipts = tmp_path / 'staff.json', tmp_path / 'receipts.json'
    code = cli(monkeypatch, all_coach_sources(), '--out', str(out), '--receipts-out', str(receipts))
    assert code == 0
    entries = json.loads(out.read_text())
    assert len(entries) == 96 + 32 + 2 and {e['role'] for e in entries} == {'coach', 'owner', 'gm'}
    written = json.loads(receipts.read_text())['receipts']
    assert len(written) == 99
    table = capsys.readouterr().out
    assert 'staff coach: 96 resolved, 0 unresolved' in table
    assert 'staff owner: 32 resolved, 0 unresolved' in table
    assert 'staff gm: 2 resolved, 0 unresolved' in table


def test_staff_cli_honours_the_role_flags(tmp_path, monkeypatch):
    out = tmp_path / 'staff.json'
    code = cli(monkeypatch, all_coach_sources(), '--gms', '--out', str(out))
    assert code == 0
    assert [e['role'] for e in json.loads(out.read_text())] == ['gm', 'gm']


def test_staff_cli_exits_3_on_an_unresolved_seed_ref_and_writes_nothing(tmp_path, monkeypatch, capsys):
    sources = all_coach_sources()
    sources['coaches'].pop(('CAR', 'Dave Canales'))
    out = tmp_path / 'staff.json'
    code = cli(monkeypatch, sources, '--out', str(out))
    assert code == 3 and not out.exists()
    err = capsys.readouterr()
    assert 'UNRESOLVED coach coach:CAR:HC' in err.out and '1 staff unresolved' in err.err


def test_staff_cli_allow_unresolved_writes_the_rest(tmp_path, monkeypatch):
    sources = all_coach_sources()
    sources['coaches'].pop(('CAR', 'Dave Canales'))
    out = tmp_path / 'staff.json'
    code = cli(monkeypatch, sources, '--out', str(out), '--allow-unresolved')
    assert code == 0 and len(json.loads(out.read_text())) == 96 + 32 + 2 - 1


def test_staff_cli_dry_run_writes_nothing(tmp_path, monkeypatch):
    out = tmp_path / 'staff.json'
    code = cli(monkeypatch, all_coach_sources(), '--out', str(out), '--dry-run')
    assert code == 0 and not out.exists()


def test_staff_cli_needs_a_universe_when_several_are_registered(tmp_path, monkeypatch, capsys):
    sources = all_coach_sources()
    sources['universes'] = ['mu:one', 'mu:two']
    out = tmp_path / 'staff.json'
    assert cli(monkeypatch, sources, '--out', str(out)) == 2       # ambiguous: LifecycleError -> exit 2
    assert 'pass --universe' in capsys.readouterr().err
    assert cli(monkeypatch, sources, '--out', str(out), '--universe', 'mu:one') == 0
