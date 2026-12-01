# Project Mu: player identity for arrivals after the universe anchor Plan

**Status:** built and on main (2026-11-30).
**As built:** §2.1's premise that `validate_inventory` "currently receives `existing`" was not true of the code — the CLI passed `--existing` only to `plan_lifecycle`. U1 added the keyword-only `existing=None` parameter and U3 wired `cmd_preview` to pass it, with `None` meaning *unknown state* so no existing caller changes behaviour. §2.3's hook applies the standing `class:<season+1>` receipt too (at the draft cutoff the class is still `Draft`, so "the same hook covers the class" is honoured literally), and binds `db-player` in the same transaction (`lifecycle_store.bind_db_players`) so the newcomers' relationship envelopes resolve. **M-3188 (audit-cp, 2026-11-30) corrected four deviations.** (1) The hook is **opt-in** again (`MU_PERSONALITY_ARRIVALS=1`/`true`/`on`/`yes`; unset and `0`/`off`/`false`/`no` in any case disable it) as R5 said, not on by default (H2). (2) It requires an anchored starting roster — at least one player person in the universe — and returns `no_anchor_roster` for a staff-only universe instead of labelling a franchise `arrival:<year>` (H2). (3) A single SQL pre-check (snapshot pgids with no open `save-pgid` binding and no `player_seasons` history before the cutoff season, so a backlog pgid is not counted — M-3230 N3) returns before `export_state`/`plan_lifecycle` when nothing is new, and the seen-before lookup sets are built once per inventory, so a no-op ingest no longer pays the 18 s full pass (M1); a pre-check that cannot run falls back to the full pass instead of skipping. (4) `OFFSEASON_START` maps to `resign` week 24 (the staff stop runs before re-sign, free agency and the draft) and `PRESEASON`/`CUTDOWN` take the snapshot's calendar year and the hook's own chronological order (PRESEASON 31 before CUTDOWN 32 via `ARRIVAL_NEW_YEAR_SEQUENCES`, since `league_office_runs.week` stores them the other way round; M-3230 N2), so a binding is never dated `post_draft` and `bind_db_players` no longer refuses the whole hook at DRAFT/UDFA/PRESEASON/CUTDOWN (H3). R2 is now enforced: a newcomer whose `player_seasons.min(season)` predates the cutoff season stays `pending/arrival_before_cutoff` for the reviewed back-allocation instead of being keyed to the wrong season for life (M3); the hook's connection carries `connect_timeout=5`; and `personality_inventory arrivals` reports identified (`save-pgid`), resolvable (`db-player`) and unrostered newcomers separately (M2). R3's per-manifest review receipt is unchanged and still with JR (H1, out of scope). **`bind_db_players` binds every loaded player whose pgid has an open `save-pgid` binding** (768 on p5_shadow, the 389 `class:2027` people included), not only the people a batch created. **M-3212 (JR, 2026-11-30) closed H1 on option (a).** The hook no longer writes a receipt naming a person: its classification receipts and its batch review receipt carry `reviewer: standing-rule:PLAYER_IDENTITY_ARRIVALS`, `approved_by: JR` and `approval_ref: M-3164 D1–D4`, and `validate_review` accepts that rule only for `arrival:`/`class:` scopes — a `roster:`, `person:`, `staff:`, `batch:` (revert) or class-entry review is refused, while a personal `JR` receipt from the reviewed CLI path validates exactly as before. R2's rule is what keeps the backlog off the automatic path: a newcomer whose first season predates the cutoff is `pending/arrival_before_cutoff`, and one whose first appearance is the cutoff season is an arrival at that cutoff and is covered, so no offset was needed.
**Builds on:** PROJECT_SPEC §7.11 (personality core and lifecycle), [`PERSONALITY_DRAFT_INTEGRATION_PLAN.md`](../done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md) (the layout inventory this extends), `CLOSE_OUT_CHECKLIST` P5-03.

