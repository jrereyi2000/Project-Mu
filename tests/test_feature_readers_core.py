"""engines/tuning/feature_readers_core.py (P5_FEATURE_REPORTS_PLAN §2.2, §4, U4).

Offline: every reader runs on an in-memory fake cursor that answers the module's `/* q:<name> */` SELECTs,
so nothing connects to a database and no database is mutated. The tests cover:
  producers      a clean season passes; FAILED runs and missing ticks/observations fail; empty and
                 unmigrated evidence is INCOMPLETE
  relationships  _trust quantiles and the +/-cap share are exact; shadow without a numeric policy reports
                 NOT_MEASURED; empty evidence is INCOMPLETE
  profiles       counts, lifecycle coverage and the unbound share; empty evidence is INCOMPLETE
  evolution      DB rows, the summary row preferred in shadow, the .md fallback, the one-change invariant,
                 and empty evidence
  focus_refresh  DB rows, the summary row preferred in shadow, the .md fallback, and empty evidence
  the contract   the READERS map, KeyError for an unknown feature, read-only SELECTs, the exact dict shape
                 and a fail-soft INCOMPLETE when a reader raises.
"""
import os
import re

import pytest

from engines.tuning import feature_readers_core as fr
from personality import relationship_events as rev
from personality import relationships as rel

SEASON = 2026
UNIVERSE = 'mu:00000000-0000-4000-8000-000000000001'
SECTION_KEYS = {'feature', 'mode', 'version', 'shadow_since', 'status', 'metrics', 'reasons', 'sources'}
METRIC_KEYS = {'key', 'label', 'value', 'target', 'status', 'note'}
SECTION_STATUSES = {'PASS', 'FAIL', 'REPORT_ONLY', 'NOT_MEASURED', 'INCOMPLETE'}
METRIC_STATUSES = {'PASS', 'FAIL', 'REPORT_ONLY', 'NOT_MEASURED'}


# ------------------------------------------------------------------------------------------- fake database ---

DEFAULTS = {
    'producer_runs': [],          # [(tick, stop, status, counts, error, created_at, rules_version)]
    'has_run_stop': True,         # relationship_producer_runs.stop (2027_03_03)
    'observations': [],           # [(tick, count)]
    'pending': [],                # [(status, reason, count)]
    'relationship_events': [],    # [envelope]
    'relationship_config': None,  # (config, version) | None
    'profile_types': [],          # [(persona_type, count)]
    'profile_traits': [],         # [(trait_count, profiles)]
    'lifecycle_people': [],       # [(role, state, count)]
    'roster_players': 0,
    'bound_players': 0,
    'roster_coaches': 0,
    'bound_coaches': 0,
    'evolution_runs': [],         # [(universe, rules_version, counts, status, error)]
    'evolution_candidates': [],   # [(persona_type, persona_id, status, source, rule_id, change, reason)]
    'shadow_rows': {},            # {(feature, season): [(universe, mode, summary, report_path)]}
    'focus_runs': [],             # [(universe, rules_version, counts, status, error)]
    'focus_slots': [],            # [(slot, count)]
    'fail_tag': None,             # a query tag whose execute raises
}


class FakeDB:
    def __init__(self, missing=(), **data):
        unknown = set(data) - set(DEFAULTS)
        assert not unknown, f'unknown fixture keys {sorted(unknown)}'
        self.missing = set(missing)
        self.data = dict(DEFAULTS, **data)
        self.queries = []


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self._rows = []

    def execute(self, sql, params=None):
        text = ' '.join(str(sql).split())
        self.db.queries.append(text)
        match = re.search(r'/\* q:(\w+) \*/', text)
        assert match, f'untagged SQL: {text}'
        body = re.sub(r'/\*.*?\*/', '', text).strip()
        assert body.upper().startswith('SELECT'), f'non-SELECT statement: {text}'
        tag = match.group(1)
        if tag == self.db.data['fail_tag']:
            raise RuntimeError('boom')
        self._rows = list(getattr(self, 'q_' + tag)(params or ()) or [])

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    # -- the questions each reader asks ---------------------------------------------------------------
    def q_table(self, params):
        return [(params[0] not in self.db.missing,)]

    def q_column(self, params):
        table, column = params
        return [(self.db.data['has_run_stop'] and column == 'stop'
                 and table == 'relationship_producer_runs',)]

    def q_producer_runs(self, params):
        return list(self.db.data['producer_runs'])

    def q_observation_ticks(self, params):
        return list(self.db.data['observations'])

    def q_pending_events(self, params):
        return list(self.db.data['pending'])

    def q_relationship_events(self, params):
        return [(event,) for event in self.db.data['relationship_events']]

    def q_relationship_config(self, params):
        row = self.db.data['relationship_config']
        return [] if row is None else [row]

    def q_profile_types(self, params):
        return list(self.db.data['profile_types'])

    def q_profile_traits(self, params):
        return list(self.db.data['profile_traits'])

    def q_lifecycle_people(self, params):
        return list(self.db.data['lifecycle_people'])

    def q_roster_players(self, params):
        return [(self.db.data['roster_players'],)]

    def q_bound_players(self, params):
        return [(self.db.data['bound_players'],)]

    def q_roster_coaches(self, params):
        return [(self.db.data['roster_coaches'],)]

    def q_bound_coaches(self, params):
        return [(self.db.data['bound_coaches'],)]

    def q_evolution_runs(self, params):
        return list(self.db.data['evolution_runs'])

    def q_evolution_candidates(self, params):
        return list(self.db.data['evolution_candidates'])

    def q_shadow_summary(self, params):
        feature, season = params
        return list(self.db.data['shadow_rows'].get((feature, season), []))

    def q_focus_runs(self, params):
        return list(self.db.data['focus_runs'])

    def q_focus_slots(self, params):
        return list(self.db.data['focus_slots'])


