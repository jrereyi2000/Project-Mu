# Project Mu: Combine Position Tryouts (CB → S) Plan

**Status:** built and on main (2026-12-14); all four units merged, including U4 which folds the tryout save edit into the COMBINE stage write. **The live first run rides on the next season or tuning run (JR, 2026-12-14)** — no standalone run is made for it.
**Builds on:** PROJECT_SPEC §3.3c (the draft class), §3.3g (scouting engine), [`DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md) §2.6/§2.7, [`DRAFT_CLASS_2027_FIT.md`](../reference/DRAFT_CLASS_2027_FIT.md) (the measurement that found this).

**Goal:** The imported draft class is a college-position class. In a real draft a slice of its corners are safeties in the
NFL, and nothing in Madden or Project Mu has ever modelled that. At the combine, the league asks those players to try
the other position: the event is recorded as a scouting event, the player's position and archetype change, his OVR and
projected slot move with them, and the class's position composition lands where a real draft's does.

**Delivers:**
- `engines/position_tryouts.py` — the projection rule (pure).
- `pipeline/scouting_tryouts.py` — the event write, the board move and the save edits.
- A combine-stage step, run once per class on the league-office walk.
- `tools/position_tryouts.py` — `plan` / `apply` / `report` for running it by hand on a scratch save.

**JR's answers (2026-12-14):**
- D1 **CB → S only** to start; other families later.
- D2 **League-wide**: every team's tryouts happen, not just JR's team's.
- D3 **The projected pick moves with the OVR** — the tryout is an evaluation change, and the board must show it.
- D4 **The combine stage is the home** — it is the stage Mu already walks, not a new one.
- D5 **Every class** runs the tryouts, not only a class whose composition is out of tolerance — the projection is about the player, and the composition gate is how it is checked.
- D6 **The tryout reaches the draft coverage** as a combine note; the event row is already readable by the writers.
- D7 **A scan that overwrites the position is corrected only when the event exists and disagrees**, never for a player Mu did not move.
- As built (U3 + U4): `league_office.step_combine_tryouts` records the events and moves the board **and** merges each moved prospect's `Position`/`PlayerType` into the stage's single writer document via `Plan.set_fields` (values from `save_tryouts.edits_for`/`writable_edits`), so the tryout is written in the COMBINE stage's one write. A refused archetype is logged and listed in `summary.combine_tryouts.refused`; a field already planned with a different value raises `CompositionError`. The `save_tryouts.apply`/`read_back` path remains for the manual tool (`tools.position_tryouts apply --save`).
- As built (U2): the combine **step** is 24 (`scouting_engine.step_for(week=27, stage=1)` — the engine's combine phase, not the league-state week 27); the event also moves `draft_prospects.ovr` and `scout_prospects.true_value`/`value_inputs`, because the board re-rank reads them; a tryout is distinguished from the engine's own COMBINE events by `from_position`/`to_position` in the payload.
- D8 **The save edit is accepted**: JR has made position/archetype changes to players before and Madden takes them (2026-12-14), so R1/R2/R6 are answered without a spike. The first `apply` on a clone still reads both fields back as a test.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | The 2027 class carries 56 CB and 36 S; real drafts carry 9.4% and 10.9% of a class. 13 corner→safety moves land it at 9.6% / 10.9%. | The whole composition gap is one family switch, on 13 players. |
| S2 | Safeties in the class weigh 202.2 lb and run 88.6; corners 190.3 and 90.9; safeties tackle +4 and hit +7. | The two positions separate on measurable profile, so a rule can find the candidates without guessing. |
| S3 | **Zero** of the 56 corners grade *higher* as a safety (`ovr_weights.predict_ovr` at `SS`/`FS`); most lose 1. | The switch is never a grade gain — it is "he cannot play the position he is listed at". It must be a scouting event, not an optimisation. |
| S4 | `scout_events` already exists with `kind` including **`COMBINE`** and a `payload JSONB`, keyed `(draft_season, step, prospect_key, kind, seq)` (`db/migrations/2026_12_12_scouting.sql:68`). | The tryout needs **no new table**: a `COMBINE` event with a payload carries from/to, both OVRs and the reason. |
| S5 | `pipeline/league_office.py:19-26` maps Madden's eight offseason stops, and league-state week **27 is COMBINE**, 28 PRO_DAY. | The step hangs on an existing stage, exactly as JR asked. |
| S6 | `engines/scouting_engine.py` has `_rerank` (board re-rank) and `board_rows`, and every class step is keyed on `(draft_season, step)`. | The board move reuses the existing re-rank rather than a new ordering. |
| S7 | `pipeline/madden_player_edit.py` holds `madden_archetype` / `TO_MADDEN_POSITION`; `pipeline/save_reader/save_writer.mjs` writes `Player.Position` and `PlayerType`. | The save edit is a field write the writer already supports. |
| S8 | `engines/ovr_weights.predict_ovr(doc, position, ratings)` needs the save's own position names, so a safety is graded at `SS` and `FS` and the better kept. | `S` is not a slot key; the engine must try both, as the fit tool must. |
| S9 | Nothing in `engines/` or `pipeline/` evaluates a position change (`grep` finds none). | This is a new subsystem, not a repair. |

## 1. Scope

**In:**
- A projection rule for corners whose measurable profile is outside the league's own corner distribution.
- A `COMBINE` scouting event per tryout, with the story text.
- `Position` + `PlayerType` written to the save once, at the combine stage, before the draft.
- The board move: Mu's board re-ranks by the new OVR, and Madden's board reflects it on the next scan because the save changed.
- A composition check after the move, and a report of every tryout.

**Out (non-goals):**
- Other families (T↔G, DE↔DT, OLB↔ILB, S→LB). The rule module is written to take a family, but only CB→S ships (D1).
- Any change to ratings. The archetype at the new position produces the OVR; a rating is never edited.
- Players already in the league. This acts on the coming class only.
- A post-draft or in-season switch (a real "he moved to safety in year three" story). Later.
- Deciding whether a *team* asked: the event records the team that most needs the position (D2).

## 2. Design

### 2.1 The rule (`engines/position_tryouts.py`, pure)

```python
PROFILE = {"speed_floor_pct": 0.10, "weight_floor_pct": 0.60, "ovr_cap_pct": 0.75}

def thresholds(rows, position="CB") -> dict      # from the class's own distribution
def grade_at(weights, position, ratings) -> int  # SS/FS for a safety, the position itself otherwise
def candidates(rows, weights, family="cb_s", thresholds=None) -> list[dict]
```

A corner is a candidate when he is **outside the corner profile on speed or weight** — below the class's 10th
percentile speed, or at/above its 60th percentile weight — **and** he is not already good there (OVR below the
class's 75th percentile at his position) **and** his zone coverage is not materially worse than his man coverage
(`zone >= man - 2`), which is what makes the move plausible rather than arbitrary. Thresholds are read from the class
it is applied to, never hardcoded; `thresholds()` returns them so a report can print what was used.

Each candidate carries `{name, prospect_key, pgid, from_position, to_position, ovr_before, ovr_after, reason,
score}` where `ovr_after` is `grade_at()` at the new position. Measured on the 2027 class with the defaults:
**13 candidates, CB 12.4% → 9.6%, S 8.0% → 10.9%** against real 9.4% / 10.9%.

### 2.2 The event (`pipeline/scouting_tryouts.py`)

`record(cur, draft_season, step, candidates, *, apply=False)` writes one `scout_events` row per tryout:

- `kind = 'COMBINE'`, `step` the class's combine step (`scouting_engine.step_for(week=27, stage=...)`);
- `payload = {"from_position", "to_position", "ovr_before", "ovr_after", "reason", "thresholds", "team_id"}`
  (`team_id` the team with the largest need at the destination, from `engines/gm_direction`'s slots);
- `headline`/`blurb` from a template ("`<Name>` worked out at safety at the combine" plus the measurable that
  triggered it), `text_source='TEMPLATE'`. No model call.

The row is the audit trail: the same tryout can be read back, printed, or reverted by name.

### 2.3 The board and the projected slot (D3)

After a tryout, `ovr_after` replaces the prospect's grade, and `scouting_engine._rerank` re-orders the board for that
class and step, so the projected slot moves with the evaluation. `draft_prospects.position` is updated to the new
position; `projected_pick` follows the re-rank where Mu owns it. Madden's own board follows on the next load, because
the save was written.

### 2.4 The save edit (D4)

`apply` builds the writer edits: `Position` and `PlayerType` (via `madden_player_edit`), one player per tryout, and
writes them through `pipeline/save_reader/save_writer.mjs` with a read-back of both fields. It runs **once**, at the
combine stage, before the DRAFT stage, and refuses to run twice for the same class (the `scout_events` rows are the
guard: a class whose combine events exist is done).

### 2.5 The stage hook

`pipeline/league_office.py` gains one call in its combine stage: after the stage's own work, `scouting_tryouts.run`
plans and applies the class's tryouts. It is idempotent, logs one line per tryout, and `--dry-run` prints the plan and
writes nothing. A class with no candidates logs "no combine tryouts" and writes nothing.

### 2.6 The tool

`python3 -m tools.position_tryouts plan|apply|report --draft-season N [--db DSN] [--dry-run] [--json]`:
`plan` prints the candidates and the composition before/after; `apply` writes the events and the save; `report` reads
the stored events back. `--dry-run` never writes.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | ~~Madden may reject a mid-offseason `Position` edit for a Draft-status player.~~ **Answered (JR, 2026-12-14): accepted — he has made edits like this before.** | The first `apply` on a clone reads both fields back. | The move is dropped for that class and the plan says so; the composition stays as imported. |
| R2 | `PlayerType` must be a legal archetype for the new position, or the game misreads the player. **Confirmed as the rule to enforce (JR's prior edits carried it).** | The read-back checks `PlayerType` against `ovr_weights.slots["SS"]`/`["FS"]`. | Refuse the write for that player and report it. |
| R3 | The thresholds are fitted on one class. | `plan` prints the thresholds and the distribution they came from; the 2028 and 2029 classes are run as a check. | Thresholds become a stored constant JR tunes, like the shape gate's. |
| R4 | 13 moves at −1 OVR each shift the class level by ~0.03, so the level gate is untouched — but a bad rule could move a top player. | The `ovr_cap_pct` floor and a per-class cap on moves (`MAX_MOVES`, default 20). | The cap stops a runaway rule. |
| R5 | The board re-rank could disagree with the captured `projected_pick`. | `plan` prints both orders for the moved players. | Mu's board order wins (it already does for scouting), and the difference is reported. |
| R6 | A later Madden board scan could overwrite the new position with the old one. **Answered (JR, 2026-12-14): edits persist.** | The first live scan after `apply` is read back. | The event's position is re-applied on the next load, or the move is made permanent at DRAFT. |

**Spike: answered** (JR, 2026-12-14) — he has made position/archetype edits to players before and Madden accepts them, so
R1/R2/R6 are not gated on a separate run. The first `apply` on a `CAREER-TUNE-*` clone still reads `Position` and
`PlayerType` back through `pc_save_reader` as an ordinary test, and the first live board scan is read once.

## 4. Tests (synthetic, no live DB)

- `tests/test_position_tryouts.py` — thresholds come from the class's own distribution; a slow corner is a candidate; a fast one is not; a good corner is not (`ovr_cap_pct`); a man-heavy corner is not (`zone >= man - 2`); `grade_at` tries `SS` and `FS` and keeps the better; `candidates` on the 2027 fixture yields the 13 measured names; the composition lands in tolerance.
- `tests/test_scouting_tryouts.py` — one `COMBINE` event per candidate with the payload fields; the headline names the measurable; a second run on the same class writes nothing; `--dry-run` writes neither events nor save edits; the board re-rank moves the projected slot of a moved player.
- `tests/test_league_office_tryouts.py` — the combine stage calls the step once; a class with no candidates logs and writes nothing; the step is refused before the combine and after the draft.

Run with `pytest -m "not integration" tests/test_position_tryouts.py tests/test_scouting_tryouts.py tests/test_league_office_tryouts.py`.

## 5. Work breakdown

Shared files (orchestrator only): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: The projection rule

- **Owns:** `engines/position_tryouts.py` (new), `tests/test_position_tryouts.py` (new)
- **Reads:** `engines/ovr_weights.py` (`predict_ovr`), `engines/draft_class_shape.py` (the composition constants), `docs/reference/DRAFT_CLASS_2027_FIT.md`
- **Depends on:** none
- **Done when:** `candidates()` returns the 13 measured players from a 2027 fixture, with their OVRs before and after.
- **Verify:** `pytest -m "not integration" tests/test_position_tryouts.py` green.

### U2: The event and the board

- **Owns:** `pipeline/scouting_tryouts.py` (new), `tests/test_scouting_tryouts.py` (new)
- **Reads:** `db/migrations/2026_12_12_scouting.sql` (`scout_events`), `engines/scouting_engine.py` (`_rerank`, `board_rows`, `step_for`), `pipeline/draft_board.py`
- **Depends on:** U1
- **Done when:** a run on a fixture writes one `COMBINE` event per candidate, re-ranks the board, and is idempotent.
- **Verify:** `pytest -m "not integration" tests/test_scouting_tryouts.py` green.

### U3: The save edit and the stage hook

- **Owns:** `pipeline/save_tryouts.py` (new), `pipeline/league_office.py`, `tools/position_tryouts.py` (new), `tests/test_league_office_tryouts.py` (new)
- **Reads:** `pipeline/save_reader/save_writer.mjs`, `pipeline/madden_player_edit.py`, `pipeline/league_office.py:19` (the stage map)
- **Depends on:** U2
- **Done when:** the combine stage runs the step once; the save edits for the moved players read back; the CLI's `plan`/`apply`/`report` work and `--dry-run` writes nothing.
- **Verify:** `pytest -m "not integration" tests/test_league_office_tryouts.py` green; `python3 -m tools.position_tryouts --help` exits 0.

## 6. Waves

| Wave | Units | Needs merged first | Why |
|---|---|---|---|
| 1 | U1 | — | The rule is pure and decides everything else. |
| 2 | U2 | U1 | Uses the candidate shape. |
| 3 | U3 | U2 | Writes the save and hooks the stage. |

**File ownership check:**

| File | Unit |
|---|---|
| `engines/position_tryouts.py` | U1 |
| `tests/test_position_tryouts.py` | U1 |
| `pipeline/scouting_tryouts.py` | U2 |
| `tests/test_scouting_tryouts.py` | U2 |
| `pipeline/save_tryouts.py` | U3 |
| `pipeline/league_office.py` | U3 |
| `tools/position_tryouts.py` | U3 |
| `tests/test_league_office_tryouts.py` | U3 |

## 7. Spec changes when built

- §3.3g: a `COMBINE` tryout event kind, its payload, and that it moves the board.
- §2.6 (league office): the combine stage gains the tryout step.
- §3.3c: `draft_prospects.position` may change after the combine, recorded by the event.
- Repository Layout: `engines/position_tryouts.py`, `pipeline/scouting_tryouts.py`, `pipeline/save_tryouts.py`, `tools/position_tryouts.py`, and the three test files.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Do the 13 tryouts happen for *every* class, or only when the composition is out of tolerance? | **Answered (JR, 2026-12-14): every class** (D5). |
| Q2 | Should a moved player's story reach the newsroom (a combine note in the draft coverage)? | **Answered: yes** (D6). |
| Q3 | If Madden's board scan overwrites the new position, re-apply on every load or once at DRAFT? | **Answered: re-apply only when the event exists and disagrees** (D7). |


## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | u1-tryout-rule | /home/jrereyi/mu-worktrees/u1-tryout-rule | merged | 9889b092 |
| U2 | 2 | u2-tryout-events | /home/jrereyi/mu-worktrees/u2-tryout-events | merged | db55f282 |
| U3 | 3 | u3-tryout-save | /home/jrereyi/mu-worktrees/u3-tryout-save | merged | d0dd1a31 |
| U4 | 4 | u4-tryout-save-in-stage | /home/jrereyi/mu-worktrees/u4-tryout-save-in-stage | merged | fdbdace5 |
