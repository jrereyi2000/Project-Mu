"""personality/owner_profiles.py and the review tool's --kind owner (OWNERS_SCOUTS_VOTERS_PLAN.md §2.1-§2.2, §4).
Synthetic profiles and temp directories only; no network. One opt-in case runs on PostgreSQL (the owner read's
savepoint, `INBOX_SAVEPOINT_TEST_DSN`) and skips without a scratch DSN."""
from copy import deepcopy
import json
from pathlib import Path

from newsroom import personas as legacy
from personality import coach_profiles as cp
from personality import core
from personality import owner_profiles as op
from tools import coach_profile_review as tool

ROOT = Path(__file__).resolve().parent.parent
OWNER_TRAITS = ('MEDDLER', 'HANDS_OFF', 'DEEP_POCKETS', 'BUDGET_CONSCIOUS', 'HEADLINE_HUNTER', 'PATIENT_BUILDER')
SCOUT_TRAITS = ('TRAITS_CHASER', 'TAPE_GRINDER', 'CHARACTER_HAWK', 'FLOOR_SEEKER', 'CEILING_GAMBLER')


def ev(eid, confidence='high', published='2025-03-01'):
    return {'id': eid, 'url': f'https://example.com/{eid}', 'publisher': 'Example Times', 'published': published,
            'accessed': '2026-11-06', 'confidence': confidence,
            'summary': f'Source {eid} shows the owner explaining a franchise decision.'}


def profile(status='approved'):
    return {
        'schema_version': op.SCHEMA_VERSION, 'key': 'owner:CAR', 'name': 'David Tepper', 'role': 'OWNER',
        'team': 'CAR', 'seed_ref': {'table': 'OWNERS_DATA', 'team': 'CAR', 'name': 'David Tepper'},
        'sliders': {'temperament': 3, 'sociability': 5, 'confidence': 8, 'openness': 5, 'warmth': 5, 'drive': 8},
        'slider_evidence': {'temperament': ['E1'], 'confidence': ['E2'], 'drive': ['E1']},
        'traits': ['MEDDLER', 'DEEP_POCKETS', 'HEADLINE_HUNTER'],
        'trait_evidence': {'MEDDLER': ['E1'], 'DEEP_POCKETS': ['E2'], 'HEADLINE_HUNTER': ['E1', 'E3']},
        'views': [{'text': f'Owner view number {i}.', 'when': w} for i, w in enumerate(
            (['FRONT_OFFICE'], ['COACHING'], ['LOSING_STREAK'], ['CONTENDER'], ['CAP'], ['DRAFT']))],
        'signatures': ['talks about winning now', 'answers questions about the coach himself'],
        'want': 'a winner soon', 'fear': 'being seen as the problem',
        'voice': 'Blunt and impatient in public.',
        'ties': [{'target': {'kind': 'coach', 'seed_ref': {'table': 'COACHES_DATA', 'team': 'CAR', 'role': 'HC'}},
                  'relationship_kind': 'collaboration', 'outcome': 'positive', 'evidence': ['E3']},
                 {'target': {'kind': 'gm', 'name': 'Dan Morgan', 'team_2026': 'CAR'},
                  'relationship_kind': 'collaboration', 'outcome': 'positive', 'evidence': ['E4']}],
        'evidence': [ev('E1'), ev('E2'), ev('E3', 'medium'), ev('E4', 'low')],
        'review': ({'status': status, 'reviewer': 'JR', 'reviewed_at': '2026-11-06', 'notes': None}
                   if status in cp.REVIEWED else {'status': status, 'reviewer': None, 'reviewed_at': None,
                                                  'notes': None}),
        '_file': 'CAR.json',
    }


def has(errs, fragment):
    return any(fragment in e for e in errs)


def test_owners_data_has_the_32_seed_teams():
    teams = [t for t, _, _ in op.OWNERS_DATA]
    assert len(teams) == 32 == len(set(teams))
    assert set(teams) == {k[1] for k in cp.seed_index()}
    assert op.owner_index()['CAR'] == {'table': 'OWNERS_DATA', 'team': 'CAR', 'name': 'David Tepper',
                                       'start_season': 2018}


