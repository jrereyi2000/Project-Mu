# Project Mu: Long-Horizon Progression Fit Plan

**Status:** approved by JR (2026-12-11); building, wave 3 of 4 (gate: JR reviews the Wave-0/2 fidelity and spike report before the exit tunables are enabled in a search run).

**As built (wave 0).** U2 ran after U1 rather than beside it: U2's Verify is the real 20-season retained replay, which needs U1's `retain_players`, and both units write `tests/test_progression_long.py` (U1 creates the retention half, U2 appends the scoring half). The joint Wave-0 measurement is U2's own CLI run, recorded in `data/tuning/progression_long_measure.md` (git-ignored). The primary snapshot is `data/tuning/seasons/p5-02/snapshot.json` (CAREER-MU2026 2026 week 1) because every 2026 OffSeason snapshot on disk has **zero** rostered `years_pro==0` players (R3 confirmed), so it could not feed A6/A7 or a drafted cohort at all; the week-1 census is 2,310 rostered / 339 reference rookies / 256 drafted R1–R7 (32/32/36/40/41/35/40). A1's runway rule reads `entry_season <= horizon_last - 11` (the horizon's last season; under the player's-own-last-season reading no completed career could qualify). The A6 monotonic check is scored as one error unit per ascending adjacent pair (0 = non-increasing) and participates in `long_error`; NOT MEASURED (fewer than two measured rounds) adds the fixed 2.0. The (B) spike is post-hoc: it evaluates `evaluate_active_retirement` on every retained player-season of a 5-season replay rather than re-simulating a counterfactual, and derives health from assigned games against the measured starter mean because the retained record carries `games`, not the replay's own missed/IR weeks. Gate results are pooled across seeds (career records are a list, not a pid-keyed dict — the replay mints the same pid range per seed) with per-seed `long_error` reported separately.
**Builds on:** [`MADDEN_PILOT_AND_TUNING_PLAN.md`](../done/MADDEN_PILOT_AND_TUNING_PLAN.md) §2.4 (the offline progression fit), [`TUNING_ACCEPTANCE_THRESHOLDS.md`](../reference/TUNING_ACCEPTANCE_THRESHOLDS.md) §A1/§A2/§A6/§A7, [`TUNING_LEDGER.md`](../reference/TUNING_LEDGER.md) (P6-03/P6-05), `PROJECT_SPEC.md` §3 (tuning modules).

**Goal:** JR gets a fit that can actually see the FAILED_LONG gates — drafted career length (A1), retirement age (A2), draft-by-round survival (A6) and rookie usage (A7) — instead of a 5-season shape score whose career targets cannot measure any of them. The long fit replays 15–20 seasons from the CAREER-MU2026 snapshot, keeps per-player histories, scores completed careers directly against `data/tuning/decision_targets.json`, and only then searches — including the exit/retirement constants the current fit cannot move. Like today's fit it **recommends constants and never applies them** (`.claude/skills/tune/SKILL.md:15`).

**Delivers:**
- `engines/tuning/progression_fit.py`: `replay(..., retain_players=True)` — per-player-season histories and exit detail in the replay result; snapshot draft facts (`draft_round`) retained on players and reference rookies; `LONG_TUNABLES` (the 22 current tunables + the 7 exit constants); fast league-term calibration path.
- `engines/tuning/progression_long.py` (new): cohort extraction from retained histories, A1/A2/A6/A7 scoring against `decision_targets.json`, RPLY-window fidelity report, `python3 -m engines.tuning.progression_long <snapshot.json> --seasons 20 --seeds 0,1,2 --measure-only` CLI.
- `engines/tuning/progression_parallel.py` (new): fork `ProcessPoolExecutor` candidate pool — `evaluate_many(tasks, workers) -> [results]` in submission order.
- `engines/tuning/long_progression_fit.py` (new): `python3 -m engines.tuning.long_progression_fit <snapshot.json> --seasons 20 --budget 60 --seeds 0,1,2,3 --workers 16` — parallel search at long horizon, multi-seed finalist validation, writes `data/tuning/progression_long_fit.json` + `.md` (recommendation only).
- `engines/dev_quality.py`: `dev_rank` memoised (behaviour-preserving).
- Tests: `tests/test_progression_long.py`, `tests/test_progression_parallel.py`, `tests/test_progression_fastpath.py`.
- Docs: `PROJECT_SPEC.md` tuning entry, `TUNING_ACCEPTANCE_THRESHOLDS.md` (replay-proxy section), `TUNING_LEDGER.md` (long-fit receipt entry; no constants recorded by this plan), `.claude/skills/tune/SKILL.md` (long mode; the stale cost line corrected).