def ctx(mode='shadow', **over):
    base = {'season': SEASON, 'mode': mode, 'version': 'v-test', 'shadow_since': {'season': SEASON, 'tick': 24},
            'targets': {}, 'outputs_root': over.pop('outputs_root', 'verify_output')}
    base.update(over)
    return base


def metric(section, key):
    found = [m for m in section['metrics'] if m['key'] == key]
    assert found, f'no metric {key!r} in {[m["key"] for m in section["metrics"]]}'
    return found[0]


def all_queries_are_selects(db):
    blocked = ('INSERT', 'UPDATE', 'DELETE', 'COMMIT', 'ROLLBACK', 'CREATE', 'DROP', 'ALTER', 'TRUNCATE')
    for text in db.queries:
        body = re.sub(r'/\*.*?\*/', '', text).strip()
        upper = body.upper()
        assert upper.startswith('SELECT'), text
        for word in blocked:
            assert not re.search(rf'\b{word}\b', upper), f'{word} in {text}'


# ------------------------------------------------------------------------------------ relationships fixtures ---

U = 'u-test'
REG = {'team:3': {'team_id': 3}, 'team:5': {'team_id': 5}, 'team:7': {'team_id': 7}}
ME = {'kind': 'person', 'universe_id': U, 'role': 'player', 'persona_id': 'p7'}
GM = {'kind': 'person', 'universe_id': U, 'role': 'gm', 'persona_id': 'gm1'}
_counter = [0]


def _tp(season, tick):
    return {'season': season, 'tick': tick}


def _team(key):
    return {'kind': 'team', 'universe_id': U, 'team_key': key}


def envelope(kind, payload, *, subject=ME, target=None, at=(SEASON, 32), responsible=()):
    _counter[0] += 1
    sid = f'src:{kind}:{_counter[0]}'
    event = {'schema_version': rev.RELATIONSHIP_SCHEMA_VERSION, 'universe_id': U, 'event_id': sid + '|t',
             'source_event_id': sid, 'source_kind': 'producers', 'source_refs': [], 'kind': kind,
             'occurred_at': _tp(*at), 'subject': subject,
             'target': target if target is not None else _team('team:3'), 'actor': None,
             'basis': 'verified_simulation', 'confidence': 'high', 'reviewer': None, 'evidence_scope': [],
             'visibility': 'private',
             'attribution': {'responsible': list(responsible), 'reason_code': None, 'evidence_refs': []},
             'payload': payload, 'supersedes_source_event_id': None}
    return rev.validate_event(event, team_registry=REG)


def treatment(key, kind='support', outcome='positive', significance='routine', at=(SEASON, 32)):
    return envelope('treatment', {'team_key': key, 'treatment_kind': kind, 'outcome': outcome,
                                  'significance': significance, 'outcome_refs': []},
                    target=_team(key), responsible=[_team(key)], at=at)


def talk(target, outcome='positive', significance='routine', at=(SEASON, 32), subject=ME):
    return envelope('meaningful_interaction', {'relationship_kind': 'support', 'outcome': outcome,
                                               'significance': significance, 'opportunity_ref': 'opp'},
                    subject=subject, target=target, at=at)


def trial_config():
    deltas = {code: 0.0 for code in rel.CONTRIBUTION_CODES}
    deltas.update({'interaction.positive.routine': 0.1, 'interaction.positive.meaningful': 0.2,
                   'interaction.negative.routine': -0.1, 'interaction.negative.meaningful': -0.2,
                   'treatment.dismissal.negative': -0.5, 'treatment.disrespect.negative': -0.3,
                   'treatment.recognition.positive': 0.3, 'treatment.support.positive': 0.2,
                   'promise.kept': 0.2, 'promise.broken': -0.4})
    return {'trust': {'cap': 0.8, 'positive_half_life_ticks': 32, 'deltas': deltas,
                      'breach_floor': {'material': -0.25, 'minor': -0.05},
                      'repair_step': {'acknowledgment': 0.0, 'restitution': 0.5, 'commitment_met': 0.5,
                                      'reconciliation': 1.0}},
            'attachment': {'tiers': {
                'weak': {'min_tenure_ticks': 16, 'min_affirmative': 1, 'min_connections': 0},
                'established': {'min_tenure_ticks': 48, 'min_affirmative': 3, 'min_connections': 1},
                'strong': {'min_tenure_ticks': 96, 'min_affirmative': 6, 'min_connections': 2}}}}


def trust_events():
    """One subject, four edges: team:3 saturates at the cap, team:5 +0.1, team:7 +0.2, gm1 -0.2."""
    return [
        treatment('team:3', 'support'),
        treatment('team:3', 'recognition'),
        treatment('team:3', 'support'),
        treatment('team:3', 'support'),
        talk(_team('team:5')),
        talk(_team('team:7'), significance='meaningful'),
        talk(GM, outcome='negative', significance='meaningful'),
    ]


# ---------------------------------------------------------------------------------------- producers tests ---

def producer_rows(ticks=range(1, 24), *, status='APPENDED', counts=None, failed=(), stop=1):
    base = {'appended': 10, 'duplicates': 2, 'held': 0, 'rejected': 0, 'dropped': 0}
    rows = []
    for tick in ticks:
        rows.append((tick, stop, 'FAILED' if tick in failed else status,
                     dict(base, **(counts or {})), 'boom' if tick in failed else None, '2026-01-01', 'producers-v2'))
    return rows


def observations_for(ticks):
    return [(tick, 53) for tick in ticks]


def test_producers_clean_season_passes():
    db = FakeDB(producer_runs=producer_rows(), observations=observations_for(range(1, 24)))
    section = fr.read(FakeCursor(db), 'producers', ctx())
    assert section['feature'] == 'producers'
    assert section['status'] == 'PASS'
    assert metric(section, 'tick_coverage')['status'] == 'PASS'
    assert metric(section, 'tick_coverage')['value'] == '23/23'
    assert metric(section, 'failed_runs')['value'] == 0
    assert metric(section, 'rejected')['status'] == 'PASS'
    assert metric(section, 'rejected')['target'] == '0'
    assert metric(section, 'observation_coverage')['status'] == 'PASS'
    assert metric(section, 'appended')['value'] == 230
    assert metric(section, 'duplicates')['value'] == 46
    assert set(section['sources']) == {'relationship_producer_runs', 'relationship_roster_observations',
                                       'relationship_pending_events'}
    assert section['reasons'] == []
    all_queries_are_selects(db)


