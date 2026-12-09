"""Personality inputs for the league office (docs/done/PERSONALITY_ACTIVATION_PLAN.md §2.3, U2).

`PersonalityDeps` is a `pipeline.league_office.Deps` whose engine calls pass each personality feature's inputs
according to that feature's mode in the switchboard (`personality/features.py`), read once per write and frozen:

  resign_decisions / run_wave /               contract_inputs, when contracts_ambition / contracts_relationships
  udfa_market / street_market                 is not off (the contract plan's policy, PERSONALITY_CONTRACT_POLICY_PLAN)
  progression_weekly                          development_config / development_context, when development_learning
                                              is not off (PERSONALITY_DEVELOPMENT_COACHING_PLAN U3)
  chart_adjustments                           opportunity score adjustments for CPU staff charts, used only when
                                              development_opportunity is active (shadow: computed and recorded);
                                              when coach_loop is shadow/active the coach loop chooses the chart first
                                              (shadow records and returns the development baseline; active returns
                                              the score adjustments that reproduce the chosen chart)
  contract_inputs                             per-player contract inputs; when player_loop is not off each entry
                                              carries a `counter_chooser` (the player loop picks the clearing counter:
                                              shadow records and keeps the engine's, active uses the loop's); its
                                              ctx gets the season's 50th-highest AAV as the marquee floor, so a
                                              top-50 ask may spend the week's MARQUEE_PER_WEEK model budget
  retirement_decision                         the retirement policy's keep / retire for players Madden retired
                                              (PERSONALITY_RETIREMENT_PLAN); never retires an active player
  cpu_offers                                  each CPU team's owner spending knobs (owner_spending;
                                              OWNERS_SCOUTS_VOTERS_PLAN §2.3 U5); shadow plans the owner offers
                                              without storing them and records per-team counts
  signings_from_decisions                     the owner's review of a CPU team's top-50 free-agent signing
                                              (owner_meddling): active drops a VETOed signing (one veto a team a
                                              season, stored in owner_decisions when the table exists); shadow
                                              records the decisions. JR's teams are never reviewed.

Modes: **off** is today's call, exactly. **shadow** runs the baseline (today's call), returns it unchanged, and
records the adjusted result (computed as if active) in `receipts`; an adjusted-path error is recorded and never
fails the write. Development learning is the exception: its progression events are written while they are
prepared, so it is not run twice; the development policy's own shadow mode records the comparison in the
progression receipt and changes nothing. **active** returns the adjusted result; an adjusted-path error fails the
plan (the league office records the failure and writes nothing), except owner-read errors in `owner_spending` and
`owner_meddling`, which fail soft (log a warning, record `'error'`, and continue with the baseline, D15).

  deps_for(cur, snapshot) -> Deps          PersonalityDeps when any feature beyond producers is not off, else Deps()
  default_deps(cur) -> Deps                the switchboard snapshot for league_state's league, then deps_for
  contract_policy(snapshot, *, counterfactual=False) -> policy config | None

Both carry `modes_snapshot`; the league office stores it in the run's operation record so `--recover` rebuilds
the same deps without reading the switchboard again. The feature calls themselves go through `features`
(`LiveFeatures` by default), so tests pass fakes and no feature logic lives here.
"""
from __future__ import annotations

from copy import deepcopy
import logging

from personality import features as pf
from pipeline import league_office as lo

log = logging.getLogger(__name__)

CONTRACT_FEATURES = ('contracts_ambition', 'contracts_relationships')
OWNER_FEATURES = ('owner_spending', 'owner_meddling')
LOOP_FEATURES = ('coach_loop', 'player_loop')
LEAGUE_OFFICE_FEATURES = CONTRACT_FEATURES + ('development_learning', 'development_opportunity', 'retirement') + \
    LOOP_FEATURES + OWNER_FEATURES
ORDER = {m: i for i, m in enumerate(pf.MODES)}
YOUTH_MAX_AGE, VETERAN_MIN_AGE = 24, 30        # cohort labels for opportunity candidates (the coaching plan's cohorts)
OFFSEASON_TICK = 24                             # a free-agency stage without a week: the first offseason tick
COACH_CLOSE_WINDOW = 1.0        # close_window when development_opportunity has no positive close_score_window
# The loop's attachment weight (0..1) from the contract context's earned tier: a loop-only weighting.
ATTACHMENT_SHARE = {'none': 0.0, 'weak': 1.0 / 3.0, 'established': 2.0 / 3.0, 'strong': 1.0, 'unknown': 0.0}


def _fields(cls, data, drop=('mode', 'version')):
    names = set(getattr(cls, '__dataclass_fields__', {}))
    return {k: v for k, v in (data or {}).items() if k in names and k not in drop}


def chart_candidates(roster, scheme, injuries):
    """Opportunity candidates for one CPU chart, exactly as LiveFeatures.chart_adjustments builds them."""
    from engines import depth_chart_engine as dce
    out = []
    for p in roster:
        age = p.get('age') or 0
        cohort = 'youth' if age and age <= YOUTH_MAX_AGE else 'veteran' if age >= VETERAN_MIN_AGE else 'other'
        for slot in dce.POSITION_SLOTS:
            score = dce.slot_score(p, slot, scheme)
            if score is None:
                continue
            out.append({'player_id': p['player_id'], 'slot': slot, 'neutral_score': score,
                        'eligible': True, 'out': dce.is_out(p['player_id'], injuries), 'cohort': cohort,
                        'cohort_weight': 1.0})
    return out


def swap_adjustments(option):
    """Score adjustments that reproduce a chosen SWAP chart option: +gap on the promoted man, -gap on the demoted
    one at the slot (gap = the option's neutral-score gap, +0.01 to break the tie; each clamped to the engine's
    MAX_SCORE_ADJUSTMENT)."""
    from engines import depth_chart_engine as dce
    d = (option or {}).get('detail') or {}
    if not d:
        return None
    delta = min(abs(float(d.get('gap') or 0.0)) + 0.01, dce.MAX_SCORE_ADJUSTMENT)
    return {d['slot']: {d['promote']: delta, d['demote']: -delta}}


def _player_id(player):
    return ((player or {}).get('id') if (player or {}).get('id') is not None
            else (player or {}).get('player_id'))