def test_catalogue_has_owner_and_scout_traits_that_pass_the_catalogue_checks():
    cat = legacy.load_traits()
    assert legacy.validate_trait_catalogue(cat)
    for t in OWNER_TRAITS:
        assert cat[t]['group'] == 'ownership' and cat[t]['roles']['owner'] > 0
        assert all(w == 0 for r, w in cat[t]['roles'].items() if r != 'owner')
        assert cat[t]['effects'] == {}
    for t in SCOUT_TRAITS:
        assert cat[t]['group'] == 'scouting' and cat[t]['roles']['scout'] > 0
        assert all(w == 0 for r, w in cat[t]['roles'].items() if r != 'scout')
    for a, b in (('MEDDLER', 'HANDS_OFF'), ('DEEP_POCKETS', 'BUDGET_CONSCIOUS'),
                 ('HEADLINE_HUNTER', 'PATIENT_BUILDER'), ('FLOOR_SEEKER', 'CEILING_GAMBLER')):
        assert b in cat[a]['conflicts'] and a in cat[b]['conflicts']


def test_an_owner_can_hold_one_trait_from_each_of_the_three_pairs():
    p = core.initialize(core.Identity('u', 'owner', 'curated-owner:CAR:2026'), 'real', 2026,
                        sliders={s: 5 for s in legacy.SLIDERS}, traits=['MEDDLER', 'DEEP_POCKETS', 'HEADLINE_HUNTER'])
    assert sorted(p['traits']) == ['DEEP_POCKETS', 'HEADLINE_HUNTER', 'MEDDLER']


def test_new_traits_do_not_change_other_roles_seeded_traits():
    cat = legacy.load_traits()
    old = {k: v for k, v in cat.items() if k not in OWNER_TRAITS + SCOUT_TRAITS}
    for role in ('player', 'coach', 'writer', 'gm', 'media'):
        for pid in ('a', 'b', 'c', 'd'):
            assert legacy.seed_traits(role, pid, traits=cat) == legacy.seed_traits(role, pid, traits=old)


def test_valid_fixture_passes():
    assert op.validate_profile_file(profile()) == []
    assert op.validate_profile_file(profile('draft')) == []


def test_identity_rules():
    d = profile()
    d['key'] = 'owner:DAL'
    assert has(op.validate_profile_file(d), 'does not match team')
    d = profile()
    d['_file'] = 'CAR_HC.json'
    assert has(op.validate_profile_file(d), 'file name')
    d = profile()
    d['role'] = 'HC'
    assert has(op.validate_profile_file(d), 'role must be OWNER')
    d = profile()
    d['name'] = d['seed_ref']['name'] = 'Someone Else'
    assert has(op.validate_profile_file(d), 'differs from OWNERS_DATA')
    d = profile()
    d['seed_ref']['table'] = 'COACHES_DATA'
    assert has(op.validate_profile_file(d), 'matches no OWNERS_DATA row')


def test_trait_rules_use_owner_eligibility():
    d = profile()
    d['traits'][0] = 'SCHEME_NERD'
    d['trait_evidence'] = {'SCHEME_NERD': ['E1'], 'DEEP_POCKETS': ['E2'], 'HEADLINE_HUNTER': ['E1']}
    assert has(op.validate_profile_file(d), 'not eligible for owners')
    d = profile()
    d['traits'] = ['MEDDLER', 'HANDS_OFF', 'DEEP_POCKETS']
    d['trait_evidence'] = {t: ['E1'] for t in d['traits']}
    assert has(op.validate_profile_file(d), 'conflicts with')
    d = profile()
    d['traits'].append('LEGACY_BUILDER')
    d['trait_evidence']['LEGACY_BUILDER'] = ['E4']
    assert has(op.validate_profile_file(d), 'low-confidence')