def test_producers_sum_every_stop_at_a_tick():
    """audit-cp M-3046 HIGH INFO (M-3062): the free-agency waves both tick at 26 and each keeps its own run, so the
    reader must not keep only the newest stop's counts at that tick. Every stop adds to the totals while tick
    coverage stays per tick."""
    rows = producer_rows(range(1, 27)) + producer_rows([26], stop=2, counts={'appended': 4})
    db = FakeDB(producer_runs=rows, observations=observations_for(range(1, 24)))
    section = fr.read(FakeCursor(db), 'producers', ctx())
    assert section['status'] == 'PASS'
    assert metric(section, 'tick_coverage')['value'] == '26/26'
    assert metric(section, 'appended')['value'] == 26 * 10 + 4
    assert metric(section, 'duplicates')['value'] == 26 * 2 + 2
    assert metric(section, 'failed_runs')['value'] == 0


def test_producers_report_without_the_stop_column():
    """A database migrated to 2027_01_28 only has no `stop`: the reader falls back to one stop per tick and still
    reports instead of failing on an undefined column."""
    db = FakeDB(producer_runs=producer_rows(), observations=observations_for(range(1, 24)), has_run_stop=False)
    section = fr.read(FakeCursor(db), 'producers', ctx())
    assert section['status'] == 'PASS'
    assert metric(section, 'appended')['value'] == 230
    assert metric(section, 'tick_coverage')['value'] == '23/23'


def test_producers_failed_run_and_missing_ticks_fail():
    ticks = [tick for tick in range(1, 24) if tick != 7]
    db = FakeDB(producer_runs=producer_rows(ticks, failed={12}, counts={'rejected': 2}),
                observations=observations_for([t for t in ticks if t != 9]),
                pending=[('DROPPED', 'subject_unresolved', 2), ('PENDING', 'universal_unregistered', 1)])
    section = fr.read(FakeCursor(db), 'producers', ctx())
    assert section['status'] == 'FAIL'
    assert metric(section, 'failed_runs')['status'] == 'FAIL'
    assert '12' in metric(section, 'failed_runs')['note']
    assert metric(section, 'tick_coverage')['status'] == 'FAIL'
    assert '7' in metric(section, 'tick_coverage')['note']
    assert metric(section, 'rejected')['status'] == 'FAIL'
    assert metric(section, 'rejected')['value'] == 44          # 22 kept ticks x 2
    assert metric(section, 'observation_coverage')['status'] == 'FAIL'
    assert '9' in metric(section, 'observation_coverage')['note']
    assert metric(section, 'dropped_events')['value'] == 2
    assert 'subject_unresolved=2' in metric(section, 'dropped_events')['note']
    assert metric(section, 'pending_events')['value'] == 1


def test_producers_empty_and_unmigrated_are_incomplete():
    empty = fr.read(FakeCursor(FakeDB()), 'producers', ctx())
    assert empty['status'] == 'INCOMPLETE'
    assert any(reason.startswith('not measured:') for reason in empty['reasons'])

    unmigrated = fr.read(FakeCursor(FakeDB(missing={'relationship_producer_runs'})), 'producers', ctx())
    assert unmigrated['status'] == 'INCOMPLETE'
    assert 'relationship_producer_runs' in unmigrated['reasons'][0]


def test_producers_season_before_the_last_game_is_incomplete():
    section = fr.read(FakeCursor(FakeDB(producer_runs=producer_rows(range(1, 10)),
                                        observations=observations_for(range(1, 10)))),
                      'producers', ctx())
    assert section['status'] == 'INCOMPLETE'
    assert metric(section, 'tick_coverage')['status'] == 'PASS'
    assert any('stop at tick 9' in reason for reason in section['reasons'])


# ------------------------------------------------------------------------------------ relationships tests ---

def test_relationships_trust_quantiles_and_cap_share_are_exact():
    db = FakeDB(relationship_events=trust_events(),
                relationship_config=(trial_config(), 'relationships-v1'))
    section = fr.read(FakeCursor(db), 'relationships', ctx(mode='active'))
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'active_personas')['value'] == 1
    assert metric(section, 'events')['value'] == 7
    assert metric(section, 'kind_mix')['value'] == {'meaningful_interaction': 3, 'treatment': 4}
    assert metric(section, 'source_kind_mix')['value'] == {'producers': 7}
    assert metric(section, 'trust_min')['value'] == pytest.approx(-0.2)
    assert metric(section, 'trust_p10')['value'] == pytest.approx(-0.11)
    assert metric(section, 'trust_median')['value'] == pytest.approx(0.15)
    assert metric(section, 'trust_p75')['value'] == pytest.approx(0.35)
    assert metric(section, 'trust_p90')['value'] == pytest.approx(0.62)
    assert metric(section, 'trust_max')['value'] == pytest.approx(0.8)
    assert metric(section, 'capped_share')['value'] == pytest.approx(25.0)
    assert metric(section, 'positive_share')['value'] == pytest.approx(75.0)
    assert metric(section, 'negative_share')['value'] == pytest.approx(25.0)
    assert metric(section, 'trust_edges')['value'] == 4
    assert set(section['sources']) == {'persona_relationship_events', 'personality_feature_modes'}
    all_queries_are_selects(db)


def test_relationships_shadow_without_a_numeric_policy_is_explicitly_not_measured():
    db = FakeDB(relationship_events=trust_events())          # no reviewed trust config in the switchboard
    section = fr.read(FakeCursor(db), 'relationships', ctx(mode='shadow'))
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'trust_quantiles')['status'] == 'NOT_MEASURED'
    assert metric(section, 'capped_share')['status'] == 'NOT_MEASURED'
    assert any('not measured:' in reason for reason in section['reasons'])
    assert metric(section, 'events')['value'] == 7