**JR's answers:** recorded in §8 ("JR decisions recorded 2026-12-11") and on the board in M-4459 — Q1 simplified hazard primary + Wave-0 spike; Q2 P1 started proxy; Q3 decided after the Wave-0 census; Q4 complement in reporting / replace in objective at a 20-season horizon; Q5 candidate pool and batch semantics approved, RNG-stream optimisation deferred; Q6 P6-05 freeze waits for the long fit; Q7 as proposed.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | The current fit replays `engines/progression.py` pure functions from a snapshot league and patches module constants in memory, always restored; it never writes the engine (`engines/tuning/progression_fit.py:7-10,182-200`; hard rule `.claude/skills/tune/SKILL.md:15`). | The long fit inherits this contract exactly: recommendation only, `patched()` around every evaluation. |
| S2 | `TUNABLES` has **22** entries (`progression_fit.py:117-140`): `AGE_BAND_OFFSET[0..5]`, `PERF_WEIGHT`, `UPKEEP_K`, `BAND_GROWTH_PER_SPREAD[*][1]`, `BAND_ROOM_FULL`, `LEAGUE_TERM_WEIGHT[*][1]`, `LEAGUE_TERM_OVR_WEIGHT[*][1]`, `STAR_OVR`, `STAR_MAX_AGE`, `MAX_SEASON_CHANGE`. No exit constant is tunable. | Wave 3 adds the 7 exit constants (S7) to make 29. |
| S3 | `replay()` returns only per-season aggregates: `{"start", "seasons": [{season, shape, exits, rookies, league_term, star_term, retention, games}], ...}` (`progression_fit.py:345-351,444-451`). `_replay` discards who left, who entered, and per-player games/starters after aggregating (`:368-383,399-411,444-447`). | A1/A2/A6/A7 are uncomputable today. Wave 0 adds opt-in retained per-player histories (§2.1); default off keeps today's return shape. |
| S4 | Career scoring today is a survivor-biased cross-section: `career_targets()` reads `data/history/nfl_careers_through_2025.csv`, scores years-pro shares and relative games shape, and explicitly does **not** score retention (`progression_fit.py:51-60,456-498,677-680`). | The long fit must score completed careers from the replay itself, not this CSV (Wave 2). |
| S5 | `league_from_snapshot` keeps `{pid, team, position, engine_position, group, age, ovr, dev, years_pro, last_games, last_prod}` (`progression_fit.py:253-256`) and builds reference rookies from `{position, engine_position, group, age, ovr, dev}` (`:272-273`). It **drops** `draft_round`/`draft_pick`/`year_drafted`, which the snapshot carries (`pipeline/save_reader/pc_save_reader.mjs:446-456,488-491`). | A6-by-round and the drafted cohorts for A1/A2 cannot be built until Wave 0 retains draft facts on players and rookie sources. Verified on disk: `data/tuning/seasons/RPLY/snapshot_2028.json` has 358 rostered `years_pro==0` players, 228 with `draft_round` 1–7 (~30–40 per round) and 130 with `null`. Coverage in the CAREER-MU2026 week-1 snapshot is **unverified** — Wave 0 counts it first (R3). |
| S6 | Rookies in the replay are cloned from the snapshot's own `years_pro==0` class, one per leaver, same position group and team (`progression_fit.py:40-41,406-411`; `engines/progression.py:1856-1864`). If the snapshot has no rookies, a roster-shaped fallback class is used (`progression_fit.py:389-390`). Verified: RPLY `snapshot_2027.json` (OffSeason stage 1) has **zero** rostered `years_pro==0` players, so a replay from it would take the fallback. | The reference-class size pins expected exits per season (S8). Wave 0 must report the actual class size for the tuning snapshot; a thin/empty class changes what the fit means. |
| S7 | Exit constants today: `RETIRE_AGE=37, RETIRE_AGE_KP=41, CUT_QUANTILE=0.10, CUT_HAZARD=0.6, EXIT_BASE=0.05, EXIT_PER_YEAR=0.06, EXIT_AGE=29` (`engines/progression.py:1744-1746`), used by `exit_hazard` (`:1790-1796`) and `shape_exits_and_rookies` (`:1822-1865`). Forced retirement is age-only (`h is None` above the retire age). | These are the Wave-3 tunables. Note S9 before assuming tuning them moves career length. |
| S8 | `shape_exits_and_rookies` scales all hazards by one factor `_exit_factor` so expected exits **equal the reference rookie class size** (`engines/progression.py:1799-1814,1847-1855`). Composition (who exits) follows age/OVR/years-pro; the *count* is pinned to the snapshot class. | Tuning `EXIT_BASE`/`EXIT_PER_YEAR`/`CUT_HAZARD` mostly **redistributes who exits**, not how many. A1/A2 medians move only through composition and the forced-retirement ages. The plan states this wherever exit-tuning results are reported (§2.4, R2). |
| S9 | The shared exit step is **calibration-only live**: `league_shape_projection` is read-only and "never retires, deletes or creates a real player" (`engines/progression.py:1868-1878,1270-1271`), called from `run_progression` to size the league-term pool (`:1355-1366`). Actual live retirements run through `retirement_policy.evaluate_active_retirement` (`pipeline/league_office_personality.py:415-447`) with `calibrated_active_policy()` (`engines/retirement_policy.py:348-371`, P3-05 curves), plus guards (`RETIRE_ACTIVE_SIGNED_OVR_MIN=75`, `signed_max_age=35`: `pipeline/league_office.py:2430-2431,2536-2540`) that the replay cannot reproduce (no contracts/status/market). | **Fidelity choice (§2.4):** primary = tune the simplified hazard directionally, labelled projection-only; a Wave-0 spike replays one horizon through `retirement_policy` to measure the transfer gap before JR is asked to trust exit-constant recommendations. Applying exit-constant recommendations later would change the live *calibration projection*, not `RETIRE_ACTIVE` — applying anything to the retirement policy is a separate follow-up. |
| S10 | `CUT_QUANTILE` is read at league-build time: `league_from_snapshot` computes `cut_line` once with the imported float (`progression_fit.py:78,279`), and the replay passes that fixed line in (`:394-395`); `shape_exits_and_rookies` only computes a cut line from `CUT_QUANTILE` when none is passed (`engines/progression.py:1844-1845`). Live recomputes it per season. | Patching `CUT_QUANTILE` alone is a **no-op in the replay today**. Wave 3 must recompute `cut_line` inside the patched block per candidate, with a test that the candidate actually changes exits (§4). |
| S11 | Targets already exist in machine-readable form: `data/tuning/decision_targets.json` (built by `engines/tuning/decision_targets.py`, output shape at `:1107-1115`) contains `career_length` drafted medians (QB 6, RB 5, WR 5, TE 6, OL 6, DL 6, LB 5, DB 5, K 6, P 6), `retirement_age` drafted medians (QB 29.12 … K 30.8), `draft_by_round` `share_started_2plus` (85/65/48/34/31/15/11%), and `rookie_usage` (n=2326, median 9, share_8plus 0.558, share_12plus 0.364) — verified by reading the file on disk; construction at `decision_targets.py:823-834,837-859,998-1029`. | Wave 2 scores against this file as-is; no target rebuild is in scope. Tolerances: A1 ±1 (±1.5 QB/K/P), A2 ±1.5, A6/A7 shares ±10pts, A7 median ±2 (`engines/tuning/decision_compare.py:112-119`); groups with n<15 are NOT_MEASURED (`decision_targets.py:68`). |
| S12 | Real A6 "started season" = 8+ games started **at the player's own position** on the weekly depth chart (`TUNING_ACCEPTANCE_THRESHOLDS.md:333-338`; implemented `decision_compare.py:1040-1100`, def. `:120,328-346`). The replay has no depth charts; it has `_starters()` — top `STARTER_SLOTS` per (team, position-**group**) by OVR (`progression_fit.py:94,283-292`) — and a per-player `starter` flag + assigned games (`:370-383`). Groups are coarse (REC lumps WR+TE; FRONT lumps DL+LB). | §2.2 defines the replay proxy (starter **and** games ≥ 8) and names its known infidelity. Wave 0 reports both proxy variants so JR can see the spread before choosing (Q2). |
| S13 | Cost, supplied measurement on PC-1 (16 cores), **not re-measured in this survey**: replay ≈5.6 s/season single-core, 2,366-player snapshot (1 season 5.4 s incl. load; 3 seasons 17.0 s). cProfile hotspots supplied: `calibrate_league_term` loop calling `compute_player_delta` per player per candidate term; per-player `random.Random(...)` construction (1.17M calls/2 seasons); `dev_rank` lookups (675k); `round()` (8.7M). Corroborating code facts: `calibrate_league_term` tries 13×13 = 169 (dev, star) pairs × the full staying pool (`engines/progression.py:112-113,1898-1900`); `compute_player_delta` constructs `Random(f"prog:{season}:{player_id}")` and calls `band_growth` (`Random(f"band:{season}:{player_id}")`) and `dev_rank` on **every** call (`:194,199,232,481`); breakdown dict rounds 13 values per call (`:296-315`). The tuning skill's "~0.8 s per season" (`SKILL.md:28`) is stale against both the measurement and the module docstring's "~8 s a season … (3,236 players, p2g)" (`progression_fit.py:62-63`). | Timing model in §2.6/§3 uses 5.6 s/season at the 2,366-player snapshot and scales by seasons × evaluations ÷ workers. Wave 0 re-measures on the actual snapshot and records N. |
| S14 | RPLY pilot window on disk (`data/tuning/seasons/RPLY/`, DB `madden_tune_rply`): `decisions_2028.md` shows A3 mean 6 PASS, A4.in_season 19.6667 PASS (accepted by JR with the week-6 caveat recorded in `TUNING_ACCEPTANCE_THRESHOLDS.md:189-192`), A5 21.8% (2026→27) then 14.1% FAIL. **Correction to the brief:** inflow is **419 newcomers in 2027 (247 drafted + 139 undrafted + 33 veteran) and 390 in 2028 (227 drafted)**, not "~247/season" total (`decisions_2027.json`/`decisions_2028.json` `observed.player_inflow`; `season_2027.md:3`/`season_2028.md:3`: 272 games, ~2,011/2,001 players with lines). RPLY A1/A2 drafted medians exist from 2027 onward (2028: A1 QB 11 FAIL … RB 6 PASS; A2 mostly PASS) and A6/A7 are NOT_MEASURED there. | Wave-0 fidelity (§2.3) compares replay seasons 1–3 only on observables the replay can produce (exits≈inflow scale, shapes, games-assigned). A3/A4/A5/`completed_games` as match outcomes are **not checkable** by the replay (no coaches, trades, FA or matches; teams are static, rookies replace leavers on the same team, `progression_fit.py:410-411`) and are listed as known blind spots, not silently skipped. |
| S15 | Determinism seams: the exit draw is keyed `Random(f"exits:{season}:{seed}")` (`engines/progression.py:1851`) and the fit keys games/perf on `(seed, sim_s)` (`progression_fit.py:321,363`); per-player noise is keyed on `(season, player_id)` inside `compute_player_delta` (`engines/progression.py:232`). Live terms in `test_progression_shape.py:163-188,360-385` pin fit-first-season == live-pool behaviour. | Behaviour-preserving optimisations must reproduce identical OVRs (Wave 1 acceptance); any RNG-stream change breaks these pins and every prior fit baseline — deferred behind JR decision Q5. |
| S16 | The ledger rule: constants are recorded per (name, version); a frozen version cannot be edited — post-freeze changes need a new version (`docs/reference/TUNING_LEDGER.md:3-5,34-36`). P6-05 (freeze declaration) is still open (`docs/CLOSE_OUT_CHECKLIST.md:450`); progression constants in the ledger today are only `AGE_BAND_OFFSET[0..5]` under `p3-04a` (`TUNING_LEDGER.md:99,107,133-142`). | This plan records **no** constants (recommendation only). Whether P6-05 waits for the long fit is JR decision Q6; if JR later applies recommendations, they land under a new ledger version with this plan's report as receipt. |