def test_coach_rules_still_apply():
    d = profile()
    d['evidence'][0]['published'] = '2026-09-10'
    assert has(op.validate_profile_file(d), 'after the source cutoff')
    d = profile()
    d['sliders']['warmth'] = 9
    assert has(op.validate_profile_file(d), 'slider warmth=9 cites no evidence')
    d = profile()
    d['views'][0]['when'] = ['NOPE']
    assert has(op.validate_profile_file(d), 'unknown tags')
    d = profile()
    d['ties'][0]['target'] = {'kind': 'writer', 'name': 'x', 'team_2026': 'CAR'}
    assert has(op.validate_profile_file(d), 'not allowed')
    d = profile()
    d['ties'][0]['target']['seed_ref']['role'] = 'GM'
    assert has(op.validate_profile_file(d), 'coach seed row')
    d = profile()
    d['review'] = {'status': 'approved'}
    assert has(op.validate_profile_file(d), 'reviewer')


def test_lifecycle_entries_use_role_owner_and_skip_drafts():
    entries = op.lifecycle_entries([profile(), dict(profile('draft'), key='owner:ZZZ')])
    assert len(entries) == 1
    e = entries[0]
    assert e['role'] == 'owner' and e['origin'] == 'real'
    assert e['birth_key'] == 'curated-owner:CAR:2026'
    assert e['alias']['namespace'] == 'db-owner' and e['alias']['table'] == 'team_owners'
    assert e['review_receipt']['schema_version'] == 'owner-profile-v1'
    p = core.initialize(core.Identity('u', 'owner', e['birth_key']), 'real', 2026, **e['initial_values'])
    assert p['traits'] == ['MEDDLER', 'DEEP_POCKETS', 'HEADLINE_HUNTER']


def test_persona_for_and_tie_events():
    from tests.test_coach_profiles import person
    persona = op.persona_for(profile())
    assert legacy.render_persona(persona)

    def resolve(target):
        if target['kind'] == 'owner':
            return person('o-car')
        if target['kind'] == 'coach':
            return person('c-car')
        return None
    envs, unresolved = op.tie_events(profile(), resolve)
    assert len(envs) == 1 and envs[0]['source_kind'] == 'owner_profile'
    assert envs[0]['event_id'] == 'mu:owner-tie:owner:CAR:1' and envs[0]['payload']['prehistory'] is True
    assert envs[0]['subject']['persona_id'] == 'o-car' and envs[0]['confidence'] == 'medium'
    assert [u['index'] for u in unresolved] == [2]
    envs, unresolved = op.tie_events(profile(), lambda t: None)
    assert envs == [] and 'himself' in unresolved[0]['reason']
    try:
        op.tie_events(profile('draft'), resolve)
        raise AssertionError('a draft must not leave the module')
    except ValueError:
        pass


def test_review_tool_validate_report_and_apply_with_kind_owner(tmp_path, capsys):
    doc = profile('draft')
    (tmp_path / 'CAR.json').write_text(json.dumps(op.file_doc(doc), indent=2))
    assert tool.main(['validate', '--kind', 'owner', '--dir', str(tmp_path), '--teams', 'CAR,DAL']) == 0
    out = capsys.readouterr().out
    assert 'owner:CAR: ok' in out and 'not written yet: DAL' in out
    page = tmp_path / 'r.md'
    assert tool.main(['report', '--kind', 'owner', '--dir', str(tmp_path), '--teams', 'CAR', '--out', str(page)]) == 0
    text = page.read_text()
    assert text.startswith('# Owner profile review') and '**Decision (owner:CAR):**' in text
    dec = tmp_path / 'd.json'
    dec.write_text(json.dumps({'owner:CAR': {'status': 'approved'}}))
    assert tool.main(['apply-review', '--kind', 'owner', '--decisions', str(dec), '--dir', str(tmp_path),
                      '--today', '2026-11-07']) == 0
    stored = json.loads((tmp_path / 'CAR.json').read_text())
    assert stored['review']['status'] == 'approved' and stored['review']['reviewed_at'] == '2026-11-07'