def test_relationships_legacy_placeholder_gives_explicit_upgrade_reason():
    db = FakeDB(relationship_events=trust_events(),
                relationship_config=({'enabled': True}, 'protorunb-1'))
    section = fr.read(FakeCursor(db), 'relationships', ctx(mode='shadow'))
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'trust_quantiles')['status'] == 'NOT_MEASURED'
    assert metric(section, 'capped_share')['status'] == 'NOT_MEASURED'
    assert any("legacy {'enabled': True} placeholder" in r for r in section['reasons'])
    assert metric(section, 'events')['value'] == 7


def test_relationships_empty_evidence_is_incomplete():
    empty = fr.read(FakeCursor(FakeDB()), 'relationships', ctx())
    assert empty['status'] == 'INCOMPLETE'
    assert 'no persona_relationship_events' in empty['reasons'][0]

    history_only = fr.read(FakeCursor(FakeDB(relationship_events=trust_events())),
                           'relationships', ctx(season=SEASON + 1))
    assert history_only['status'] == 'INCOMPLETE'
    assert 'in season' in history_only['reasons'][0]

    unmigrated = fr.read(FakeCursor(FakeDB(missing={'persona_relationship_events'})), 'relationships', ctx())
    assert unmigrated['status'] == 'INCOMPLETE'
    assert 'persona_relationship_events' in unmigrated['reasons'][0]


# ----------------------------------------------------------------------------------------- profiles tests ---

def profile_db():
    return FakeDB(profile_types=[('coach', 40), ('owner', 32), ('player', 500)],
                  profile_traits=[(3, 100), (4, 472)],
                  lifecycle_people=[('coach', 'ready', 40), ('owner', 'ready', 32), ('player', 'ready', 500)],
                  roster_players=500, bound_players=450, roster_coaches=72, bound_coaches=60)


def test_profiles_counts_and_unbound_share():
    db = profile_db()
    section = fr.read(FakeCursor(db), 'profiles', ctx())
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'profiles_by_type')['value'] == {'coach': 40, 'owner': 32, 'player': 500}
    assert metric(section, 'trait_distribution')['value'] == {'3': 100, '4': 472}
    assert metric(section, 'lifecycle_people')['value'] == {'coach:ready': 40, 'owner:ready': 32,
                                                            'player:ready': 500}
    assert metric(section, 'unbound_pct')['value'] == pytest.approx(10.8)
    assert metric(section, 'roster_binding')['value'] == {
        'players': {'roster': 500, 'bound': 450, 'unbound': 50},
        'coaches': {'roster': 72, 'bound': 60, 'unbound': 12},
    }
    assert set(section['sources']) == {'persona_core_profiles', 'persona_lifecycle_people',
                                       'persona_lifecycle_bindings', 'players', 'coaches'}
    all_queries_are_selects(db)


def test_profiles_empty_and_missing_tables_are_incomplete():
    empty = fr.read(FakeCursor(FakeDB()), 'profiles', ctx())
    assert empty['status'] == 'INCOMPLETE'
    assert 'persona_core_profiles' in empty['reasons'][0]

    missing = fr.read(FakeCursor(FakeDB(missing={'coaches'}, profile_types=[('player', 5)])), 'profiles', ctx())
    assert missing['status'] == 'INCOMPLETE'
    assert 'coaches' in missing['reasons'][0]


def test_profiles_optional_target_gates_the_unbound_share():
    targets = {'profiles': {'max_unbound_pct': {'max': 5}}}
    failing = fr.read(FakeCursor(profile_db()), 'profiles', ctx(targets=targets))
    assert failing['status'] == 'FAIL'
    assert metric(failing, 'unbound_pct')['status'] == 'FAIL'
    assert metric(failing, 'unbound_pct')['target'] == '<= 5%'

    passing = fr.read(FakeCursor(profile_db()), 'profiles',
                      ctx(targets={'profiles': {'max_unbound_pct': {'max': 20}}}))
    assert metric(passing, 'unbound_pct')['status'] == 'PASS'
    assert passing['status'] == 'PASS'


def test_profiles_empty_roster_reports_the_ratio_as_not_measured():
    db = FakeDB(profile_types=[('player', 5)], roster_players=0, roster_coaches=0)
    section = fr.read(FakeCursor(db), 'profiles', ctx())
    assert section['status'] == 'REPORT_ONLY'
    assert metric(section, 'unbound_pct')['status'] == 'NOT_MEASURED'


# ---------------------------------------------------------------------------------------- evolution tests ---

EVOLUTION_COUNTS = {'people': 40, 'candidates': 5, 'drawn_out': 2, 'blocked': 1, 'superseded': 0,
                    'applied': 2, 'by_rule': {'TITLE_LEGACY': {'candidates': 1, 'changes': 1}},
                    'missing_sources': []}


def evolution_db(**over):
    data = dict(evolution_runs=[(UNIVERSE, 'evolution-v1', EVOLUTION_COUNTS, 'APPLIED', None)],
                evolution_candidates=[
                    ('player', 'p1', 'applied', 'RULE', 'R1',
                     {'kind': 'slider', 'slider': 'temperament', 'step': 1}, None),
                    ('coach', 'c1', 'applied', 'RULE', 'R2', {'kind': 'trait', 'add': 'MENTOR'}, None),
                    ('player', 'p2', 'blocked', 'RULE', 'R3',
                     {'kind': 'slider', 'slider': 'confidence', 'step': 1}, 'sixth trait'),
                ])
    data.update(over)
    return FakeDB(**data)