def attachment_share(context, team_id):
    """0..1 earned attachment to the offering team from context v1's tier, or None when it isn't known."""
    rec = (((context or {}).get('teams') or {}).get(team_id))
    if not isinstance(rec, dict):
        return None
    return ATTACHMENT_SHARE.get(rec.get('attachment'))


class _LoopLLM:
    """The loop model, built on first use (never when the loops are off)."""

    def __init__(self):
        self._built = False
        self._llm = None

    def get(self):
        if not self._built:
            from engines.agent_loops import base
            self._llm = base.make_loop_llm()
            self._built = True
        return self._llm


def contract_policy(snapshot, *, counterfactual=False):
    """The contract policy config for this write from the frozen snapshot (read_contract_activation's rules), or
    None when both contract features are off. counterfactual=True treats a shadow family as active (what shadow
    records)."""
    from engines import personality_contract_store as cs
    from engines.personality_contract_policy import validate_contract_policy
    modes, cfg = {}, cs._default_config()
    for family, name in cs.SWITCHBOARD_FEATURES.items():
        row = ((snapshot or {}).get('features') or {}).get(name) or {}
        m = row.get('mode') or 'off'
        modes[family] = 'active' if counterfactual and m == 'shadow' else m
        raw_cfg = cs.clean_contract_config(row.get('config'))
        cfg.update(raw_cfg)
        if row.get('version'):
            cfg['version'] = row['version']
    top = max(modes.values(), key=ORDER.get)
    if top == 'off':
        return None
    cfg['mode'] = top
    cfg['ambition_enabled'] = modes['ambition'] == top
    cfg['relationship_enabled'] = modes['relationship'] == top
    validate_contract_policy(cfg)
    return cfg


def _savepoint(cur, name):
    """True when the savepoint could be taken (a scripted cursor in tests cannot)."""
    try:
        cur.execute(f"SAVEPOINT {name}")
        return True
    except Exception:      # noqa: BLE001
        return False


def _release_savepoint(cur, name):
    try:
        cur.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:      # noqa: BLE001
        pass


def _rollback_savepoint(cur, name):
    try:
        cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
        cur.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:      # noqa: BLE001
        pass


