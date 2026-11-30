"""Staff into the person lifecycle: the reviewed coach, owner and GM registry (JR 2026-11-19).

The reviewed profiles already exist — 96 `coach-profile-v2` files and 32 `owner-profile-v2` files, every one
approved by JR on 2026-11-07 — and so does the receipt vocabulary (`personality/lifecycle.py`), but nothing fed
the lifecycle's staff intake: `coach_profiles.lifecycle_entries` and `owner_profiles.lifecycle_entries` emit
`{key, name, role, birth_key, alias, initial_values, review_receipt}` while `personality_inventory preview --staff`
wants `{role, aliases, source_person_id, profile, creation_receipt}`. This module is that adapter, plus the
classification receipts a staff intake needs.

  coach_entries(docs, universe_id, resolve)     (entries, unresolved) for the approved coach profile files
  owner_entries(docs, universe_id, resolve)     (entries, unresolved) for the approved owner profile files
  gm_entries(rows, universe_id)                 entries for the open `gm_profiles` tenure rows
  staff_receipts(coach_docs, owner_docs, ...)    the classification receipts: the three blanket scopes and one
                                                `person:coach:<source_person_id>` per reviewed coach
  staff_person_id(universe_id, key)             uuid5(LIFECYCLE_NS, '<universe>|staff-create|<key>'), the same id
                                                `engines.coaching_carousel.staff_person_id` gives a created coach
  creation_receipt(...)                          the small, stable `creation_receipt` a generated staff entry needs
  fingerprint(entries, receipts)                 canonical hashes, so two runs on the same inputs are identical

Identity keys (`<key>`, the argument to `staff_person_id`): `coach:<TEAM>:<ROLE>` (the profile file's own key),
`owner:<TEAM>` and `gm:<gm_profiles.id>`. A reviewed coach keeps the id a carousel-created one would get for the
same key, so one namespace covers both.

**The receipt split is the crux** (JR 2026-11-19: GMs in the lifecycle, owners maintained in Project Mu only):

- `staff:coach` is a blanket **generated** receipt. Carousel hires, replacements and JR's fired-and-replaced
  coordinators are invented people created at runtime (`engines/coaching_carousel.staff_lifecycle` already
  requires exactly this: a `generated` `staff:coach` receipt), and a blanket `real` would strand each of them at
  `pending real_profile_missing` because none will ever have a reviewed file.
- The 96 reviewed coaches instead carry their own `person:coach:<source_person_id>` **real** receipt, which is
  the more specific scope in `lifecycle._classify`.
- `staff:owner` is a blanket **real** receipt: all 32 owner files are approved, and every owner is a fictional
  character inspired by the real controlling owner (`owner_profiles.py`), so `real` here means "a reviewed
  profile exists for this seat". There is no generated-owner creation path, so a blanket receipt is safe.
- `staff:gm` is a blanket **generated** receipt: `engines/gm_personas.py` invents one GM per team and never uses
  a real NFL executive's name. Every GM entry therefore carries its own `creation_receipt`.

Pure apart from reading the source files' bytes for a hash: no database, network, model calls or clock reads.
The database half (resolving a `seed_ref` to a row id) lives in `tools/personality_inventory.py`, which passes a
`resolve` callable in. `ensure_reviewed_coaches` below is the one function that reads a database itself, and it is
an **explicit operator helper**: the producers and the watcher never call it (JR, 2026-11-29; audit-cp M-3046 MED-1).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import uuid

from personality import coach_profiles as cp
from personality import lifecycle as L
from personality import owner_profiles as op

REPO_ROOT = Path(__file__).resolve().parent.parent

# The 2026 league start: the profile files are written to the eve of the 2026 opener (cp.SOURCE_CUTOFF), so a
# classification built from them takes effect with that season. Overridable per call and on the CLI.
LEAGUE_START = '2026-09-09'
# JR ruled the staff split (GMs in the lifecycle, owners maintained in Project Mu only) on 2026-11-19 (M-2145).
# A blanket receipt records that ruling; a per-person coach receipt takes its own file's reviewed_at (2026-11-07).
REVIEWED_AT = '2026-11-19'
REVIEWER = 'JR'
ROLES = ('coach', 'owner', 'gm')
COACH_SOURCE = 'engines/coaching_carousel.py'
GM_SOURCE = 'engines/gm_personas.py'
OWNER_SOURCE = 'newsroom/config/owner_personas/'
# How a GM's name was chosen, from gm_profiles.bio_source (engines/gm_personas.py: one Gemini call per GM, with the
# seeded name pool as its fallback; a template row never consulted the model).
NAME_SOURCES = {
    'LLM': 'engines.gm_llm model call, with the seeded name pool as its fallback when the answer fails validation',
    'TEMPLATE': 'the seeded name pool, random.Random(sha256("gm:" + abbr)) over gm_personas.FIRST_NAMES/LAST_NAMES',
}


# ----------------------------------------------------------------------------------------------- identities ---

def coach_key(doc) -> str:
    """`coach:<TEAM>:<ROLE>` — the profile file's own key."""
    return f"coach:{doc['team']}:{doc['role']}"