def test_evolution_from_database_rows():
    db = evolution_db()
    section = fr.read(FakeCursor(db), 'evolution', ctx(mode='active'))
    assert section['status'] == 'PASS'
    assert metric(section, 'run_status')['status'] == 'PASS'
    assert metric(section, 'people')['value'] == 40
    assert metric(section, 'candidates')['value'] == 5
    assert metric(section, 'applied')['value'] == 2
    assert metric(section, 'apply_rate')['value'] == pytest.approx(40.0)
    assert metric(section, 'drawn_out')['value'] == 2
    assert metric(section, 'blocked')['value'] == 1
    assert metric(section, 'max_changes_per_persona')['value'] == 1
    assert metric(section, 'max_changes_per_persona')['status'] == 'PASS'
    assert metric(section, 'change_mix')['value'] == {'slider': 1, 'trait': 1}
    assert metric(section, 'blocked_reasons')['value'] == {'sixth trait': 1}
    assert section['sources'] == ['persona_evolution_runs', 'persona_evolution_candidates']
    all_queries_are_selects(db)


def test_evolution_two_changes_for_one_persona_fails_the_invariant():
    rows = list(evolution_db().data['evolution_candidates'])
    rows.append(('player', 'p1', 'applied', 'RULE', 'R4', {'kind': 'slider', 'slider': 'drive', 'step': 1}, None))
    section = fr.read(FakeCursor(evolution_db(evolution_candidates=rows)), 'evolution', ctx(mode='active'))
    assert section['status'] == 'FAIL'
    assert metric(section, 'max_changes_per_persona')['value'] == 2
    assert metric(section, 'max_changes_per_persona')['status'] == 'FAIL'


def evolution_report_text(count=7, people=44):
    rows = '\n'.join(f'| player `p{n}` | R{n} | temperament +1 | a note | 0.5000 / 0.50 | '
                     f'src:{n} | chosen | cand{n} |' for n in range(1, count + 1))
    return ('# Personality evolution, season 2026\n\n'
            f'Universe `{UNIVERSE}`, rules `evolution-v1`, run dry_run, input `abc123`.\n\n'
            f'{count} would change; 1 drawn out, 0 blocked, 0 superseded, of {count + 1} candidates for '
            f'{people} people.\n\n'
            '## Changes\n\n| Person | Rule | Change | Note | Draw / chance | Cause | Status | Candidate |\n'
            '|---|---|---|---|---|---|---|---|\n' + rows + '\n')


def write_report(tmp_path, subdir, name, text):
    directory = tmp_path / subdir
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(text)
    return path


def test_evolution_prefers_the_summary_row_then_falls_back_to_the_md(tmp_path):
    path = write_report(tmp_path, fr.EVOLUTION_DIR, f'evolution_mu_x_{SEASON}.md',
                        evolution_report_text(count=7, people=44))
    counts = {'people': 40, 'candidates': 9, 'drawn_out': 5, 'blocked': 1, 'superseded': 1, 'would_apply': 2}
    db = FakeDB(evolution_runs=[], shadow_rows={('evolution', SEASON): [(UNIVERSE, 'shadow', counts, str(path))]})
    section = fr.read(FakeCursor(db), 'evolution', ctx(mode='shadow', outputs_root=str(tmp_path)))
    assert metric(section, 'applied')['value'] == 2          # the row's counts win over the .md's 7
    assert metric(section, 'people')['value'] == 40
    assert metric(section, 'max_changes_per_persona')['value'] == 1   # detail still read from the .md
    assert 'personality_shadow_summaries' in section['sources']
    assert str(path) in section['sources']
    assert section['status'] == 'PASS'

    # no row -> the .md's counts are used
    fallback = fr.read(FakeCursor(FakeDB(evolution_runs=[])), 'evolution',
                       ctx(mode='shadow', outputs_root=str(tmp_path)))
    assert metric(fallback, 'applied')['value'] == 7
    assert metric(fallback, 'people')['value'] == 44
    assert metric(fallback, 'candidates')['value'] == 8
    assert str(path) in fallback['sources']
    assert fallback['status'] == 'PASS'


def test_evolution_summary_counts_alone_report_detail_as_not_measured():
    counts = {'people': 40, 'candidates': 9, 'drawn_out': 5, 'blocked': 1, 'superseded': 1, 'would_apply': 2}
    db = FakeDB(evolution_runs=[], shadow_rows={('evolution', SEASON): [(UNIVERSE, 'shadow', counts, None)]})
    section = fr.read(FakeCursor(db), 'evolution', ctx(mode='shadow'))
    assert metric(section, 'applied')['value'] == 2
    assert metric(section, 'max_changes_per_persona')['status'] == 'NOT_MEASURED'
    assert metric(section, 'change_mix')['status'] == 'NOT_MEASURED'
    assert metric(section, 'blocked_reasons')['status'] == 'NOT_MEASURED'
    assert section['status'] == 'REPORT_ONLY'


def test_evolution_ambiguous_summary_rows_are_incomplete():
    rows = [('mu:a', 'shadow', {'people': 1}, None), ('mu:b', 'shadow', {'people': 2}, None)]
    section = fr.read(FakeCursor(FakeDB(evolution_runs=[], shadow_rows={('evolution', SEASON): rows})),
                      'evolution', ctx(mode='shadow'))
    assert section['status'] == 'INCOMPLETE'
    assert 'refusing to pick one' in section['reasons'][0]


def test_evolution_empty_evidence_is_incomplete(tmp_path):
    section = fr.read(FakeCursor(FakeDB(evolution_runs=[])), 'evolution',
                      ctx(outputs_root=str(tmp_path)))
    assert section['status'] == 'INCOMPLETE'
    assert any(reason.startswith('not measured:') for reason in section['reasons'])


def test_evolution_unparsable_report_is_incomplete(tmp_path):
    write_report(tmp_path, fr.EVOLUTION_DIR, f'evolution_mu_x_{SEASON}.md', 'nothing to see\n')
    section = fr.read(FakeCursor(FakeDB(evolution_runs=[])), 'evolution',
                      ctx(outputs_root=str(tmp_path)))
    assert section['status'] == 'INCOMPLETE'
    assert 'could not be parsed' in section['reasons'][0]