## 1. Scope

**In:**
- Wave 0: measurement-only 20-season replays at current constants (few seeds) with retained per-player histories; direct A1/A2/A6/A7 measurement; RPLY first-3-seasons fidelity report; snapshot draft-facts/reference-class census; one `retirement_policy`-through-replay spike (§2.4) to size the exit-fidelity gap. No search.
- Wave 1: parallel candidate pool (fork processes) + behaviour-preserving replay micro-optimisations, each proven output-identical on fixtures; RNG-stream change explicitly **not** bundled (needs re-baseline, Q5).
- Wave 2: extended scoring — completed-career A1/A2, A6 survival, A7 rookie games against `decision_targets.json`, with per-target detail and NOT_MEASURED handling; combined score defined (§2.5).
- Wave 3: extended tunable set (+7 exit constants, with the S10 cut-line fix), long-horizon search at reduced budget on the parallel pool, multi-seed finalist validation, recommendation report (never applied).
- Docs: spec/ledger/thresholds/skill updates listed in §7 (orchestrator-owned).

**Out (non-goals):**
- **No live-engine constant changes in any build wave.** The fit recommends; applying is a separate JR-approved follow-up for the progression/retirement owners (S1, S16). `engines/progression.py` constants, `retirement_policy` curves and guards are untouched by the build.
- No pilot/Madden runs, no PC-1 screen time, no save reads beyond the offline snapshot JSON the fit already consumes.
- No A5/A4.offseason engine work (separate live-engine items; the replay cannot see them, S14).
- No backfill of existing DBs, no schema changes, no changes to `decision_compare`'s live gate definitions or tolerances.
- No retuning of the real-NFL targets (`decision_targets.py`/`decision_targets.json` are inputs, read as-is).
- No replacement of the existing 5-season shape fit unless JR chooses it (Q4); by default the long fit complements it and both reports are produced.

## 2. Design

### 2.1 Retained histories and cohorts (`progression_fit.py`)

`replay(snapshot, seasons=5, params=None, seed=0, hold_shape=True, retain_players=False)`. Default `False` returns exactly today's shape (S3). With `retain_players=True` each `history` season additionally carries:
- `"player_seasons"`: one record per player on the roster at that season's top: `{pid, season, age, ovr, years_pro, position, engine_position, group, team, starter (bool), games (int), draft_round (int|null), draft_pick (int|null), origin ("snapshot"|"generated"), entry_season}`.
- `"exits_detail"`: one record per leaver that season: `{pid, season, age, ovr, years_pro, position, engine_position, group, forced (bool)}` where `forced` = hazard was `None` (age cliff, `engines/progression.py:1792-1793`).

Sequencing facts the records must honour (from `_replay`, `progression_fit.py:361-442`): games/starters are assigned at the season top to everyone on the roster, leavers included; exits are drawn after games; leavers do not progress; rookies are created at season end with `years_pro=0` and first appear at the next season's top. Therefore:
- **Entry season** of a generated rookie = the first `sim_s` whose top-of-roster record carries them. **Last season** of an exited player = the `sim_s` at whose top they were last recorded (the exit-iteration season — they were assigned games that season). Career length = `last − entry + 1`. A fixture test pins both off-by-ones (§4).
- **Snapshot-origin** players get `entry_season ≈ first_replay_season − years_pro` (approximation: missed seasons are invisible; flagged in every report that uses them, and they are **not** the primary A1 cohort).
- **Draft facts**: `league_from_snapshot` gains `draft_round`/`draft_pick` (null when undrafted/unset, mirroring the reader, `pc_save_reader.mjs:452-453`) on each player and on each reference rookie; generated rookies inherit their source rookie's draft facts. Undrafted generated rookies keep `draft_round=null` and form the undrafted population. If the snapshot's `years_pro==0` sources lack draft facts, Wave 0 reports coverage and Wave 2 needs JR's assignment rule (Q3) — the plan does not invent one silently.

