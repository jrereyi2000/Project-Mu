"""The arrival rule: a never-seen pgid after the anchor allocates `arrival:<season>` (plan §2.1). No database."""
import uuid

import pytest

from engines import prospect_ids
from personality import core, lifecycle as L

UNIVERSE_UUID = uuid.UUID('11111111-2222-3333-4444-555555555555')
START = dict(season=2026, phase='league_start', sequence=0)
LATER = dict(season=2027, phase='post_draft', sequence=0)


def snapshot(players=None, draft_class=True):
    players = players if players is not None else [
        dict(pgid=101, status='Signed', first_name='Tom', last_name='Starter'),
        dict(pgid=102, status='PracticeSquad', first_name='Pat', last_name='Squad'),
        dict(pgid=103, status='FreeAgent', first_name='Fred', last_name='Agent'),
        dict(pgid=201, status='Draft', first_name='Danny', last_name='Prospect'),
    ]
    snap = dict(meta=dict(game_year=27, reader_version=5, read_at='2026-11-30T00:00:00Z', source='/x/save'),
                franchise=dict(league_id='LEAGUE-1'), season=dict(calendar_year=2026), players=players)
    if draft_class:
        snap['draft_class'] = [dict(pgid=p['pgid'], initial_draft_rank=i + 1)
                               for i, p in enumerate(players) if p['status'] == 'Draft']
    return snap


def universe(snap=None):
    return L.new_universe('LEAGUE-1', L.snapshot_sha256(snap or snapshot()), 2026, universe_uuid=UNIVERSE_UUID)


def receipt(scope, origin='generated'):
    return dict(origin=origin, source_ref='fixture', source_sha256='0' * 64, reviewer='JR', reason='fixture',
                reviewed_at='2026-11-30', effective_at='2026-11-30', scope=scope)


def classes(*scopes):
    return dict(receipts=[receipt(s) for s in scopes])


def inventory(snap, cutoff, existing, *scopes):
    return L.validate_inventory(snap, classes(*scopes), universe=universe(), cutoff=cutoff, existing=existing)


def manifest(inv, existing=None):
    catalogue = core.legacy.load_traits()
    return L.plan_lifecycle(inv, existing or {}, core_version=core.CORE_VERSION,
                            catalogue_version=core.catalogue_version(catalogue), catalogue=catalogue)


def by_pgid(inv, pgid):
    return [p for p in inv['people'] if p['source'].get('pgid') == pgid]


def binding(pgid, spid=None, *, valid_to=None):
    return dict(role='player', namespace='save-pgid:1', external_id=str(pgid),
                source_person_id=spid or str(uuid.uuid4()), valid_from=START, valid_to=valid_to)


def test_newcomer_allocates_arrival_identity_and_is_ready():
    inv = inventory(snapshot([dict(pgid=777, status='Signed')], draft_class=False), LATER, {}, 'arrival:2027')
    person = by_pgid(inv, 777)[0]
    spid = L.roster_person_id(f'mu:{UNIVERSE_UUID}', 2027, 777)
    assert person['source_person_id'] == spid
    assert person['birth_key'] == L.birth_key(spid)
    assert person['status'] == 'ready' and person['classification'] == 'generated'
    assert person['receipt']['scope'] == 'arrival:2027'
    assert {'namespace': 'save-pgid:1', 'external_id': '777'} in person['aliases']
    assert {'namespace': 'source-person', 'external_id': spid} in person['aliases']
    m = manifest(inv)
    entry = [p for p in m['people'] if p['source'].get('pgid') == 777][0]
    assert entry['action'] == 'initialize' and entry['persona_id']


def test_known_person_is_still_pending_resolve_by_alias():
    spid = str(uuid.uuid4())
    existing = dict(bindings=[binding(777, spid)],
                    people=[dict(role='player', source_person_id=spid, classification='generated', state='ready',
                                 revision=0, profile_hash='x')])
    inv = inventory(snapshot([dict(pgid=777, status='Signed')], draft_class=False), LATER, existing, 'arrival:2027')
    person = by_pgid(inv, 777)[0]
    assert person['status'] == 'pending' and person['reason'] == 'resolve_by_alias'
    assert person['source_person_id'] is None
    assert person['resolve'] == {'namespace': 'save-pgid:1', 'external_id': '777'}
    handed = manifest(inv, existing)['people'][0]        # the handoff keeps him, it never mints a second identity
    assert handed['source_person_id'] == spid and handed['action'] == 'bind'
    assert person['receipt'] is None