**Goal:** every player who joins the league after the universe is anchored gets a persona identity, automatically, so `profiles` coverage stays at 100% in every season instead of only the season the universe was registered in. Today the only moment a newcomer can be given an identity is a narrow window while he is still `status = 'Draft'`, and nothing in the season loop looks during it: the 2026 anchor caught that season's class by luck, the 2027 class (379 players) was missed entirely, and P5-03 cannot evidence its "100% coverage" claim because of it.

**Delivers:**
- `personality/lifecycle.py`: an **arrival** allocation branch (`arrival:<season>` scope, `roster_person_id` keyed by the season the player first appears) for a pgid the universe has never seen, and the existing `class:<draft_season>` branch allowed at any cutoff
- a **standing classification receipt** at `arrival:<season>` and `class:<season>` so the rule is reviewed once, not per season
- `pipeline/watch_save.py`: `bootstrap_new_people(...)`, an ingest hook beside `bootstrap_new_players`, that allocates identities for newcomers and records the batch
- `python -m tools.personality_inventory arrivals` — a CLI that lists every rostered player the universe has no identity for, by first season (the measurement P5-03 needs)

**JR's answers (2026-11-30):**
- D1 — automate the inventory at the **draft cutoff** (yes).
- D2 — the 379 already-missed 2027 arrivals get a **back-allocation rule** (yes), not a measured exclusion.
- D3 — the arrival rule covers a newcomer **whether or not he is rostered**: identity is allocated at first appearance in the snapshot, because the next ingest may sign him and a season of missed identity is the defect being fixed.
- D4 — the standing receipt is scoped **per season** (`arrival:2027`, `arrival:2028`, …), written the first time that season's arrivals appear, so each season can be audited on its own.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `personality/lifecycle.py:381-392`: `if status == 'Draft'` → `class:<draft_season>`; `elif at_start` → `roster:<season>`; `else` → `status='pending', reason='resolve_by_alias'` | The class branch already works at any cutoff. **Only the roster branch is anchor-gated**, and a player who is no longer `Draft` can never allocate. This is the bug. |
| S2 | `personality/lifecycle.py:404-410` comment: *"Later checkpoints never allocate roster identities: they resolve by verified alias (handoff)"* | The intent was to stop re-keying people who already have an identity, not to refuse new ones. The rule has to distinguish "seen before" from "never seen". |
| S3 | `personality/lifecycle.py:157-159` `roster_person_id(universe_id, season, pgid)`; `:162` `prospect_person_id(draft_season, pgid)` | A season in the key means allocating at 2027 for a player who already has a 2026 identity would mint a second id and split his history. The arrival rule must fire only for pgids with no identity in the universe. |
| S4 | `personality/lifecycle.py:35` `PHASES = ('league_start','preseason','regular_season','playoffs','resign','free_agency','draft','post_draft')` | The "draft cutoff" JR asked for already exists in the cutoff vocabulary; no new phase is needed. |
| S5 | `personality/lifecycle.py:247-256` `_receipts(classifications)` and `:257-266` `_classify(by_scope, scopes)`; receipts carry `scope`, `origin`, `reviewer`, `reviewed_at`, `effective_at`, `source_ref`, `source_sha256` | A standing receipt is a data change, not a code change: `arrival:<season>` and `class:<season>` scopes with `reviewer: JR` and a reason that covers every year. |
| S6 | `pipeline/load_save.py:49-50` and `pipeline/load_capture.py:1731-1740`: identities are applied only through `--personality-manifest PATH --personality-review PATH` at a load; `tools/personality_inventory.py` is the CLI that produces them | Nothing schedules it. This is the half of the bug that no allocation rule can fix. |
| S7 | `pipeline/watch_save.py:1738-1766` `bootstrap_new_players` — the ingest hook that gave drafted rookies neutral *progression* state, for exactly this class of problem ("before this hook a drafted rookie failed the whole first regular week") | The precedent to copy: an ingest-time hook, idempotent, eligibility decided by the database ("no row yet"), never fatal. |
| S8 | `pipeline/watch_save.py:1484` calls `bootstrap_new_players` from the ingest; `pipeline/league_office_personality.py:178-179` only **reads** the universe (`universe_for_league`) | The identity hook belongs beside S8's call, inside the ingest, where it sees the snapshot and the load report. |
| S9 | Measured on PC-2, 2026-11-30: 3,236 profiles (all `origin: generated`), 2026 rostered 1,816 / profiled 1,592, 2027 rostered 2,088 / profiled 1,498; a 2027-cutoff preview returns 379 `pending`, every one `resolve_by_alias`, all `years_of_experience = 0` in 2027 | The gap is 379 people who arrived in 2027 (227 drafted + 152 UFA/UDFA). Their `Draft` window has closed, so only a back-allocation rule can reach them. |
| S10 | `tests/`: `test_personality_cli.py`, `test_personality_bind_players_pg.py`, `test_league_office_personality.py`; the inventory CLI is `tools/personality_inventory.py` | Tests for this change are offline and synthetic, like the existing personality tests. |