Memory: 20 seasons × ~2.4k players ≈ 48k small records per replay — acceptable for measurement/finalist runs; search evaluations run with `retain_players=True` only when scoring needs cohorts (they do, Wave 2+), so retained records are the search-path cost and are counted in Wave-1 benchmarks.

### 2.2 Replay proxy for "started" (A6)

Real definition (S12): 8+ games started at own position. Replay proxy **P1 (recommended)**: a player-season counts as started iff `starter == True` (top-`STARTER_SLOTS` per (team, group) by OVR at season top, `progression_fit.py:283-292`) **and** assigned `games >= 8` that season. Rationale: it is the only depth-1 analogue the replay has, and the games condition mirrors the real 8-game bar using the replay's own games accounting (starter mean games minus injury-missed weeks, `:375-377`). Known infidelities, printed in the report: slots are per coarse group (REC/FRONT), not per own position; starter rank is recomputed once per season, not weekly; a starter who is injured down still counts if games ≥ 8.

Wave 0 also computes **P2** (starter flag alone, ignoring games) so JR sees the proxy spread on identical replays before choosing (Q2). Wave 2 adopts the chosen proxy; the other is reported as a sensitivity line. The proxy choice changes A6 numbers only — it never feeds the search's shape component.

### 2.3 Cohorts and gate scoring (`progression_long.py`, new)

Inputs: retained replay histories + `data/tuning/decision_targets.json`. All cohorts are **generated** rookies unless explicitly labelled snapshot-origin (fidelity diagnostics only).

- **A1 drafted career length.** Population: generated rookies with `draft_round` 1–7 and ≥12 seasons of runway (`entry_season <= last_season - 11`), so censoring is bounded. Length = seasons present from entry through last recorded season (exited players) — completed careers only for the primary median. Per decision group (QB/RB/WR/TE/OL/DL/LB/DB/K/P via `decision_compare.mu_group_of`-equivalent mapping on `engine_position`): `{n_completed, n_censored, median, mean}` vs target drafted median, tolerance ±1 (±1.5 QB/K/P). Also reported: Kaplan–Meier median treating horizon-end survivors as censored (sensitivity; Wave 0 prints both so JR can judge whether completed-only is safe). Snapshot-origin drafted players are reported separately as `A1.snapshot_origin` (truncated, report-only).
- **A2 retirement age.** Same generated-drafted cohorts; age at last recorded season for completed careers; median vs drafted target, ±1.5.
- **A6 draft by round.** Generated drafted rookies with ≥4 seasons runway (`entry_season <= last_season - 3`, mirroring the real target's class window, `decision_targets.py:1013-1015`). `started_seasons` counted by the chosen proxy (§2.2); per round 1–7: `{n, share_started_2plus}` vs target ±10pts, plus the monotonic-decline check (non-increasing shares, as in `decision_compare.py:2388-2395`).
- **A7 rookie usage.** Generated drafted rookies whose decision group is not OL (mirroring `decision_targets.py:1000-1005`), first-season assigned games: `{n, median_games, share_8plus, share_12plus}` vs target (median ±2, shares ±10pts).
- **NOT_MEASURED rule.** A group/round with `n_completed < 15` (`MIN_COHORT`, `decision_targets.py:68`) reports `NOT_MEASURED` — never a silent pass (thresholds §1 "no silent pass"). In the Wave-3 search objective a NOT_MEASURED gate contributes a fixed penalty error of 2.0 (recommendation; Q7) so the search cannot profit from an unmeasurable gate.

**RPLY fidelity (Wave 0, Stage-1 check).** The first 3 replay seasons are compared, report-only, against on-disk RPLY observables (`data/tuning/seasons/RPLY/decisions_2027.json`, `decisions_2028.json`, `season_2027.md`, `season_2028.md`, `snapshot_2027.json`, `snapshot_2028.json`): exits/rookies per season vs newcomers (419 in 2027 = 247 drafted + 139 undrafted + 33 veteran; 390 in 2028) — expect a scale gap equal to reference-class size vs true inflow, reported as a ratio, not hidden; roster size (constant by construction, `progression_fit.py:448`) vs RPLY roster slots (2,660/2,771); `count_90_plus`/mean OVR/avg age vs shapes computed from the RPLY snapshots; share of players with games > 0 vs players-with-lines (~2,011/2,001); snapshot-origin A1/A2 medians (20-season replay) vs RPLY 2028's published medians, labelled truncated-vs-full-`yoe`. Explicitly **not checked**: A3 (mean 6 PASS), A4.in_season (19.6667, JR-accepted with week-6 caveat), A5 (21.8% → 14.1%), completed_games=272 as match outcomes — the replay produces none of these (S14). Wave 0 issues no pass/fail; Wave 2's gate to JR includes the fidelity deltas, and if exits/shape deltas are large the long-fit recommendations carry that warning verbatim (Q4 decision context).

### 2.4 Exit fidelity — the head-on choice

Facts from S8/S9: the replay's exits are the calibration projection's hazards, count-pinned to the reference class; live retirements are `RETIRE_ACTIVE` through `retirement_policy` with calibrated curves and guards the replay lacks.

**Recommendation: (A) primary, (B) spike.**
- **(A) Simplified hazard, tuned directionally (primary path, Waves 0–3).** Wave 3 tunes the 7 exit constants in the replay. Results are labelled: *composition effects transfer; level effects do not* — because `_exit_factor` re-pins the count every season (S8), and because live application of these constants would change only the calibration projection pool (S9), never a real retirement. Any recommendation JR later applies to `engines/progression.py` must say so.
- **(B) Replay through `retirement_policy.evaluate_active_retirement` (Wave-0 spike only).** Build a `RetirementContext` per player-season from replay fields only: ability from OVR (a stated OVR→employability mapping, e.g. linear clamp — **unverified as a faithful stand-in**, which is part of what the spike measures), health from assigned missed/IR, opportunity `has_contract=True, market_open=False` (mirroring the sparse live context at `league_office_personality.py:421-431`), features off, policy `calibrated_active_policy()`. Run 5 seasons × 1 seed at current constants; compare exit counts, exit-age medians and A1/A2 shapes against (A) and against RPLY. Budget: spike capped at 30 min wall; if context construction dominates, report cost and stop. The spike answers: is (A)'s composition close enough to (B) that directional tuning is defensible, or does Wave 3 need to tune policy curve knots instead (a much larger space, ledger `protorunc-1` lineage — separate JR decision, Q1)?

Neither path is silently chosen: Wave 0's report carries both numbers side by side when (B) completes.

### 2.5 Combined score (Wave 2)

Per-gate error = `|observed − target| / tolerance` (tolerances S11), capped at 5.0 per gate (recommendation). `long_error` = mean of capped gate errors over measured gates (NOT_MEASURED gates add the fixed 2.0 penalty, §2.3). Search score (Wave 3) = `0.5 × shape_error + 0.5 × long_error`, where `shape_error` is the existing score's shape component only (`progression_fit.py:506-555` shape detail). The survivor-biased cross-section career component is still computed and reported (it is today's score) but excluded from the long objective, since A1/A2 now measure careers directly (Q4 covers replace-vs-complement: default = complement in reporting, replace in objective). Fewer than the required cohorts measurable at the chosen horizon degrades `long_error` via the penalty rule rather than failing the run — but the report must print which gates were penalised.