def test_existing_person_carrying_the_minted_identity_is_never_allocated_twice():
    spid = L.roster_person_id(f'mu:{UNIVERSE_UUID}', 2027, 777)
    existing = dict(people=[dict(role='player', source_person_id=spid, classification='generated', state='ready')])
    inv = inventory(snapshot([dict(pgid=777, status='Signed')], draft_class=False), LATER, existing, 'arrival:2027')
    person = by_pgid(inv, 777)[0]
    assert person['status'] == 'pending' and person['reason'] == 'resolve_by_alias'
    assert person['source_person_id'] is None


def test_a_different_pgid_on_file_does_not_make_a_newcomer_seen():
    existing = dict(bindings=[binding(101)])
    inv = inventory(snapshot([dict(pgid=777, status='Signed')], draft_class=False), LATER, existing, 'arrival:2027')
    assert by_pgid(inv, 777)[0]['source_person_id'] == L.roster_person_id(f'mu:{UNIVERSE_UUID}', 2027, 777)


def test_draft_player_still_allocates_class_at_a_non_anchor_cutoff():
    inv = inventory(snapshot([dict(pgid=303, status='Draft')]), LATER, {}, 'class:2028')
    person = by_pgid(inv, 303)[0]
    uid = str(prospect_ids.uid_from_birth_key(prospect_ids.birth_key(2028, 303)))
    assert person['source_person_id'] == uid
    assert person['status'] == 'ready' and person['receipt']['scope'] == 'class:2028'
    assert person['source']['draft_season'] == 2028
    assert [p['action'] for p in manifest(inv)['people']] == ['initialize']


def test_anchor_cutoff_is_unchanged_whether_the_state_is_absent_or_empty():
    absent = inventory(snapshot(), START, None, 'roster:2026', 'class:2027')
    empty = inventory(snapshot(), START, {}, 'roster:2026', 'class:2027')
    assert absent == empty
    for person in absent['people']:
        if person['source']['status'] == 'Draft':
            assert person['receipt']['scope'] == 'class:2027'
        else:
            assert person['source_person_id'] == L.roster_person_id(f'mu:{UNIVERSE_UUID}', 2026,
                                                                    person['source']['pgid'])
            assert person['receipt']['scope'] == 'roster:2026'
    assert manifest(absent)['manifest_sha256'] == manifest(empty)['manifest_sha256']
    assert {p['action'] for p in manifest(absent)['people']} == {'initialize'}


def test_no_export_means_no_allocation_even_with_an_arrival_receipt():
    snap = snapshot([dict(pgid=777, status='Signed'), dict(pgid=303, status='Draft')], draft_class=False)
    inv = inventory(snap, LATER, None, 'arrival:2027', 'class:2028')
    newcomer = by_pgid(inv, 777)[0]
    assert newcomer['status'] == 'pending' and newcomer['reason'] == 'resolve_by_alias'
    assert newcomer['source_person_id'] is None
    prospect = by_pgid(inv, 303)[0]                      # the class branch needs no state and is unchanged
    assert prospect['status'] == 'ready' and prospect['receipt']['scope'] == 'class:2028'
    assert inv['counts']['by_status'] == {'pending': 1, 'ready': 1}


def test_duplicate_pgid_is_quarantined_and_never_allocated():
    snap = snapshot([dict(pgid=555, status='Signed'), dict(pgid=555, status='FreeAgent')], draft_class=False)
    inv = inventory(snap, LATER, {}, 'arrival:2027')
    rows = by_pgid(inv, 555)
    assert len(rows) == 2
    for person in rows:
        assert person['status'] == 'quarantined' and person['reason'] == 'duplicate_pgid'
        assert person['source_person_id'] is None
    assert {'kind': 'duplicate_pgid', 'pgid': 555} in inv['issues']
    assert [p['action'] for p in manifest(inv)['people']] == ['quarantine', 'quarantine']