def test_review_tool_on_the_owner_template(tmp_path, capsys):
    template = str(ROOT / op.PROFILE_DIR / '_TEMPLATE.json')
    assert tool.main(['validate', '--kind', 'owner', '--file', template]) == 1
    errs = capsys.readouterr().out
    assert 'matches no OWNERS_DATA row' in errs and '1 error(s)' in errs
    out = tmp_path / 't.md'
    assert tool.main(['report', '--kind', 'owner', '--file', template, '--out', str(out)]) == 0
    assert '### Sources' in out.read_text()


def test_coach_kind_is_still_the_default(tmp_path, capsys):
    from tests.test_coach_profiles import profile as coach_profile
    (tmp_path / 'CAR_HC.json').write_text(json.dumps(cp.file_doc(coach_profile('draft'))))
    assert tool.main(['validate', '--dir', str(tmp_path)]) == 0
    assert 'coach:CAR:HC: ok' in capsys.readouterr().out
    assert deepcopy(profile())['key'] == 'owner:CAR'


# ---------------------------------------------------- 32 real files (owner_views R1, audit 7e4be81) ----------

def test_all_32_real_persona_files_validate_and_reviewed_build():
    """Every `newsroom/config/owner_personas/*.json` (the _TEMPLATE.json is underscore-prefixed and skipped)
    validates, and each approved/edited file also builds through core_initial_values — so a broken reviewed
    file fails the suite at commit time instead of silently dropping a team from owner_views (audit R1)."""
    docs = op.load_profiles()
    real = [d for d in docs if d.get('review', {}).get('status') in cp.REVIEWED]
    assert len(docs) == 32, [d.get('_file') for d in docs]
    for doc in docs:
        assert op.validate_profile_file(doc) == [], doc.get('_file')
    for doc in real:
        op.core_initial_values(doc)   # must not raise
    assert len(real) == 32, 'all 32 real owner profiles must be reviewed'


def test_owner_views_skipped_marks_reviewed_malformed_and_drafts(tmp_path):
    """owner_views(directory, skipped=s) keeps the good teams, drops a broken reviewed file and records it as
    `malformed`, and records a draft as `draft` (both with the reason) — while a draft produces no `malformed`
    entry, so a caller that only surfaces malformed ones stays silent on drafts (audit R1)."""
    from engines import owner_context as octx
    ok = profile()                                   # approved CAR
    broken = profile()
    broken['_file'] = 'CLE.json'
    broken['key'] = 'owner:CLE'
    broken['team'] = 'CLE'
    broken['seed_ref'] = dict(profile('draft')['seed_ref'], team='CLE')
    broken['name'] = 'Jimmy Haslam'
    del broken['trait_evidence']                     # reviewed but fails to build
    draft = profile('draft')
    draft['_file'] = 'XXX.json'
    draft['key'] = 'owner:XXX'
    draft['team'] = 'XXX'
    draft['seed_ref'] = dict(profile('draft')['seed_ref'], team='XXX', name='X Owner')
    draft['name'] = 'X Owner'
    for fn, d in (('CAR.json', ok), ('CLE.json', broken), ('XXX.json', draft)):
        (tmp_path / fn).write_text(json.dumps(d, indent=2))

    skipped = []
    views = octx.owner_views(str(tmp_path), skipped=skipped)
    assert list(views) == ['CAR']
    malformed = [s for s in skipped if s[1] == 'malformed']
    drafts = [s for s in skipped if s[1] == 'draft']
    assert len(malformed) == 1 and malformed[0][0] == 'CLE'
    assert 'trait_evidence' in malformed[0][2] and 'KeyError' in malformed[0][2]
    assert len(drafts) == 1 and drafts[0][0] == 'XXX' and drafts[0][1] == 'draft'

    # without a `skipped` list nothing changes (the existing callers stay silent)
    assert list(octx.owner_views(str(tmp_path))) == ['CAR']