### 2.6 Parallel pool and micro-optimisations (Wave 1)

**Parallel pool** (`progression_parallel.py`): `concurrent.futures.ProcessPoolExecutor` with fork start method (Linux default), `max_workers` CLI-configurable (default `min(16, os.cpu_count() - 2)`, floor 1). Workers are initialised once with the `league_from_snapshot` result (pickled per worker via `initializer`); each task is `(params dict, seed, seasons)` and returns `(score, detail, per-season shapes)` — small payloads only, never retained histories (histories stay in measurement/finalist paths). Results are reassembled **by submission index**, never completion order, so output is deterministic for a given task list on any worker count. `patched()` mutates `engines.progression` module globals (`progression_fit.py:182-200`) — safe per-process, and the pool test asserts two workers cannot leak patches into each other or the parent. Search semantics change honestly: candidates in one coordinate pass are evaluated from the same incumbent in parallel (Jacobi-style batch: all ±step candidates scored, then the single best improving move applied, steps halved on no-improvement passes — same step/bounds machinery as `fit()` at `:565-636`, different acceptance order). Batch results are therefore **not** bit-comparable to the old sequential fit; the report says so. Seasons inside one replay stay sequential (state carries over); parallelism is across candidates and seeds only.

**Micro-optimisations, classified:**
1. **League-term base precompute (behaviour-preserving, the big one).** In `_replay`'s `progress` closure (`progression_fit.py:422-436`), `calibrate_league_term` calls `compute_player_delta` 169 times per staying player per season (`engines/progression.py:1898-1900`), but only the league/star terms vary across those calls: the returned breakdown's `unclamped_delta` at `(league_adj=0, star_adj=0)` plus `dev × league_term_weight(age, ovr)` (`engines/progression.py:320-323`) plus the star flag (`ovr >= STAR_OVR and age <= STAR_MAX_AGE`, `:238`) reproduces every candidate exactly, with the existing clamp/round block (`:248-265`) applied locally. Fast path computes the base once per player-season (killing ~168/169 of the `Random` constructions, `dev_rank` calls and breakdown `round()`s), and falls back to the full call when `hold_shape=False` or a verification flag is set. Drift risk (clamp replication) is pinned by an equivalence property test over a player grid (§4). No live-engine change.
2. **`dev_rank` memoisation (behaviour-preserving).** `functools.lru_cache` on the pure `dev_rank` (`engines/dev_quality.py:51-59`, which re-sorts `DEV_RANK` keys per call). One-line change, trivially equivalent; modest gain once (1) lands.
3. **Single RNG stream per season with counter substreams (NOT behaviour-preserving — deferred).** Replacing per-player `Random(f"prog:{season}:{pid}")` etc. (`engines/progression.py:141,232,467,481,515`) with one sequential stream changes every draw: all prior fit baselines and the live/fit pins in `tests/test_progression_shape.py:163-188,360-385` break, and the live engine would need the same change to stay in lockstep. Only if Wave-1 benchmarks still miss the timing acceptance *and* JR approves re-baselining (Q5).

**Acceptance for Wave 1:** on a fixed 3-season fixture, identical replay output (hash of per-season shapes + OVRs) with fast path on/off; measured speedup reported (target ≥3× on the calibrate-dominated path — estimate from S13 hotspots, **unverified until benchmarked**); pool results identical to serial results for a fixed candidate list at workers=1 vs 8; wall-clock scaling printed in the wave report.

### 2.7 Extended tunables and search (Wave 3)

`LONG_TUNABLES` = `TUNABLES` (22) + exit constants with proposed step/bounds (JR-settable, Q7):
`RETIRE_AGE` (int, step 1, 35–40), `RETIRE_AGE_KP` (int, 1, 38–45), `CUT_QUANTILE` (float, 0.02, 0.02–0.25), `CUT_HAZARD` (float, 0.1, 0.1–1.2), `EXIT_BASE` (float, 0.01, 0.01–0.12), `EXIT_PER_YEAR` (float, 0.01, 0.0–0.15), `EXIT_AGE` (int, 1, 26–33). `CUT_QUANTILE` requires the S10 fix: inside the patched block, recompute `cut_line` per candidate from the league's OVRs by `shape_group` (same `_quantile` helper, `progression_fit.py:209-210`) and pass it to `shape_exits_and_rookies`; test asserts a `CUT_QUANTILE` move changes the exit set in a fixture where the unpatched code does not.

Driver (`long_progression_fit.py`): snapshot → league → coordinate search over `LONG_TUNABLES` at `--seasons` (default 20) with the §2.5 combined score, `--seeds` (search seed; finalist validation runs all seeds), `--budget` **counting candidate evaluations** (each = one replay at one seed; multi-seed finalist validation is extra and itemised), `--workers`. Finalists: the search winner + the incumbent (current constants) + up to 3 runners-up from the search history, each validated on every seed in `--seeds` (default 0–4) with mean/max long_error printed; a recommendation whose gain does not survive across seeds is downgraded in the report to "single-seed only" (the P3-02 lesson, `CLOSE_OUT_CHECKLIST.md:298`). Output `data/tuning/progression_long_fit.json` (params, scores before/after per component, per-gate detail for incumbent and winner, fidelity summary carried from Wave 0, `applied: false`) + `.md`.