## 1. Scope

**In:**
- An **arrival** rule: a pgid the universe has never seen gets `roster_person_id(universe, <season first seen>, pgid)` under the scope `arrival:<season>`, at **any** cutoff at or after the anchor.
- The **class** rule already in S1 stays, and is documented as available at any cutoff.
- A **standing receipt** (`arrival:2027`, `arrival:2028`, … generated by one reviewed rule) so a new season needs no new JR review.
- `bootstrap_new_people(...)` in the ingest: allocate + apply for newcomers, idempotent, bounded, never fatal, receipted.
- The **back-allocation run** for the 379 measured arrivals, using the same code path (a second `apply` at the 2027 cutoff).
- `tools/personality_inventory arrivals`: list un-identified rostered players by first season — the P5-03 coverage measurement.

**Out (non-goals):**
- Re-keying or splitting existing identities. Anyone with an identity keeps it (S3).
- Changing how a *draft class* is captured (the `Draft` status window from S1 stays the primary route).
- Identities for staff, owners or scouts — `staff:scout` already has its receipt.
- Rescoring P5-03 or editing the checklist; the report and the row are JR's call after the measurement exists.

## 2. Design

### 2.1 The arrival rule (`personality/lifecycle.py`)

`validate_inventory` currently receives `existing` (the `export` of the universe) as `--existing`. A person is **new** when no `existing` person carries his `save-pgid:1` alias and no `persona_core_aliases` row exists for it in the database. For a new person:

```python
if status == 'Draft':                       # unchanged: any cutoff
    scopes = [f'class:{draft_season}', f'person:player:{spid}']
elif at_start:                              # unchanged: the anchor roster
    scopes = [f'roster:{season}', f'person:player:{spid}']
elif seen_before is False:                  # NEW: the arrival branch
    spid = roster_person_id(universe['universe_id'], season, pgid)
    scopes = [f'arrival:{season}', f'person:player:{spid}']
else:                                       # unchanged: a known person under a new pgid
    people.append(_person(..., status='pending', reason='resolve_by_alias', resolve=pgid_alias))
```

`seen_before` is computed once per person from `existing` + the alias table, so the alias path keeps its "handoff" meaning: it is only for a pgid that *might* be an existing person, never for a first appearance.

The identity key embeds the season of first appearance, so a player who arrives in 2027 keeps `roster_person_id(universe, 2027, pgid)` for life; a later season never re-keys him because he is `seen_before` by then.

### 2.2 The standing receipt

One reviewed receipt per scope family, written by JR's approval of this plan and carried in the manifest's `classifications` (shape as amended by M-3212: the reviewer is the rule, not a person):

```json
{"scope": "arrival:2027", "origin": "generated", "reviewer": "standing-rule:PLAYER_IDENTITY_ARRIVALS",
 "approved_by": "JR", "approval_ref": "M-3164 D1–D4", "reviewed_at": "2026-11-30",
 "effective_at": "2026-11-30", "reason": "every player who joins the tuned league after the 2026 anchor is a generated identity…",
 "source_ref": "the ingest snapshot whose players[] carry this season's newcomers", "source_sha256": "<snapshot sha>"}
```

