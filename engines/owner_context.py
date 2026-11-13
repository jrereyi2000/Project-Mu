"""Owner wiring context (docs/done/OWNERS_SCOUTS_VOTERS_PLAN.md §2.3, U5): the shared reads behind the four
owner features, so the engines that use them (coach_hot_seat, gm_rollover, coaching_carousel, transactions_engine,
the league office's personality layer and the inbox OWNER kind) stay small.

  feature_mode(cur, feature) -> 'off' | 'shadow' | 'active'   the switchboard mode for league_state's league;
                                                              missing tables, no league or any read error -> 'off'
  owner_views(directory=PROFILE_DIR) -> {abbr: view}          the reviewed (approved / edited) owner profiles as
                                                              {key, team, name, traits, sliders}
  team_owner_views(cur, *, exclude=()) -> {team_id: view}     by teams.abbreviation; `exclude` drops team ids
  user_team_ids(cur) -> {team_id}                             gm_team_settings.user_controlled (JR's teams)
  patience_terms(cur) -> {team_id: owner_policy.patience}     CPU teams only
  vetoes_used(cur, season, team_id) -> int                    VETO rows in owner_decisions (0 without the table)
  record_decision(cur, *, season, tick, team_id, move_kind, move_ref, decision, alternative=None) -> bool

The owner's view is his reviewed profile file (personality/owner_profiles.core_initial_values: the effective
sliders and traits, views-v2). team_owners and owner_decisions come from the owners plan's U6 migration (held):
until it exists the owner features can't leave 'off' in the switchboard (personality/features.REQUIREMENTS), and
record_decision / vetoes_used read and write nothing. JR's teams never get an owner term: every helper that
returns per-team terms leaves them out, and meddling never reviews their moves (owner_policy.meddle_options).
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import uuid

FEATURES = ('owner_patience', 'owner_hiring', 'owner_spending', 'owner_meddling', 'scout_directors',
            'media_voters')
MODES = ('off', 'shadow', 'active')


@contextmanager
def _savepoint(cur):
    name = 'owner_ctx_' + uuid.uuid4().hex
    cur.execute(f'SAVEPOINT {name}')
    try:
        yield
    except BaseException:
        cur.execute(f'ROLLBACK TO SAVEPOINT {name}')
        cur.execute(f'RELEASE SAVEPOINT {name}')
        raise
    else:
        cur.execute(f'RELEASE SAVEPOINT {name}')


def _regclass(cur, table):
    cur.execute('SELECT to_regclass(%s) IS NOT NULL', (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def feature_mode(cur, feature) -> str:
    """'off' | 'shadow' | 'active' for an owner feature (personality/features.py) for the loaded league."""
    if feature not in FEATURES:
        raise ValueError(f'not an owner feature: {feature!r}')
    try:
        with _savepoint(cur):
            if not _regclass(cur, 'league_state'):
                return 'off'
            cur.execute('SELECT madden_league_id FROM league_state WHERE id = 1')
            row = cur.fetchone()
            if not row or row[0] is None:
                return 'off'
            from personality import features
            mode = features.mode(cur, int(row[0]), feature)
    except Exception:  # noqa: BLE001 - an engine never fails on the switchboard
        return 'off'
    return mode if mode in MODES else 'off'


def owner_views(directory=None, *, skipped=None) -> dict:
    """{abbr: {key, team, name, traits, sliders}} for every reviewed owner profile; drafts and unreadable files
    are left out (that team's owner is neutral). When `skipped` is a list, every profile that fails to build is
    appended as `(team_or_file, kind, reason)` — `malformed` for a reviewed (approved/edited) file that fails to
    build (a data error), `draft` for one that is not reviewed (the documented neutral-owner skip). Drafts stay
    silent to callers that only surface `malformed` entries, so the reason is left as a trace without deciding
    fail-soft versus fail-loud (audit F3 / R1 of 7e4be81)."""
    from personality import owner_profiles as op
    from personality import coach_profiles as cp
    out = {}
    for doc in op.load_profiles(directory or op.PROFILE_DIR):
        team = str(doc.get('team') or '').upper()
        label = team or str(doc.get('_file') or '?')
        try:
            values = op.core_initial_values(doc)
        except Exception as exc:  # noqa: BLE001 - not reviewed or malformed: neutral owner
            if skipped is not None:
                review = (doc.get('review') or {}).get('status')
                kind = 'malformed' if review in cp.REVIEWED else 'draft'
                skipped.append((label, kind, f'{type(exc).__name__}: {exc}'))
            continue
        if team:
            out[team] = {'key': doc.get('key'), 'team': team, 'name': doc.get('name'),
                         'traits': list(values['traits']), 'sliders': dict(values['sliders'])}
    return out


def team_owner_views(cur, *, exclude=(), views=None, skipped=None) -> dict:
    """{team_id: owner view} for teams with a reviewed owner profile, without the team ids in `exclude`."""
    views = owner_views(skipped=skipped) if views is None else views
    cur.execute('SELECT id, abbreviation FROM teams WHERE abbreviation IS NOT NULL')
    skip = set(exclude or ())
    return {tid: views[str(abbr).upper()] for tid, abbr in cur.fetchall()
            if tid not in skip and str(abbr).upper() in views}


def user_team_ids(cur) -> set:
    """JR's teams (gm_team_settings.user_controlled); empty when the table is missing."""
    try:
        with _savepoint(cur):
            if not _regclass(cur, 'gm_team_settings'):
                return set()
            cur.execute('SELECT team_id FROM gm_team_settings WHERE user_controlled')
            return {r[0] for r in cur.fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def patience_terms(cur, *, views=None, skipped=None, log=None, warnings=None) -> dict:
    """{team_id: {hot_seat_line_scale, min_tenure_delta}} for CPU teams with a reviewed owner; never raising.

    JR's Godfather Q2 (M-1364/1365, fail soft with a logged warning): a malformed owner profile — a JSON parse
    error in load_profiles, which empties every team's view, or a reviewed file that fails to build, which drops
    only its own team — never raises out of a hot seat. The read fails to `{}` (or drops that team) and is logged
    through `log` and appended to `warnings`; drafts stay silent and off-mode is unchanged (audit N1 of 7e4be81)."""
    from engines import owner_policy as op
    local = skipped if skipped is not None else []
    try:
        by_team = team_owner_views(cur, exclude=user_team_ids(cur), views=views, skipped=local)
    except Exception as exc:  # noqa: BLE001 - an owner read never fails a hot seat
        note = (f"owner patience terms unread ({type(exc).__name__}: {exc}); no owner term moves")
        if warnings is not None:
            warnings.append(note)
        if log:
            log(f"  {note}")
        return {}
    for team_or_file, kind, reason in local:
        if kind != "malformed":
            continue
        note = f"owner patience terms: profile {team_or_file} skipped ({reason}); that owner is neutral"
        if warnings is not None:
            warnings.append(note)
        if log:
            log(f"  {note}")
    return {tid: op.patience(v) for tid, v in by_team.items()}


def vetoes_used(cur, season, team_id) -> int:
    try:
        with _savepoint(cur):
            if not _regclass(cur, 'owner_decisions'):
                return 0
            cur.execute("SELECT count(*) FROM owner_decisions WHERE season = %s AND team_id = %s "
                        "AND decision = 'VETO'", (season, team_id))
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001
        return 0


def record_decision(cur, *, season, tick, team_id, move_kind, move_ref, decision, alternative=None) -> bool:
    """Store a VETO / PUSH (or APPROVE) in owner_decisions (idempotent on its unique key). False when the table
    doesn't exist yet (U6's migration) or the write fails; the caller's decision stands either way."""
    try:
        with _savepoint(cur):
            if not _regclass(cur, 'owner_decisions'):
                return False
            cur.execute("""INSERT INTO owner_decisions (season, tick, team_id, move_kind, move_ref, decision,
                                                        alternative)
                           VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s::jsonb) ON CONFLICT DO NOTHING""",
                        (season, tick, team_id, move_kind, json.dumps(move_ref, sort_keys=True, default=str),
                         decision, None if alternative is None else json.dumps(alternative, sort_keys=True,
                                                                               default=str)))
            return True
    except Exception:  # noqa: BLE001
        return False
