# Project Mu: Player Progression Plan

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** implemented (2026-10-31 plan, kept for the record).


**Status (2026-10-31):** revised evidence/calendar, fractional development/band policy, receipt-driven permanent-state ledger, offseason reconciliation and save/form/drift adapters are implemented. Scratch event/receipt tests and temporary real-save write/readback cover no-double-pay, form separation, playoff-run review and retries. Shared public/private explanations and applied-only in-season writer access are implemented. U13 must consume the proposal/receipt contract below before live activation. Personality effects and independent gameplay ability assignment remain deferred; the new rates, opportunity thresholds and label mapping are calibration candidates.
**Accepted revision (JR, 2026-10-31):** the calendar, form, band-review and dev-label rules below supersede the older offseason-only and two-season breakthrough rules. Pure policy and receipt adapters implement the revision; live scheduling/application and tuning acceptance are separate gates.

**Comes after:** the PC migration ([`PC_MIGRATION_PLAN.md`](../done/PC_MIGRATION_PLAN.md)). It needs the save reader, the save writer and the OVR weights from §4–§5 there.  
**2026-10-29: the teleport is dropped for a fresh 2034 PC franchise, and Mu's 2026–2036 history is discarded** ([`PC_MIGRATION_PLAN.md`](../done/PC_MIGRATION_PLAN.md), decision at the top; obsolete code in [`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md) §3b). References to "teleport time" and the teleporter's edits below now mean the fresh league's first offseason and the save writer. The backtest on the 2035→2036 offseason stays on `madden_2036`; recalibrate on the new league. `engines/progression.py` now uses `pipeline/madden_player_edit.py` rather than importing `pipeline/teleport.py` (ledger §3b decoupling completed).
**Companions:** [`MMC_MOD_SURVEY.md`](../MMC_MOD_SURVEY.md) (the community progression tools), V2.13 (personalities) and V2.14 (this plan's summary) of the migration plan. [`LEAGUE_OFFICE_PLAN.md`](../done/LEAGUE_OFFICE_PLAN.md) uses the same personality traits for free agency, contracts and depth charts, and its coach-set depth charts feed the playing-time term here.

Turn off Madden's own player progression on the PC. Project Mu then decides how every player's ratings change and writes the result into the save. Progression becomes something the universe can explain: every rating change has causes the newsroom can report. Later, player and coach personalities become some of those causes.

Timings and counts below are estimates until checked on the PC.

---

## 1. Why

Today Madden decides progression and Project Mu only records it. `engines/dev_quality.py` and the aging fit in `engines/trade_value.py` measure changes after the fact, and writers can say *that* a player improved but never *why*. On the PC, Project Mu can write ratings (the teleporter already does), so it can own progression:

* **Stories with causes.** A breakout has a reason (a new position coach, a full season of snaps, a player who lives in the film room), and so does a decline (age, a knee injury, a big contract and no hunger left). Writers, the Agent Wire, press conferences (V2.2) and storylines (V2.12) draw on the same causes.
* **Scouting means something over a career.** Each prospect's hidden true value `V` (spec §2.18) can set his ceiling, so a scouting miss plays out over years instead of only on draft night.
* **Front offices and coaches matter causally.** `dev_quality` and `fo_quality` stop being only measurements of Madden's dice. Hiring a coach known for developing quarterbacks becomes a real decision for the GM agents and the coaching carousel.
* **Personalities have consequences.** Personas (V2.13) do more than set a tone of voice: they move the numbers, within limits the engine sets.

The ground rule from V2.0 holds: **numbers stay deterministic.** The engine decides every rating change from stored inputs and a seed. Language models write about the changes and the personalities and never decide them.

---

## 2. What the save offers (checked on `CAREER-GIANTS-AUTOSAVE`, 2026-10-28)

| Where | What | Use |
|---|---|---|
| `LeagueSetting` → four slider records (checked 2026-10-30 on `CAREER-GIANTS-AUTOSAVE` and `CAREER-2026SB`) | The league's progression and regression sliders, league-wide (not user vs CPU). Schema 620 doesn't decode `LeagueSetting`'s field names, so they are matched by the schema's attribute order and the values: `Field_165` progression by age (`int[]` row 0, 16 values), `Field_166` progression by position (`ProgressionXPSlider` row 0), `Field_167` regression by age (`int[]` row 1, 10 age bands), `Field_168` regression by position (`ProgressionXPSlider` row 1). `CAREER-2026SB` has all four at the default 100. `CAREER-GIANTS-AUTOSAVE` has progression at 0 (LS 100), regression by position at 70 (K and P 50, LS 100) and regression by age ramping 50 → 110. Regression's 50 matches the in-game floor: the menu won't go below 50 (JR, 2026-10-30), but the save holds plain integers | Writer step: progression by position and by age to 0; regression by position and by age to 0 if Madden honours it (phase A (8)), else the 50 floor. `LeagueSetting.IsDevTraitRegressionEnabled` (schema default on) off, so Madden never lowers a dev trait (Project Mu owns them, phase H) |
| `Player.ExperiencePoints`, `SkillPoints` | XP banked and unspent skill points (almost all 0) | Clear both in the writer step so no player can spend points |
| `Player.RegressionPoints` | 0 for all 3,086 players in the sample (mid-season) | Probably filled at the season rollover. Shows when Madden regresses players |
| `Player.TraitDevelopment` | Normal / Star / Superstar / XFactor (prospects: `College_*`, the same stored values) | Dev trait. Project Mu changes it as part of progression |
| `Player.Focus` | `LoveOfTheGame` 1,374, `Winning` 650, `Financial` 638, `PersonalAccolades` 424 | Madden's own motivation field. A starting value for one personality trait (§6) |
| `HistoryEntry` and the `HistoryManager_*Regression*` / `*DevelopmentTrait*` reactions | Madden's log of progression, regression and dev changes | Read once on the PC to see what Madden changes and when, then use as the check that it changed nothing |
| `FranchiseServer_PlayerProgressionFlow`, `ProgressionPackagesFlow`, `RetirementFlow`, `FocusTraining` | Madden's progression, package, retirement and weekly-training systems | Turned off or overwritten (§3) |
| `Player.Original*Rating` (56 fields) | Each player's ratings when he entered the league: current minus original grows with `YearsPro` (+1.2 average for rookies, +10 at 5–7 years) | Calibration of the rating groups (§5.4). Not a second rating layer, so it can't hold form (§5.11) |
| `Player.PT_*` (94 flags, 59 in use) | Madden's behaviour traits: `PT_HAPPYFEET` 32, `PT_SEEINGGHOSTS` 35, `PT_PARANOID` 14, `PT_PANICBUTTON` 31, `PT_DISCIPLINED` 805, `PT_UNDISCIPLINED` 386, `PT_SHOWBOAT` 413, `PT_COVERBALL` 296, `PT_BIGHITTER` 120, … | Gained and lost through progression (§5.12); starting points for some personality traits (§6) |
| `Player.ConfidenceRating` and the morale tables (`MoraleManager`, `MoraleUpdateEvent` with `PlayerMoraleAward`/`TeamMoraleAward`, `MoraleManager_PreSeasonStart_Reaction`, `PlayerGoalsEval_MoraleUpdateReaction`) | Madden's morale, most likely stored per player as `ConfidenceRating`: 26–99; 1,898 players at 50 (the default), 209 at 90+ (mean OVR 84 against 72 for the league). Updated by Madden from events and player goals; the tuning (`MoraleManager.MoraleTuning`) points outside the save, so it can't be edited | Madden's morale logic is replaced by Project Mu's form (§5.11) |
| `Player.InjuryRating`, `ToughnessRating`, `InjuryType`, `InjurySeverity`, `WasPreviouslyInjured` | Injury proneness, toughness, current injury (e.g. `KneeACLCompleteTear` 10), history flag | Starting point for durability (§5.8); which injuries can do lasting damage |

EA's help pages say regression can't be fully turned off, only offset by earning XP, and that it mostly happens in the offseason. So setting XP to 0 isn't enough: Madden's offseason regression has to be overwritten.

---

## 3. Turning off Madden's progression

Two layers. The second makes the first a safety net.

1. **Stop XP and shrink regression.** The writer sets the progression sliders to 0 and the regression sliders to 0 (or the 50 floor if Madden won't take 0), and turns `IsDevTraitRegressionEnabled` off (§2, `LeagueSetting`). The in-game sliders can only take progression to 0; regression stops at 50 and clears `ExperiencePoints` and `SkillPoints`. *Sabos Franchise Mod* (XP disabled, regression reworked, fewer retirements) is the community route to the same result and is worth installing anyway. Its regression rework doesn't matter once step 2 runs.
2. **Overwrite what Madden still changes.** Before the stage where Madden ages and regresses players, read and keep a snapshot. After that stage, write every player's ratings as Project Mu decides them, starting from the snapshot and not from Madden's regressed values. The same comparison with the snapshot, run each week, catches anything else Madden changes (weekly training, abilities).

**Editing needs the franchise closed.** Every franchise tool says to save and quit to the main menu before editing. In-season writes (§5.3) therefore happen while Madden is closed, and they fit the nightly GPU queue's window (migration plan §7.8).

### Why not a community progression tool

| Tool | What it does | Why not as the long-term answer |
|---|---|---|
| **MFT Progression Tool** (Sinthros) | Progression from MyFranchise Tool; needs XP off | A player's path is tied to the save file's name, and a Presentation ID change re-rolls it, so it clashes with the teleporter and the commentary-ID fix. A closed box: Project Mu sees only the results |
| **Madden Trainer** (Buhbooh) | Weekly-training progression in place of XP (XP sliders at 0) | Also a closed box. Runs alongside Madden's own systems, which are being turned off |
| **Sabos Franchise Mod** | XP off, regression reworked, fewer retirements | Keep for XP off and retirements. Its regression is overwritten by §5 |

A tool remains the fallback for the first PC season (§8, phase B) if the engine isn't ready by the 2037 offseason.

---

## 4. Inputs Project Mu already has

| Input | Source | Role |
|---|---|---|
| OVR, age, position, archetype, dev trait | `player_seasons`; on the PC `pipeline/load_save.py` | The state being changed |
| Age curve by position group | `trade_value.py` aging fit (age bands ≤23 … 34+, shrunk toward a generic +1.5 … −3.0) | Starting age term |
| Expected change by age, OVR band, dev, rookie | `dev_quality.py` ridge fit | Calibration target for the whole league (§5.5) |
| Prospect ceiling | `scout_prospects.true_value` (hidden) | Starting ceiling for each draftee |
| Snaps, starts, per-game lines | `GameOffensiveStats` and the other per-game tables: `DOWNSPLAYED`, `GAMESSTARTED`, `CTHALLOWED`, `OLINEPANCAKES`, `OLINESACKSALLOWED`, … (migration plan §5.3). `GAMERATING` is too sparse to use (§5.15) | Playing-time and performance term |
| Injuries | the save's `Injury` table, `injuries`, IR flags | Missed time and setback risk |
| Head coach, coordinators, schemes | `coaches`, `coordinators`, `coach_tenures`, `coordinator_tenures` | Coaching term (§7) |
| Contract | `player_contracts` | Contract-year and just-paid effects through personality (§6) |
| Team direction | `gm_team_seasons` (CONTEND / RETOOL / REBUILD) | Playing time for young players on rebuilding teams |
| OVR formulas | `engines/ovr_weights.py`, `adjust_ratings`, `predict_ovr` | Turning an OVR change into rating edits |
| Career usage | season stat tables from the 2026–2034 backfill on (carries, targets, receptions, tackles, starts); on the PC also `DOWNSPLAYED` per game | Mileage (§5.8) |
| Scheme continuity | `coordinator_tenures`, `coach_tenures` (years with the same OC, DC, head coach) | Learning penalty after staff changes (§5.13) |
| Position room | rosters; on the PC the save's depth chart | Mentors (§5.13), supporting cast (offensive line for QBs) |

---

## 5. The engine (`engines/progression.py`)

### 5.1 Three rating groups, then OVR

Ratings fall into three groups that age on their own timelines (§5.4): **physical** (set mostly on draft day, worn down by age and mileage), **technical** (learned through snaps and coaching over 2–4 seasons, then a plateau) and **mental** (grows with snaps, film study and mentors, and declines last and slowest). Veterans stay good when mental and technical gains offset what their bodies lose, and how long that holds is a player's prime.

1. **Decide the change for each group** (§5.2), from its own terms.
2. **Add the groups up into an OVR change** with the position's OVR weights, then apply the league-shape term and the clamp (§5.5). Built today as one ΔOVR; the revision (phase C2) gives each term a group, so the league term and the clamp scale the groups' changes rather than replacing them.
3. **Spread each group's change over its ratings** in a way that fits the cause, then check with `predict_ovr` that the result is the target OVR and that his archetype is still on top. This is the teleporter's Step 2 and its archetype settling, run every season.

### 5.2 The OVR change

For player *i* in season *s*:

```
ΔOVR_i = age(group, age)                    curve by position group
       + dev(dev_trait, age)                young players with a better trait grow faster
       + pull(ceiling_i − OVR_i)            room to grow; shrinks toward 0 near the ceiling
       + play(snaps share, game grade)      playing time and how well he played
       + coach(staff, group)                §7; 0 until coach personalities exist
       + persona(traits_i, situation)       §6; 0 until player personalities exist
       + injury(games missed, severity)     missed time, and lasting damage for major injuries
       + ε_i                                seeded noise: random.Random(f"prog:{season}:{player_id}")
```

clamped to a band per age and OVR (a 99 can't go up; a single season moves at most about ±8 OVR outside major injuries).

**By group (revision, phase C2).** Each term above lands in one group, and the revision adds the terms of §5.8–§5.13:

```
Δphysical  = strength program (first 2 seasons, +1…+2)  − wear(age, mileage, durability)  − lasting injury damage
Δtechnical = growth(snaps, efficiency, room to ceiling) × coaching × continuity  − erosion once physical loss is large
Δmental    = growth(snaps, film study, mentor, room to ceiling)  − slow decline late in a career
ΔOVR       = Σ OVR weights(position) · group change  + upkeep (above 90) + league term + persona + ε
```

`age` splits into the physical wear curve and the technical and mental growth curves; `dev` and `pull` become growth rates toward each group's ceiling (§5.9); `play` and `performance` feed technical and mental growth; `injury` is physical. Every term stays stored on its own, and the backtest against Madden (§5.5) must still pass.

**How well he played (built 2026-10-28, JR):** the `play` term is two parts: playing time (games and snaps, about ±0.3) and a **performance term** from Project Mu's season stats (`engines/progression.py` `performance_scores`). Each player's production per game (QB: passing and rushing yards with touchdowns and interceptions; RB, WR/TE: scrimmage yards and touchdowns; OL: sacks allowed; front seven and DBs: tackles, TFL, sacks, picks, deflections, forced fumbles, touchdowns; K: FG% with long makes; P: net average) is ranked within his position group among players with 6+ games, giving −1 (worst) to +1 (best) OVR a year, plus award bonuses (First Team All-Pro +1, Second Team or MVP/OPOY/DPOY/OROY/DROY +0.5, at most +1.5); the term is clamped to −1 … +2 and stored as `performance_term`. Madden's own 2035→2036 changes barely follow production (correlation 0.03), so this is Project Mu's choice, not a fit: the Madden backtest goes from MAE 1.13 to 1.19 with it (`--backtest --with-performance`). On the 2037 dry run, award winners average +1.0 OVR, the top quarter of producers +0.25, the middle −0.16, the bottom quarter −0.72. The simulation draws each season's production from OVR plus noise, with 62 All-Pros. With it the star term of the league shape falls to about 0: standout seasons and All-Pros keep the 90+ count instead. The terms are additive, so each one is stored separately and becomes a reason a writer can cite (§5.6). Positions whose box scores say little (linemen, defensive backs) get per-down rates, unit credit and a reliability weight (§5.15).

**Ceiling** (hidden, like `true_value`; never in a view, writer tool or `#debug`):
* Draftees: from the prospect's `true_value`, so a player the consensus underrated can outgrow his draft slot and an overrated one can stall.
* Players already in the league at teleport time: drawn from OVR, age and dev trait, seeded per player, so an 84-OVR 23-year-old Superstar has more room than an 84-OVR 29-year-old.
* Ceilings can move: a dev upgrade or an elite personality (§6) raises it; a major injury lowers it.
* The revision replaces the single ceiling with a band per group, a floor and a spread, and adds breakthroughs (§5.9).

### 5.3 When it runs

| Point | What | Share of a year's change |
|---|---|---|
| **Offseason development** | Largest physical/technical changes, conditioning, aging and remaining annual development; reconcile gains already awarded in-season | ~70%, league-level starting target |
| **Mental development** | Every four completed team games, including playoffs: lasting learning from experience and reviewed coaching/mentor inputs | Part of ~30% in-season starting target |
| **Technical development** | Midseason and season-end checkpoints, including playoff experience; refine supported skills actually used | Part of the same in-season allocation |
| **Development-band review** | Normally after roughly 6–8 meaningful appearances; regular-season and playoff evidence can combine. An entire sustained playoff run can independently trigger review despite being shorter | Review is not an automatic upgrade |
| **Major injury** | Record immediately; distinguish temporary impairment from lasting damage assessed through recovery | Separate from routine growth |
| **Form** | Weekly, including playoffs; temporary execution overlay, initially ±3 OVR, no universal +1/week restriction; reset offseason | Excluded from permanent annual development |

**One annual accounting system:** in-season gains count toward annual development, and offseason work awards what remains rather than paying twice for the same snaps. The 70/30 split is a league-level calibration target, not a hard individual entitlement. Physical improvement is concentrated in the offseason without an absolute biological prohibition; mental learning continues during offseason preparation. Ordinary age decline is primarily offseason, not a birthday-triggered in-season drop. Byes do not advance completed-game checkpoints. A season-end reconciliation includes residual games and postseason experience without counting evidence already used at earlier checkpoints twice. Weekly writes use the post-Advance-Week ingest boundary with the franchise closed.

### 5.3a Engine interface and U13 application contract

**Authoritative handoff for the U13 agent (2026-10-31).** Progression is a deterministic engine. U13 owns stage scheduling and save application; the engine owns player checkpoint timing, numerical development, form composition and development accounting. The old assumption that a three-argument hook returns run_progression-style rows is superseded. Do not catch an interface mismatch as "no hook" and silently skip progression in a managed league.

`progression_state.py` owns authoritative base/band revisions, checkpoint events, annual accounting and evidence consumption; `progression_evidence.py` owns completed-game calendars/review windows; `progression_inputs.py` reads cutoff-bounded game evidence; `progression_policy.py` returns fractional skill entitlements and separate band revisions; `progression_offseason.py` reconciles annual targets; `progression_checkpoint.py` prepares edits and acknowledges verified application.

| Stage | Actual implemented API | Meaning of season |
|---|---|---|
| Explicit initial setup | `progression_checkpoint.bootstrap_pass(cur, snapshot, season, source_fingerprint=source_sha256, form_neutral=True)` | Current application year; requires known-neutral form and player ConfidenceRating50. Apply migration and establish neutral save first; do not assert neutrality for an arbitrary ingest. |
| Every regular-season/playoff weekly stage | `progression.in_season_checkpoint(cur, season, week, snapshot=snapshot, source_fingerprint=source_sha256)` | Current earned/application season; week bounds completed evidence inclusively. Engine decides whether individual mental/technical checkpoints or band reviews are due. |
| Equivalent direct weekly entry | `progression_checkpoint.prepare_weekly_pass(cur, snapshot, season, week, source_fingerprint=source_sha256)` | Same behavior as the wrapper; call one entry, not both. |
| Offseason progression | `progression_checkpoint.prepare_offseason_pass(cur, snapshot, season, source_fingerprint=source_sha256)` | Target application year S; reconciles development earned in S−1 against immutable annual-start ratings. Removes form. Translate U13's stage-year convention explicitly. |
| After verified application | `progression_checkpoint.acknowledge_pass(cur, prepared, output_snapshot, output_fingerprint=output_sha256, writer_verified=True)` | Uses retained event earned/application years. Returns acknowledged event records; does not commit. |

Import the actual modules with `from engines import progression, progression_checkpoint`. The weekly hook exists and returns the preparation envelope below; calling it with only `(cur, season, week)` raises ValueError. Snapshot/input fingerprint and later receipt acknowledgement are mandatory for safe integration.

```python
prepared = progression.in_season_checkpoint(
    cur, season, week,
    snapshot=input_snapshot,
    source_fingerprint=input_save_sha256,
)
# Or, at the offseason boundary:
# prepared = progression_checkpoint.prepare_offseason_pass(
#     cur, input_snapshot, target_season,
#     source_fingerprint=input_save_sha256,
# )

# Actual return shape:
# {
#   "document": {"players": [...], "records": [...]},
#   "event_ids": ["pending-event-id", ...],
#   "source_fingerprint": "input-save-sha256",
#   "edits_hash": "canonical-progression-document-sha256",
# }

# U13 then composes other moves, writes/verifies a candidate and durably applies it.
# Retain prepared unchanged; do not replace its document/hash with the combined one.
acknowledged_events = progression_checkpoint.acknowledge_pass(
    cur, prepared, verified_output_snapshot,
    output_fingerprint=actual_output_save_sha256,
    writer_verified=True,  # only after the actual writer/readback succeeded
)
# U13 owns the caller transaction commit and filesystem recovery protocol.
```

**Composition ownership:** the prepared document already contains permanent base plus the weekly form overlay, OVR/grades/PlayerType, morale50 and progression-setting safeguards. Offseason documents also support PT changes and reset form. Merge it with depth-chart, IR, roster and contract edits in U13's one save write; do not run a second form overlay or independently spend/store progression. Conflicting player fields are integration errors, not last-writer-wins. If a roster move invalidates edits (for example save_writer forbids players edits for a released player), resolve eligibility/composition before freezing the corresponding proposal; never silently remove its edits and acknowledge its event anyway. The actual dev-field gate remains closed.

**Two hashes have different jobs:** `prepared["edits_hash"]` fingerprints the unchanged progression document, not U13's final combined write. U13 must separately retain the combined document/hash, input file hash, verified output file hash and operation identity. `source_fingerprint`/`output_fingerprint` are hashes of actual save bytes, not snapshot JSON or timestamps. The engine verifies its owned output fields and stored absolute event targets; U13/save_writer verifies the entire combined write, including fields the reader omits such as raw XP balances. `writer_verified=True` represents that completed verification; it is not a request to perform verification.

**Durability and recovery sequence:**

1. Ingest at the agreed post-Advance-Week boundary; verify the franchise is not loaded, input fingerprint and authoritative base revisions. No raw observation may become permanent base merely because it was ingested.
2. Prepare the weekly/offseason envelope and durably retain the PREPARED event identities, unchanged progression document/hash, combined write and recovery information **before replacing a save**. A transaction may persist PREPARED records without awarding growth; do not rely on uncommitted event rows surviving a crash.
3. Write a candidate copy and run whole-document save_writer/readback checks. A failed writer, stale input, rejected merge or failed readback awards nothing and must not call acknowledgement.
4. U13 durably replaces/reconciles the output under its save-write guard, retains actual output fingerprint/verification evidence, then acknowledges the unchanged progression envelope and commits its transaction. Acknowledgement advances permanent base, annual accounting, applied form and annual/C2 summaries together.
5. If replacement succeeded but acknowledgement/commit was interrupted, use the durable operation record and observed output fingerprint to acknowledge the original events. Do not recalculate development, reroll a review or advance Madden again. If only a candidate was generated, verify whether replacement actually happened before awarding anything. Filesystem replacement and PostgreSQL commit are not one atomic operation.

All progression helpers leave commits and save replacement to U13. Dry-run must roll back preparation and perform no acknowledgement. An empty pending event list means no new accounting award; it is not permission to create a synthetic award. Stale prepared or historical applied targets refuse reuse after a newer base revision. Weekly year transitions refuse skipping offseason reconciliation.

Native player_attributes rows remain observations, including overlays or drift; managed permanent state is independent. Form does not alter physical attributes or Injury. The form CLI emits edits without recording applied form. Candidate rates and the ~30/70 aggregate target still need career/gameplay calibration. Existing C2 annual recovery/decline inputs handle lasting injury consequences; no new live injury instrumentation is claimed.

### 5.3b Development results and explanations

**Implemented (2026-10-31):** `engines/progression_report.py` supplies a versioned common projection for weekly events and annual numerical calculations. Reporting is separate from the application envelope: explanations do not replace the document/event IDs/source/edits hash retained by U13 and cannot award development. Default audience is public; private audit is an explicit opt-in.

```python
from engines import progression, progression_checkpoint, progression_report

# Annual numerical calculation: CALCULATED, never an applied receipt.
calculation_reports = progression.development_report(result, audience="public")

# Retained weekly/offseason event proposals: PROPOSED before acknowledgement.
proposal_reports = progression_checkpoint.explain_prepared(cur, prepared, audience="public")

# Internal audit only; do not send this view to writers/UI/public logs.
audit_reports = progression_checkpoint.explain_prepared(cur, prepared, audience="private")

# After the existing write/verify/replace/acknowledge sequence from §5.3a:
# each acknowledged event has metadata["report_public"] with APPLIED status.
# Pure projections are also available individually:
# progression_report.project_event(event, audience="public" or "private")
# progression_report.project_annual(row, audience="public" or "private")
# progression_report.sanitize_public(stored_json) -> public dict or None
```

| Schema_version1 field | Meaning |
|---|---|
| `status` | CALCULATED annual numerical result; PROPOSED prepared event; APPLIED only from a verified acknowledgement. Never infer application from report generation. |
| `identity`, `calendar` | Player/event/kind, earned/application season and application week. Offseason targeting the next year is week0 there; original earned-year stage remains private. |
| `permanent` | Underlying before/after OVR, separate planned OVR, integer rating changes and before/after OVR source (RATINGS, RECORDED_OVR, or unknown). Proposed after-values remain candidates. |
| `form` | Requested before/after form, absolute effective before/after OVR, and explicitly named OVR contribution deltas. Form is not permanent development. |
| `reasons`, `evidence`, `failures` | Recorded safe codes, evidence IDs/count and recorded reliability when available. No fabricated aggregate confidence across multiple different decisions. Missing context and distribution failures are explicit, not zero-change success. |
| `development_label` | Desired band-derived display label, actual observed before trait, and actual after trait only from verified readback. Raw annual dev_after does not imply a desired band label or an applied dev change. |
| `audit` (private only) | Full before/after ratings, requested fractional learning/carry, band changes, numeric term breakdown, calibration/clamp/rounding/rating-target-gap details and provenance. |

New event preparation captures authoritative before-base/band and the overlay attached to that revision, plus observed actual dev-before; it does not infer those facts from resulting deltas. Acknowledgement captures actual dev-after and stores a frozen `report_public` alongside applied state in the same savepoint. If reporting fails, the whole acknowledgement rolls back. Receipt-only report enrichment does not change the original proposal's replay identity. Older records without the before context remain unknown rather than reconstructed; existing events are not automatically backfilled.

`run_progression` retains its internal `{season,players_count,mean_delta,causes,results}` calculation interface and now records ratings_before, explicit distribution failure/status, calibration offset and numerical clamp/rounding facts. Use the projection helpers for explanations. A main cause is a priority-selected shorthand, not proof of the largest numeric contribution; positive ceiling-pull cause CEILING is publicly described as POTENTIAL_HEADROOM. Upkeep is nested inside league and must not be counted twice. Group rating-point totals are not OVR contributions. Planned OVR, rating-derived OVR and actual acknowledged state are distinct.

**Writer access:** `get_player_progression` returns sanitized legacy `changes` and applied public `events`. It reads only metadata.report_public from APPLIED events, revalidates nested fields/player/event/calendar, excludes the article's current week and future seasons, and suppresses matching legacy annual fallback whenever a verified annual event exists. Thus malformed/invisible event data cannot leak through fallback. Next-year offseason week0 is visible to that year's week1 article. Legacy cause/label/numeric values are also whitelisted; absent or unsupported records stay unknown. Private metadata, seeds, durability and numerical potential never reach this tool. The existing dispatcher registration is unchanged.

**U13 integration acceptance checks:** compose progression+form+depth-chart+IR once; preserve the envelope and use public proposal reports for dry-run logs, applied report_public only after acknowledgement for successful logs. Verify failed/stale/conflicting writes award nothing, durable recovery after replacement-before-commit, no duplicate awards, historical replay refusal, earned/target-year conversion, postseason/byes and public-data filtering. Reference tests/test_progression_{state,checkpoint,scenarios,offseason,report,reporting_integration,writer}.py. Engine/reporting tests do not establish that U13 itself is implemented or accepted.

### 5.4 Which ratings move

* **Physical** (Speed, Acceleration, Agility, ChangeOfDirection, Strength, Jumping, Stamina, ThrowPower, Toughness): about fixed on draft day. A strength program adds +1 or +2 (mostly Strength and Stamina) in the first two seasons. Decline starts in the late 20s, earlier for HB, WR and CB, and its speed depends on mileage and durability as much as on age (§5.8).
* **Technical** (route running, release, catching in traffic, pass and run block technique, pass rush moves, man and zone coverage, press, tackling, ball-carrier vision, throw accuracy, kick accuracy): grows with snaps, coaching and scheme continuity over 2–4 seasons, then holds through the late 20s and early 30s. It erodes slowly, and only once physical decline is large.
* **Mental** (Awareness, PlayRecognition): grows with snaps, film study and mentors, and declines last and slowest (D10, JR). It is how a veteran wins once his burst is gone, and the ceiling caps it so veterans don't all drift to 99. **Decline is set by the peak** (JR): the engine keeps each player's career-high mental ratings, and once his physical decline is under way he loses a share each season of what he gained between draft day (`Original*Rating`) and that peak, rising slowly with the years past it. A player who built a big mental edge loses it in proportion, never all at once, and never falls below his draft-day level from age alone.
* **Madden's own league already looks like this.** Current minus draft-day ratings (`Original*Rating`) in the 2036 sample: physical +0.0 (0–1 years pro), +0.7 (2–3), +2.1 (4–6), +2.3 (7–9), +1.7 (10+); awareness and play recognition +0.2, +15.3, +32.6, +37.0, +19.6. The engine is fitted to these shapes. The 10+ group probably mixes in players whose entry ratings date from before the franchise began, so it is checked, not fitted.
* **Cause shapes the mix:** a coaching gain goes to the technical ratings the coach teaches (§7); an injury hits physical ratings; a film-room personality (§6) adds to awareness and play recognition.
* Only each archetype's `skills` move (the `adjust_ratings` rule), so markers like QB long snap stay as they are.

### 5.5 Keeping the league stable

Madden's league has a shape (count of 90+ players, mean starter OVR by position, age mix). A progression system with even a small upward bias inflates it within a few seasons. Each run:

* Compares the league's mean ΔOVR by age band and OVR band with the `dev_quality` fit from Madden's own seasons (2035→2036 and, once the PS5 finishes, 2036→2037). These are the only seasons where Madden decided progression, so keep them as the reference.
* Checks the counts by OVR band and position against the 2036 roster. A season where they drift past a set limit is reported, and the age term is adjusted for next season, never mid-run.
* `--simulate N [--follow-madden]` runs the engine N seasons ahead on a copy, with departures at Madden's own 2035→2036 rates and rookie classes shaped like the real 2036 class, and checks every season against limits relative to 2036 (`STABILITY_BOUNDS_2036`). First result (2026-10-28, PRE_PC_WORK.md R6): the league shrinks as Madden's does (90+ players 144 → 46 in five seasons), mostly from weak rookie classes replacing better veterans; the correction (±0.4 OVR a year at most) can't hold it. **JR decided (2026-10-28): year over year the league keeps roughly its 2036 shape, the same number of 90+ players and the same mean OVR.** The engine does it in two layers. (1) Each player's change is calibrated to Madden: a per-age-band offset (`AGE_BAND_OFFSET`) fitted on the 2035→2036 backtest, every band within ~0.1 of Madden (34+ has 5 players). (2) A league-shape term, fitted each offseason before it runs (`calibrate_league_term`): a development term for young players below star level (full weight to 23 and OVR ≤ 79, tapering to 0 at 30 and OVR 88) holds the mean, and a star term for players at 86+ and 32 or younger holds the 90+ count. The fit projects the league after the coming draft, with the draft class shaped like the real 2036 class. Stored per player as `league_term` so writers can cite it. `--follow-madden` turns it off. Five simulated seasons from 2036 (2026-10-28 run, with the performance term): 90+ count 143–148 (2036: 144), mean OVR 78.05–78.21 (78.13), starters 85.8–86.4 (85.51). The cost: the development term runs +4.5 to +5.5 OVR a year at full weight, so a 68-OVR rookie gains ~5–6 a year where Madden's offseason gave ~1; the star term sits at −0.25 to 0, since standout seasons and All-Pros now keep the 90+ count (it was +0.75 to +1 before the performance term).

**With the revision**, the league term keeps the *count* of 90+ players and peak upkeep (§5.10) decides *who* they are: players who stop performing or wear down drop out, and the star term goes to the players who produce. The league term's development part goes into technical and mental ratings, never physical ones.

### 5.6 What it stores

* **`player_progression_history`** (built, `db/migrations/2027_01_08_player_progression.sql`): `season`, `player_id`, `old_ovr`, `new_ovr`, `delta_ovr`, one column per term (`age_term`, `dev_term`, `ceiling_term`, `play_term`, `injury_term`, `noise_term`, `league_term`, `performance_term`), `ratings_diff` (JSONB). Added by the rating-group and V2 core migrations: `checkpoint` (`OFFSEASON` | `W4` | …), `dev_before`, `dev_after`, `cause` (main cause tag: `AGE`, `BREAKOUT`, `BREAKTHROUGH`, `PLAYING_TIME`, `COACHING`, `INJURY`, `WEAR`, `UPKEEP`, `PERSONALITY`, `CEILING`, …), and for the revision `group_changes` (JSONB: physical, technical, mental), `wear_term`, `upkeep_term`, `continuity_term`, `mentor_term`, `persona_term`, `coach_term`, `behaviour_changes` (JSONB: `PT_*` flags gained or lost).
* **`player_ceilings`** (hidden, built): `player_id`, `ceiling`, `source`, `updated_season`. The revision adds `floor`, `spread`, per-group ceilings (§5.9) and `peak_mental` (JSONB: career-high Awareness and PlayRecognition, for the mental decline of §5.4).
* **`player_durability`** (hidden, revision): `player_id`, `durability` (0–1), `source`, `updated_season`.
* **`player_mileage`** (revision): per player and season, touches, hits, snaps and the wear they add (§5.8). Readable by writers ("1,600 career touches by 26").
* The save writer's edits for that run, as the teleporter writes them.

Writer tools read `player_progression_history` with the hidden parts left out: the ceiling and durability never, the terms only as cause tags and plain amounts ("+3 OVR, mostly playing time").

### 5.7 Dev traits

**Implemented design (JR, 2026-10-31; live gameplay gate closed):** dev tiers summarize the hidden development band. Remove the independent performance-based promotion/demotion lottery: evidence may change skills or revise a band, then the display label follows that band. A label change must not itself award growth or raise potential again. An incoming Madden dev tier may initialize an unknown band once, but must not become a recurring driver. Exact label mapping remains to be calibrated rather than treating the current 75/85/95 cutoffs as approved.

**Implementation:** the independent tier lottery is removed. `progression_policy.summarize_band` produces a desired label with provisional configurable mapping; managed annual targets use stored bands rather than dev-driven reinitialization. Explicit neutral bootstrap can seed an unknown band once from the incoming tier. Actual Madden TraitDevelopment changes stay gated because ability eligibility remains coupled; no ability decoupling is claimed.

### 5.8 Durability and mileage

* **Durability** (hidden, 0–1): how well a body resists wear per snap. Seeded per player (`sha256("durability:" + player_id)`) around a starting point from Madden's `InjuryRating` and `ToughnessRating`; draftees from scouting's medical notes. Like the ceiling, it never shows in a view or writer tool.
* **Mileage:** career touches, hits and snaps, weighted by position (an RB carry and a WR catch over the middle count more than a clean target; trench snaps for linemen). Counted from the season stat tables now and from `DOWNSPLAYED` per game on the PC.
* **Wear:** the physical decline of §5.4 grows with mileage above what is normal for his age and position, and shrinks with durability. A 26-year-old RB with 1,600 career touches declines faster than a 28-year-old committee back with 650.
* **Lasting injury damage:** a major lower-body or structural injury (`KneeACLCompleteTear`, Achilles, Lisfranc, patellar tendon) rolls, seeded, for a permanent −1 … −3 to Speed, Acceleration or Agility on his return, and lowers his physical ceiling. Resilience (§6) and later team medical staff (§7) change the odds. He then has to win with technical and mental growth, which is a story.
* **Playing hurt:** players who play through minor injuries (by personality, §6) add extra wear for those weeks.

### 5.9 Ceiling bands and breakthroughs

* **Band:** each player has a floor, a ceiling and a spread (how widely his path can land between them), with a ceiling per group: physical about at his draft-day ratings plus the strength program, technical and mental from `true_value` and his profile. A polished four-year starter has a narrow band near the top of his range and reaches it fast; a raw elite athlete has a wide band that needs coaching and snaps; a late-round pick sits low with a small tail. These profiles come out of the prospect's entry ratings and scouting's uncertainty about him; they are not fixed classes.
* **Growth toward the ceiling** replaces the dev multiplier: room to grow sets the rate, and the spread sets how far a seeded draw can move him each season.
* **Breakthrough review (JR, 2026-10-31; implemented with candidate thresholds):** roughly 6–8 meaningful appearances normally establish review eligibility, using position-specific opportunities, efficiency, baseline change and supported context. Regular-season and playoff games both count. **A sustained full playoff run is an independent route to review**, even when fewer than six games; neither reaching the postseason nor a single spectacular game guarantees a breakout. A first-round bye is not evidence and must not disqualify a shorter deep run. The shorter sample carries uncertainty; exact opportunity and reliability thresholds need testing. There is no hard under-26 or age-28 cutoff in the accepted review design.
* **Review outcomes:** no lasting change; supported underlying skill improvement; upward technical/mental band revision; or both skill and band changes, accounted for separately. A trigger starts assessment, not an automatic reward. Do not impose unsupported metrics such as separation per route when inputs are unavailable. Missing or unit-level evidence reduces confidence.
* **Revisable resistance bands:** progress becomes harder near a band's upper end; sufficiently strong evidence can move it. A slump does not automatically lower potential. Aging mainly lowers current physical ability; serious injury may reduce future physical capacity. Preserve league calibration rather than making every good stretch remove growth resistance.
* **Implementation:** normal reviews initially require six fresh meaningful appearances; a closed playoff-run review initially requires three fresh playoff appearances. Both are configurable, not guarantees of improvement. Consumed review evidence cannot generate another weekly lottery. Historical backtest helpers retain their old comparison formula, but managed progression does not invoke the two-season breakthrough or a hard youth cutoff.

### 5.10 Peaks and upkeep

Peaks should be short for most players and long for a few. Above 90 OVR, an **upkeep term** pulls a player down unless he keeps producing: roughly `−k · (OVR − 90)` scaled down by his performance rank and up by missed games and wear, so a 98 who has a middling season or misses six games loses 2–3. The league term (§5.5) keeps the number of 90+ players, so upkeep changes who holds the spots rather than how many there are (D8, JR decided 2026-10-28: keep the count; no hard cap on underlying ratings). Upkeep reads the reliability-weighted performance score (§5.15), so stars at positions with thin stats aren't taxed for noise.

Prime length then comes out of the groups and not from a label: a player who peaks on physical ratings with low durability and average mental ceilings falls fast once his speed goes (a short peak); a player with high durability and high technical and mental ceilings offsets his physical decline into his 30s (a long one).

### 5.11 Form (in-season; D9)

Form is how a player is playing this month, separate from his underlying ratings: hot streaks, slumps, nagging minor injuries, a better or worse supporting cast. It moves weekly from the last few games, within about ±3 OVR, and **resets to neutral every offseason**, so a player coming off an MVP season starts camp at his underlying level and has to earn it again.

It rides on the weekly in-season write the league office already needs (§5.3) (D9, JR decided 2026-10-28: build it, in phase E).

**Madden's morale is the same idea, decided badly.** Madden already moves a per-player morale (most likely `ConfidenceRating`, §2) from game events and player goals, and in JR's experience it doesn't behave sensibly. Its tuning sits outside the save, so it can't be fixed, only overridden. Project Mu takes it over: every weekly write sets `ConfidenceRating` for all players, so Madden's own morale changes last at most until the next write (one game). **D13 decided (JR, 2026-10-30): option 1.** Form is Project Mu's own quantity, kept separate from Madden's morale: morale is pinned at 50 for every player on every weekly write, and form reaches the game only as a ratings overlay. JR's in-game observation backs the choice: morale moves a player's key position ratings by up to ~5 (QB accuracy, WR hands, OL blocking), which is too large and too opaque to carry form. The two options as weighed:

1. **Morale fixed, form as a ratings overlay** (chosen). Every player's `ConfidenceRating` is set to one value, so morale no longer differs between players; form is a small overlay on ratings, written each week and removed at the offseason pass. Project Mu stores the underlying ratings; the save holds underlying plus form, and the scan-OVR rule and the save loader (migration plan §4.3, §5) have to know which layer they read. The fixed value should be the one at which Madden applies no effect: 50 is Madden's default and probably neutral; 99 for everyone would give every player Madden's high-morale effect, so the sim would play above the OVRs Project Mu fits and shows, and a form overlay would start from a boosted base.
2. **Morale as the carrier** (not chosen). Project Mu writes each player's form into `ConfidenceRating` weekly (neutral form = the neutral value). Ratings and Madden's displayed OVR stay untouched, and Madden's own in-sim morale effect plays it out. Better if the PC test shows morale's effect is of a sensible size and direction; if its effect is opaque or too large, option 1.

PC test (phase A (6)), answered by JR 2026-10-30: morale visibly changes play, raising a player's key position ratings by up to ~5. Assumed neutral: 50, Madden's default (most players sit there). Pinning everyone at 50 every week means Madden's morale changes last at most one game before the next write resets them.

Form isn't stored in `player_ceilings` or used by the yearly change; the yearly change reads the season's production instead.

**Accepted clarification (JR, 2026-10-31):** retain ±3 OVR as the initial production setting while testing stronger alternatives; a strong game may change the calculated overlay immediately. Form changes relevant execution skills while preserving physical limits, and should not reproduce the whole statistical outcome through a rating boost. Exceptional outcomes must remain possible without prior boosts. Never convert a percentage of form directly into permanent ratings: sustained performance is evidence for a separate development assessment. Temporary impairment/rest is separate from permanent injury damage. No automatic three-week defensive-adjustment tag, new perceived-OVR system or restoration of the rejected young-player rating-range display is approved. Public expectations may change through narratives and recorded evidence without a new numerical OVR layer.

### 5.12 Madden's behaviour traits (`PT_*`)

Madden's `PT_*` flags change how a player plays in the sim (Happy Feet, Seeing Ghosts, Paranoid, Panic Button, Disciplined, Undisciplined, Covers Ball, Big Hitter, …). Project Mu gains and removes them in the offseason pass:
* **Gaining a bad one** depends on circumstances: a young QB behind a weak line who takes many sacks can get `PT_HAPPYFEET` or `PT_SEEINGGHOSTS`; a defender with many penalties can get `PT_UNDISCIPLINED`. Temperament and confidence (§6) raise or lower the odds; a mentor or a good coach lowers them.
* **Losing it** depends on coaching, experience and a better situation.
* At most one gained and one lost per player per season, seeded. Stored in `behaviour_changes` with the cause, so a writer can report that the sacks got into his head.
* PC checks (phase A): Madden keeps written flags; with XP off, nothing else assigns them; which flags are mutually exclusive.

### 5.13 Context: efficiency, supporting cast, continuity, mentors

* **Efficiency over volume:** the performance term (§5.2) uses per-play rates where the stats allow (yards per attempt and per target, interception and sack rates, per-down rates for linemen and defenders, §5.15), so a rookie force-fed 180 inefficient targets doesn't grow from volume alone. Playing time still counts, as reps.
* **Supporting cast:** a QB's offensive line, a receiver's QB. A bad environment raises the odds of bad behaviour traits (§5.12) and slows growth a little; it doesn't touch physical ratings.
* **Scheme continuity:** the first season under a new coordinator (from `coordinator_tenures`) cuts technical and mental growth for his side of the ball by a learning penalty; the size depends on the coach's openness (§7). Teams that keep their staff are rewarded.
* **Mentors:** a veteran at the same position group with awareness 85+ on the roster speeds mental growth for young players there. The Mentor trait (§6) multiplies it, a Loner gives nothing. Stored as a relationship (`MENTOR`, PERSONALITY_PLAN §4.7) so stories can say who taught whom.

### 5.14 Dropped: hidden ratings for young players

The design proposed showing young players' ratings as ranges until they had logged snaps. Madden's own screens show JR every rating, and Project Mu can't hide them there; ceilings, durability and spreads are hidden already (D5). JR dropped it (D11, 2026-10-28).

### 5.15 Performance for positions with thin stats

Box scores describe QBs, backs, receivers and pass rushers well, and linemen and defensive backs poorly: a corner who is never thrown at has an empty line, and a guard's line is downs, pancakes and sacks allowed. `GAMERATING` doesn't fill the gap. In the sample save it is 0 on all 1,347 `GameOLineStats` rows, nonzero on only 704 of 3,661 defensive rows (2,339 rows with 20+ downs have 0) and 717 of 1,831 offensive rows, so it isn't a grade for every player. The performance term therefore works like this:

1. **Per-down rates.** `DOWNSPLAYED` is on every per-game row, so counts become rates per down: sacks allowed and pancakes for linemen; sacks, half sacks, tackles for loss, forced fumbles and deflections for the front seven; catches allowed (`CTHALLOWED`), interceptions and deflections for defensive backs. Few catches allowed over many downs scores as good coverage, not as missing data. Until the PC's per-game tables arrive, season totals per game stand in.
2. **Misleading stats left out.** Tackles by corners and safeties are neutral (many often means he is being thrown at, or the front is leaking); big hits don't count.
3. **Unit credit.** For linemen and the secondary, part of the score comes from the unit, shared by downs played and judged against the league that season: the team's sack rate allowed and yards per carry for the offensive line; opponents' completion rate, yards per attempt and passing touchdowns for the secondary; rushing yards allowed for the front. Proposed own/unit split: OL 50/50, DB 60/40, front seven 80/20, skill positions all own.
4. **Reliability weight per group.** Each group's score is multiplied by how well it predicts itself: the year-to-year correlation of a player's score over consecutive seasons that both have downs played (2035 on; earlier per-game seasons made volume look repeatable, front seven r 0.80 against 0.36 per down), and on the PC split halves of a season. A group whose score barely repeats gets a small performance term and leans on playing time and health. Built 2026-10-28 from 2035→2036: RB 1.0, REC 0.86, QB 0.79, OL 0.63, P 0.62, DB 0.60, front seven 0.45, K 0 (kickers didn't repeat). Players with few games are shrunk toward 0 as well (games / (games + 4)).
5. **Awards stay.** All-Pro and the defensive awards are chosen by position, so they reach linemen and DBs whatever the box score says.
6. **Checked, not trusted.** The backtest reports for each group how the score relates to OVR, to awards and to itself the next season. A group that fails gets its weight cut toward 0; no formula is invented to fill the gap.

---

## 6. Player personalities (V2.13) and progression

The traits below are entries in the shared trait catalogue of [`PERSONALITY_PLAN.md`](PERSONALITY_PLAN.md) §4.2, not a separate system.

V2.13 plans personas for players (identity line, takes log, season summaries). This plan adds a small set of **numeric traits** to each persona, decided by the engine and stored, so personality can affect the numbers without a language model deciding anything:

| Trait (0–1) | Effect on progression | Other uses |
|---|---|---|
| **Work ethic** | Larger ceiling pull; slower decline after 30 | Press quotes, training-camp stories |
| **Football IQ / film study** | Growth weighted to awareness and play recognition; extends late-career value | Scouting reports, broadcast notes |
| **Coachability** | Multiplies the coaching term (§7); a stubborn star gains less from a good coach | Coach–player friction stories |
| **Drive** (from Madden's `Focus`: `Winning` and `PersonalAccolades` high; `LoveOfTheGame` steady; `Financial` drops after a big deal) | Contract-year bump; a dip after a big extension for low-drive players | Holdouts and contract-year stories in the inbox (V2.9) |
| **Resilience** | Size of the injury term; recovery of physical ratings after major injuries | Comeback stories |
| **Ego / temperament** | No direct effect on ratings; affects how he reacts to losing snaps (which then affects playing time through the depth chart) | Agent Wire tone, locker-room stories |

### 6.1 Where traits act on the revised engine

The numeric traits above and the named catalogue traits (PERSONALITY_PLAN §4.2) multiply the terms of §5.8–§5.13. Talent, durability and the ceiling band set the limits; personality sets the rate and the shape inside them.

| Mechanism | Raised by | Lowered by |
|---|---|---|
| Physical wear (§5.8) | Coasting; Money First in the two seasons after a big extension; playing hurt (Ring Chaser, Spotlight Seeker play through minor injuries more often) | Workout Fanatic; work ethic |
| Lasting injury damage (§5.8) | — | Resilience (odds of permanent loss, and how much physical rating comes back) |
| Technical growth | Perfectionist; coachability × the coach's demands (§7) | Coasting; low coachability under a demanding coach |
| Mental growth and the mental ceiling | Film Room Rat; football IQ | Coasting |
| Mentoring young players (§5.13, as the veteran) | Mentor (×1.5); Loyal to the team | Loner (none); Diva (none, and a rookie's form dips) |
| Breakthrough odds (§5.9) | Film Room Rat, Perfectionist, Workout Fanatic | Coasting |
| Peak upkeep (§5.10) | Money First after getting paid; low drive | Legacy Builder, Ring Chaser; high drive |
| Form swings (§5.11) | Confidence slider (brash: bigger swings both ways); Temperament (volatile) | Calm temperament; a Players' Coach (§7) |
| Bad behaviour traits (§5.12) | Low confidence (Happy Feet, Seeing Ghosts, Panic Button); volatile temperament (Undisciplined) | Mentor in the room; Disciplinarian or QB Whisperer coach |
| Scheme learning penalty (§5.13) | — | Football IQ; Film Room Rat |

* **The cap covers the total:** the personality effect is the season's change with his traits minus the change with neutral traits, capped at about ±1.5 OVR, so stacking traits can't exceed it. Over a career the effect is larger, because wear and ceilings compound; that is the point (a Workout Fanatic with high durability stays in his prime longer), and the league term (§5.5) still holds the league's shape.
* **Madden's fields as starting points:** `Focus` for drive; `PT_DISCIPLINED` and `PT_UNDISCIPLINED` for temperament; `PT_SHOWBOAT` (413 players) raises the odds of Spotlight Seeker or Diva; `ToughnessRating` for resilience. Once seeded, personality isn't re-read from the save: the flags Project Mu changes later (§5.12) are outcomes, not traits.

### 6.2 Seeding, limits and change

* **Seeding:** deterministic per player (`sha256("persona:" + player_id)`), stratified like the GM traits, with Madden's `Focus` as a starting point for drive. Draftees get theirs from scouting: character flags and interview answers (V2.10) reveal traits the engine already set, never change them.
* **Limits:** the personality term is capped (about ±1.5 OVR a season, measured as in §6.1), so personality colours careers without overriding age and talent.
* **Can change slowly:** a player's traits may shift after life events the engine records (a title, a major injury, a big contract), a small seeded step at most once a season. Identity stays fixed, like `agent_memories.persistent_memory`.
* **Prose:** the persona's identity line and voice come from the local model once (V2.13), written from the stored traits, never the other way round.

---

## 7. Coach personalities and progression

Coaches have `slant`, schemes and tenure records today. This plan adds development traits to head coaches and coordinators (and later position coaches, if a staff table is built):

| Trait | Effect |
|---|---|
| **Teacher** (0–1) | Size of the coaching term for the groups he coaches (head coach: all players a little; OC: offense; DC: defense). Coaching gains go to technical ratings; a coordinator's scheme installation also adds to mental ratings in his second season and later |
| **Specialty** (position groups) | Extra effect on one or two groups, e.g. a QB whisperer or a pass-rush coach. Gains go to that group's technical ratings |
| **Youth vs veteran trust** | Shifts playing time toward rookies or veterans, which feeds the playing-time term and mileage (§5.8) |
| **Demands** (0–1) | Works with player coachability: a demanding coach gets more from high-coachability players and less from low-coachability ones |
| **Scheme fit** | A player whose archetype fits the scheme progresses a little faster (Madden's scheme-fit idea, decided here) |
| **Openness** (persona slider, traditional ↔ experimental) | Size of the scheme learning penalty when he arrives (§5.13): an experimental coach overhauls the playbook. A Scheme Nerd costs more in year one and raises his players' technical ceilings a little |
| **Workload** (0–1) | How hard he leans on his best players: an Old School coach with a workhorse back adds mileage fast (§5.8), so coaching choices can shorten careers |
| **Discipline style** (Disciplinarian ✕ Players' Coach) | Disciplinarian: removes Undisciplined and similar flags (§5.12), clashes with volatile players (form dips). Players' Coach: steadies form for low-confidence players (§5.11) |

**Staff traits at team level** (until a staff table exists): **strength and conditioning** sets the size of the first-two-seasons physical gain and slows wear a little; **medical** changes the odds and size of lasting injury damage (§5.8) and, with `LEAGUE_OFFICE_PLAN.md`, injury durations. Seeded per team, nudged by JR, and visible to GM agents as a hiring and spending factor.

* **Effects of hiring.** The coaching carousel (spec §2.19) and the hot seat can weigh development: a REBUILD team's GM agent prefers a teacher, and a coach whose groups regress loses standing. `dev_quality` gains the coaching term as an explained part of each team's score.
* **Careers as a coaching outcome.** With wear, continuity and mentors in the engine, a GM agent weighing a coach also weighs how long his stars will last: a workload-heavy coach wins now and wears out backs; frequent coordinator changes slow every young player.
* **Staff memory.** A coordinator who developed a QB gets credit in writers' tools and in his next job's introduction stories.
* **Seeding:** existing coaches' traits are seeded deterministically and can be nudged by JR before the first PC season; real-world coaches get traits consistent with their known reputations (the hallucination policy allows invented narrative, never contradicting data).

---

## 8. Phases

| Phase | What | Needs |
|---|---|---|
| **A. PC checks** | (1) XP sliders at 0 stop all in-season changes, weekly training included (the sliders are league-wide, §2). (2) At which offseason stage Madden ages and regresses players, and what `HistoryEntry` logs. (3) ~~Madden keeps written ratings and recomputes OVR from them, or needs `OverallRating` written~~ answered 2026-10-30 (V2 plan V2.14): Madden recomputes OVR at runtime from the written ratings; the writer still writes `OverallRating`, `OverallGrade0-4` and `PlayerType` too, because the save and Madden's CPU logic read the stored column. (4) How abilities (Superstar, X-Factor) are assigned with XP off. (5) Whether retirement chances depend on the ratings Project Mu writes. (6) Madden's morale (§5.11): that `ConfidenceRating` is morale, which value is neutral (all players at 50, then at 99), and how much morale changes play. (7) Madden keeps written `PT_*` flags and nothing else assigns them with XP off; which flags exclude each other (§5.12) (8) Regression sliders written below the menu's 50 floor (0) are kept on load and stop Madden's offseason regression, or are clamped to 50; and whether `IsDevTraitRegressionEnabled` off holds. *Results so far (2026-10-30, `CAREER-NOPROGRESSION` from `CAREER-WEEK1`):* 0 survives load and re-save, and Advance Week. Opening the slider menu and backing out resets the regression-by-position values the menu shows to 50 (C, FB, G, HB, QB, T, TE, WR) and leaves the rest (defense, K, P) and regression by age at 0, so the menu is never opened in a league Project Mu runs. A year simmed from 0 ended (2027 preseason) with every regression slider at 50 and Madden's age regression clearly applied (31+: 196 of 267 players changed, mean −0.98 OVR), so either the season rollover resets the sliders or the menu was opened on that run. Still open: sim to the Super Bowl, save, advance into the offseason, save, and compare. *(1) so far (same run, XP and skill points cleared at week 0, all sliders 0):* at the Wild Card round all sliders were still 0, no player had gained a point (XP accrued only for 33 long snappers, whose slider stays 100), but 70 of 2,856 players lost ratings (none gained): mostly CB (21) and tackles (LT 15, RT 13), ages 26–34, none 24 or under, 44 of them with no injury on record; awareness, injury and blocking ratings most often. The drops are permanent (none of the 70 recovered by the 2027 preseason) and not morale (their `ConfidenceRating` rose more than other players', +9.6 against +6.1). Madden's `HistoryEntry` log has them as one event: 502 rows with `HistorySource` `Ability`, `PlayerAbility` `Invalid_` and a negative `ProgressionValue` (−1 to −6, one row per rating lowered), all at `CurrentWeek` 17 (the last regular-season week), for the dropped players only. Wear and tear is the leading suspect (the schema has `WearAndTearTalentTierInfo_AffectsRating` / `_AffectsAge` and per-body-part `Player.WearAndTear_*` fields), but saved wear doesn't separate them: every player sits near 10 per body part at the Super Bowl. To pin it: save just before and just after week 17 and compare wear and `SeasonHealthPool`. The weekly comparison with the snapshot (§3, step 2) catches and overwrites it either way. *(8) at the offseason start (Super Bowl save → first offseason save, Madden's `PlayerRegressionEval_OffSeasonStartReaction`):* all sliders still 0 after the rollover, and only 8 of 2,809 players lost ratings, all long snappers aged 33–37, the one position whose regression slider was left at 100 (the menu doesn't show LS). Madden's age regression follows the per-position regression slider and honours 0 written to the save: the writer sets LS to 0 too. Dev traits still changed for 19 players (`IsDevTraitRegressionEnabled` was on). *At the next season's start (2027 preseason):* all sliders still 0 (LS 100), and from the first offseason save to the 2027 preseason (re-signing, free agency, draft, camp) not one returning player's rating or dev trait changed. Players age at the offseason start (2,146 of 2,795 a year older than at the Super Bowl). **(8) answered:** regression written to 0 holds for a whole season and offseason, and only the slider menu resets it (the first run's 50s). Madden's regression is fully off at the slider level except dev traits (`IsDevTraitRegressionEnabled`, still to test) and the in-season drops under (1). Either way, the snapshot-and-overwrite (§3, step 2) stays as the safety net *JR, 2026-10-30:* (5) not a blocker: before Madden's retirement stage the league office snapshots the roster, and afterwards un-retires any retired player Project Mu wants to keep (no mod needed). (6) morale moves ratings: a high-morale player gains a few points (up to ~5 seen) in his position's key ratings (QB accuracy, WR hands, OL blocking), so D13's ratings overlay must take morale into account or hold morale fixed. `IsDevTraitRegressionEnabled` off: tested by JR in-game, behaves as expected (no dev-trait drops). (7) under test: `CAREER-WEEK1` written 2026-10-30 with Derrick Brown +`PT_BIGHITTER`, Chuba Hubbard +`PT_COVERBALL`, Tetairoa McMillan +`PT_RACRECEIVER`, Bryce Young −`PT_THROWAWAY`, Jaycee Horn `PT_UNDISCIPLINED` → `PT_DISCIPLINED` (backup in verify_output/save_backups). **(7) answered:** JR saw all five in-game, and they were still set after Advance Week (`CAREER-WEEK1-AUTOSAVE`). **(4) answered from the save:** Superstar / X-Factor abilities aren't stored per player. `SignatureAbilitiesEval.PlayersGrantedSignatures` (the only player-to-ability list) is empty in all four `CAREER-NOPROGRESSION` saves (week 0, Super Bowl, offseason start, 2027 preseason), and each `PositionSignatureAbility` carries its own `DevTraitRequirement`, `OVRRequirement` and `ArchetypeRequirement` and a `CalculateRank`. So Madden derives a player's abilities from his dev trait, OVR and archetype, and Project Mu controls them by writing those. | The PC, a test franchise |
| **B. First PC season** | Sabos with XP off; Madden's offseason regression left alone if the engine isn't ready, or a tool (§3) as a stopgap. Keep the `HistoryEntry` log of what Madden did | Phase A |
| **C. Engine, offline** | Complete (2026-10-28): `engines/progression.py` built with age, dev, ceiling, playing-time, injury and seeded noise terms, the per-age-band calibration, the league-shape term and the performance term. 2035→2036 backtest: mean ΔOVR −0.159 vs actual −0.147, MAE 1.134, every age band within 0.12 (34+ aside); `--simulate 5` holds the 2036 shape (§5.5). 15 tests in `tests/test_progression.py`. Tables on `madden_test` only. | `dev_quality`, aging fit, scouting |
| **C2. Revision, offline** | **Implemented (V2 core U7, 2026-10-30):** rating groups and mental decline, thin-stat reliability, durability/mileage/wear, lasting injury damage, ceiling bands/breakthroughs, upkeep, continuity, mentors and PT outcomes. U1 supplies storage. Persona and coach effects stay 0 (D4). Backtest MAE 1.134; five-season OVR stability rechecked on scratch data. | C, sample save |
| **D. Engine in the save** | **Offline components implemented:** progression_save builds one document with absolute Mu rating targets, OVR/grades/archetype, dev/PT changes, XP/skill clearing, morale 50, four zero slider records including LS and both dev flags off. drift_check detects unauthorized changes; get_player_progression exposes only public recorded outcomes. Temporary-copy save writer validation passes. Scheduling, pre-rollover snapshot capture, applied-save receipt/history coordination and in-game acceptance remain the V2 league-office integration boundary (U13/U16/U17). | A, C2, V2 integration |
| **E. In-season checkpoints and form** | **Weekly form implemented (U10):** base ratings plus a separate overlay, morale pinned at 50; neutral in preseason/offseason. Permanent checkpoints are implemented under revised D3; live proposal/receipt scheduling belongs to V2 integration. | D |
| **F. Player personality traits** | Traits table, seeding (Focus, `PT_*` and toughness as starting points), the trait multipliers of §6.1. Personas' voices (V2.13) | D (C2 for the terms offline), V2.13 |
| **G. Coach traits** | Coach and coordinator traits (including openness, workload, discipline style), team strength and medical staff, the coaching term, carousel and GM weighting | D, F (coachability) |
| **H. Dev traits, ceilings and behaviour traits fully owned** | **Engine and edit builders implemented:** desired dev labels follow revised bands, with actual dev writes gated; breakthroughs and injury effects on bands, PT gains/losses supported. Full live ownership still requires the V2 integration acceptance run. | D, A(7), V2 integration |

Phases F and G can start before D as data (traits seeded, shown to writers) with the terms at 0, so personalities appear in stories first and in the numbers once the engine writes.

---

## 9. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| D1 | Who owns ratings after the move: Project Mu (this plan) or Madden? | Project Mu, from the 2038 offseason at the latest |
| D2 | First PC season (2037): Madden's own progression, a community tool, or this engine? | Madden's own with XP off via Sabos, unless phase C is ready by the 2037 offseason |
| D3 | In-season checkpoints, or offseason only? | **JR decided (2026-10-31): both**, one annual accounting system; mental checkpoints every four completed team games, technical midseason/end, playoff evidence included (§5.3). Receipt-driven implementation; U13 application pending. |
| D4 | How much weight performance gets against age and talent | Playing time and grade together about a quarter of a typical season's change |
| D5 | Can JR see ceilings or traits? | Ceilings never (like `true_value`); personality traits visible on player pages once seeded |
| D6 | Does Project Mu also take over retirements? | Not in this plan; Sabos's lower retirement chance for now, revisit after phase D |
| D7 | Can JR's own team's coaching choices affect his players? | Yes, the same rules as every team (JR's team is scored in `dev_quality` today) |
| D8 | Peaks: keep the 90+ count (league term) and let upkeep decide who holds the spots, or hard-cap underlying ratings at 93–95 with form for the rest? | **JR decided (2026-10-28): keep the count**, upkeep decides who (§5.10) |
| D9 | Form: build it at all? It rides on the weekly in-season write (§5.3) | **JR decided (2026-10-28): yes**, in phase E, replacing Madden's morale logic (§5.11) |
| D10 | Mental ratings: never decline, or decline last and slowest? | **JR decided (2026-10-28): last and slowest, at a rate set by the peak** (§5.4) |
| D11 | Rating ranges instead of numbers for young players on Project Mu's pages? | **JR decided (2026-10-28): dropped** (§5.14) |
| D13 | How form reaches the game: morale fixed for everyone (50 or 99) with a ratings overlay, or form written into morale itself? | **Decided (JR, 2026-10-30): morale pinned at 50 for everyone on every weekly write; form is separate from morale and is carried by a ratings overlay** (§5.11). |
| D12 | Dev trait under ceiling bands | **JR reaffirmed (2026-10-31): label follows band**, no independent promotion lottery or recurring growth benefit; ability coupling remains an integration gate (§5.7). |
| D14 | Partial-season and postseason breakouts | **JR decided (2026-10-31): review after meaningful partial-season evidence; a sustained full playoff run can independently qualify even below the normal 6–8 appearances.** Review is not guaranteed improvement (§5.9). |

---

## 10. Spec and verification status

The engine, receipt adapters and implemented explanation/writer views are documented in PROJECT_SPEC §2.21 and the ledger schema in §3.3n. Validation on 2026-10-31 included the initial 291-test progression batch and a subsequent 354-test progression/reporting/form/save/loader/watcher/writer batch. Final explanation follow-ups passed 35 numerical unit checks and 93 reporting/receipt/writer checks, including real isolated PostgreSQL temporal queries, legacy privacy filtering, projection-failure rollback and idempotent report enrichment. Isolated schemas in madden_test exercised migration idempotence, failed/stale receipts, cross-player rollback, unchanged permanent base after observed/form ingestion, per-rating annual reconciliation, fresh-evidence consumption, historical replay refusal, window-specific skill evidence and postseason review. A temporary copy of the real sample save passed actual save_writer write/readback, byte fingerprints and receipt acknowledgement; its original bytes were unchanged.

The diagnostic 2035→2036 backtest remains MAE 1.134 on 1,385 pairs. The existing five-season OVR-turnover simulation passes (90+ count 143–147, mean OVR 78.08–78.10). This baseline is not a validation of every new multi-year event, injury or personality trajectory, nor of the ~30/70 aggregate split. Candidate policy rates, opportunity/reliability minima and dev-label mapping still need career/gameplay tuning. The scratch migration was not applied to the archive or a live franchise.

Remaining integration gate: U13 must use the snapshot/fingerprint prepare/verified-ack contract, perform durable save replacement/recovery and commit the caller's transaction. Weekly progression refuses a year transition that skipped offseason reconciliation. Actual Madden dev-field changes stay gated by independent ability-assignment feasibility; personality effects stay neutral pending reviewed mappings. No live franchise was started or advanced by this work.