`source_sha256` is per run (the snapshot the arrivals were read from), while `reason`/`reviewer` are standing. The hook writes the receipt into the manifest it applies, so the applied batch records exactly which run classified whom.

### 2.3 The ingest hook (`pipeline/watch_save.py`)

```python
def bootstrap_new_people(dsn, snapshot, *, season, cutoff, log_fn=log) -> dict:
    """Allocate a persona identity for every player the universe has never seen (JR 2026-11-30)."""
```

- Runs **after** the load and the persona step, beside `bootstrap_new_players` (S8), and only when the database has a registered universe for the league.
- Eligibility is the database's, like S7: no `persona_core_aliases` row for the player's `save-pgid:1` alias — not "the ids this load created".
- Builds the inventory in-process (`validate_inventory(..., existing=export_state)`) and applies it through `lifecycle_store.import_identities` with the standing receipt, so no manifest file is written in the hot path.
- **Bounded and quiet**: at most one apply per ingest; a failure is a warning and the next ingest retries; nothing about it can fail the week.
- Receipt on the ingest: `personality_identities: {applied: true, batch_id, initialised: n, scopes: [...], hash}`.

At the **draft cutoff** (S4) the class is still `Draft`, so the same hook covers the class through the existing branch and the arrival branch stays for UDFA and late signings. Both are automatic; the draft cutoff is where the class route lands first.

### 2.4 The measurement CLI (`tools/personality_inventory.py arrivals`)

```bash
python -m tools.personality_inventory arrivals --dsn DSN --universe ID [--season S] [--out report.json]
```

Prints, per season: rostered players (`player_seasons.team_id is not null`), how many resolve to a persona through any alias, how many do not, and the ids of the missing. This is the query P5-03 needs and the only durable evidence of the ≤100% claim.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | A pgid reused by Madden for a different person would silently join two people | Count `duplicate_pgid` issues per season in the arrivals report (S1 already quarantines them) | Keep the quarantine; the arrival branch inherits it and refuses |
| R2 | An arrival allocated at the wrong season would carry the wrong key for life | The arrivals report prints first season per pgid; the 2027 back-allocation is checked against `player_seasons.min(season)` before applying | Apply at the measured season only; a mismatch is a refusal, not a guess |
| R3 | The back-allocation changes identity rows on a database that already has 135k+ producer events | Dry run first (`--dry-run`), then compare event counts and `persona_core_profiles` before/after | Roll back with `personality_inventory revert --batch …` |
| R4 | A standing receipt could be read as blanket approval of *any* future identity | The receipt is scoped `arrival:<season>` and names the snapshot hash it was applied against | A season with no receipt refuses, exactly as today |
| R5 | The ingest hook adds work to every week | Time one ingest on `madden_tune_p5_shadow` before/after; the hook runs only when the arrivals query is non-empty | Gate it behind `MU_PERSONALITY_ARRIVALS=1` until measured, then default on |

**Spike first:** none. R3's dry run and R5's timing are both part of U2/U3 verification, not a separate spike.

## 4. Tests (synthetic, no live DB)

- `tests/test_personality_lifecycle_arrivals.py` → a newcomer with no alias allocates under `arrival:<season>`; a known person under a new pgid still goes `pending/resolve_by_alias`; a `Draft` player still allocates under `class:<season>` at a non-anchor cutoff; an anchor-cutoff run is unchanged; a duplicate pgid is still quarantined.
- `tests/test_personality_inventory_arrivals.py` → the CLI reports rostered/profiled/missing per season from a fixture, and exits non-zero when the universe is unknown.
- `tests/test_watch_save_personality_arrivals.py` → the hook applies once, is idempotent on a second ingest, warns instead of failing when the apply raises, and does nothing when the database has no universe.

Run with `pytest -m "not integration" tests/test_personality_lifecycle_arrivals.py tests/test_personality_inventory_arrivals.py tests/test_watch_save_personality_arrivals.py`.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: the arrival rule