# ------------------------------------------------------------------------------------ focus_refresh tests ---

FOCUS_COUNTS = {'people': 40, 'rows': 36, 'kept': 30, 'replaced': 5, 'jr_stale': 1,
                'by_cause': {'SUBJECT_RETIRED': 3, 'EXPIRED': 1}, 'missing_sources': []}


def test_focus_refresh_from_database_rows():
    db = FakeDB(focus_runs=[(UNIVERSE, 'focus-v1', FOCUS_COUNTS, 'APPLIED', None)],
                focus_slots=[('fear', 18), ('want', 18)])
    section = fr.read(FakeCursor(db), 'focus_refresh', ctx(mode='active'))
    assert section['status'] == 'PASS'
    assert metric(section, 'run_status')['status'] == 'PASS'
    assert metric(section, 'checked_personas')['value'] == 40
    assert metric(section, 'focus_rows')['value'] == 36
    assert metric(section, 'kept')['value'] == 30
    assert metric(section, 'refreshed')['value'] == 5
    assert metric(section, 'jr_stale')['value'] == 1
    assert metric(section, 'slots')['value'] == {'fear': 18, 'want': 18}
    assert metric(section, 'stale_causes')['value'] == {'EXPIRED': 1, 'SUBJECT_RETIRED': 3}
    assert metric(section, 'stale_cause_top_share')['value'] == pytest.approx(75.0)
    assert section['sources'] == ['persona_focus_runs', 'persona_focus']
    all_queries_are_selects(db)


def focus_report_text(changed=2, kept=30, people=40):
    rows = '\n'.join(f'| `p{n}` | {"want" if n % 2 else "fear"} | old | new | HOLDER_MOVED | note |'
                     for n in range(1, changed + 1))
    return ('# Focus refresh, season 2026\n\n'
            f'Universe `{UNIVERSE}`, rules `focus-v1`, run dry_run, input `abc123`.\n\n'
            f'{changed} would change; {kept} kept, 1 set by JR and stale (not replaced), of 36 focus rows '
            f'for {people} people.\n\n'
            '## Changes\n\n| Person | Slot | Was | Now | Causes | Note |\n|---|---|---|---|---|---|\n' + rows + '\n\n'
            '## By cause\n\n| Cause | Count |\n|---|---|\n| SUBJECT_RETIRED | 2 |\n')


def test_focus_refresh_prefers_the_summary_row_then_falls_back_to_the_md(tmp_path):
    path = write_report(tmp_path, fr.FOCUS_DIR, f'focus_mu_x_{SEASON}.md',
                        focus_report_text(changed=2, kept=30, people=40))
    counts = {'people': 40, 'rows': 36, 'kept': 34, 'changed': 1, 'jr_stale': 1, 'by_cause': {}}
    # the summary row stores `replaced` in a real run; the reader also accepts `changed`
    counts['replaced'] = 1
    db = FakeDB(focus_runs=[], shadow_rows={('focus_refresh', SEASON): [(UNIVERSE, 'shadow', counts, str(path))]})
    section = fr.read(FakeCursor(db), 'focus_refresh', ctx(mode='shadow', outputs_root=str(tmp_path)))
    assert metric(section, 'refreshed')['value'] == 1        # the row wins over the .md's 2
    assert metric(section, 'checked_personas')['value'] == 40
    assert metric(section, 'slots')['value'] == {'changed:fear': 1, 'changed:want': 1}
    assert 'from the .md changes' in metric(section, 'slots')['note']
    assert 'personality_shadow_summaries' in section['sources']

    fallback = fr.read(FakeCursor(FakeDB(focus_runs=[])), 'focus_refresh',
                       ctx(mode='shadow', outputs_root=str(tmp_path)))
    assert metric(fallback, 'refreshed')['value'] == 2
    assert metric(fallback, 'kept')['value'] == 30
    assert metric(fallback, 'stale_causes')['value'] == {'SUBJECT_RETIRED': 2}
    assert metric(fallback, 'stale_cause_top_share')['value'] == pytest.approx(100.0)


def test_focus_refresh_summary_counts_alone_report_slots_as_not_measured():
    counts = {'people': 40, 'rows': 36, 'kept': 34, 'replaced': 1, 'jr_stale': 1, 'by_cause': {}}
    db = FakeDB(focus_runs=[], shadow_rows={('focus_refresh', SEASON): [(UNIVERSE, 'shadow', counts, None)]})
    section = fr.read(FakeCursor(db), 'focus_refresh', ctx(mode='shadow'))
    assert metric(section, 'slots')['status'] == 'NOT_MEASURED'
    assert metric(section, 'stale_causes')['value'] == {}
    assert section['status'] == 'REPORT_ONLY'


def test_focus_refresh_empty_evidence_is_incomplete(tmp_path):
    section = fr.read(FakeCursor(FakeDB(focus_runs=[])), 'focus_refresh', ctx(outputs_root=str(tmp_path)))
    assert section['status'] == 'INCOMPLETE'
    assert any(reason.startswith('not measured:') for reason in section['reasons'])


# ------------------------------------------------------------------------------------------ the contract ---

def full_db():
    report = os.path.join('does-not-exist', 'x.md')
    return FakeDB(producer_runs=producer_rows(), observations=observations_for(range(1, 24)),
                  relationship_events=trust_events(),
                  relationship_config=(trial_config(), 'relationships-v1'),
                  profile_types=[('coach', 40), ('owner', 32), ('player', 500)],
                  profile_traits=[(3, 100), (4, 472)],
                  lifecycle_people=[('coach', 'ready', 40)],
                  roster_players=500, bound_players=450, roster_coaches=72, bound_coaches=60,
                  evolution_runs=[(UNIVERSE, 'evolution-v1', EVOLUTION_COUNTS, 'APPLIED', None)],
                  evolution_candidates=evolution_db().data['evolution_candidates'],
                  shadow_rows={('evolution', SEASON): [(UNIVERSE, 'shadow', {'people': 4}, report)],
                               ('focus_refresh', SEASON): [(UNIVERSE, 'shadow', FOCUS_COUNTS, report)]},
                  focus_runs=[(UNIVERSE, 'focus-v1', FOCUS_COUNTS, 'APPLIED', None)],
                  focus_slots=[('fear', 18), ('want', 18)])