class LiveFeatures:
    """Production adapters over the merged feature modules. Each returns plain data; tests replace the object."""

    def __init__(self):
        self._universe = {}

    # -- shared
    def universe(self, cur, league_id):
        if league_id not in self._universe:
            cur.execute("SELECT to_regclass('persona_lifecycle_universes') IS NOT NULL")
            if not cur.fetchone()[0] or league_id is None:
                self._universe[league_id] = None
            else:
                from personality import lifecycle_store
                self._universe[league_id] = lifecycle_store.universe_for_league(cur, league_id)
        return self._universe[league_id]

    def _universe_or_fail(self, cur, league_id):
        u = self.universe(cur, league_id)
        if u is None:
            raise lo.StageError(f'no personality lifecycle universe for league {league_id}')
        return u

    def _pgids(self, cur):
        cur.execute('SELECT id, madden_pgid FROM players WHERE madden_pgid IS NOT NULL')
        return {int(p): int(g) for p, g in cur.fetchall()}

    def head_coach(self, cur, team_id, season):
        cur.execute("SELECT to_regclass('coach_tenures') IS NOT NULL")
        if not cur.fetchone()[0]:
            return None
        cur.execute('SELECT coach_id FROM coach_tenures WHERE team_id = %s AND start_season <= %s '
                    'AND COALESCE(end_season, 9999) >= %s ORDER BY start_season DESC, id DESC LIMIT 1',
                    (team_id, season, season))
        row = cur.fetchone()
        return None if row is None else row[0]

    # -- contracts
    def contract_inputs(self, cur, league_id, policy, *, stage, season, week, players, batch_id):
        """{player_id: {view, context, policy}}. players None = the re-sign stage's candidates (contracts ending
        this season or entering their final year)."""
        from engines import personality_contract_context as pcc
        from engines import transactions_engine as te
        from personality import lifecycle as plc
        universe = self._universe_or_fail(cur, league_id)
        if players is None:
            league = te.fetch_league(cur, season)
            S, T = league['season'], league['target']
            players = [p for p in league['players'].values() if p.get('team_id') and te.end_season(p) in (S, T)]
        pgids, cache, out = self._pgids(cur), {}, {}
        as_of = {'season': season, 'week': week, 'stage': stage}
        for p in players:
            pid = p.get('id', p.get('player_id'))
            if pid is None:
                continue
            team = p.get('team_id')
            pgid = pgids.get(int(pid))
            view, ctx = pcc.load_contract_context(
                cur, universe_id=universe['universe_id'], player_id=int(pid),
                alias_namespace=plc.pgid_namespace(universe), external_id='none' if pgid is None else pgid,
                as_of=as_of, team_ids=[team] if team else [], batch_id=batch_id,
                dependencies={'current_team': lambda _pid, _a, t=team: t}, cache=cache)
            out[int(pid)] = {'view': view, 'context': ctx, 'policy': policy}
        return out

    # -- development learning
    def development_config(self, row, mode):
        from engines.personality_development import DevelopmentConfig, P5_MAX_ANNUAL_OVR_DIFFERENCE
        dc = DevelopmentConfig.from_dict(dict(_fields(DevelopmentConfig, row.get('config')), version=row.get(
            'version') or '', mode='enabled' if mode == 'active' else 'shadow'))
        if dc.max_annual_ovr_difference > P5_MAX_ANNUAL_OVR_DIFFERENCE:
            raise lo.StageError(
                f'development_learning max_annual_ovr_difference {dc.max_annual_ovr_difference} '
                f'exceeds P5 bound {P5_MAX_ANNUAL_OVR_DIFFERENCE}')
        return dc

    def development_inputs(self, cur, league_id, inputs, *, season, week):
        """inputs (progression_inputs.fetch_inputs) with a frozen development_context per player. Teaching stays
        neutral without caller-verified exposure intervals (none are recorded yet)."""
        from engines.personality_development_inputs import load_development_context
        from personality import lifecycle as plc
        universe = self._universe_or_fail(cur, league_id)
        if inputs:
            cur.execute(
                'SELECT player_id, team_id FROM player_seasons '
                'WHERE season = %s AND player_id = ANY(%s) AND released_week IS NULL AND team_id IS NOT NULL',
                (season, sorted(inputs)),
            )
            teams = dict(cur.fetchall())
        else:
            teams = {}
        out = {}
        for pid, data in inputs.items():
            hc = self.head_coach(cur, teams.get(pid), season) if teams.get(pid) else None
            ctx = load_development_context(
                cur, universe_id=universe['universe_id'], player_id=int(pid), earned_season=season,
                as_of_week=week, player_alias=(plc.pgid_namespace(universe), str(data.get('pgid'))),
                staff_aliases=[('db-coach', str(hc))] if hc is not None else [], mentor_alias=None,
                source_event_ids=[])
            out[pid] = dict(data, development_context=ctx)
        return out

    # -- depth-chart opportunities
    def chart_adjustments(self, cur, league_id, row, *, team_id, season, week, roster, scheme, injuries):
        """The coaching policy's result {adjustments, shadow_adjustments?, reasons} for one CPU chart, computed as
        enabled (the caller decides whether it is used)."""
        from engines import personality_coaching as pc
        universe = self._universe_or_fail(cur, league_id)
        config = pc.CoachingConfig.from_dict(dict(_fields(pc.CoachingConfig, row.get('config')),
                                                  version=row.get('version') or '', mode='enabled'))
        view = self.coach_view(cur, league_id, team_id, season)
        candidates = chart_candidates(roster, scheme, injuries)
        return pc.opportunity_adjustments(candidates=candidates, coach_view=view, config=config)

    def coach_view(self, cur, league_id, team_id, season):
        """The head coach's coaching feature view (the same resolution chart_adjustments uses), or None."""
        from personality import core, store
        universe = self._universe_or_fail(cur, league_id)
        hc = self.head_coach(cur, team_id, season)
        if hc is None:
            return None
        ident = store.resolve_alias(cur, universe['universe_id'], 'coach', 'db-coach', str(hc))
        return core.feature_view(None if ident is None else store.read(cur, ident), 'coaching')

    # -- owners
    def owner_views(self, cur, exclude=()):
        """{team_id: owner view} for CPU teams with a reviewed owner profile (engines/owner_context)."""
        from engines import owner_context as oc
        skipped = []
        saved = _savepoint(cur, 'owner_views')
        try:
            views = oc.team_owner_views(cur, exclude=set(exclude) | oc.user_team_ids(cur), skipped=skipped)
            if saved:
                cur.execute('RELEASE SAVEPOINT owner_views')
        except Exception:
            if saved:
                try:
                    cur.execute('ROLLBACK TO SAVEPOINT owner_views')
                    cur.execute('RELEASE SAVEPOINT owner_views')
                except Exception:  # noqa: BLE001
                    pass
            raise
        for team_or_file, kind, reason in skipped:
            if kind == 'malformed':
                log.warning('owner views: profile %s skipped (%s); that owner is neutral', team_or_file, reason)
        return views

    def owner_vetoes_used(self, cur, season, team_id):
        from engines import owner_context as oc
        return oc.vetoes_used(cur, season, team_id)

    def owner_record(self, cur, **decision):
        from engines import owner_context as oc
        return oc.record_decision(cur, **decision)

    # -- retirement
    def _retirement_policy(self, row, mode, *, active=False):
        from engines import retirement_policy as rp
        from personality import features as pf
        cfg = row.get('config') or {}
        row_version = row.get('version')
        default_version = rp.CALIBRATED_ACTIVE_POLICY_VERSION if active else rp.CALIBRATED_POLICY_VERSION
        raw = cfg.get('active_policy') if active else cfg.get('policy')
        if raw is not None:
            policy_dict = dict(raw)
        elif not active and 'curves' in cfg:
            policy_dict = {k: v for k, v in cfg.items() if k not in ('report_path', 'active_policy')}
        elif mode == 'shadow':
            factory = rp.calibrated_active_policy if active else rp.calibrated_policy
            return factory(version=row_version or default_version), pf.is_legacy_placeholder(cfg)
        else:
            label = 'active policy' if active else 'policy'
            raise lo.StageError(f'retirement is active without a reviewed {label} in its switchboard config')
        if row_version:
            policy_dict['version'] = row_version
        elif 'version' not in policy_dict:
            policy_dict['version'] = default_version
        return rp.policy_from_dict(policy_dict), False

    def _retirement_context(self, cur, league_id, *, player, season, extra_evidence=None):
        from engines import retirement_context as rc
        from personality import lifecycle as plc, store
        universe = self._universe_or_fail(cur, league_id)
        uid, pgid = universe['universe_id'], player.get('pgid')
        if pgid is None:
            return None
        ident = store.resolve_alias(cur, uid, 'player', plc.pgid_namespace(universe), str(pgid))
        if ident is None:
            return None
        profile = store.read(cur, ident)
        tick = {'season': season, 'tick': 24}
        cur.execute('SELECT id FROM players WHERE madden_pgid = %s', (pgid,))
        found = cur.fetchone()
        if found is None:
            return None
        pid = found[0]
        evidence = {
            'ability': {'version': rc.EVIDENCE_VERSION, 'universe_id': uid, 'source_event_ids': [f'save:{pgid}'],
                        'as_of': tick, 'coverage': 'partial', 'fingerprint': f'ovr:{player.get("overall")}',
                        'data': {'base_overall': player.get('overall')}},
            'profile': {'version': rc.EVIDENCE_VERSION, 'universe_id': uid, 'source_event_ids': [f'profile:{pgid}'],
                        'as_of': tick, 'coverage': 'complete', 'fingerprint': f'rev:{(profile or {}).get("revision")}',
                        'data': rc.profile_view(profile)}}
        if extra_evidence:
            for domain, spec in extra_evidence.items():
                evidence[domain] = {
                    'version': rc.EVIDENCE_VERSION, 'universe_id': uid, 'source_event_ids': [f'save:{pgid}'],
                    'as_of': tick, **spec}
        snap = {'universe_id': uid, 'person_key': ident.birth_key,
                'identity_status': 'verified', 'player_id': int(pid), 'pgid': int(pgid), 'earned_season': season,
                'decision_season': season, 'age': player.get('age'), 'age_status': 'known' if player.get('age')
                else 'unknown', 'position': player.get('position')}
        return rc.build_context(snap, evidence, feature_mode='effects')

    def retirement(self, cur, league_id, row, mode, *, player, season, seed):
        """{keep, reason, decision} from the retirement policy for a player Madden retired, or None when the
        policy can't decide (blocked data, no identity)."""
        from engines import retirement_policy as rp
        policy, placeholder_fallback = self._retirement_policy(row, mode, active=False)
        ctx = self._retirement_context(cur, league_id, player=player, season=season)
        if ctx is None:
            return None
        d = rp.evaluate_annual(ctx, policy, features_enabled=True, production=mode == 'active')
        if d.intent == 'BLOCKED_DATA':
            return None
        keep = d.intent == 'AVAILABLE'
        reason = (f"{'kept' if keep else 'retired'} by the retirement policy {d.policy_version}: "
                  f"p {d.final_p:.3f}, draw {d.draw:.3f}")
        if placeholder_fallback:
            reason += ' (legacy placeholder fallback)'
        out = {'keep': keep, 'reason': reason, 'decision': rp.to_dict(d)}
        if placeholder_fallback:
            out['placeholder_fallback'] = True
        return out

    def active_retirement(self, cur, league_id, row, mode, *, player, season, seed):
        """{retire, reason, decision} from the active-retirement policy for a native-active player, or None when the
        policy can't decide (blocked data, no identity)."""
        from engines import retirement_policy as rp
        policy, placeholder_fallback = self._retirement_policy(row, mode, active=True)
        status = player.get('status')
        extra = {
            'opportunity': {
                'coverage': 'complete',
                'fingerprint': f'opp:{status}',
                'data': {
                    'has_contract': status in ('Signed', 'PracticeSquad', 'Expiring'),
                    'offer_ids': [],
                    'market_open': False,
                },
            }
        }
        ctx = self._retirement_context(cur, league_id, player=player, season=season, extra_evidence=extra)
        if ctx is None:
            return None
        d = rp.evaluate_active_retirement(ctx, policy, features_enabled=True, production=mode == 'active',
                                          native_status=status)
        if d.intent == 'BLOCKED_DATA':
            return None
        retire = d.intent == 'RETIRE_INTENT'
        reason = (f"{'retired' if retire else 'kept active'} by the active retirement policy {d.policy_version}: "
                  f"p {d.final_p:.3f}, draw {d.draw:.3f}")
        if placeholder_fallback:
            reason += ' (legacy placeholder fallback)'
        out = {'retire': retire, 'reason': reason, 'decision': rp.to_dict(d)}
        if placeholder_fallback:
            out['placeholder_fallback'] = True
        return out