- **Owns:** `personality/lifecycle.py`, `tests/test_personality_lifecycle_arrivals.py` (new)
- **Reads:** `personality/lifecycle_store.py`, `tools/personality_inventory.py`
- **Depends on:** none
- **Done when:** `validate_inventory` allocates `arrival:<season>` for a never-seen pgid at a non-anchor cutoff, `class:<season>` still works there, a known person is still `resolve_by_alias`, and the anchor path is byte-identical to today.
- **Verify:** `pytest -m "not integration" tests/test_personality_lifecycle_arrivals.py` → all pass; `pytest -m "not integration" tests/test_personality_cli.py tests/test_personality_bind_players_pg.py` → unchanged.

### U2: the ingest hook

- **Owns:** `pipeline/watch_save.py`, `tests/test_watch_save_personality_arrivals.py` (new)
- **Reads:** `pipeline/load_save.py`, `personality/lifecycle_store.py`, U1's branch
- **Depends on:** U1
- **Done when:** `bootstrap_new_people` allocates for newcomers after a load, records `personality_identities` on the ingest, is a no-op on a second ingest with the same snapshot, warns and continues when the apply raises, and does nothing when the league has no universe.
- **Verify:** `pytest -m "not integration" tests/test_watch_save_personality_arrivals.py` → all pass; `python3 -m pipeline.watch_save --help` unchanged.

### U3: the measurement CLI

- **Owns:** `tools/personality_inventory.py`, `tests/test_personality_inventory_arrivals.py` (new)
- **Reads:** `personality/lifecycle.py`, `personality/lifecycle_store.py`
- **Depends on:** none (it reads the database, not U1's branch)
- **Done when:** `arrivals` prints per-season rostered/profiled/missing with the missing ids, takes `--season` and `--out`, refuses an unknown universe, and never writes.
- **Verify:** `python3 -m tools.personality_inventory --help` lists `arrivals`; `pytest -m "not integration" tests/test_personality_inventory_arrivals.py` → all pass.

**Waves:** wave 1 = U1 + U3 (disjoint, no shared file); wave 2 = U2 (needs U1). The back-allocation run for the 379 is operational after wave 2 and is not a unit: it is `personality_inventory preview` at the 2027 cutoff with the standing receipt, JR reviews the manifest hash, then `apply --dry-run` and `apply`. P5-03's report is written from U3's output by the orchestrator, not by a unit.

## 6. File ownership check

| Path | Unit |
|---|---|
| `personality/lifecycle.py` | U1 |
| `pipeline/watch_save.py` | U2 |
| `tools/personality_inventory.py` | U3 |
| `tests/test_personality_lifecycle_arrivals.py` | U1 |
| `tests/test_watch_save_personality_arrivals.py` | U2 |
| `tests/test_personality_inventory_arrivals.py` | U3 |

No path appears twice.

## 7. Spec and layout changes (orchestrator)

- `PROJECT_SPEC.md` §7.11: the lifecycle allocation rules gain the **arrival** branch and the standing receipt; `roster_person_id` is documented as keyed by the season of first appearance.
- `PROJECT_SPEC.md` §2.x pipeline section: `watch_save`'s personality step list gains `bootstrap_new_people` beside `bootstrap_new_players`.
- Repository Layout: `tests/test_personality_lifecycle_arrivals.py`, `tests/test_personality_inventory_arrivals.py`, `tests/test_watch_save_personality_arrivals.py`, and the `arrivals` subcommand on `tools/personality_inventory.py`.
- `docs/reference/P5_REPORT_READINESS.md` row 3: the coverage query it says does not exist now does (`arrivals`).

## 8. Open questions

Both were answered by JR with the recommendations: D3 (cover unrostered newcomers) and D4 (per-season receipts). No open questions remain.

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | `identity-u1` | `/home/jrereyi/.local/share/opencode/worktree/404d9f/identity-u1` | merged | `5395a344` |
| U3 | 1 | `identity-u3` | `/home/jrereyi/.local/share/opencode/worktree/404d9f/identity-u3` | merged | `a2720f4e` |
| U2 | 2 | `identity-u2` | `/home/jrereyi/.local/share/opencode/worktree/404d9f/identity-u2` | merged | `01aa216f` |