def test_receipt_scope_accepts_arrival_and_still_rejects_malformed_scopes():
    assert L.validate_receipt(receipt('arrival:2027'))['scope'] == 'arrival:2027'
    assert L.validate_receipt(receipt('arrival:2026'))['scope'] == 'arrival:2026'
    for bad in ('arrival:27', 'arrival:abcd', 'arrival:', 'arrivals:2027'):
        with pytest.raises(L.LifecycleError, match='unsupported receipt scope'):
            L.validate_receipt(receipt(bad))


# ---------- plan R2 / M-3188 M3: the cutoff season must be the season of first appearance ----------

def test_an_arrival_whose_first_season_is_earlier_stays_pending_for_the_reviewed_path():
    """A disabled, failed or late hook leaves backlog; keying it to today's season would be wrong for life."""
    snap = snapshot([dict(pgid=777, status='Signed')], draft_class=False)
    inv = L.validate_inventory(snap, classes('arrival:2027'), universe=universe(), cutoff=LATER, existing={},
                               first_seasons={777: 2026})
    person = by_pgid(inv, 777)[0]
    assert person['status'] == 'pending' and person['reason'] == 'arrival_before_cutoff'
    assert person['source_person_id'] is None and person['receipt'] is None
    assert person['aliases'] == [{'namespace': 'save-pgid:1', 'external_id': '777'}]
    assert {'kind': 'arrival_before_cutoff', 'pgid': 777, 'first_season': 2026, 'cutoff_season': 2027} in inv['issues']
    m = manifest(inv)
    assert [p['action'] for p in m['people']] == ['pending']


def test_an_arrival_first_seen_in_the_cutoff_season_is_allocated():
    snap = snapshot([dict(pgid=777, status='Signed')], draft_class=False)
    inv = L.validate_inventory(snap, classes('arrival:2027'), universe=universe(), cutoff=LATER, existing={},
                               first_seasons={777: 2027})
    person = by_pgid(inv, 777)[0]
    assert person['status'] == 'ready'
    assert person['source_person_id'] == L.roster_person_id(f'mu:{UNIVERSE_UUID}', 2027, 777)
    assert manifest(inv)['people'][0]['action'] == 'initialize'


def test_first_seasons_only_date_the_arrival_branch():
    """A Draft prospect and the anchor roster are untouched: the class and roster branches keep their own scope."""
    snap = snapshot()
    inv = L.validate_inventory(snap, classes('roster:2026', 'class:2027'), universe=universe(), cutoff=START,
                               existing={}, first_seasons={101: 2019, 201: 2019})
    assert {p['status'] for p in inv['people']} == {'ready'}
    assert {p['receipt']['scope'] for p in inv['people']} == {'roster:2026', 'class:2027'}


def test_first_season_evidence_rides_in_the_input_hashes_only_when_given():
    snap = snapshot([dict(pgid=777, status='Signed')], draft_class=False)
    without = inventory(snap, LATER, {}, 'arrival:2027')
    with_first = L.validate_inventory(snap, classes('arrival:2027'), universe=universe(), cutoff=LATER, existing={},
                                      first_seasons={777: 2027})
    assert 'first_seasons' not in without['input_hashes']
    assert 'first_seasons' in with_first['input_hashes']
    assert with_first['input_hashes']['first_seasons'] != ''
    assert with_first['people'] == without['people']          # the evidence never changes the inventory itself


# ---------- M-3188 M1: one lookup index per inventory ----------

def test_the_seen_index_is_built_once_and_none_still_means_unknown():
    spid = str(uuid.uuid4())
    export = dict(bindings=[binding(777, spid)], people=[dict(role='player', source_person_id=spid)])
    index = L._seen_index(export)
    assert index == ({('save-pgid:1', '777')}, {spid})
    assert L._seen_index(None) is None
    assert L._seen_index({}) == (set(), set())
    universe_ = universe()
    assert L._pgid_seen_before(index, universe_, 2027, 777, 'save-pgid:1') is True
    assert L._pgid_seen_before(index, universe_, 2027, 778, 'save-pgid:1') is False
    assert L._pgid_seen_before(None, universe_, 2027, 778, 'save-pgid:1') is None