class PersonalityDeps(lo.Deps):
    """league office Deps that pass personality inputs by switchboard mode (module docstring)."""

    def __init__(self, cur=None, league_id=None, snapshot_modes=None, features=None):
        self.cur = cur
        self.modes_snapshot = deepcopy(snapshot_modes) if snapshot_modes else {
            'league_id': league_id, 'source': 'default', 'features': {}}
        self.league_id = league_id if league_id is not None else self.modes_snapshot.get('league_id')
        self.features = features or LiveFeatures()
        self.receipts = []
        self.run_id = None
        self.stage = {'stage': None, 'season': None, 'week': None, 'wave': None, 'seed': None}
        self._fa_rank = {}
        self._owner_vetoes = {}
        self._marquee_floors = {}
        self._active_guards = None
        self._active_retirement_summary = {
            'evaluated': 0, 'retire': 0, 'stay': 0, 'blocked': 0, 'blocked_by_guard': 0, 'error': 0,
            'by_status': {}, 'by_age_bucket': {}, 'by_guard': {},
        }

    # -- hooks the league office calls
    def bind_run(self, run_id):
        self.run_id = run_id

    def begin_stage(self, stage, season, week, wave, seed):
        self.stage = {'stage': stage, 'season': season, 'week': week, 'wave': wave, 'seed': seed}

    def personality_report(self):
        counts = {}
        for r in self.receipts:
            key = f"{r['feature']}:{r['mode']}:{r['status']}"
            counts[key] = counts.get(key, 0) + 1
        out = {'modes': {f: self.mode(f) for f in LEAGUE_OFFICE_FEATURES}, 'counts': counts,
               'receipts': self.receipts}
        if self._active_retirement_summary['evaluated'] > 0:
            ar = dict(
                self._active_retirement_summary,
                by_status=dict(self._active_retirement_summary['by_status']),
                by_age_bucket=dict(self._active_retirement_summary['by_age_bucket']),
            )
            if ar.get('blocked_by_guard'):
                ar['by_guard'] = dict(self._active_retirement_summary['by_guard'])
            else:
                ar.pop('blocked_by_guard', None)
                ar.pop('by_guard', None)
            out['active_retirement'] = ar
        return out

    # -- modes
    def mode(self, feature):
        return pf.snapshot_mode(self.modes_snapshot, feature)

    def row(self, feature):
        return ((self.modes_snapshot.get('features') or {}).get(feature)) or {}

    def contract_mode(self):
        return max((self.mode(f) for f in CONTRACT_FEATURES), key=ORDER.get)

    def batch_id(self):
        s = self.stage
        return f"{self.run_id if self.run_id is not None else s['seed']}:{s['stage']}:{s['wave'] or 0}"

    def record(self, feature, mode, status, **detail):
        self.receipts.append(dict({'feature': feature, 'mode': mode, 'status': status,
                                   'stage': self.stage['stage'], 'season': self.stage['season']}, **detail))

    def _dual(self, feature, mode, what, baseline, adjusted):
        """off: baseline; shadow: baseline returned, adjusted recorded (errors recorded); active: adjusted."""
        if mode == 'off':
            return baseline()
        if mode == 'shadow':
            base = baseline()
            saved = _savepoint(self.cur, "dual_shadow")
            try:
                adj = adjusted()
                if saved:
                    _release_savepoint(self.cur, "dual_shadow")
            except Exception as e:      # noqa: BLE001 - shadow never fails the write
                if saved:
                    _rollback_savepoint(self.cur, "dual_shadow")
                self.record(feature, mode, 'error', what=what, error=f'{type(e).__name__}: {e}')
                return base
            self.record(feature, mode, 'recorded', what=what, baseline=base, adjusted=adj)
            return base
        adj = adjusted()
        self.record(feature, mode, 'applied', what=what, adjusted=adj)
        return adj

    # -- contracts
    def _contract_hook(self):
        """(receipt feature, combined mode): the contract policy's mode or the player loop's, whichever is higher."""
        contract, loop = self.contract_mode(), self.mode('player_loop')
        return ('contracts' if contract != 'off' else 'player_loop'), max(contract, loop, key=ORDER.get)

    def _contract_inputs(self, cur, players, stage):
        policy = contract_policy(self.modes_snapshot, counterfactual=self.contract_mode() == 'shadow')
        s = self.stage
        inputs = self.features.contract_inputs(cur, self.league_id, policy, stage=stage, season=s['season'],
                                               week=s['week'], players=players, batch_id=self.batch_id())
        loop_mode = self.mode('player_loop')
        if loop_mode == 'off' or not inputs:
            return inputs
        llm = _LoopLLM()
        out = {}
        for pid, entry in inputs.items():
            row = dict(entry or {})
            row['counter_chooser'] = self._counter_chooser(cur, row, loop_mode, llm)
            out[pid] = row
        return out

    def _marquee_floor(self, cur, season):
        """The season's 50th-highest average salary from ACTIVE player contracts (the contract loop's marquee
        floor), or None. One read per deps/season; a missing table, a failed query or no rows is None: the floor
        is an optimization, never a rule, so it must never fail a shadow or an active write."""
        if season in self._marquee_floors:
            return self._marquee_floors[season]
        floor = None
        saved = _savepoint(cur, "marquee_floor")
        try:
            from engines.agent_loops import player as player_loop
            cur.execute("SELECT to_regclass('player_contracts') IS NOT NULL")
            found = cur.fetchone()
            if found and found[0]:
                cur.execute("SELECT total_value, length FROM player_contracts WHERE season = %s "
                            "AND status = 'ACTIVE' AND length > 0", (season,))
                aavs = [tv / ln for tv, ln in cur.fetchall() if tv is not None and ln]
                if aavs:
                    floor = player_loop.marquee_floor(aavs)
            if saved:
                cur.execute("RELEASE SAVEPOINT marquee_floor")
        except Exception:      # noqa: BLE001 - the floor is an optimization, never a rule
            if saved:
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT marquee_floor")
                except Exception:  # noqa: BLE001
                    pass
            floor = None
        self._marquee_floors[season] = floor
        return floor

    def _counter_chooser(self, cur, entry, mode, llm):
        """The player loop's chooser for one player's CPU contract counters (COACH_PLAYER_AGENT_LOOPS_PLAN §2.5)."""
        from engines.agent_loops import base
        from engines.agent_loops import player as player_loop
        view, context = entry.get('view'), entry.get('context') or {}
        stage = self.stage
        week = stage.get('week')
        tick = week if isinstance(week, int) and not isinstance(week, bool) and 1 <= week <= 32 else OFFSEASON_TICK
        season = stage.get('season')
        floor = self._marquee_floor(cur, season)

        def chooser(offer, player, team, market, bar, accepts):
            team = team or {}
            team_id = team.get('team_id') or (offer or {}).get('team_id')
            ctx = {'league_id': self.league_id, 'season': season, 'tick': tick, 'player': player, 'team': team,
                   'market': market, 'bar': bar, 'accepts': False, 'store': base.SqlStore(cur),
                   'attachment': attachment_share(context, team_id), 'marquee_floor': floor,
                   'shadow': mode != 'active'}
            name = team.get('name') or team.get('abbr')
            if name:
                ctx['team_name'] = name
            saved = mode != 'active' and _savepoint(cur, "counter_chooser_shadow")
            try:
                res = player_loop.respond_contract(cur, view, offer, ctx, llm=llm.get(), seen=False)
                if saved:
                    _release_savepoint(cur, "counter_chooser_shadow")
            except Exception as e:      # noqa: BLE001 - shadow never fails the write
                if saved:
                    _rollback_savepoint(cur, "counter_chooser_shadow")
                if mode == 'active':
                    raise
                self.record('player_loop', mode, 'error', what=f'contract:{_player_id(player)}',
                            error=f'{type(e).__name__}: {e}')
                return None
            self.record('player_loop', mode, 'recorded' if mode == 'shadow' else 'applied',
                        what=f'contract:{_player_id(player)}', outcome=res.get('status'),
                        counter=res.get('counter'))
            return res.get('counter') if mode == 'active' and res.get('status') == 'COUNTER' else None

        return chooser

    def resign_decisions(self, cur, season, seed):
        from engines import transactions_engine as te
        base = lambda: super(PersonalityDeps, self).resign_decisions(cur, season, seed)     # noqa: E731
        adj = lambda: te.resign_decisions(cur, season, seed,                                 # noqa: E731
                                          contract_inputs=self._contract_inputs(cur, None, lo.RESIGN))
        feature, mode = self._contract_hook()
        return self._dual(feature, mode, 'resign', base, adj)

    def run_wave(self, players, offers, wave, seed):
        from engines import free_agency_engine as fae
        base = lambda: super(PersonalityDeps, self).run_wave(players, offers, wave, seed)    # noqa: E731
        adj = lambda: fae.run_wave(players, offers, wave, seed,                              # noqa: E731
                                   contract_inputs=self._contract_inputs(self.cur, players, lo.FREE_AGENCY))
        feature, mode = self._contract_hook()
        return self._dual(feature, mode, f'free_agency:{wave}', base, adj)

    def udfa_market(self, prospects, needs, seed):
        from engines import free_agency_engine as fae
        base = lambda: super(PersonalityDeps, self).udfa_market(prospects, needs, seed)      # noqa: E731
        adj = lambda: fae.udfa_market(prospects, needs, seed,                                # noqa: E731
                                      contract_inputs=self._contract_inputs(self.cur, prospects, lo.UDFA))
        feature, mode = self._contract_hook()
        return self._dual(feature, mode, 'udfa', base, adj)

    def street_market(self, players, needs, seed):
        from engines import free_agency_engine as fae
        stage = (self.stage or {}).get('stage') or lo.REGULAR_WEEK
        base = lambda: super(PersonalityDeps, self).street_market(players, needs, seed)      # noqa: E731
        adj = lambda: fae.street_market(players, needs, seed,                                # noqa: E731
                                        contract_inputs=self._contract_inputs(self.cur, players, stage))
        feature, mode = self._contract_hook()
        return self._dual(feature, mode, 'street', base, adj)

    # -- development learning (not run twice: the development policy's own shadow mode records the comparison)
    def progression_weekly(self, cur, season, week, snapshot, source_fingerprint):
        mode = self.mode('development_learning')
        if mode == 'off':
            return super().progression_weekly(cur, season, week, snapshot, source_fingerprint)
        from engines import form_engine as form
        from engines import progression_checkpoint as pc
        from engines.progression_inputs import fetch_inputs
        saved = mode != 'active' and _savepoint(cur, "progression_weekly_shadow")
        try:
            config = self.features.development_config(self.row('development_learning'), mode)
            saved_pgids = {p['pgid'] for p in snapshot.get('players', []) if p.get('pgid', 0) > 0}
            inputs = {pid: d for pid, d in fetch_inputs(cur, season, week).items() if d.get('pgid') in saved_pgids}
            inputs = self.features.development_inputs(cur, self.league_id, inputs, season=season, week=week)
            if saved:
                _release_savepoint(cur, "progression_weekly_shadow")
        except Exception as e:      # noqa: BLE001
            if saved:
                _rollback_savepoint(cur, "progression_weekly_shadow")
            if mode == 'active':
                raise
            self.record('development_learning', mode, 'error', what='weekly', error=f'{type(e).__name__}: {e}')
            return super().progression_weekly(cur, season, week, snapshot, source_fingerprint)
        prepared = pc.prepare_pass(cur, snapshot, season, week, source_fingerprint=source_fingerprint,
                                   player_inputs=inputs, forms=form.weekly_form(cur, season, week),
                                   development_config=config)
        self.record('development_learning', mode, 'applied' if mode == 'active' else 'recorded', what='weekly',
                    players=len(inputs), config_version=config.version)
        return prepared

    # -- depth-chart opportunities and the coach loop
    def _dev_chart_adjustments(self, cur, team_id, season, week, roster, scheme, injuries):
        """Today's development_opportunity result (the coach loop off path, byte for byte)."""
        mode = self.mode('development_opportunity')
        if mode == 'off' or not roster:
            return None

        def compute():
            res = self.features.chart_adjustments(cur, self.league_id, self.row('development_opportunity'),
                                                  team_id=team_id, season=season, week=week, roster=roster,
                                                  scheme=scheme or {}, injuries=injuries or {})
            return res.get('adjustments') or res.get('shadow_adjustments') or {}

        adj = self._dual('development_opportunity', mode, f'chart:{team_id}', lambda: None, compute)
        return adj or None

    def _coach_chart(self, cur, team_id, season, week, roster, scheme, injuries):
        """Run the coach loop for one chart: build the neutral chart and candidates, choose, return
        {chart, decision} (choose_chart records the decision)."""
        from engines import depth_chart_engine as dce
        from engines.agent_loops import base, coach
        candidates = chart_candidates(roster, scheme, injuries)
        neutral = dce.staff_depth_chart(roster, scheme, injuries)
        close_window = COACH_CLOSE_WINDOW
        cfg = (self.row('development_opportunity').get('config') or {})
        value = cfg.get('close_score_window')
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            close_window = float(value)
        options = coach.chart_options(neutral, candidates, close_window, scheme=scheme)
        store = base.SqlStore(cur)
        promises = coach.open_promises(store, self.league_id, season, team_id=team_id)
        view = self.features.coach_view(cur, self.league_id, team_id, season)
        tick = week if isinstance(week, int) and not isinstance(week, bool) and 1 <= week <= 32 else OFFSEASON_TICK
        return coach.choose_chart(cur, team_id, season, tick, view, options, llm=base.make_loop_llm(),
                                  league_id=self.league_id, neutral_chart=neutral, candidates=candidates,
                                  close_window=close_window, open_promises=promises, store=store)

    def chart_adjustments(self, cur, team_id, season, week, roster=None, scheme=None, injuries=None):
        dev_mode, loop_mode = self.mode('development_opportunity'), self.mode('coach_loop')
        if not roster or (dev_mode == 'off' and loop_mode == 'off'):
            return None
        # A CPU loop never runs for JR's own team (plan §0 S4 and the non-goals): the caller skips it only when it
        # has JR's chart stored, so the guard belongs here too.
        if loop_mode != 'off' and team_id in (self.user_team_ids(cur) or set()):
            loop_mode = 'off'
        scheme, injuries = scheme or {}, injuries or {}

        def dev_baseline():
            return self._dev_chart_adjustments(cur, team_id, season, week, roster, scheme, injuries)

        if loop_mode == 'off':
            return dev_baseline()
        if loop_mode == 'shadow':
            baseline = dev_baseline()
            saved = _savepoint(cur, "coach_chart_shadow")
            try:
                res = self._coach_chart(cur, team_id, season, week, roster, scheme, injuries)
                if saved:
                    _release_savepoint(cur, "coach_chart_shadow")
            except Exception as e:      # noqa: BLE001 - shadow never fails the write
                if saved:
                    _rollback_savepoint(cur, "coach_chart_shadow")
                self.record('coach_loop', loop_mode, 'error', what=f'chart:{team_id}',
                            error=f'{type(e).__name__}: {e}')
                return baseline
            decision = res['decision']
            extra = {'healed_from': decision['healed_from']} if decision.get('healed_from') else {}
            self.record('coach_loop', loop_mode, 'recorded', what=f'chart:{team_id}', baseline=baseline,
                        chosen=decision['chosen_key'], subject=decision['subject_key'], **extra)
            return baseline
        res = self._coach_chart(cur, team_id, season, week, roster, scheme, injuries)
        decision = res['decision']
        out = dev_baseline() if decision['chosen_key'] == 'NEUTRAL' else swap_adjustments(decision['option'])
        extra = {'healed_from': decision['healed_from']} if decision.get('healed_from') else {}
        self.record('coach_loop', loop_mode, 'applied', what=f'chart:{team_id}', chosen=decision['chosen_key'],
                    subject=decision['subject_key'], adjustments=out, **extra)
        return out

    # -- owners (OWNERS_SCOUTS_VOTERS_PLAN §2.3, U5)
    def _owner_views(self, cur):
        saved = _savepoint(cur, "owner_user_teams")
        try:
            jr = set(self.user_team_ids(cur) or ())
            if saved:
                _release_savepoint(cur, "owner_user_teams")
        except Exception:      # noqa: BLE001 - no registry: the owner layer still skips gm_team_settings teams
            if saved:
                _rollback_savepoint(cur, "owner_user_teams")
            jr = set()
        return self.features.owner_views(cur, exclude=jr)

    def cpu_offers(self, cur, season, stage, wave, seed):
        mode = self.mode('owner_spending')
        if mode == 'off':
            return super().cpu_offers(cur, season, stage, wave, seed)
        from engines import owner_policy as op
        from engines import transactions_engine as te
        saved = _savepoint(cur, "owner_spending_views")
        try:
            spending = {t: op.spending(v) for t, v in self._owner_views(cur).items()}
            if saved:
                _release_savepoint(cur, "owner_spending_views")
        except Exception as e:      # noqa: BLE001 - owner reads fail soft in both shadow and active (D15)
            if saved:
                _rollback_savepoint(cur, "owner_spending_views")
            log.warning('owner_spending (%s) owner read failed (%s: %s); falling back to baseline cpu_offers',
                        mode, type(e).__name__, e)
            self.record('owner_spending', mode, 'error', what=f'free_agency:{wave}', error=f'{type(e).__name__}: {e}')
            return super().cpu_offers(cur, season, stage, wave, seed)

        def counts(offers):
            out = {}
            for o in offers or []:
                out[str(o.get('team_id'))] = out.get(str(o.get('team_id')), 0) + 1
            return out

        if mode == 'active':
            offers = te.cpu_offers(cur, season, stage, wave, seed, spending=spending)
            self.record('owner_spending', mode, 'applied', what=f'free_agency:{wave}', teams=len(spending),
                        offers=counts(offers))
            return offers
        base = super().cpu_offers(cur, season, stage, wave, seed)
        saved = _savepoint(cur, "owner_spending_shadow")
        try:
            league = te.fetch_league(cur, season, te.target_season(season, stage=stage))
            adj = te.plan_offers(league, stage, wave, seed, spending=spending)
            if saved:
                _release_savepoint(cur, "owner_spending_shadow")
            self.record('owner_spending', mode, 'recorded', what=f'free_agency:{wave}', teams=len(spending),
                        baseline=counts(base), adjusted=counts(adj))
        except Exception as e:      # noqa: BLE001 - shadow never fails the write
            if saved:
                _rollback_savepoint(cur, "owner_spending_shadow")
            self.record('owner_spending', mode, 'error', what=f'free_agency:{wave}', error=f'{type(e).__name__}: {e}')
        return base

    def free_agent_pool(self, cur, season, target):
        pool = super().free_agent_pool(cur, season, target)
        ranked = sorted(pool or [], key=lambda p: (-(p.get('ovr') or 0), p.get('id') or 0))
        self._fa_rank = {p.get('id'): n for n, p in enumerate(ranked, 1) if p.get('id') is not None}
        return pool

    def signings_from_decisions(self, decisions, offers):
        moves = super().signings_from_decisions(decisions, offers)
        mode = self.mode('owner_meddling')
        if mode == 'off' or not moves:
            return moves
        from engines import owner_policy as op
        cur, s = self.cur, self.stage
        season = s['season']
        week = s['week']
        tick = week if isinstance(week, int) and 1 <= week <= 32 else OFFSEASON_TICK
        saved = _savepoint(cur, "owner_meddling_views")
        try:
            views = self._owner_views(cur)
            if saved:
                _release_savepoint(cur, "owner_meddling_views")
        except Exception as e:      # noqa: BLE001 - owner reads fail soft in both shadow and active (D15)
            if saved:
                _rollback_savepoint(cur, "owner_meddling_views")
            log.warning('owner_meddling (%s) owner read failed (%s: %s); keeping baseline signings',
                        mode, type(e).__name__, e)
            self.record('owner_meddling', mode, 'error', what='signings', error=f'{type(e).__name__}: {e}')
            return moves
        kept, reviewed = [], []
        for m in moves:
            view = views.get(m.get('team_id'))
            move = {'kind': 'SIGNING', 'team_id': m.get('team_id'), 'ref': m.get('player_id'),
                    'fa_rank': self._fa_rank.get(m.get('player_id')), 'user_controlled': view is None}
            if view is None or not op.is_big_move(move):
                kept.append(m)
                continue
            key = (season, m.get('team_id'))
            if key not in self._owner_vetoes:
                self._owner_vetoes[key] = int(self.features.owner_vetoes_used(cur, season, m.get('team_id')) or 0)
            decision = op.meddle_choice(move, view, season=season, tick=tick, vetoes_used=self._owner_vetoes[key])
            reviewed.append({'team_id': m.get('team_id'), 'player_id': m.get('player_id'),
                             'fa_rank': move['fa_rank'], 'decision': decision})
            if decision == 'VETO' and mode == 'active':
                self._owner_vetoes[key] += 1
                self.features.owner_record(cur, season=season, tick=tick, team_id=m.get('team_id'),
                                           move_kind='SIGNING', move_ref={'player_id': m.get('player_id'),
                                                                          'offer_id': m.get('offer_id')},
                                           decision='VETO')
                continue
            kept.append(m)
        if reviewed:
            self.record('owner_meddling', mode, 'applied' if mode == 'active' else 'recorded', what='signings',
                        decisions=reviewed)
        return kept if mode == 'active' else moves

    # -- retirement
    def retirement_decision(self, cur, player, season, seed):
        if player.get('status') != 'Retired':
            return True, 'not retired by Madden: the retirement policy never retires an active player'
        mode = self.mode('retirement')
        base = lambda: super(PersonalityDeps, self).retirement_decision(cur, player, season, seed)   # noqa: E731
        if mode == 'off':
            return base()

        def adjusted():
            r = self.features.retirement(cur, self.league_id, self.row('retirement'), mode, player=player,
                                         season=season, seed=seed)
            if r is None:                     # blocked data / unknown identity: today's rule decides
                keep, reason = base()
                return {'keep': keep, 'reason': f'{reason} (retirement policy blocked)', 'blocked': True}
            return r

        out = self._dual('retirement', mode, f"player:{player.get('pgid')}", base, adjusted)
        if isinstance(out, tuple):
            return out
        return bool(out['keep']), out['reason']

    def active_retirement_min_age(self):
        mode = self.mode('retirement')
        if mode == 'off':
            return None
        if hasattr(self.features, '_retirement_policy'):
            policy, _ = self.features._retirement_policy(self.row('retirement'), mode, active=True)
            return int(policy.min_review_age)
        return 24

    @staticmethod
    def _active_age_bucket(age):
        return ('unknown' if isinstance(age, bool) or not isinstance(age, int)
                else '<24' if age < 24 else '24-26' if age <= 26 else '27-29' if age <= 29
                else '30-32' if age <= 32 else '33+')

    def bind_active_guards(self, guards):
        self._active_guards = guards

    def record_active_guard_blocked(self, player, guard_reason):
        summary = self._active_retirement_summary
        status = str(player.get('status') or 'UNKNOWN')
        bucket = self._active_age_bucket(player.get('age'))
        what = f"active:{player.get('pgid')}"
        for rec in reversed(self.receipts):
            if rec.get('feature') == 'retirement' and rec.get('what') == what and rec.get('status') == 'applied':
                rec['status'] = 'blocked'
                rec['blocked_by_guard'] = guard_reason
                break
        if summary['retire'] > 0:
            summary['retire'] -= 1
        if summary['by_status'].get(status, 0) > 1:
            summary['by_status'][status] -= 1
        else:
            summary['by_status'].pop(status, None)
        if summary['by_age_bucket'].get(bucket, 0) > 1:
            summary['by_age_bucket'][bucket] -= 1
        else:
            summary['by_age_bucket'].pop(bucket, None)
        summary['blocked_by_guard'] += 1
        summary['by_guard'][guard_reason] = summary['by_guard'].get(guard_reason, 0) + 1

    def active_retirement_decision(self, cur, player, season, seed):
        mode = self.mode('retirement')
        base = lambda: super(PersonalityDeps, self).active_retirement_decision(cur, player, season, seed)   # noqa: E731
        if mode == 'off':
            return base()
        summary = self._active_retirement_summary
        summary['evaluated'] += 1
        status = str(player.get('status') or 'UNKNOWN')
        bucket = self._active_age_bucket(player.get('age'))
        pgid = player.get('pgid')
        what = f"active:{pgid}"

        if mode == 'shadow':
            b_res = base()
            saved = _savepoint(self.cur, "dual_shadow")
            try:
                adj = self.features.active_retirement(cur, self.league_id, self.row('retirement'), mode,
                                                      player=player, season=season, seed=seed)
                if saved:
                    _release_savepoint(self.cur, "dual_shadow")
            except Exception as e:      # noqa: BLE001 - shadow never fails the write
                if saved:
                    _rollback_savepoint(self.cur, "dual_shadow")
                summary['error'] += 1
                self.record('retirement', mode, 'error', what=what, error=f'{type(e).__name__}: {e}')
                return b_res
            if adj is None:
                summary['blocked'] += 1
                return b_res
            if adj.get('retire'):
                guard_reason = (self._active_guards.check(pgid, player)
                                if self._active_guards is not None and pgid is not None else None)
                if guard_reason is not None:
                    summary['blocked_by_guard'] += 1
                    summary['by_guard'][guard_reason] = summary['by_guard'].get(guard_reason, 0) + 1
                    self.record('retirement', mode, 'recorded', what=what, baseline=b_res, adjusted=adj,
                                blocked_by_guard=guard_reason)
                else:
                    if self._active_guards is not None and pgid is not None:
                        self._active_guards.record_retire(pgid, player)
                    summary['retire'] += 1
                    summary['by_status'][status] = summary['by_status'].get(status, 0) + 1
                    summary['by_age_bucket'][bucket] = summary['by_age_bucket'].get(bucket, 0) + 1
                    self.record('retirement', mode, 'recorded', what=what, baseline=b_res, adjusted=adj)
            else:
                summary['stay'] += 1
            return b_res

        adj = self.features.active_retirement(cur, self.league_id, self.row('retirement'), mode,
                                              player=player, season=season, seed=seed)
        if adj is None:
            summary['blocked'] += 1
            return base()
        if adj.get('retire'):
            summary['retire'] += 1
            summary['by_status'][status] = summary['by_status'].get(status, 0) + 1
            summary['by_age_bucket'][bucket] = summary['by_age_bucket'].get(bucket, 0) + 1
            self.record('retirement', mode, 'applied', what=what, adjusted=adj)
        else:
            summary['stay'] += 1
        return bool(adj['retire']), adj['reason']


def deps_for(cur, snapshot):
    """PersonalityDeps when any feature beyond producers is not off, else a plain Deps; both keep the snapshot."""
    if snapshot and any(pf.snapshot_mode(snapshot, f) != 'off' for f in pf.FEATURES if f != 'producers'):
        return PersonalityDeps(cur, snapshot.get('league_id'), snapshot)
    deps = lo.Deps()
    deps.modes_snapshot = deepcopy(snapshot) if snapshot else None
    return deps


def default_deps(cur):
    """deps_for the switchboard snapshot of league_state's league (plain Deps without a league or tables). The
    instance carries `annual_steps`, so a real run also fires the league office's once-a-season producers and
    articles after a WRITTEN FREE_AGENCY write (pipeline.league_office.annual_offseason_steps); test fakes don't
    set it and stay inert."""
    cur.execute('SELECT madden_league_id FROM league_state WHERE id = 1')
    row = cur.fetchone()
    deps = deps_for(cur, None) if not row or row[0] is None else deps_for(cur, pf.snapshot(cur, int(row[0])))
    deps.annual_steps = True
    return deps