def owner_key(doc) -> str:
    """`owner:<TEAM>` — the profile file's own key."""
    return f"owner:{doc['team']}"


def gm_key(row) -> str:
    """`gm:<gm_profiles.id>`."""
    return f"gm:{row['id']}"


def staff_person_id(universe_id, key) -> str:
    """A staff member's source_person_id: uuid5 of the universe and the durable identity key.

    The same derivation `engines.coaching_carousel.staff_person_id` uses for a created coach, so a reviewed coach
    and a carousel-created one cannot collide and a person created by either path keeps one id."""
    return str(uuid.uuid5(L.LIFECYCLE_NS, f'{universe_id}|staff-create|{key}'))


def reviewer_reviewed_at(review, *, reviewer=REVIEWER, reviewed_at=None):
    """(reviewer, reviewed_at) from a profile file's review block, with the call's defaults as the fallback."""
    review = review or {}
    return (review.get('reviewer') or reviewer), (review.get('reviewed_at') or reviewed_at or LEAGUE_START)


def file_sha256(path) -> str:
    """sha256 of a repository file's bytes (`<path>` taken as relative to the repository root)."""
    p = Path(path)
    return hashlib.sha256((p if p.is_absolute() else REPO_ROOT / p).read_bytes()).hexdigest()


def creation_receipt(creator, table, row_id, season, name, how) -> dict:
    """The durable `creation_receipt` a `generated` staff entry carries.

    Six keys, fixed: who made the person, the table its row lives in, that row's id, the season the tenure
    started, the name it was given and how the name was chosen. `lifecycle._staff_people` treats a `generated`
    entry without one as `pending missing_creation_receipt`, so this is what lets an invented person in."""
    return dict(creator=creator, table=table, row_id=int(row_id), season=int(season), name=str(name), how=str(how))


# ------------------------------------------------------------------------------------------------- entries ---

def _reviewed(doc) -> bool:
    return (doc.get('review') or {}).get('status') in cp.REVIEWED


def coach_entries(docs, universe_id, resolve) -> tuple[list[dict], list[dict]]:
    """(entries, unresolved) in the `preview --staff` entry shape for the approved coach profile files.

    `resolve(seed_ref)` -> `{namespace, external_id}` for the database row in place (`db-coach` for a head coach,
    `db-coordinator` for a coordinator), or None when no row resolves. An unresolved file is reported, never
    guessed: it is left out of `entries` so a caller that wants it must fix the database or say `--allow-unresolved`."""
    entries, unresolved = [], []
    for doc in sorted(docs, key=lambda d: d.get('key', '')):
        if not _reviewed(doc):
            continue
        key = coach_key(doc)
        alias = resolve(dict(doc.get('seed_ref') or {}))
        if alias is None:
            unresolved.append(dict(role='coach', key=key, name=doc.get('name'),
                                   seed_ref=dict(doc.get('seed_ref') or {})))
            continue
        entries.append(dict(role='coach', source_person_id=staff_person_id(universe_id, key),
                            aliases=[alias], profile=cp.core_initial_values(doc)))
    return entries, unresolved