**Timing model** (5.6 s/season serial at 2,366 players, S13; seasons sequential, candidates parallel; effective workers ≈ workers−2 for the parent/OS):
- One 20-season replay ≈ 112 s serial (≈17 s at 3 seasons measured → linear extrapolation, Wave 0 re-measures).
- Wave 0 measurement: 3 seeds × 20 seasons ≈ 336 core-s ≈ 2 min wall on 3 workers (+ retention overhead, measured).
- Wave 3 search, budget 60 × 20 seasons ≈ 6,720 core-s ÷ 14 ≈ **8 min wall ideal; plan 15–30 min** with batch overhead and any retention cost. At 15 seasons: ≈6 min ideal. Serial equivalent ≈ 1.9 h — the reason Wave 1 precedes Wave 3.
- Finalist validation: 5 candidates × 5 seeds × 20 × 5.6 ≈ 2,800 core-s ÷ 14 ≈ 3–4 min wall.
- If the Wave-1 fast path hits ≥3×, all Wave-3 numbers divide accordingly; the wave report prints measured, not modelled, times.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Exit-hazard tuning does not transfer to live `RETIRE_ACTIVE` (S9): composition in the projection ≠ retirement-policy outcomes. | Wave-0 spike (B) vs (A) vs RPLY (§2.4). | Wave-3 exit recommendations labelled projection-only; tuning policy knots becomes a separate JR decision (Q1). Long A1/A2 scores still valid *within replay semantics*. |
| R2 | `_exit_factor` pins exit count to reference-class size every season (S8), so career-length *level* is largely set by snapshot inflow, not hazards. | Wave-0 census: reference class size vs RPLY inflow (419/390). | If class size ≈250 vs inflow ≈400, replay careers run long by construction; Wave-3 exit tuning can only redistribute. Report must show inflow arithmetic (`slots/inflow` bound, thresholds §0.2) beside every A1 number. Fixing inflow modelling is out of scope (Q4 context). |
| R3 | CAREER-MU2026 snapshot `years_pro==0` sources may lack `draft_round` or be empty (RPLY 2027 snapshot had zero, S6). | Wave-0 census on the actual tuning snapshot (5-min count). | Fallback roster-shaped class + JR assignment rule needed (Q3) before A6-by-round means anything; A1/A2 drafted cohorts then rest on the assignment. |
| R4 | Censoring: 20-season horizon truncates long careers (QB drafted p90 = 15 seasons in targets). | Wave-0 KM sensitivity vs completed-only median; runway ≥12 rule (§2.3). | Completed-only median biased short for long-career groups; KM is the fallback primary if Wave 0 shows a material gap (JR call at Wave-2 review). |
| R5 | Small cohorts at the tail: drafted K/P per season in the source pool may be ~1–2, so A1.K/A2.P may stay NOT_MEASURED even at 20 seasons. | Wave-0 prints n per group/round. | Penalty rule (§2.3) keeps search honest; gates remain report-only until measurable. No pooling invented without JR approval. |
| R6 | Started-proxy infidelity: coarse-group slots ≠ own-position starts (S12); REC/FRONT lumping may inflate WR/TE or DL/LB started shares. | Wave-0 P1-vs-P2 spread; per-round sanity vs real monotonic shape. | JR picks proxy (Q2); A6 reported as proxy-measured with the caveat printed. A position-slot replay is a separate, larger change — out of scope. |
| R7 | Parallel pool nondeterminism or patch leakage across workers (`patched()` mutates module globals). | Pool test: workers 1 vs 8 identical results; per-worker isolation fixture. | Fall back to `workers=1` correctness with sequential search; timing acceptance fails openly, Wave 3 budget cut to fit. |
| R8 | Fast-path clamp replication drifts from `compute_player_delta` if the live clamp block changes. | Equivalence property test over a (age, ovr, dev, games, terms) grid vs the full call (§4). | Fast path disabled by flag; Wave 1 ships pool-only and re-times Wave 3. |
| R9 | RNG-stream optimisation temptation breaks all baselines/live-fit pins (S15). | Deferred by design (§2.6 item 3). | Only with JR re-baseline approval (Q5); never bundled silently. |
| R10 | PC-1 contention: other sessions using cores distort timing and slow the pool. | Workers configurable; wave reports print wall + core-seconds; default leaves 2 cores free. | Reduce workers/budget; estimates re-issued from measured throughput. |
| R11 | Batch (Jacobi) search semantics differ from the sequential fit's greedy path; gains may not reproduce older recommendations. | Report prints acceptance order + per-pass candidates; incumbent always scored identically. | Accept: long fit is a new objective anyway. If JR wants sequential semantics, pool still accelerates seeds/finalists (Q7). |
| R12 | Snapshot dependence: timings and class size quoted at 2,366 players (supplied) vs skill's 2,279 and docstring's 3,236-player p2g (S13). | Wave 0 records actual N, class size, and per-season seconds on the tuning snapshot. | All downstream estimates re-scaled; no decision in §8 depends on the exact N. |

**Spike first:** Wave 0 *is* the spike, run before Waves 1–3 are approved to proceed past their first units: (i) snapshot census (draft-facts coverage, reference-class size, N, seconds/season — ~30 min), (ii) 20-season × 3-seed measurement with retained histories + A1/A2/A6/A7 + RPLY fidelity (~2–5 min compute at modelled rates, plus the (B) retirement-policy variant capped at 30 min wall). JR reviews the Wave-0 report before Wave 3's exit tunables are trusted (gate between Waves 2 and 3).

## 4. Tests (synthetic, no live DB)

Run with `pytest -m "not integration" <files>`. New fixtures build `_league`-dicts directly (the format at `progression_fit.py:275-280`) — no snapshot files, no DB.

- `tests/test_progression_long.py` → retained-history shape and off-by-ones (entry/last-season/length on a 3-season synthetic league with a forced exit); `league_from_snapshot` draft-facts retention (parent-red: raises KeyError today); generated-rookie draft_round inheritance from source; QB career-length cohort fixture (synthetic drafted QBs entering season 1, `RETIRE_AGE` patched low → completed lengths and A2 ages match hand-computed values); drafted cohorts by round fixture (two rounds with different rookie OVR/noise → A6 shares by round + monotonic check); rookie games distribution fixture (A7 median/share_8plus/share_12plus on hand-set games); censoring/runway rule (late entrants excluded, censored share printed); NOT_MEASURED below n=15; P1/P2 proxy divergence fixture (starter with games <8 counts under P2 only); `CUT_QUANTILE` candidate changes exit set (parent-red: no-op today, S10); RPLY fidelity reader against a miniature on-disk fixture (inflow ratio + unchecked-gates list always printed).
- `tests/test_progression_parallel.py` → pool == serial scores for a fixed candidate list at workers=1 and workers=4 (parent-red: module absent); results returned in submission order under jittered completion; patched params in a worker do not leak to parent or siblings; budget/seed determinism (same task list twice → identical output).
- `tests/test_progression_fastpath.py` → fast-path `progress` == `compute_player_delta` new OVR over a grid (ages × OVRs × dev traits × games × dev/star terms, incl. clamp boundaries 90/95/99 and age 29/32); full 3-season fixture replay hash identical fast-path on/off (parent-red: fast path absent → AttributeError); `dev_rank` cache equivalence trivially (same outputs, cache populated).
- Existing suites that must stay green: `tests/test_progression_shape.py` (integration, pins live/fit first-season terms — the fast path must not move them), `tests/test_progression.py`, `tests/test_tuning.py`, `tests/test_decision_targets.py`, `tests/test_decision_compare.py` (unchanged live definitions).