def test_readers_map_and_unknown_feature():
    assert set(fr.READERS) == {'producers', 'relationships', 'profiles', 'evolution', 'focus_refresh'}
    db = full_db()
    for name, reader in fr.READERS.items():
        section = fr.read(FakeCursor(db), name, ctx(mode='active'))
        assert section['feature'] == name
        assert reader is fr.READERS[name]
    with pytest.raises(KeyError):
        fr.read(FakeCursor(db), 'media_voters', ctx())


def test_every_section_and_metric_has_the_exact_shape_and_only_selects():
    db = full_db()
    for name in fr.FEATURES:
        section = fr.read(FakeCursor(db), name, ctx(mode='active'))
        assert set(section) == SECTION_KEYS, (name, set(section))
        assert section['status'] in SECTION_STATUSES
        assert isinstance(section['reasons'], list) and isinstance(section['sources'], list)
        for item in section['metrics']:
            assert set(item) == METRIC_KEYS, (name, set(item))
            assert item['status'] in METRIC_STATUSES
    all_queries_are_selects(db)


def test_read_is_fail_soft_and_does_not_mutate_ctx():
    db = FakeDB(producer_runs=producer_rows(), observations=observations_for(range(1, 24)),
                fail_tag='producer_runs')
    context = ctx()
    before = dict(context)
    section = fr.read(FakeCursor(db), 'producers', context)
    assert section['status'] == 'INCOMPLETE'
    assert any('RuntimeError' in reason for reason in section['reasons'])
    assert context == before

    for bad in (None, {}, 42):
        section = fr.read(FakeCursor(FakeDB()), 'producers', bad)
        assert section['status'] == 'INCOMPLETE'
        assert section['reasons']


def test_only_selects_are_issued_when_tables_are_missing():
    db = FakeDB(missing={'relationship_producer_runs', 'persona_relationship_events', 'persona_core_profiles',
                         'persona_evolution_runs', 'persona_focus_runs'})
    for name in fr.FEATURES:
        section = fr.read(FakeCursor(db), name, ctx())
        assert section['status'] in {'INCOMPLETE', 'REPORT_ONLY'}
    all_queries_are_selects(db)


def test_profiles_bound_coaches_queries_db_coach_open_bindings_only():
    db = full_db()
    fr.read(FakeCursor(db), 'profiles', ctx())
    coach_sql = [sql for sql in db.queries if '/* q:bound_coaches */' in sql]
    player_sql = [sql for sql in db.queries if '/* q:bound_players */' in sql]
    assert len(coach_sql) == 1 and len(player_sql) == 1
    assert "b.namespace = 'db-coach'" in coach_sql[0]
    assert 'db-coordinator' not in coach_sql[0]
    assert 'b.valid_to IS NULL' in coach_sql[0]
    assert 'b.valid_to IS NULL' in player_sql[0]


# ------------------------------------------------------ real PostgreSQL: the writer/reader summary shape ---
# audit F2: the writer stores {"status", "counts"} and the reader read the whole object as the counts, so every
# evolution/focus metric was NOT_MEASURED under REPORT_ONLY while both unit suites passed on the flat fixture.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _psql(*args, stdin=None):
    import subprocess
    try:
        return subprocess.run(['docker', 'exec', '-i', 'madden-db', 'psql', '-U', 'postgres', *args],
                              input=stdin, capture_output=True)
    except FileNotFoundError:
        return None