def owner_entries(docs, universe_id, resolve) -> tuple[list[dict], list[dict]]:
    """(entries, unresolved) for the approved owner profile files, as `coach_entries`.

    `resolve(seed_ref)` -> `{namespace: 'db-owner', external_id: team_owners.id}` for the owner in place, or None.
    Owners live in Project Mu only (`team_owners`, seeded by `owner_profiles.ensure_owners`), never in a save."""
    entries, unresolved = [], []
    for doc in sorted(docs, key=lambda d: d.get('key', '')):
        if not _reviewed(doc):
            continue
        key = owner_key(doc)
        alias = resolve(dict(doc.get('seed_ref') or {}))
        if alias is None:
            unresolved.append(dict(role='owner', key=key, name=doc.get('name'),
                                   seed_ref=dict(doc.get('seed_ref') or {})))
            continue
        entries.append(dict(role='owner', source_person_id=staff_person_id(universe_id, key),
                            aliases=[alias], profile=op.core_initial_values(doc)))
    return entries, unresolved


def gm_entries(rows, universe_id) -> list[dict]:
    """Entries for the open `gm_profiles` tenure rows, each with its own `creation_receipt` and no profile.

    Rows need `id`, `gm_name`, `start_season` and `bio_source` (plus `team`, copied into the receipt's reason by
    the caller's report); `gm_entries` itself only needs the identity keys. A `generated` entry must not carry a
    profile (`_staff_people` quarantines it as `generated_with_supplied_profile`), so the GM's personality is the
    core's own generated draw, recorded by the receipt."""
    entries = []
    for row in sorted(rows, key=lambda r: r['id']):
        entries.append(dict(
            role='gm', source_person_id=staff_person_id(universe_id, gm_key(row)),
            aliases=[dict(namespace='db-gm', external_id=str(row['id']))],
            creation_receipt=creation_receipt('engines.gm_personas', 'gm_profiles', row['id'],
                                              row['start_season'], row['gm_name'],
                                              NAME_SOURCES.get(row.get('bio_source'), row.get('bio_source')))))
    return entries


# ------------------------------------------------------------------------------------------------ receipts ---

def _receipt(scope, origin, source_ref, source_sha256, reason, *, reviewer=REVIEWER, reviewed_at=None,
             effective_at=None) -> dict:
    return dict(origin=origin, source_ref=source_ref, source_sha256=source_sha256, reviewer=reviewer,
                reason=reason, reviewed_at=reviewed_at or REVIEWED_AT,
                effective_at=effective_at or LEAGUE_START, scope=scope)


def _owner_manifest_sha256(owner_docs) -> str:
    """One hash over the reviewed owner files: [{file, sha256}] sorted by file name."""
    return L.canonical_hash([dict(file=d.get('_file'), sha256=op.content_sha256(d))
                             for d in sorted(owner_docs, key=lambda d: d.get('_file') or '')
                             if _reviewed(d)])


def coach_receipt(doc, universe_id, *, effective_at=None) -> dict:
    """The per-person `person:coach:<source_person_id>` real receipt for one reviewed coach file."""
    key = coach_key(doc)
    spid = staff_person_id(universe_id, key)
    review = doc.get('review') or {}
    reviewer, reviewed_at = reviewer_reviewed_at(review, reviewed_at=effective_at)
    sha = cp.content_sha256(doc)
    reason = (f"{doc['name']}, {doc['role']} of {doc['team']} in 2026: a reviewed {doc.get('schema_version')} "
              f"profile ({doc.get('_file')}, sha256 {sha}) approved by {reviewer} on {reviewed_at}. `real` because a "
              f"reviewed profile exists for this seat and the lifecycle initializes him from it "
              f"(docs/done/REAL_COACH_PROFILES_PLAN.md §2.1-§2.2). The blanket `staff:coach` receipt stays "
              f"`generated` for the carousel's invented coaches; this person-scoped receipt is the more specific "
              f"scope and overrides it.")
    return _receipt(f'person:coach:{spid}', 'real', f"{cp.PROFILE_DIR}/{doc.get('_file')}", sha, reason,
                    reviewer=reviewer, reviewed_at=reviewed_at, effective_at=effective_at)