Parent-red discipline: each new test file is first run against the pre-wave code (or with the new flag off) and shown failing for the stated reason before the implementation lands.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`, `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md`, `docs/reference/TUNING_LEDGER.md`, `.claude/skills/tune/SKILL.md`.

### U1 (Wave 0): Retained histories + draft facts in the replay
- **Owns:** `engines/tuning/progression_fit.py`
- **Reads:** `progression_fit.py:239-451`, `engines/progression.py:1822-1908`, `pipeline/save_reader/pc_save_reader.mjs:441-504`
- **Depends on:** none
- **Done when:** `replay(..., retain_players=True)` returns §2.1 records; `league_from_snapshot` retains `draft_round`/`draft_pick` on players and reference rookies; default-off return is byte-identical to today; snapshot census (N, reference-class size, draft-facts coverage) printed by a `--census`-style run or test fixture report.
- **Verify:** `pytest -m "not integration" tests/test_progression_long.py -k "retain or census or draft"` → retained-record and off-by-one tests pass; existing progression tests unchanged.

### U2 (Wave 0): Long scoring + RPLY fidelity + retirement-policy spike
- **Owns:** `engines/tuning/progression_long.py` (new), `tests/test_progression_long.py` (new, scoring half)
- **Reads:** this plan §2.2–2.4, `engines/tuning/decision_targets.py:67-68,823-859,998-1029`, `engines/tuning/decision_compare.py:112-119,169-177,2020-2067,2368-2418`, `engines/retirement_policy.py:348-371,607-621`, `data/tuning/seasons/RPLY/decisions_2028.md`
- **Depends on:** U1's record shapes (interface fixed in §2.1, so U2 can build against synthetic fixtures in parallel)
- **Done when:** `python3 -m engines.tuning.progression_long <snapshot> --seasons 20 --seeds 0,1,2 --measure-only` writes JSON+MD with A1/A2/A6/A7 (P1 and P2), KM sensitivity, censored shares, RPLY fidelity table (incl. unchecked gates), and the (B)-spike comparison or its timed-out note; no search; seconds/season measured and printed.
- **Verify:** `pytest -m "not integration" tests/test_progression_long.py` → cohort fixtures (QB lengths, by-round drafted cohorts, rookie games) pass; Wave-0 run completes 3×20 seasons within ~15 min wall on PC-1.

### U3 (Wave 1): Parallel candidate pool
- **Owns:** `engines/tuning/progression_parallel.py` (new), `tests/test_progression_parallel.py` (new)
- **Reads:** `progression_fit.py:345-451,565-636`, this plan §2.6
- **Depends on:** U1/U2 merged (pool evaluates the same `replay`+score path)
- **Done when:** `evaluate_many` returns submission-ordered results identical to serial for a fixed task list at workers 1 and 8; patch isolation test passes; a 12-candidate × 3-season benchmark prints wall/core-seconds.
- **Verify:** `pytest -m "not integration" tests/test_progression_parallel.py` → all pass.

### U4 (Wave 1): Behaviour-preserving micro-optimisations
- **Owns:** `engines/tuning/progression_fit.py` (fast-path `progress` closure only), `engines/dev_quality.py` (`dev_rank` cache), `tests/test_progression_fastpath.py` (new)
- **Reads:** `engines/progression.py:157-323,1888-1908`, `progression_fit.py:413-436`, `engines/dev_quality.py:51-59`, this plan §2.6
- **Depends on:** U1 merged (same file, sequential wave-internal order: U4 after U1, never concurrent with U3 on `progression_fit.py` — U3 owns only its new file)
- **Done when:** fixture replay hash identical with fast path on/off; grid equivalence test passes; 3-season benchmark speedup measured and reported (target ≥3×; if missed, report why and what dominates now); RNG streams untouched.
- **Verify:** `pytest -m "not integration" tests/test_progression_fastpath.py tests/test_progression.py` → pass; `tests/test_progression_shape.py` integration pins unchanged (terms still (1.0, 0.0) fit-first-season etc.).

### U5 (Wave 2): Combined score + long-scoring integration
- **Owns:** `engines/tuning/progression_long.py` (score/report half), `engines/tuning/progression_fit.py` (`fit()` glue: optional long scorer, defaults off)
- **Reads:** `progression_fit.py:506-636`, `progression_long.py` (U2), this plan §2.3/§2.5
- **Depends on:** U2, U4 (scoring must run on the fast replay for search economics)
- **Done when:** §2.5 combined score exposed (`score_long` + combined in one dict per evaluation); per-gate detail carries {gate, n, observed, target, tolerance, error, status}; NOT_MEASURED penalty rule implemented; old 5-season score still produced unchanged when long scoring is off.
- **Verify:** `pytest -m "not integration" tests/test_progression_long.py tests/test_tuning.py` → pass incl. penalty/NOT_MEASURED fixtures.

### U6 (Wave 3): Extended tunables + long search driver + finalist validation
- **Owns:** `engines/tuning/long_progression_fit.py` (new), `engines/tuning/progression_fit.py` (`LONG_TUNABLES` + `CUT_QUANTILE` cut-line fix only)
- **Reads:** `progression_fit.py:117-140,182-200,209-210,279,394-395`, `engines/progression.py:1744-1746,1844-1845`, `progression_parallel.py` (U3), this plan §2.5–2.7
- **Depends on:** U3, U5; **JR gate:** Wave-0/2 fidelity + spike report reviewed before exit tunables are enabled in a search run (Q1)
- **Done when:** `python3 -m engines.tuning.long_progression_fit <snapshot> --seasons 20 --budget 60 --seeds 0,1,2,3 --workers 16` completes within the §2.7 timing envelope (measured, printed), writes `progression_long_fit.json/.md` with incumbent-vs-winner per-gate detail, multi-seed finalist table (single-seed gains flagged), the S8 composition/volume warning, and `applied: false`. No engine file touched.
- **Verify:** `pytest -m "not integration" tests/test_progression_long.py tests/test_progression_parallel.py` → pass incl. `CUT_QUANTILE` exit-set fixture; one full driver run on the tuning snapshot recorded in the wave report with wall time, evaluations, and worker count.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 | U1, U2 | — | Measurement only, no search. U2 builds against §2.1's fixed record shapes with synthetic fixtures while U1 lands the real retention; both finish with one joint 20-season measurement run. |
| 1 | U3, U4 | Wave 0 | Speed before search. U3 owns only its new files; U4 touches `progression_fit.py`/`dev_quality.py` — no shared files, safe in parallel. |
| 2 | U5 | Waves 0–1 | Scoring on retained histories, running fast enough to search with. Single unit. |
| 3 | U6 | Wave 2 + JR fidelity gate (Q1) | Search driver + exit tunables, only after the spike says how much to trust them. |

**File ownership check:**

| File | Unit |
|---|---|
| `engines/tuning/progression_fit.py` | U1 (Wave 0), then U4 fast-path hunk (Wave 1), U5 glue (Wave 2), U6 tunables/cut-line (Wave 3) — sequential waves, never two units in one wave |
| `engines/tuning/progression_long.py` | U2 (Wave 0), U5 (Wave 2) |
| `engines/tuning/progression_parallel.py` | U3 |
| `engines/tuning/long_progression_fit.py` | U6 |
| `engines/dev_quality.py` | U4 |
| `tests/test_progression_long.py` | U2 scoring fixtures, extended by U5/U6 (sequential waves) |
| `tests/test_progression_parallel.py` | U3 |
| `tests/test_progression_fastpath.py` | U4 |
| `PROJECT_SPEC.md`, thresholds, ledger, tune skill, this plan | orchestrator (shared) |

## 7. Spec changes when built

- `PROJECT_SPEC.md` §3 tuning entry: add `progression_long.py`, `progression_parallel.py`, `long_progression_fit.py` with the long-horizon method, the exit-count pinning caveat (S8), the started-proxy definition, and measured cost on the tuning snapshot; correct the "~0.8 s/season" implication by pointing at measured values.
- `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md`: new subsection (replay proxies) recording the P1/P2 started proxy, generated-cohort/runway/censoring rules, NOT_MEASURED penalty, and the RPLY fidelity limits (A3/A4/A5 not replay-checkable). Live gate definitions unchanged.
- `docs/reference/TUNING_LEDGER.md`: receipt entry for the long-fit report (recommended constants listed as *unapplied*; no ledger rows added — rows only when JR approves application, under a new version per S16).
- `.claude/skills/tune/SKILL.md`: add the long-fit mode (measure → search → finalist validation), keep the never-apply hard rule verbatim, replace the stale replay-cost line with the Wave-0 measured figure.
- Repository Layout: the three new `engines/tuning/` modules above.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | **Exit fidelity:** tune the simplified hazard directionally (projection-only effect), or replay exits through `retirement_policy.evaluate_active_retirement` and tune policy curves? | Simplified hazard as primary (fast, shared with live calibration), with the Wave-0 (B) spike quantifying the gap; escalate to policy-knot tuning only if the spike shows material divergence. Either way, recommendations for `engines/progression.py` exit constants must be labelled projection-only (S9). |
| Q2 | **Started-season proxy:** P1 (replay-starter **and** games ≥ 8) or P2 (starter flag alone)? | P1 — closest analogue of the real 8+ definition; Wave 0 prints both so the cost of the choice is visible before it is locked. |
| Q3 | **Draft-round assignment** if the tuning snapshot's rookie sources lack usable `draft_round` coverage (R3): clone-only (cohorts shrink), or assign rounds by within-class OVR quantile? | Decide after the Wave-0 census; until then A6-by-round is reported with its true n and no invented assignment. |
| Q4 | **Replace or complement** the existing 5-season shape fit? And horizon 15 vs 20 seasons? | Complement in reporting, replace in objective (cross-section career component reported, not searched — §2.5). Horizon 20 for measurement/finalists (runway + censoring), 15 acceptable for search passes if timing demands; cost scales linearly (§2.7). |
| Q5 | **Parallelisation + RNG streams:** approve the candidate pool and batch search semantics (§2.6)? Approve deferring the single-RNG-stream optimisation (requires full re-baseline) unless Wave-1 benchmarks miss target? | Approve pool + batch semantics now; defer RNG-stream change — it buys speed only by invalidating every prior baseline and the live/fit determinism pins (S15). |
| Q6 | **P6-05 freeze timing:** does the freeze declaration wait for the long fit, and if JR later applies its recommendations, under a new ledger version? | Freeze need not wait for *measurement* (recording nothing changes nothing); but any applied long-fit constants must land post-freeze under a new version with the long-fit report as receipt (S16). JR may still choose to sequence freeze after Wave 3 for cleanliness. |
| Q7 | **Search budget/seeds/workers and score details:** budget 60 evaluations at 20 seasons, seeds 0–4 for finalists, 14–16 workers; per-gate error cap 5.0; NOT_MEASURED penalty 2.0; exit-tunable bounds in §2.7? | As proposed — total Wave-3 wall ≈15–30 min at modelled rates; re-issue from Wave-0/1 measured throughput before the search run. |

### JR decisions recorded 2026-12-11

- **Q1:** Agree with the recommendation — simplified hazard tuned directionally (labelled projection-only), Wave-0 spike (B) quantifies the gap before Wave 3.
- **Q2:** P1 (replay-starter and games ≥ 8).
- **Q3:** Decide after the Wave-0 census (no assignment rule chosen now).
- **Q4:** Accept the recommendation (complement in reporting, replace in objective); **20-season horizon**.
- **Q5:** Accept the recommendation (candidate pool + batch semantics approved; RNG-stream optimisation deferred).
- **Q6:** **Wait for the long fit** — the P6-05 freeze declaration waits until the long fit lands and rechecks (overrides the table's "need not wait for measurement" note).
- **Q7:** As proposed (budget 60 at 20 seasons, seeds 0–4 finalists, 14–16 workers, per-gate cap 5.0, NOT_MEASURED penalty 2.0, exit-tunable bounds as in §2.7; re-issue from measured throughput).

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 0 | `lh-u1-retain` | `~/.local/share/opencode/worktree/404d9f/lh-u1-retain` | merged (`e5946106`); Verify 6 passed + 56 passed; default-off output hash-identical to `HEAD` on a synthetic fixture; census on `p5-02`: 3,238 players / 2,310 rostered / 339 reference rookies, 256 drafted R1–R7 (32/32/36/40/41/35/40), 83 undrafted | `1b125bc3` |
| U2 | 0 | `lh-u2-long-scoring` | `~/.local/share/opencode/worktree/404d9f/lh-u2-long-scoring` | merged (`7b04c520`); Verify 18 passed; real run 5.80 s/season (383 s, 3×20), long error P1 1.33, no NOT MEASURED gate, fidelity + (B) spike 626 vs 1,718 exits | `72115969` |
| U3 | 1 | `lh-u3-parallel` | removed | merged (`9c7f42dd`); Verify 12 passed on main (after U4); bench 12×3 seasons, 12 workers: 454.2 s serial → 82.3 s pool (5.52×, ideal 37.9 s), cores +4%, results identical and submission-ordered | `266e0bae` |
| U4 | 1 | `lh-u4-fastpath` | removed | merged (`36cf3094`); Verify 91 passed on main; real-snapshot 3-season replay hash **identical** fast on/off (independent check), 41.2 s → 4.4 s; `test_progression_shape.py` 12 skipped (no `mu_scratch_*` shape DB on this box — auditor can run it) | `362b88c3` |
| U5 | 2 | `lh-u5-combined` | removed | merged (`54bd0368`); Verify 160 passed on main; combined 1.0756 = 0.5 × shape 0.4354 + 0.5 × long 1.7159 at 5 seasons (20 A1/A2 gates penalised, as designed); default `fit()` output byte-identical | `b8d3cc68` |