def test_owner_views_survives_a_wrong_shaped_file_and_keeps_the_other_teams(tmp_path):
    """NEW-1 of 420fc52a (R1's regression): a CLE.json that is `[]`, or whose `review` is the string `"approved"`,
    raised out of `owner_views` — `team`/`label` were read before the `try`, and the handler itself called
    `doc.get('review').get(...)` — so one bad file emptied every team's owner view (the Godfather gate shut for all
    32, both hot seats lost every term). It now costs only CLE, which is recorded once as `malformed`, and the
    no-`skipped` form is safe too."""
    from engines import owner_context as octx
    good = json.dumps(profile())
    bad_review = profile()
    bad_review.update(team='CLE', key='owner:CLE')
    bad_review['review'] = 'approved'                # claims review, but not the documented object
    for i, body in enumerate(('[]', json.dumps(bad_review))):
        d = tmp_path / f'case{i}'
        d.mkdir()
        (d / 'CAR.json').write_text(good)
        (d / 'CLE.json').write_text(body)
        skipped = []
        assert list(octx.owner_views(str(d), skipped=skipped)) == ['CAR'], body
        assert [s[1] for s in skipped] == ['malformed'], (body, skipped)
        # The trace names the team, or the file for a document that is not an object at all.
        assert skipped[0][0] == ('CLE.json' if body == '[]' else 'CLE'), (body, skipped)
        assert list(octx.owner_views(str(d))) == ['CAR'], body


def test_patience_terms_rolls_back_its_own_sql_error_on_postgres(scratch_pg, monkeypatch, tmp_path):
    """NEW-2 of 420fc52a: the new `try` around `team_owner_views` had no SAVEPOINT, so a SQL error inside the owner
    read was swallowed but left PostgreSQL in `InFailedSqlTransaction`: the hot seat's next statement died with a
    misleading error instead of the honest one. The read now runs in `owner_context._savepoint`, so the terms fail
    soft to `{}` with a warning naming the real error and the caller's transaction is still usable. Only the real
    server aborts a transaction on a failed statement, so this needs `INBOX_SAVEPOINT_TEST_DSN` (madden_test or a
    `mu_scratch_*` DSN) and skips otherwise."""
    from engines import owner_context as octx
    from personality import owner_profiles as opf
    (tmp_path / 'CAR.json').write_text(json.dumps(profile()))
    monkeypatch.setattr(opf, 'PROFILE_DIR', str(tmp_path))
    warnings = []
    assert octx.patience_terms(scratch_pg, warnings=warnings) == {}   # the fresh schema has no `teams` table
    assert len(warnings) == 1 and 'UndefinedTable' in warnings[0]
    scratch_pg.execute('SELECT 1')                                    # InFailedSqlTransaction before the fix
    assert scratch_pg.fetchone() == (1,)


# ------------------------------------------------- v2 schema (INFERRED_SLIDERS_AND_FOCUS_PLAN.md §2.1, §4) ---

def test_owner_v2_validates_and_overlays():
    from personality import slider_inference as si
    d = cp.convert_v2(profile(), op.SCHEMA_VERSION_V2, today='2026-11-07')
    assert d['schema_version'] == 'owner-profile-v2'
    assert op.validate_profile_file(d) == []
    assert op.validate_profile_file(profile()) == []
    d['review'] = {'status': 'approved', 'reviewer': 'JR', 'reviewed_at': '2026-11-07', 'notes': None}
    vals = op.core_initial_values(d)
    for s in d['slider_inference']['values']:
        assert si.is_inferred(vals['evidence']['slider:' + s])
    assert sum(vals['sliders'].values()) in range(24, 37)
    p = op.persona_for(d)
    assert p['want'] == profile()['want'] and 'focus_want' not in p
    d['focus'] = {'want': {'text': 'a title with ' + 'Bryce Young', 'subjects': [
        {'kind': 'player', 'name': 'Bryce Young', 'team_2026': 'CAR'}], 'until_season': None}, 'fear': None}
    assert op.validate_profile_file(d) == []
    d['motivation']['want'] = 'to see Young win it all'
    assert has(op.validate_profile_file(d), 'names Bryce Young')
    d = cp.convert_v2(profile(), op.SCHEMA_VERSION, today='2026-11-07')
    assert has(op.validate_profile_file(d), 'unknown fields')