def staff_receipts(coach_docs, owner_docs, universe_id, *, reviewer=REVIEWER, reviewed_at=REVIEWED_AT,
                   effective_at=LEAGUE_START, coach_source=COACH_SOURCE, gm_source=GM_SOURCE) -> list[dict]:
    """The classification receipts for a staff intake, sorted by scope: three blanket scopes plus one
    `person:coach:<source_person_id>` per approved coach file.

    Every receipt carries all eight `lifecycle.RECEIPT_FIELDS`. The blanket receipts cite the code or the reviewed
    file set that makes the claim, with the file's bytes (or the file set's canonical hash) as `source_sha256`;
    a per-person coach receipt cites its own profile file and that file's canonical JSON hash."""
    receipts = [
        _receipt('staff:coach', 'generated', coach_source, file_sha256(coach_source),
                 'Carousel-created, replacement and fired-and-replaced coaches are invented people, created at '
                 'runtime by engines/coaching_carousel.py (staff_lifecycle initializes each one from its own '
                 'creation event: uuid5(universe|staff-create|<event>), a name from engines/staff_names.py and '
                 'traits from the personality core). No real person is claimed, so this blanket scope must stay '
                 '`generated`: a blanket `real` would leave every future coach pending real_profile_missing '
                 'because none of them will ever have a reviewed profile file. The 96 reviewed 2026 coaches '
                 'carry their own person:coach:<source_person_id> receipt instead '
                 '(docs/done/REAL_COACH_PROFILES_PLAN.md §2.1, S6).',
                 reviewer=reviewer, reviewed_at=reviewed_at, effective_at=effective_at),
        _receipt('staff:gm', 'generated', gm_source, file_sha256(gm_source),
                 'GMs are invented people: engines/gm_personas.py seeds one GM per team and never uses a real NFL '
                 "executive's name (the name comes from the model call or the seeded FIRST_NAMES/LAST_NAMES pool), "
                 'and his traits are deterministic (random.Random(sha256("gm:" + abbr))) and stratified across the '
                 'league. No generated-owner/GM path ever supplies a reviewed profile, so the blanket scope is '
                 '`generated` and every GM entry carries its own creation_receipt (gm_profiles.id, gm_name, '
                 'start_season, bio_source).',
                 reviewer=reviewer, reviewed_at=reviewed_at, effective_at=effective_at),
        _receipt('staff:owner', 'real', OWNER_SOURCE, _owner_manifest_sha256(owner_docs),
                 'All 32 owners hold a reviewed owner-profile-v2 file approved by JR on 2026-11-07 '
                 '(personality/owner_profiles.py OWNERS_DATA, one file per team in newsroom/config/owner_personas/). '
                 'Every owner is a fictional character inspired by the real controlling owner as of the eve of the '
                 '2026 season, so `real` means "a reviewed profile exists for this seat" and each owner is '
                 'initialized from that file. There is no generated-owner creation path, so a blanket receipt '
                 'covers every owner seat. Owners are maintained in Project Mu only (team_owners, seeded by '
                 'owner_profiles.ensure_owners); nothing about an owner is read from or written to a save '
                 '(docs/done/OWNERS_SCOUTS_VOTERS_PLAN.md §2.1-§2.2).',
                 reviewer=reviewer, reviewed_at=reviewed_at, effective_at=effective_at),
    ]
    for doc in sorted(coach_docs, key=lambda d: d.get('key', '')):
        if _reviewed(doc):
            receipts.append(coach_receipt(doc, universe_id, effective_at=effective_at))
    return sorted(receipts, key=lambda r: r['scope'])


# ----------------------------------------------------------------------------------------------- canonical ---

canonical_json = L.canonical_json
canonical_hash = L.canonical_hash


def fingerprint(entries, receipts) -> dict:
    """Canonical hashes of a staff intake, so two runs on the same inputs are byte-identical."""
    return dict(staff_sha256=canonical_hash(entries or []), receipts_sha256=canonical_hash(receipts or []),
                roles={role: sum(1 for e in entries or [] if e.get('role') == role) for role in ROLES})


# ------------------------------------------------------------------------------- the intake, in one call ---

def _coach_seats(cur, season) -> dict:
    """The head coaches and coordinators **in place in `season`**, keyed the way a profile file's `seed_ref` names
    them: `{(team, name): coaches.id}` and `{(team, role, name): coordinators.id}`. A team abbreviation is
    upper-cased and stripped, as the reviewed files spell it."""
    window = (int(season), int(season))
    coaches, coordinators = {}, {}
    cur.execute('''SELECT c.id, c.coach_name, t.abbreviation
                   FROM coaches c JOIN coach_tenures ct ON ct.coach_id = c.id
                   JOIN teams t ON t.id = ct.team_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY c.id''', window)
    for cid, name, abbr in cur.fetchall():
        coaches.setdefault((str(abbr).strip().upper(), name), int(cid))
    cur.execute('''SELECT co.id, co.coordinator_name, t.abbreviation, ct.role
                   FROM coordinators co JOIN coordinator_tenures ct ON ct.coordinator_id = co.id
                   JOIN teams t ON t.id = ct.team_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY co.id''', window)
    for cid, name, abbr, role in cur.fetchall():
        coordinators.setdefault((str(abbr).strip().upper(), role, name), int(cid))
    return {'coaches': coaches, 'coordinators': coordinators}