@pytest.fixture(scope='module')
def pg():
    import uuid
    name = f'mu_scratch_p5fix_{uuid.uuid4().hex[:10]}'
    made = _psql('-c', f'CREATE DATABASE "{name}"')
    if made is None or made.returncode != 0:
        pytest.skip('no Postgres container madden-db for the real-database test')
    loaded = _psql('-d', name, '-v', 'ON_ERROR_STOP=1',
                   stdin=open(os.path.join(ROOT, 'db', 'init_db.sql'), 'rb').read())
    if loaded.returncode != 0:
        _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.skip(f'db/init_db.sql did not load into {name}')
    yield f'host=localhost dbname={name} user=postgres password=postgres'
    _psql('-c', f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_real_db_f2_the_writer_and_reader_agree_on_the_summary_row(pg, tmp_path):
    psycopg = pytest.importorskip('psycopg')
    from personality import shadow_summary
    conn = psycopg.connect(pg)
    conn.execute('TRUNCATE personality_shadow_summaries')
    conn.commit()
    # Exactly the call pipeline/watch_save.py makes: counts nested under "counts" inside the summary row.
    assert shadow_summary.record(conn, 'evolution', UNIVERSE, SEASON, 'shadow',
                                 {'status': 'dry_run',
                                  'counts': {'people': 40, 'candidates': 12, 'would_apply': 3, 'drawn_out': 1,
                                             'blocked': 2, 'superseded': 0}}) is True
    assert shadow_summary.record(conn, 'focus_refresh', UNIVERSE, SEASON, 'shadow',
                                 {'status': 'dry_run',
                                  'counts': {'people': 40, 'rows': 55, 'kept': 50, 'would_replace': 5,
                                             'jr_stale': 2}}) is True
    cur = conn.cursor()
    root = str(tmp_path)                                   # an empty outputs root: no .md fallback
    evolution = fr.read(cur, 'evolution', ctx(outputs_root=root))
    focus = fr.read(cur, 'focus_refresh', ctx(outputs_root=root))
    conn.close()

    def metric(section, key):
        return next(m for m in section['metrics'] if m['key'] == key)

    assert metric(evolution, 'people')['value'] == 40
    assert metric(evolution, 'candidates')['value'] == 12
    assert metric(evolution, 'applied')['value'] == 3              # counts["would_apply"] in a shadow run
    assert metric(evolution, 'applied')['note'] == 'counts key "would_apply"'
    assert evolution['sources'] == ['personality_shadow_summaries']
    assert not (evolution['status'] == 'REPORT_ONLY'
                and all(m['status'] == 'NOT_MEASURED' for m in evolution['metrics']))

    assert metric(focus, 'checked_personas')['value'] == 40
    assert metric(focus, 'refreshed')['value'] == 5                # counts["would_replace"]
    assert metric(focus, 'kept')['value'] == 50
    assert not (focus['status'] == 'REPORT_ONLY'
                and all(m['status'] == 'NOT_MEASURED' for m in focus['metrics']))


def test_real_db_f2_a_summary_row_without_an_applied_count_is_incomplete(pg, tmp_path):
    psycopg = pytest.importorskip('psycopg')
    from personality import shadow_summary
    conn = psycopg.connect(pg)
    conn.execute('TRUNCATE personality_shadow_summaries')
    conn.commit()
    assert shadow_summary.record(conn, 'evolution', UNIVERSE, SEASON, 'shadow',
                                 {'status': 'dry_run', 'counts': {'people': 40}}) is True
    cur = conn.cursor()
    section = fr.read(cur, 'evolution', ctx(outputs_root=str(tmp_path)))
    conn.close()
    assert section['status'] == 'INCOMPLETE'                       # no applied/would_apply/changed: no evidence
    assert any('carries no "applied"' in r for r in section['reasons'])


def test_real_db_profiles_ignores_coordinator_collision_and_closed_bindings(pg):
    """L4 (M-3515): real-PG check for db-coordinator id collision and closed (valid_to IS NOT NULL) bindings."""
    import uuid
    psycopg = pytest.importorskip('psycopg')
    from personality import lifecycle as L, lifecycle_store as LS
    conn = psycopg.connect(pg)
    cur = conn.cursor()
    cur.execute("DELETE FROM league_state WHERE id = 1")
    cur.execute("INSERT INTO league_state (id, current_season, current_week, shape_season, madden_league_id) "
                "VALUES (1, %s, 1, %s, 777)", (SEASON, SEASON))
    cur.execute("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                "VALUES (1, 'Ravens', 'Baltimore', 'BAL', 'AFC', 'AFC North') ON CONFLICT DO NOTHING")
    cur.execute("INSERT INTO coaches (id, coach_name) VALUES (2, 'John Harbaugh') "
                "ON CONFLICT DO NOTHING")
    cur.execute("INSERT INTO coach_tenures (coach_id, team_id, start_season, end_season) VALUES (2, 1, %s, NULL)",
                (SEASON,))
    cur.execute("INSERT INTO coordinators (id, coordinator_name, side, scheme) "
                "VALUES (2, 'Todd Monken', 'OFFENSIVE', 'West Coast') ON CONFLICT DO NOTHING")
    uni = L.new_universe('777', '0' * 64, start_season=SEASON, universe_uuid=uuid.UUID(int=8))
    LS.register_universe(cur, uni)
    rec = {'scope': 'staff:coach', 'origin': 'generated', 'reviewer': 'JR', 'reviewed_at': '2026-11-19',
           'effective_at': '2026-09-09', 'reason': 'L4 test', 'source_ref': 'tests/test_feature_readers_core.py',
           'source_sha256': 'a' * 64}
    cutoff_open = {'season': SEASON, 'phase': 'resign', 'sequence': 24}
    cutoff_close = {'season': SEASON, 'phase': 'free_agency', 'sequence': 25}
    p_coord = str(uuid.uuid5(L.LIFECYCLE_NS, 'coord-2'))
    p_coach = str(uuid.uuid5(L.LIFECYCLE_NS, 'coach-2'))
    # 1. Open db-coordinator alias with id='2' must NOT count as a bound coach
    LS.initialize_person(cur, uni['universe_id'], 'coach', p_coord, 'generated', SEASON,
                         cutoff=cutoff_open, receipt=rec,
                         aliases=[{'namespace': 'db-coordinator', 'external_id': '2'}])
    # 2. Closed db-coach alias with id='2' (valid_to IS NOT NULL) must NOT count either
    LS.initialize_person(cur, uni['universe_id'], 'coach', p_coach, 'generated', SEASON,
                         cutoff=cutoff_open, receipt=rec,
                         aliases=[{'namespace': 'db-coach', 'external_id': '2'}])
    LS.close_binding(cur, uni['universe_id'], 'coach', 'db-coach', '2', cutoff=cutoff_close)
    conn.commit()
    sec1 = fr.read(cur, 'profiles', ctx())
    coaches1 = next(m['value']['coaches'] for m in sec1['metrics'] if m['key'] == 'roster_binding')
    assert coaches1 == {'bound': 0, 'roster': 1, 'unbound': 1}

    # 3. Open db-coach alias (valid_to IS NULL) on another coach counts as bound
    cur.execute("INSERT INTO coaches (id, coach_name) VALUES (3, 'Mike Tomlin') ON CONFLICT DO NOTHING")
    cur.execute("INSERT INTO coach_tenures (coach_id, team_id, start_season, end_season) VALUES (3, 1, %s, NULL)",
                (SEASON,))
    p_coach3 = str(uuid.uuid5(L.LIFECYCLE_NS, 'coach-3'))
    LS.initialize_person(cur, uni['universe_id'], 'coach', p_coach3, 'generated', SEASON,
                         cutoff={'season': SEASON, 'phase': 'free_agency', 'sequence': 26}, receipt=rec,
                         aliases=[{'namespace': 'db-coach', 'external_id': '3'}])
    conn.commit()
    sec2 = fr.read(cur, 'profiles', ctx())
    coaches2 = next(m['value']['coaches'] for m in sec2['metrics'] if m['key'] == 'roster_binding')
    assert coaches2 == {'bound': 1, 'roster': 2, 'unbound': 1}
    conn.close()
