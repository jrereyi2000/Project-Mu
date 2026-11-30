"""A standing-rule review receipt (M-3212, JR's option (a)): it names the rule, never a person, and covers only
the `arrival:`/`class:` classification scopes JR's standing approval was given for. No database."""
import pytest

from personality import lifecycle as L

HASH = 'a' * 64
SPID = '00000000-1111-2222-3333-444444444444'


def review(**kw):
    r = dict(reviewer=L.STANDING_ARRIVAL_RULE, approved_by='JR', approval_ref='M-3164 D1–D4',
             reviewed_manifest_sha256=HASH, decision='approve', reason='standing approval', reviewed_at='2026-11-30')
    r.update(kw)
    return r


def test_a_standing_review_covers_arrival_and_class_scopes():
    for scopes in (['arrival:2027'], ['class:2028'], ['arrival:2027', 'class:2028']):
        assert L.validate_review(review(), HASH, scopes=scopes)['reviewer'] == L.STANDING_ARRIVAL_RULE


def test_a_standing_review_never_covers_a_roster_person_or_batch_scope():
    for scope in ('roster:2027', f'person:player:{SPID}', 'staff:coach', 'batch:' + HASH):
        with pytest.raises(L.LifecycleError, match='only arrival:/class: scopes'):
            L.validate_review(review(), HASH, scopes=[scope])


def test_a_standing_review_must_name_its_scopes():
    with pytest.raises(L.LifecycleError, match='must name the scopes'):
        L.validate_review(review(), HASH)
    with pytest.raises(L.LifecycleError, match='must name the scopes'):
        L.validate_review(review(), HASH, scopes=[])


def test_a_standing_review_names_its_approver_and_reference():
    with pytest.raises(L.LifecycleError, match='names approved_by'):
        L.validate_review(review(approved_by=None), HASH, scopes=['arrival:2027'])
    with pytest.raises(L.LifecycleError, match='names approved_by'):
        L.validate_review(review(approved_by=' '), HASH, scopes=['arrival:2027'])
    with pytest.raises(L.LifecycleError, match='approved by JR'):
        L.validate_review(review(approved_by='someone'), HASH, scopes=['arrival:2027'])
    with pytest.raises(L.LifecycleError, match='names approval_ref'):
        L.validate_review(review(approval_ref=''), HASH, scopes=['arrival:2027'])


def test_an_unknown_standing_rule_is_refused():
    with pytest.raises(L.LifecycleError, match='unknown standing-rule'):
        L.validate_review(review(reviewer='standing-rule:SOMETHING_ELSE'), HASH, scopes=['arrival:2027'])


def test_a_personal_review_is_unchanged_and_its_scopes_are_not_inspected():
    personal = review(reviewer='JR')
    personal.pop('approved_by')
    personal.pop('approval_ref')
    assert L.validate_review(personal, HASH, scopes=['roster:2027'])['reviewer'] == 'JR'
    assert L.validate_review(personal, HASH)['reviewer'] == 'JR'      # no scopes needed for a person


def test_receipt_scopes_reads_the_manifests_own_receipts_sorted_once():
    manifest = {'classifications': {'receipts': [{'scope': 'arrival:2027'}, {'scope': 'class:2028'}]},
                'people': [{'receipt': {'scope': 'arrival:2027'}},
                           {'receipt': {'scope': f'person:player:{SPID}'}},
                           {'action': 'pending'}]}
    assert L.receipt_scopes(manifest) == sorted(['arrival:2027', 'class:2028', f'person:player:{SPID}'])
    assert L.receipt_scopes({}) == []
    assert L.receipt_scopes(None) == []