def ensure_reviewed_coaches(cur, universe_id, season, *, docs=None) -> dict:
    """Initialize (or re-bind) the reviewed real coaches' `db-coach`/`db-coordinator` aliases.

    **An explicit operator helper, never an automatic step.** The producers do not call it: persona creation is
    kept strictly separate from relationship producer work (JR, 2026-11-29; audit-cp M-3046 MED-1), and the
    supported staff path is the reviewed intake (`tools/personality_inventory` staff → `preview --staff` → JR's
    review → `apply --review --expect-hash`, with an explicit `--dsn`). Any caller of this function is such an
    explicit setup step, in its own transaction; nothing in `run_tick` or the watcher calls it.

    It is the staff counterpart of `lifecycle_store.bind_db_players`: it reads the coaches and coordinators **in
    place in `season`**, matches each approved profile file's `seed_ref` to its row by team, role and name, and
    calls `lifecycle_store.initialize_person` with the file's own `person:coach:<source_person_id>` `real` receipt
    and the profile's reviewed values. Applied and idempotent: a person already created is re-bound (a no-op when
    the alias is already there), and a seat whose name does not resolve is reported and never guessed. Nothing is
    written without a registered universe; a refused write is reported, never raised, and the seat read sits in its
    own savepoint so a failure cannot leave the caller's transaction aborted.

    Returns `{status, universe_id, season, created, bound, already, unresolved, unresolved_keys, errors}`, where
    `status` is `applied`, `universe_not_registered`, `no_staff_rows`, or `no_reviewed_profiles`."""
    from personality import lifecycle_store as LS
    from personality.store import _savepoint

    registration = LS.get_universe(cur, universe_id) if universe_id else None
    report = {'status': 'applied', 'universe_id': str(universe_id) if universe_id else None,
              'season': int(season), 'created': 0, 'bound': 0, 'already': 0, 'unresolved': 0,
              'unresolved_keys': [], 'errors': []}
    if registration is None:
        return dict(report, status='universe_not_registered')
    cutoff = registration.get('cutoff') or {}
    start_season = int(cutoff.get('season') or season)
    with _savepoint(cur):
        seats = _coach_seats(cur, season)
    if not seats['coaches'] and not seats['coordinators']:
        return dict(report, status='no_staff_rows')
    reviewed = [d for d in (cp.load_profiles() if docs is None else docs) if _reviewed(d)]
    if not reviewed:
        return dict(report, status='no_reviewed_profiles')
    for doc in sorted(reviewed, key=lambda d: d.get('key', '')):
        seed_ref = doc.get('seed_ref') or {}
        team = str(seed_ref.get('team') or '').strip().upper()
        role, name = seed_ref.get('role'), seed_ref.get('name')
        row_id = namespace = None
        if team and role and name:
            if role == 'HC':
                row_id, namespace = seats['coaches'].get((team, name)), 'db-coach'
            else:
                row_id, namespace = seats['coordinators'].get((team, role, name)), 'db-coordinator'
        if row_id is None:
            report['unresolved'] += 1
            report['unresolved_keys'].append(coach_key(doc))
            continue
        try:
            got = LS.initialize_person(
                cur, universe_id, 'coach', staff_person_id(universe_id, coach_key(doc)), 'real', start_season,
                cutoff=cutoff, receipt=coach_receipt(doc, universe_id), profile=cp.core_initial_values(doc),
                aliases=[dict(namespace=namespace, external_id=str(row_id))])
        except (L.LifecycleError, L.StaleError) as error:   # a conflict is reported, never merged
            report['errors'].append(dict(key=coach_key(doc), error=str(error)[:300]))
            continue
        if got['created']:
            report['created'] += 1
        elif got['bound']:
            report['bound'] += 1
        else:
            report['already'] += 1
    return report
