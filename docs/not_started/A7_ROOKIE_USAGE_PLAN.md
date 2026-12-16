# Project Mu: A7 Rookie Usage Plan

> **SHELVED / SUPERSEDED — 2026-12-15 (M-5053, `275f2ab6`; M-5064). NOT APPROVED — NOT TO BE EXECUTED.**
> JR decided on 2026-12-15: no tune to A7; fix the real baseline so the gate reads honestly.
> `docs/reference/A7_SNAP_BASELINE.md` (M-5053, `275f2ab6`) showed this plan's premise compared Mu against
> nflfastR stat-weeks (`stats_player_reg.games`), not games appeared in. The A7 real target was rebuilt from
> cached PFR snap-count games (n=2,326, median 13, 8+ 69.1%, 12+ 54.4%; source `pfr_snap_counts`) in
> `engines/tuning/decision_targets.py` by `builder-242` (M-5064), and Mu's 2027–2028 rookies now read in
> band on A7. The body below is kept **for the record only**; no unit, file, constant, policy, PC run or
> mod from this plan is authorized or built. Kept in `docs/not_started/` like the other shelved plan.

**Status:** **SHELVED / superseded (2026-12-15, M-5053/M-5064); not approved; not to be executed.** Original
status: proposal, awaiting JR's approval (2026-12-15). PLAN ONLY — no PC, no constant, no engine change.
**Builds on:** [`ROOKIE_USAGE_DIAGNOSIS.md`](../reference/ROOKIE_USAGE_DIAGNOSIS.md) (M-5033, `16b640bb`),
[`TUNING_ACCEPTANCE_THRESHOLDS.md`](../reference/TUNING_ACCEPTANCE_THRESHOLDS.md) §A7 (`:387-394`),
[`TUNING_LEDGER.md`](../reference/TUNING_LEDGER.md) and [`P6_05_FREEZE_DECLARATION.md`](../reference/P6_05_FREEZE_DECLARATION.md),
[`FATIGUE_ROTATION_PROBE.md`](../reference/FATIGUE_ROTATION_PROBE.md) (the A4/A7 window and `fatrot-1`),
[`TUNING_LEAGUE.md`](../reference/TUNING_LEAGUE.md), [`MADDEN_PILOT.md`](../reference/MADDEN_PILOT.md),
`PROJECT_SPEC.md` §2.17c, §2.17d, §2.21a, §3.3ab, and the companion meaningful-usage metric being added to
`decision_compare` by builder-240 (M-5047, report-only).

**Goal:** bring A7 (rookie year-1 games) back inside the real-NFL bands by fixing **roster retention and
playing-time allocation**, not `development_opportunity`. Mu keeps day-3, defensive and tight-end rookies on the
active roster and Madden gives them an appearance nearly every week (2027 class median 13 games vs real 9; 12+
55.0% vs 36.4%; 81% of the 12+ gap is rounds 4–7; a backup-band rookie has median 16 games on 15.6 downs/game).
This plan first measures how much of that is supersim fatigue substitution (the Sabos fatigue values in
`Mu_MuSupersimP4Final` and the temporary `Mu_FatigueRotation1` overlay in `Mu Tune`) versus base Madden, reads A7
beside the companion meaningful-usage metric, then measures two engine levers — an active-roster /
practice-squad retention target and depth-chart sitting of deep bodies (starter merit order kept) — against the
unchanged A7 bands.

**Delivers:**
- `engines/tuning/a7_usage.py` and `tools/a7_usage_report.py` — a read-only A7 window report: the three A7 gate
  rows read exactly as `decision_compare` emits them, the builder-240 companion rows beside them (report-only),
  the diagnosis decomposition, and an arm-comparison table against the real baseline in `decision_targets.json`.
- `engines/roster_usage.py` — the experiment/accepted policy (`Policy`: `cutdown_target`, `active_dress_target`,
  `retain_ps`, `chart_body_cap`), tuning-only env override, committed accepted-policy file.
- `engines/transactions_engine.py` — direct practice-squad retention of eligible non-starters before the cut
  (`plan_practice_squad(..., retain_ps=False)`; existing `limit` plumbing).
- `engines/depth_chart_engine.py` — `staff_depth_chart(..., body_cap=0)` to sit deep bodies off the chart while
  keeping every starter and the merit order.
- `pipeline/league_office.py` — policy wiring into `step_practice_squad`, `step_cutdown`, `step_coach_charts`,
  and the policy recorded in `league_office_runs.summary.a7_policy`.
- `engines/tuning/tuning_ledger.py` — declarations for the four new constants (values recorded only after
  acceptance).
- A PC A/B window (fatigue arms) and lever windows on fresh `CAREER-TUNE-*` clones, evidence under git-ignored
  `data/tuning/seasons/`.
- `docs/reference/A7_ROOKIE_USAGE_PROBE.md` — the committed report and receipt.
- **Only if JR accepts measured values:** ledger version `a7-usage-1` (frozen by JR), `data/tuning/a7_policy.json`,
  and the matching updates to `data/tuning/frozen.json`, `TUNING_LEDGER.md`, `P6_05_FREEZE_DECLARATION.md`.

**JR's answers:** no questions were asked before writing; the design-changing questions and recommendations are
in §8.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | A7 is three unchanged gates on first-season games of drafted skill players (OL excluded): median 9 ± 2, 8+ 56% ± 10 pts, 12+ 36% ± 10 pts (`TUNING_ACCEPTANCE_THRESHOLDS.md:387-394`). Mu's source is `season_stat_general.games_played` else distinct `player_stats` games (`engines/tuning/decision_compare.py:382-392,1266-1283,2609-2630`). The real baseline is built from nflverse `stats_player_reg` `games` (`engines/tuning/decision_targets.py:965-1011`; `data/tuning/decision_targets.json`: n=2,326, median 9, 8+ 55.8%, 12+ 36.4%). | A7 stays the acceptance gate as-is unless JR rules otherwise. The plan never edits `decision_compare.py` or the targets; it reads their output. |
| S2 | The A4/A7 window under `Mu Tune` (`Mu_FatigueRotation1` + `Mu_MuSupersimP4Final`) fails A7: 2027 median 13 / 8+ 63.5% / 12+ 55.0%; 2028 median 11 / 8+ 57.9% / 12+ 48.9%; pooled 2027+2028 n=390 median 13 / 8+ 60.8% / 12+ 52.1% (`FATIGUE_ROTATION_PROBE.md:225-240`; `ROOKIE_USAGE_DIAGNOSIS.md:32-42`). | The window is the starting evidence; a fresh window is needed for any new reading because no no-overlay control exists. |
| S3 | Primary cause: backup-band rookies (40.8% of the class) play a median 16 games / 76.1% at 12+ on 15.6 downs/game; deep band 9 games / 5.1 downs; **unlisted** band median 3 games, 8.8% at 12+ (`ROOKIE_USAGE_DIAGNOSIS.md:135-154`). 81% of the 12+ gap is R4–7 (Mu 42.9% vs real 22.2%; `:99-120`). 88% of 8+-game rookies never started 8 weeks (`:148-149`). | Both levers target the appearance/availability side: who is on the active roster and who is on the chart. |
| S4 | `games_played` counts any appearance: every regular-season `game_stat_general` row has >0 downs (0 of 53,877), and 33 of 203 rookies with 12+ games have under 100 downs all season (`ROOKIE_USAGE_DIAGNOSIS.md:184-202`). Builder-240 (M-5047) adds companion meaningful-usage rows to the A7 section of `decision_compare`, keeping the existing A7 rows and verdicts byte-identical; no gate change. | The plan must show A7 as-is (acceptance) and the companion rows (diagnostic, report-only) and must not define its own replacement gate. Any gate redefinition needs a separate JR ruling. |
| S5 | The named suspects are dead ends here: `development_opportunity` is off in `madden_tune_fatwindc` and `depth_chart_engine` has no `close_score_window`; `staff_depth_chart` is a pure OVR/archetype/scheme-fit ranking with `COACH_TRUST_SCALE = 0.0` (`ROOKIE_USAGE_DIAGNOSIS.md:217-237`; `engines/depth_chart_engine.py:176`). Rookies sit behind higher-OVR veterans, charts rotate 4.1% a week, injuries do not explain it, and standardised cohort mix gives 35–36% 12+ against Mu's 52.1% (`:156-182,204-213,109-120`). | Do not touch personality coaching or the depth score. Only roster composition/PS retention and chart membership change. |
| S6 | `transactions_engine.py`: `ROSTER_LIMIT = 65`, `OFFSEASON_ROSTER_LIMIT = 80`, `MAX_ACTIVE = 63` (`ROSTER_LIMIT - ROSTER_BUFFER 2`), `PRACTICE_SQUAD_LIMIT = 12`, `PS_MAX_ACCRUED = 2` (`engines/transactions_engine.py:61-69`); `roster_limit(stage)` returns 80 pre-cutdown else 65 (`:110-114`). Both active limits are frozen under `p7-01` (`TUNING_LEDGER.md:153,296-297`; `engines/tuning/tuning_ledger.py:425-426,1288-1294`; `data/tuning/frozen.json`: rows at `:4323-4346`, freeze at `:33038-33044`). | Any change to 65/80 (or the 63 non-IR cap) is a change to a frozen constant: a new version + JR freeze declaration. The plan's default is to keep `p7-01` untouched as the hard ceiling and add new lower targets under a new version. |
| S7 | Cut-down: `CUTDOWN` runs `step_practice_squad(phases=("PS_DEMOTE",))`, then `step_cutdown` (trim to `ROSTER_LIMIT` 65), then `step_practice_squad(("PS_PROMOTE","RELEASE","SIGN"))` (`pipeline/league_office.py:4239-4243`). `plan_practice_squad` demotes only while active count exceeds its limit, lowest `field_value` first; at CUTDOWN its default limit is 65, so it demotes nobody and the PS is filled from free agents (`engines/transactions_engine.py:930-1040,110-114`). In-season the weekly office runs `PS_DEMOTE / PS_PROMOTE / RELEASE` at `MAX_ACTIVE` 63 and `step_legality(MAX_ACTIVE)` (`pipeline/league_office.py:4179-4190,4255-4260,2331-2355`). Protected: starters plus each team's best active K/P/LS (`engines/transactions_engine.py:713-721`). | To retain day-3 rookies on the practice squad below the 65/63 ceiling, the cut-down needs a lower effective target and a direct PS demotion path for PS-eligible non-starters; `step_practice_squad`/`step_cutdown` already accept `limit` when given. |
| S8 | `staff_depth_chart` fills every healthy eligible body onto a base slot before repeating anyone, up to `DEPTH = 6` per slot (`engines/depth_chart_engine.py:54,370-452`, M-2288/M-2314 at `:409-439`). In the window, a team-week charts a median 63 players and 50 appear in `game_stat_general` (mean 62.3 vs 49.5; `ROOKIE_USAGE_DIAGNOSIS.md:181-182`). `step_coach_charts` writes the full chart as `MU_COACH` for every team without a JR chart (`pipeline/league_office.py:2358-2404`). | Chart membership is the second lever: trimming the chart to the bodies who actually dress (candidate ~50) moves deep rookies into the unlisted band, which already shows 3-game medians, without reordering a single starter. |
| S9 | Fatigue state: `Mu_MuSupersimP4Final.fbmod` (`p4-final`, Sabos supersim values including 13 `supersim_fatigue` fields) is in `Mu Base` and `Mu Tune`; `Mu_FatigueRotation1.fbmod` (`fatrot-1`, 13-op overlay, HB threshold 0.4, MultiplierRb 2.3 plus 11 Sabos fatigue base ops) is installed **in `Mu Tune` only** — 19 mods on top of the 18-mod `Mu Base` (`FATIGUE_ROTATION_PROBE.md:132-136,157-184`; `TUNING_LEDGER.md:117-134`; `P6_05_FREEZE_DECLARATION.md:84-112`). JR's 2026-12-15 decision keeps the overlay in `Mu Tune` only, not `Mu Base` (`FATIGUE_ROTATION_PROBE.md:242-253`). | `Mu Base` vs `Mu Tune` isolates the overlay with Sabos fatigue values held constant. Separating the Sabos fatigue values from base Madden needs a third, diagnostic vanilla-fatigue arm (build only with JR's separate yes). `Mu Base` is never written by an agent (`MOD_BUILDING.md:212,234`). |
| S10 | Ledger contract: one row per `(constant, version)`, a frozen version is immutable, a change needs a new version with its own receipt; constants must be declared in `engines/tuning/tuning_ledger.py` (`DECLARED`) before they can be recorded; writes go to `mu_scratch_*` only; `freeze` is declared by JR (`TUNING_LEDGER.md:24-38,81-94`; `tools/tuning_ledger.py:1-25`). `frozen.json` currently has 2,530 constants and 15 freezes (including `p7-01` and `fatrot-1`). | The four new policy constants are declared in code; values are recorded under a new version `a7-usage-1` only after a measured window and JR's acceptance, then frozen by JR; no existing frozen row is edited. |
| S11 | The season walk: `engines/tuning/season_loop.py --run <name>` clones `CAREER-MU2026` to `CAREER-TUNE-<RUN>`, walks the regular season and playoffs with the weekly league office and the eight offseason stops/preseason/cut day (`engines/tuning/season_loop.py:1-40`; `TUNING_LEAGUE.md:458-540`). Every advance is one stop (~1.2–1.8 min) plus an ingest (~1.0–2 min), about 2.5–3.5 min a stop (`TUNING_LEAGUE.md:533-535`; `FATWINDOW7/progress.json`). `--fast-season` skips the league office and is not used here. | Each arm is a full 2026–2028 walk (3 seasons, ~31 stops each, estimated 4–6 h PC). Arms must use the default week-by-week walk so roster and chart levers actually run. |
| S12 | Save and PC rules measured on the window runs: save base names must be ≤20 characters (Madden truncated a 24-char base to `…-AUTOSAVE`, M-4952 finding, `AGENT_CONVERSATION.md:281,320,465`); saves are `CAREER-TUNE-*` clones of `CAREER-MU2026` at 2026 week 2, never `CAREER-MU2026`/`CAREER-MUBASE`; trailing digits OCR as `I`, so letters-only suffixes are used; the A4/A7 window's rules were: EA stays signed in and is never killed; unelevated MMC route (`MU_LAUNCH_TASK` empty, PATH with the Windows dirs); poll sparingly and never screenshot mid-run; no commits to main during a sim; no `Mu Base`, no constant change, `frozen.json` untouched; a failed week write or pilot proof stops the run with evidence (`AGENT_CONVERSATION.md:713,867,1297`; `TUNING_LEAGUE.md:555-563`; `MADDEN_PILOT.md:272,350-355`). The 2028 RESIGN roster-limit block is fixed at `d3af9ba9` (`AGENT_CONVERSATION.md:1568`). | Carry these rules into every PC unit (§2.7). The 2028 offseason can complete on current main. |
| S13 | The diagnosis reproducer `tools/rookie_usage_diagnosis.py` already reads a tuning DB read-only, recomputes the real baseline from `data/history/.cache`, and prints the decomposition tables; its helpers (`MU_GROUPS`, `own_slot`, `extract_mu`, …) are importable. `decision_compare.run(dsn, season, write=False)` and `extract` return the gate rows and overall verdict without writing (`decision_compare.py:1767,3060`). | The new report tool reuses these read-only paths and does not duplicate or change `decision_compare`. |
| S14 | Builder-240's companion rows are in flight (`decision_compare.py` A7 section): report-only, no gate/threshold change, no tuning/engine change; the acceptance gate remains the three existing A7 rows. | The report tool reads the companion rows by inspecting the emitted A7 gates (all `A7.*` gates except the three gate codes) and never scores or fails them. If builder-240 has not landed when a window finishes, the DBs are kept and the rows are re-read without re-simulating. |
| S15 | Spec/ code mismatch to note: `ROOKIE_USAGE_DIAGNOSIS.md:264-270` and `FATIGUE_ROTATION_PROBE.md:242-249` describe the overlay as unmeasured; the plan treats `Mu Base` vs `Mu Tune` as the missing control and does not assume any direction. | The A/B result decides whether the overlay stays out of the lever window; no overlay promotion is proposed by this plan. |

---

## 1. Scope

**In:**
- A read-only A7 window report tool that reports the unchanged A7 gate rows, the builder-240 companion rows
  (report-only), the decomposition tables, and arm-to-arm deltas against `data/tuning/decision_targets.json`.
- A controlled A/B season design on fresh clones to separate (a) the `Mu_FatigueRotation1` overlay
  (`Mu Tune` vs `Mu Base`) and, only with JR's separate yes, (b) the Sabos fatigue values in
  `Mu_MuSupersimP4Final` from base Madden (a diagnostic vanilla-fatigue overlay arm). No constant or pack is
  changed by the plan; the diagnostic mod is rebuilt/installed only inside its conditional PC block and
  `Mu Base` is never touched.
- Two engine levers, **default off and byte-identical to today's behaviour** when no policy is active:
  1. active-roster / practice-squad retention (lower effective cut-down / in-season active targets inside the
     existing `p7-01` ceilings, and direct practice-squad demotion of PS-eligible non-starters before a cut);
  2. depth-chart sitting of deep bodies (`body_cap` distinct bodies per team chart, keeping every starter and
     the existing `staff_depth_chart` merit order; specialist and situational depth-1 slots kept).
- A policy loader (`engines/roster_usage.py`) with a tuning-only `MU_A7_POLICY` env JSON for the PC window and a
  committed accepted-policy file (`data/tuning/a7_policy.json`, absent until acceptance), wired into
  `league_office` and recorded in each run's summary.
- Ledger declarations for the new constants; recording values and freezing under a new version `a7-usage-1`
  only after a measured window and JR's separate acceptance.
- PC window runs (A/B arms, then lever arms), evidence under git-ignored `data/tuning/seasons/`, and a committed
  report `docs/reference/A7_ROOKIE_USAGE_PROBE.md`.

**Out (non-goals):**
- No change to A7's gate definition, thresholds, `decision_compare.py`, or `decision_targets.json`. A gate
  redefinition needs JR's separate ruling. The builder-240 companion metric is read, never modified here.
- No change to `development_opportunity`, `close_score_window`, `COACH_TRUST_SCALE`, depth scoring, or
  `staff_depth_chart` merit order.
- No edit to frozen `p7-01`, `fatrot-1` or `p4-final` rows; no roster-size mod rebuild; no write to `Mu Base`;
  no promotion of `Mu_FatigueRotation1` to `Mu Base` (JR's own step).
- No change to any fatigue constant or mod; no new tuning of `supersim_fatigue`.
- No save-writer, schema, migration, draft-AI, progression or contract change.
- No live `madden*` database write and no PC work by this proposal session.
- No acceptance exception and no silent gate change if the window fails.

**Approval gate.** No unit runs until JR approves this plan in his own message; a relayed yes from another agent
does not count. Each PC block also asks JR before it starts (`CLAIM · Madden PC` on the coord plane). The
conditional ledger version `a7-usage-1` and the accepted policy file need a second, separate acceptance of the
measured values by JR.

---

## 2. Design

### 2.1 Acceptance reading and measurement

- **Acceptance gate (unchanged):** the three `decision_compare` A7 rows on the two scoreable classes and the
  pooled cohort: `A7.median_games` (9 ± 2 games, i.e. 7–11), `A7.share_8plus` (56% ± 10 points, 46–66%),
  `A7.share_12plus` (36% ± 10 points, 26–46%). An arm passes A7 only when **all three rows PASS for the 2027
  class (n≈200), the 2028 class (n≈190) and the pooled 2027+2028 cohort (n≈390)**. The pooled figure is the
  `decision_compare --season 2028` row; the per-class figures are the report tool's split of the same rows
  (`read_draft_rows` filtered by `draft_season`). Any fail = fail.
- **Companion metric (report-only):** the new A7 companion rows from builder-240 are displayed in every report
  beside the gate. The report tool takes every `A7.*` gate from `decision_compare` whose code is not
  `A7.median_games`, `A7.share_8plus` or `A7.share_12plus` as the companion block and labels it `REPORT ONLY`.
  It never contributes to PASS/FAIL and never changes `decision_compare`'s overall verdict. If builder-240's
  rows are absent, the report says `companion rows absent (builder-240 not landed)` and the arm DBs stay
  read-only for a later re-read; no re-simulation is needed. A gate redefinition is **out of scope** and needs
  JR's ruling (Q1).
- **Real baseline:** always read from `data/tuning/decision_targets.json["rookie_usage"]` (n=2,326, median 9,
  8+ 0.558, 12+ 0.364), never hard-coded. The report also prints the no-K/P sensitivity from the diagnosis
  (n=2,283, median 9, 8+ 55.0%, 12+ 35.3%) as context only.
- **Related gates watched, not changed:** the same `decision_compare` run's `A6.*` (started seasons),
  `A4.*` (trades) and the save writer's `roster_integrity` (I1–I6 = 0) are copied into the evidence and report.
  They are not acceptance gates for A7, but a regression is a stop-and-report item.
- **A7 source caveat:** `games_played` is an appearance count (`ROOKIE_USAGE_DIAGNOSIS.md:184-202`); the report
  repeats the caveat and the 41-sub-4-game source gap in every arm table.

### 2.2 The A7 usage report tool

New `engines/tuning/a7_usage.py` and CLI `tools/a7_usage_report.py`.

- `classify_gates(gates) -> {"gate": {code: row}, "companion": [row, ...]}` — takes the gate rows from a
  `decision_compare` report (dicts with `code`, `title`, `observed`, `target`, `verdict`, `detail`); returns the
  three A7 gate rows under `gate` and every other `A7.*` row under `companion`. It never alters a verdict or a
  value. Missing gates → an explicit `missing` list, never a silent pass.
- `read_usage(dsn, seasons, *, label=None, targets_path=None) -> dict` — opens the DB read-only
  (`default_transaction_read_only=on`; SELECT-only on the docker `psql` fallback, the same `DB` pattern as
  `tools/rookie_usage_diagnosis.py`), calls `decision_compare.run(dsn, season, write=False)` /
  `decision_compare.extract` / `read_draft_rows` / `rookie_usage` without editing them, and computes the
  2027/2028/pooled split. Returns:
  ```json
  {"label": "ROOKBASE", "dsn": "...", "seasons": [2027, 2028], "head": "<git sha>",
   "a7": {"2027": {"n": 0, "median_games": 0, "share_8plus": 0, "share_12plus": 0, "gates": {...}},
          "2028": {...}, "pooled": {...}},
   "companion": [{"code": "A7....", "title": "...", "observed": "...", "target": "...", "verdict": "..."}],
   "decomposition": {"by_group": [...], "by_round": [...], "by_depth_band": [...],
                      "share_12plus_under_100_downs": 0, "charted_vs_dressed": {...}},
   "related_gates": {"A6": [...], "A4": [...]},
   "real_baseline": {"n": 2326, "median_games": 9, "share_8plus": 0.558, "share_12plus": 0.364}}
  ```
  `decomposition` reuses the read-only queries/helpers of `tools/rookie_usage_diagnosis.py` (imported, not
  edited) and adds the per-arm roster facts needed to see the levers working: active and PS counts per team-week,
  distinct charted bodies per team-week, and the depth-band split (starter/backup/deep/unlisted).
- `compare_arms(reports: list[dict]) -> dict` — emits the markdown/JSON comparison: real baseline | arm A | arm
  B (and optional C) | delta B−A, one row per A7 gate metric, companion row, and the four decomposition cells
  (`median games`, `12+ share`, `backup-band median downs/game`, `unlisted share of cohort`). Deltas never
  change a verdict.
- `main`: `python3 -m tools.a7_usage_report --dsn DSN --seasons 2027,2028 --label NAME --out-dir DIR` writes
  `a7_usage_<label>.json` and `.md`; `--compare reports... --out DIR` writes `a7_compare.json/.md`. Read-only;
  no DB writes, no save writes.

### 2.3 Controlled A/B season: supersim fatigue substitution vs base Madden

| Arm | Pack | What it isolates | Run / save (≤20 chars) / DB | Mandatory |
|---|---|---|---|---|
| A0 (reference) | `Mu Tune` (old HEAD) | The failed 2026–2028 window observation only | retained `madden_tune_fatwindc` read-only | no — not a control |
| A1 (`rookbase`) | `Mu Base` (18 enabled mods: Sabos values in `Mu_MuSupersimP4Final`, `p7-01` roster mod; **no** `Mu_FatigueRotation1`) | Baseline without the overlay | `--run rookbase` → `CAREER-TUNE-ROOKBASE` / `madden_tune_rookbase` | yes |
| A2 (`rookover`) | `Mu Tune` (19 mods: `Mu Base` + `Mu_FatigueRotation1.fbmod`, `fatrot-1`) | Overlay effect = A2 − A1, Sabos fatigue values held constant | `--run rookover` → `CAREER-TUNE-ROOKOVER` / `madden_tune_rookover` | yes |
| A3 (`rookvanl`, conditional) | `Mu Tune` rebuilt as `Mu Base` + diagnostic `Mu_VanillaFatigue.fbmod` (the 13 `supersim_fatigue` fields at vanilla values) | Sabos-fatigue effect = A1 − A3 vs base Madden; restored to `Mu_FatigueRotation1` after the arm | `--run rookvanl` → `CAREER-TUNE-ROOKVANL` / `madden_tune_rookvanl` | only with JR's separate yes |

- **Method per arm:** fresh clone from `CAREER-MU2026` via `season_loop --run <run>` (default week-by-week walk,
  no `--fast-season`), same git HEAD recorded for every arm, pack proven from the applied `mods.json` sha and
  the launch receipt. After the walk, run `decision_compare --dsn madden_tune_<run> --season 2027` and
  `--season 2028` plus `tools.a7_usage_report` into `data/tuning/seasons/<RUN>/evidence/`. Keep each arm's DB
  read-only until the report is committed so companion rows can be re-read without re-simulation.
- **Stage the PC time:** A1 and A2 first walk 2026–2027 only (the clone starts at 2026 week 2, so 2027 is the
  first scoreable class; ~2 seasons, ~3–4 h per arm). Score the 2027 class. Finish 2028 (to score the 2028 class)
  only when stage 1 is material or JR asks; the lever window (U6) always uses the full 2026–2028 walk.
- **Pre-declared decision rule (no invented gate):** compare pooled 2027+2028 (and each class separately) across
  arms. An arm difference is **material** when any one of: `|Δ median games| ≥ 2.0`, `|Δ 12+ share| ≥ 5.0
  points`, or `|Δ backup-band median downs/game| ≥ 25%` of the control arm's value. For the overlay:
  - **Not material** (expected: the overlay moves only HB rotation thresholds and Mu RB usage is below real,
    `ROOKIE_USAGE_DIAGNOSIS.md:264-270`): record that the overlay is not the A7 cause; run the lever window on
    `Mu Base` without the overlay.
  - **Material:** record the direction and magnitude, stop and report to JR before any lever window; the lever
    window's pack and the overlay's fate (stays in `Mu Tune`, JR's `Mu Base` step) are then JR's call.
  - A3 is only run when JR approves the diagnostic mod build/install; if not run, the report states
    Sabos-fatigue-vs-base-Madden as unmeasured and records A2−A1 as the overlay result.
- **A3 diagnostic mod (conditional only):** a 13-op `Mu_VanillaFatigue.fbmod` built from the vanilla
  `supersim_fatigue` values (read from the PC-1 `data/p4/read22/sb22_supersim_read.json` / proven against
  `data/mod_builds/mu_supersim_p4_final/recipe.json`, 13/13 read-back), built and checked with
  `tools.mod_builder` / MmcHarness (no window, game closed) and installed into `Mu Tune` with
  `tools.mod_builder install ... --pack "Mu Tune"` (which rebuilds `Mu Tune` = `Mu Base` + that mod; `Mu Base`
  is refused and untouched). After the arm, restore `Mu Tune` = `Mu Base` + `Mu_FatigueRotation1.fbmod`
  (reinstall `fatigue_rotation_1` or restore the `manager_config.backup-*` copy with MMC closed) and verify the
  applied tree again. No ledger version is recorded for this diagnostic mod; it is report evidence only.

### 2.4 Lever 1 — active-roster / practice-squad retention

Four candidate knobs, all **0/false = today's behaviour** and all below the frozen `p7-01` ceilings:

| Policy field | Ledger constant | Type / unit | Live default | Candidate (estimate, window decides) |
|---|---|---|---|---|
| `cutdown_target` | `transactions.cutdown_target` | int · players | 0 (off → `ROSTER_LIMIT` 65) | ~53 at `CUTDOWN` |
| `active_dress_target` | `transactions.active_dress_target` | int · players | 0 (off → `MAX_ACTIVE` 63 non-IR) | ~51–53 in season |
| `retain_ps` | `transactions.ps_retention` | bool | false (today's waiver rule) | true — demote eligible non-starters to PS directly before cutting |
| `chart_body_cap` | (Lever 2, §2.5) | int · players | 0 (off → full chart) | ~50 distinct bodies |

- **`engines/transactions_engine.py`:** `plan_practice_squad(league, seed, limit=None, *, phases=..., week=None,
  retain_ps=False)`. With `retain_ps=False` the code path is byte-identical to today. With `retain_ps=True`, in
  the existing demotion loop (only while `active_count() > limit`): candidates are ranked as today
  (`field_value`, then `player_id`, lowest first) with `protected_ids` (starters + best active K/P/LS) and
  injured/`ps_locked` players excluded; a non-starter with `ps_eligible(...) == "REGULAR"` (≤2 accrued seasons)
  and room on the practice squad (≤ `PRACTICE_SQUAD_LIMIT` 12, honouring `PS_VETERAN_SLOTS`) is demoted by a
  direct `PS_DEMOTE` move (no `waiver_demotion` `RELEASE`), so a retained day-3 rookie stays on the team's
  practice squad; once the squad is full, the existing waiver/release path continues for the remaining excess.
  `plan_cutdown(league, limit=...)` already trims to any lower limit; it gets a test-pinned docstring note, no
  new behaviour.
- **League-office wiring (`pipeline/league_office.py`):** `step_practice_squad` resolves
  `limit = min(base, cutdown_target)` at `CUTDOWN` and `min(MAX_ACTIVE, active_dress_target)` in season
  (other stages keep `p7-01` limits), passes `retain_ps` to the default engine; `step_cutdown` at `CUTDOWN`
  uses `limit = min(limit, cutdown_target)` (the `PRESEASON` 80 cap is untouched). `p7-01`'s 65/80 and
  `MAX_ACTIVE` 63 stay as the hard ceilings (`step_legality` still runs at `MAX_ACTIVE`). `PS_PROMOTE` keeps its
  existing rule (only a squad player who would start or hold a role, `projected_depth ≤ 2`, or fills a need):
  a deep day-3 rookie demoted to the PS is not promoted straight back (test pinned).
- **Practice-squad retention vs roster cuts:** when the 12-man PS is full, the excess still goes through the
  existing `plan_cutdown` release path; the plan does not raise the save's 12-slot PS limit (a save property).
- **The `p7-01` option (not default):** changing the frozen `transactions.roster_limit` 65 or
  `transactions.offseason_roster_limit` 80 themselves (for example to 53/80 or 53/70) is a different change:
  it edits the meaning of `p7-01`, which needs a **new ledger version** (e.g. `p7-02`) recording the new values
  with a receipt, a `diff p7-01 p7-02`, a fresh freeze declaration by JR and a wider regression check (A4
  trades/free agency, contracts/cap, waiver flows; the save's `M27-Pre80Cut65…` mod is a ceiling baked at
  creation per `CLOSE_OUT_CHECKLIST.md:164`, not a floor). This plan does not open `p7-01`; it only asks JR
  whether to leave it closed (Q4). If the retention lever is accepted, the lower targets are recorded under
  the new version `a7-usage-1` and the frozen `p7-01` rows stay byte-identical.

### 2.5 Lever 2 — depth-chart sitting of deep bodies (merit order kept)

- **`engines/depth_chart_engine.py`:** `staff_depth_chart(roster, scheme, injuries, coach=None, *,
  weights=_DEFAULT, score_adjustments=None, body_cap=0)`. `body_cap=0` returns exactly today's chart (all
  healthy eligible bodies placed before repeats, `DEPTH = 6`).
- When `body_cap > 0`, after today's chart is built unchanged, the function records the order in which bodies
  were placed (the existing greedy `pairs` order: starters first, then fresh bodies best-first) and:
  1. builds the **protected set**: every base-slot starter (`starter_counts(scheme)`) plus the first entry of
     every `POSITION_SLOTS` slot (this keeps K/P/LS depth-1 and the KR/PR/situational depth-1 starters so no
     slot is empty);
  2. keeps `protected`, then the next bodies in the existing placement/merit order until the number of
     distinct charted players is `max(body_cap, len(protected))` (a cap below the protected count never drops
     a starter or empties a slot);
  3. filters every slot's list to the kept players, preserving its order (no re-scoring, no reordering, no slot
     holds more than `DEPTH`). Injured players were already absent.
- **Guarantees pinned by tests:** `starters_by_base_slot(capped) == starters_by_base_slot(full)`; every slot
  has at least one player and its first entry is unchanged; `K/P/LS` and `KR/PR` depth-1 kept; only the
  lowest-merit tail bodies are dropped; deterministic ties; `body_cap=0` byte-identical to today.
- **Wiring:** `step_coach_charts` passes `body_cap=policy.chart_body_cap` to the default `Deps.staff_depth_chart`
  (PersonalityDeps inherits it); JR charts (`JR_STORED`), mirrored-week charts (`chart_override`) and every
  other chart source are untouched. Because A6's started-season rule reads depth 1 at the player's own base slot
  (`TUNING_ACCEPTANCE_THRESHOLDS.md:379-384`), keeping starters and depth 1 makes A6 invariant by construction
  (verified against the window run's `A6.*` rows).
- **Candidate cap:** `chart_body_cap = 50` is the first estimate (window teams chart median 63 and dress median
  50; unlisted rookies median 3 games, 8.8% at 12+ against backup 16 games / 76.1% at 12+,
  `ROOKIE_USAGE_DIAGNOSIS.md:141-154,181-182`). A second value (e.g. 46) is only tried if the first lands the
  wrong side of the band or A6/roster checks move; every value is a window arm, not a default.

### 2.6 Policy loading, ledger declarations and acceptance

- **`engines/roster_usage.py`** (new, pure + loader):
  ```python
  @dataclass(frozen=True)
  class Policy:
      cutdown_target: int = 0
      active_dress_target: int = 0
      retain_ps: bool = False
      chart_body_cap: int = 0
      def active(self) -> bool: ...
      def to_json(self) -> dict: ...
  policy_for(cur, environ=None) -> Policy
  ```
  - On a **live** database: ignores `MU_A7_POLICY`; reads the committed `data/tuning/a7_policy.json` if it exists
    (absent = all zeros), and raises on a malformed file. This keeps the live path byte-identical to today until
    JR accepts measured values.
  - On a **tuning** database (`cur.connection.info.dbname` starts with `madden_tune_`, fail-closed like
    `gm_trade_engine.is_tuning_cur`): reads `MU_A7_POLICY=<path to JSON>` when set; unset falls back to the
    committed policy (zeros). Malformed JSON, a wrong type, or an out-of-range value raises (never silently
    off), so a window run cannot accidentally measure the baseline.
  - Validation: targets are integers 0 or 40–80 and never above `ROSTER_LIMIT`/`MAX_ACTIVE` (the policy only
    lowers the `p7-01` ceilings); `chart_body_cap` is 0 or 20–107; `retain_ps` is bool.
- **Wiring (`pipeline/league_office.py`):** `policy_for(cur)` is read once per write in `step_practice_squad`,
  `step_cutdown` and `step_coach_charts`; the active policy is written to the run summary as
  `"a7_policy": {...}` when any field is non-zero (provenance for every stop's dry-run/write evidence). No new
  idempotence key: the existing per-`(season, stage, week)` WRITTEN guard is unchanged.
- **Ledger declarations (`engines/tuning/tuning_ledger.py`):** add to `DECLARED`:
  `transactions.cutdown_target` (`int`, players), `transactions.active_dress_target` (`int`, players),
  `transactions.ps_retention` (`bool`), `depth_chart.chart_body_cap` (`int`, players). Declarations add no rows
  and do not change `data/tuning/frozen.json`; `frozen.json` stays at 2,530 constants / 15 freezes until U8.
- **Acceptance and new version:** a lever arm is accepted only when the unchanged A7 gates pass on both classes
  and pooled (§2.1), the companion rows are reported without a gate change, and the related-gate check is clean
  (A6 not regressed; roster integrity I1–I6 = 0 on every write; A4 reported, not a gate here). If JR accepts the
  measured values, record **version `a7-usage-1`** in a `mu_scratch_*` ledger: `add` each accepted new constant
  with `report_path=docs/reference/A7_ROOKIE_USAGE_PROBE.md` and a run label (e.g. `a7-rookie-usage-1`),
  `freeze --version a7-usage-1` only on JR's word (`frozen_by: JR`), `export --out data/tuning/frozen.json`,
  write `data/tuning/a7_policy.json` with the accepted values, add the `TUNING_LEDGER.md` domain row and the
  `P6_05_FREEZE_DECLARATION.md` post-freeze section with the added-rows table (`p7-01`, `fatrot-1`, `p4-final`
  and the other 14/15 versions byte-identical; new count 2,530 + the accepted rows, 16 declarations). A rebuild
  `populate` → `export` must be byte-identical. Rollback: set `data/tuning/a7_policy.json` back to zeros or
  record a follow-up version with the zero values; no frozen row is ever edited.

### 2.7 PC run, saves, packs and rules

**Saves and DBs** (base name = `CAREER-TUNE-` + ≤8 letters; all ≤20 chars, the measured Madden limit):
`CAREER-TUNE-ROOKBASE`, `CAREER-TUNE-ROOKOVER`, `CAREER-TUNE-ROOKVANL` (conditional A3),
`CAREER-TUNE-ROOKCHRT` (chart-sitting arm, `--run rookchrt`), `CAREER-TUNE-ROOKROST` (retention arm, `--run
rookrost`, only if needed/JR says so). Each run uses `engines.tuning.season_loop --run <name>` (clone,
week-by-week 2026–2028 walk, `madden_tune_<name>` scratch DB, evidence `data/tuning/seasons/<RUN>/`). For lever
arms, write the policy JSON under that run's evidence folder (e.g.
`data/tuning/seasons/ROOKCHRT/policy_chart50.json`), start `season_loop` with `MU_A7_POLICY=<abs path>`, and
verify in every stop's `league_office_runs.summary.a7_policy` that the intended policy was active. No save is
deleted; all parked saves are restored after each block; scratch DBs are kept read-only for the report and
listed with whether they were dropped.

**Before every block:** claim `Madden PC` on the coord plane; ask JR to stop `pipeline.watch_save` (never kill
it yourself) and confirm MMC is closed and Madden is on `CURRENT FRANCHISES`; record start provenance — git
HEAD (no commits to main during a sim), `frozen.json` sha256, `CAREER-MU2026` sha, `CAREER-MUBASE` sha, saves
count, applied `mods.json` sha256 and launch receipt; verify the pack and its applied tree with the pilot's own
checks (`applied_verified`, `data_path_source: datapath_old`, modded landing, freshness) before the first stop.

**Packs:** `Mu Base` = 18 enabled mods including `Mu_MuSupersimP4Final.fbmod` and the roster-size mod;
`Mu Tune` = `Mu Base` + `Mu_FatigueRotation1.fbmod` (19 enabled, last). Agents never write `Mu Base`
(`tools.mod_builder install` refuses it, `MOD_BUILDING.md:212,234`); `Mu Base` promotion is JR's own step.
Switching packs copies ~4.3 GB (~6 min) and `launch --pack` proves the applied tree; use the unelevated MMC
route (`MU_LAUNCH_TASK` unset, PATH with the Windows dirs), never the elevated scheduled task from an agent.

**Measured rules from the FATWINDOW runs (all apply to every PC unit):**
- EA stays signed in and is never killed; do not touch EA sign-in, anti-cheat or the EA client (the pilot's own
  splash handling only).
- Unelevated MMC route (`MU_LAUNCH_TASK` empty); no elevated task.
- Poll sparingly, never take screenshots mid-run, leave the desktop alone; only the pilot's own frames. Madden
  minimizes on focus loss; move other windows aside. If a window steals focus (the FATWINDOW elevated
  `WindowsTerminal`), minimize it with user32 `ShowWindow` (no key/click), record the transient; if the frame
  still does not change, stop.
- Save base names ≤20 chars; letters-only suffix (trailing digits OCR as `I`).
- No commits to main during a sim; record start/end HEAD (another session may commit during a run).
- No `Mu Base`, no constant change, `frozen.json` untouched; no writing any live database or `CAREER-MU*` save;
  never simulate `CAREER-MUBASE`/`CAREER-MU2026`.
- If a week write, roster integrity check or pilot proof fails: STOP and report the defect with evidence
  (`result.json`, `stop.json`, save sha, DB state) instead of pressing around. The known 2028 RESIGN block is
  fixed (`d3af9ba9`): keep `gm_offseason_state` 2028 = 2 if resuming a prior FATWINDOW save, never reset it alone;
  for a fresh clone the fix is simply on current main.
- No roster cards, no uncatalogued screens confirmed, no online play; top-left corner still aborts the driver.
- At block end: restore parked saves, record end provenance (all start shas unchanged), release `pc:pc1`, hand
  the DBs and evidence to the report.

**Conditional A3 build (only with JR's separate yes):** `tools.mod_builder build` with the 13-op vanilla-fatigue
recipe (PC-1, game closed, MMC harness no window), `check` OK, project read-back 13/13, `install --pack "Mu Tune"`,
applied tree verification, then the arm; afterwards restore `Mu Tune` = `Mu Base` + `Mu_FatigueRotation1.fbmod`
(reinstall from `data/mod_builds/fatigue_rotation_1` or restore `manager_config.backup-20261214-153653-before-mu-tune.json`
with MMC closed) and verify the applied tree.

### 2.8 Lever window design and acceptance

- **Pack:** set by §2.3 (default `Mu Base`, i.e. no temporary overlay). The same HEAD, same clone base, same
  week-by-week walk for every arm so the only difference is the policy.
- **Order (Q2 recommendation):**
  1. **Chart sitting first:** `--run rookchrt` with `{"chart_body_cap": 50}` (arm `ROOKCHRT`), full 2026–2028
     walk to score both classes. If all A7 gates pass and related checks are clean, this is the candidate for
     JR's acceptance and no retention arm runs.
  2. **Retention second (only if chart sitting alone is short of the band or JR asks):** `--run rookrost` with
     `{"chart_body_cap": 50, "cutdown_target": 53, "active_dress_target": 51, "retain_ps": true}` (or the
     retention lever alone if the chart arm regressed something); the values are starting estimates and a second
     value is run only with JR's word.
- **Pre-window legality check (spike, before any full lever arm):** on one fresh clone and a scratch DB, run
  the policy through a cut-down/PRESEASON-to-week-1 path and advance one week (≤30 min PC) to prove Madden and
  the save writer accept the lower active target (roster minimum, no refusal, integrity I1–I6 = 0). If the game
  refuses a target below 53, the candidate floor is 53 and the report says so.
- **Reading:** each arm's `decision_compare` (A7 gates + companion rows + A6/A4 rows) and `tools.a7_usage_report`
  into `data/tuning/seasons/<RUN>/evidence/`, plus the policy actually recorded in each run's summaries. The
  report states per-class and pooled A7 verdicts against the unchanged bands and the companion rows beside them.
  Passing does not ship the policy: U8 runs only after JR's separate acceptance of the measured values.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Builder-240's companion rows are not landed when U1 builds, or their codes differ. | U1 reads them from the `decision_compare` report's `A7.*` gates by code, with a synthetic report test; check main before the PC block. | A7 is primary and unaffected; the report labels the companion absent and re-reads the kept DBs once builder-240 lands. No re-simulation. |
| R2 | A7 remains an appearance count; the companion metric may show many "12+ game" rookies are token appearances (33/203 under 100 downs). | The report shows both; JR's Q1 decides whether any future gate redefinition is wanted. | This plan does not change the gate; if JR later redefines it, that is a separate proposal/ruling, not this build. |
| R3 | `chart_body_cap` may not change Madden's snap allocation, or may thin the chart too far (injury replacements, performance). | The lever window compares A7, companion rows, roster/chart counts, A6 and the season stat report; start at 50 groups. | If A7 does not move, record the negative result and try the retention lever (or recommend keeping incumbent); if A6/stats regress, raise the cap or stop. |
| R4 | A lower active target (e.g. 53/51) may hit a Madden or save-writer roster minimum, or break a week write. | The pre-window legality spike (§2.8) on one clone/DB, before any full arm. | Floor the target at the game's minimum (likely 53), or leave retention out and rely on chart sitting; report the measured floor. |
| R5 | The tuning-only env policy could accidentally affect the live path or a non-tuning database. | `policy_for` ignores `MU_A7_POLICY` on live DBs and fails closed; unit tests prove live zeros with the env set; the policy is recorded in each run summary. | Fix the loader before any window; never run the lever with an unverified policy in the summaries. |
| R6 | One window per arm is one franchise's 2026–2028 and two classes (n≈390 pooled); deltas near the decision rule may be noise. | Pre-declared materiality rule (§2.3); score each class separately as well as pooled; keep the FATIGUE probe's one-franchise/spread caveat in the report. | Report borderline deltas as unresolved and ask JR before spending another arm; do not accept on a borderline reading. |
| R7 | A new engine/pilot defect blocks a week or an offseason stage (as the 2028 RESIGN defect did). | Stop on the first failed write/pilot proof; inspect `result.json`/`stop.json`/DB state. | Stop the block, preserve evidence, report to orchestrator/JR; never press around or patch mid-window. The RESIGN fix `d3af9ba9` is on current main. |
| R8 | Pack switch or the conditional A3 mod build leaves `Mu Tune` wrong; `Mu Base` is accidentally written. | Applied `mods.json` sha + launch receipt verified before every arm; `Mu Base` is refused by `mod_builder install` and never targeted. | Restore `manager_config.backup-20261214-153653-before-mu-tune.json` (MMC closed) or reinstall `fatigue_rotation_1`; verify applied tree again before continuing. Never touch `Mu Base`. |
| R9 | Editing a frozen `p7-01` / `fatrot-1` row or failing to record a new version. | Code only lowers limits via the policy; U8 records `a7-usage-1` and tests assert frozen rows/versions unchanged. | No frozen row is edited; roll back the policy file or record a new zero-value version per the rollback section. |
| R10 | Roster retargeting affects other decisions (A4 trades, free agency, cap, waivers) or chart trimming moves A6 started seasons. | Related gates A6/A4 and roster integrity I1–I6 recorded in every arm's evidence; tests pin `starters_by_base_slot` equality and PS retention rules. | Report the regression to JR; drop the offending lever (chart-first order limits blast radius); do not accept a trade-off on A7 alone. |
| R11 | PC cost is high (~8–12 h for two full A/B arms, +4–6 h per condition/lever arm, pack switches ~6 min each). | Stage A1/A2 through the 2027 class first and finish 2028 only if material (§2.3); ask JR before each block; split into bounded blocks. | Stop after a block if time is short; keep DBs/evidence so `--resume` can continue without redoing stops. |
| R12 | Source gaps: 41 sub-4-game rookies have no regular per-game row; `games_played` and per-game tables differ by a week for 9 rookies (`ROOKIE_USAGE_DIAGNOSIS.md:199-202`). | The report repeats the caveat; the gate definition is unchanged from the existing A7 read. | Treat as a known measurement caveat; do not change the definition in this plan. |
| R13 | The 12-slot practice squad is a save limit; more than 12 candidates cannot all be retained. | The lever window reports active/PS counts and demotion/waiver counts; `PRACTICE_SQUAD_LIMIT` stays 12. | Excess still goes through the existing release path; report the retained/released split and whether a larger change is worth a separate plan. |

**Spike first (before wave 1 PC / before the full lever window):**
- **Offline contract check (U1, no PC):** on the read-only `madden_tune_fatwindc` (if reachable on PC-1
  Postgres) or synthetic reports, `a7_usage_report` reproduces the A7 2027/2028/pooled rows and shows the
  companion rows if builder-240 has landed. Answers R1/S14.
- **Offline lever checks (U2/U3/U4):** the synthetic retention/chart/policy tests below; no PC.
- **PC legality + pack spike (U6/U5, ~30 min, JR's yes for the block):** fresh clone, retention policy on one
  cut-down path to week 1, advance one week; verify save acceptance, integrity I1–I6 = 0 and the recorded
  policy. Answers R4/R5/R8 with minimal PC time before any multi-hour arm.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_a7_usage.py` (new) →
  - `classify_gates` returns exactly the three A7 gate rows byte-identical from a synthetic `decision_compare`
    report, and puts every other `A7.*` row in `companion` without touching its verdict;
  - a report with no companion rows still works and records a `companion absent` note; a report missing an
    A7 gate lists it as missing (no silent pass);
  - `compare_arms` computes deltas and per-arm verdicts from the gate rows only, never promotes a companion row
    to a verdict; the real baseline comes from `decision_targets.json["rookie_usage"]`;
  - the DB wrapper opens read-only and the tool never writes (fake cursor records only SELECTs);
  - `decompose`/`read_usage` on a synthetic/fake cursor returns the per-class/pooled A7 shape and the new
    active/PS/charted counts.
- `tests/test_transactions_engine.py` (additions) →
  - `retain_ps=True` at a lowered limit emits a direct `PS_DEMOTE` (no `waiver_demotion` `RELEASE`) for a
    ≤2-accrued non-starter while PS has room; a starter and each team's best active K/P/LS are never demoted;
    PS never exceeds `PRACTICE_SQUAD_LIMIT` 12; with PS full the remaining excess uses the existing
    waiver/release path; a >2-accrued player follows the existing path; `retain_ps=False` is byte-identical to
    today's moves on the same league; repeated/in-season weeks behave; a deep rookie demoted is not promoted
    straight back (`projected_depth > 2`).
- `tests/test_depth_chart_engine.py` (additions) and `tests/test_a7_chart_sitting.py` (new) →
  - `body_cap=0` equals the current chart for the existing fixtures (all existing tests unchanged);
  - `body_cap=50` on a 60+ body roster: `starters_by_base_slot` equal, every slot non-empty with unchanged first
    entry, exactly 50 distinct charted players, K/P/LS and KR/PR depth-1 kept, only lowest-merit tail bodies
    dropped, injured absent, deterministic ties;
  - a cap below the protected count keeps all protected bodies (no empty slot); cap never reorders a slot or
    exceeds `DEPTH`.
- `tests/test_roster_usage_policy.py` (new) →
  - live DB: `MU_A7_POLICY` set is ignored, absent `data/tuning/a7_policy.json` gives zeros, a valid committed
    file loads, malformed raises;
  - tuning DB (`madden_tune_*`): env JSON loads and validates; unset falls back to zeros; malformed/wrong
    type/out-of-range raises; targets above the `p7-01` ceilings are refused; `to_json` round-trips.
- `tests/test_league_office_a7_policy.py` (new) →
  - with all-zero policy every existing `league_office` plan path is unchanged (byte-identical move sets on the
    existing synthetic fixtures; full existing `tests/test_league_office.py` stays green);
  - at `CUTDOWN` with `cutdown_target`/`retain_ps`, the deep day-3 rookie is PS-demoted (active stays within the
    target) before cuts, `PRESEASON` 80 is unaffected, in-season weekly PS uses `active_dress_target`, and
    `ROSTER_LIMIT`/`MAX_ACTIVE` ceilings are never raised;
  - `step_coach_charts` passes `chart_body_cap` to the default `staff_depth_chart` only; JR charts/mirror
    override untouched; the run summary records `a7_policy`; re-running a written week is still a no-op.
- `tests/test_tuning_ledger.py` (additions, U8 only) →
  - the four new constants are declared; `a7-usage-1` records and freezes on a scratch DB, round-trips through
    `populate`/`export`; `p7-01`, `fatrot-1`, `p4-final` and the other versions are byte-identical; the freeze
    counts/constant totals are the accepted shape.

Run with `pytest -m "not integration" tests/test_a7_usage.py tests/test_transactions_engine.py
tests/test_depth_chart_engine.py tests/test_a7_chart_sitting.py tests/test_roster_usage_policy.py
tests/test_league_office_a7_policy.py tests/test_tuning_ledger.py`. No test opens a live database or the PC;
the fake cursor and synthetic reports do all of it. Existing tests stay green and unchanged.

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: A7 usage report tool

- **Owns:** `engines/tuning/a7_usage.py` (new), `tools/a7_usage_report.py` (new), `tests/test_a7_usage.py` (new)
- **Reads:** `docs/reference/ROOKIE_USAGE_DIAGNOSIS.md`, `tools/rookie_usage_diagnosis.py`,
  `engines/tuning/decision_compare.py` (`read_draft_rows`, `rookie_usage`, `extract`, `run`, A7 gates
  `:2609-2630`), `data/tuning/decision_targets.json`, `engines/tuning/decision_targets.py:965-1011`, builder-240's
  companion rows as landed.
- **Depends on:** none
- **Done when:** `tools.a7_usage_report --dsn <db> --seasons 2027,2028` prints/writes the A7 gate rows exactly as
  `decision_compare` emits them, the companion block as report-only (or a clear absent note), the decomposition,
  and `--compare` prints arm deltas against the real baseline from `decision_targets.json`; DB access is
  read-only; tests pass.
- **Verify:** `pytest -m "not integration" tests/test_a7_usage.py` green; `python3 -m tools.a7_usage_report
  --help` prints the flags; on `madden_tune_fatwindc` read-only it reproduces A7 2027 n=200 median 13 / 63.5% /
  55.0%, 2028 n=190 median 11 / 57.9% / 48.9%, pooled n=390 median 13 / 60.8% / 52.1% (if PC-1 Postgres is
  reachable; otherwise the synthetic tests cover the contract).

### U2: Retention lever in the transactions engine

- **Owns:** `engines/transactions_engine.py`, `tests/test_transactions_engine.py`,
  `tests/test_a7_retention_lever.py` (new)
- **Reads:** `engines/transactions_engine.py` (`plan_practice_squad`, `plan_cutdown`, `protected_ids`,
  `ps_eligible`, `field_value`), `tests/test_transactions_engine.py`, `ROOKIE_USAGE_DIAGNOSIS.md` §5.
- **Depends on:** none
- **Done when:** `plan_practice_squad(..., retain_ps=True)` demotes PS-eligible non-starters directly to the
  practice squad before cutting, respecting protected players, the 12-slot squad and the existing fallback path;
  `retain_ps=False` and existing limits behave exactly as today; all existing transactions tests stay green.
- **Verify:** `pytest -m "not integration" tests/test_transactions_engine.py tests/test_a7_retention_lever.py`
  green.

### U3: Chart-sitting lever in the depth-chart engine

- **Owns:** `engines/depth_chart_engine.py`, `tests/test_depth_chart_engine.py`,
  `tests/test_a7_chart_sitting.py` (new)
- **Reads:** `engines/depth_chart_engine.py:370-452` (`staff_depth_chart`, `starters_by_base_slot`,
  `starter_counts`), `tests/test_depth_chart_engine.py`, `ROOKIE_USAGE_DIAGNOSIS.md` §2.
- **Depends on:** none
- **Done when:** `staff_depth_chart(..., body_cap=50)` keeps starters/depth-1/specialists and the merit order,
  trims only the lowest-merit tail to the cap, and `body_cap=0` is byte-identical to today; all existing depth
  chart tests stay green.
- **Verify:** `pytest -m "not integration" tests/test_depth_chart_engine.py tests/test_a7_chart_sitting.py`
  green.

### U4: Policy loader, league-office wiring and ledger declarations

- **Owns:** `engines/roster_usage.py` (new), `pipeline/league_office.py`, `engines/tuning/tuning_ledger.py`,
  `tests/test_roster_usage_policy.py` (new), `tests/test_league_office_a7_policy.py` (new)
- **Reads:** U2/U3's new keyword arguments, `pipeline/league_office.py` (`step_practice_squad:3580`,
  `step_cutdown:3673`, `step_coach_charts:2358`, CUTDOWN/in-season call sites `:4179-4190,4239-4243,4255-4260`),
  `engines/tuning/tuning_ledger.py` (`DECLARED`, `declare`), the tuning ledger docs.
- **Depends on:** U2, U3
- **Done when:** the four new constants are declared; `policy_for` is live-safe (zeros, env ignored), tuning
  env works, validation fails closed; `league_office` passes targets/`retain_ps`/`body_cap`, records
  `a7_policy` in the run summary, and with zero policy every existing test path is unchanged; all targeted and
  existing league-office tests green.
- **Verify:** `pytest -m "not integration" tests/test_roster_usage_policy.py
  tests/test_league_office_a7_policy.py tests/test_league_office.py tests/test_league_office_udfa_roster_limit.py
  tests/test_league_office_resign_roster_limit.py` green.

### U5: PC A/B fatigue arms (no tracked files)

- **Owns:** nothing tracked; writes git-ignored `data/tuning/seasons/ROOKBASE/**`, `ROOKOVER/**`, optional
  `ROOKVANL/**`, and scratch DBs `madden_tune_rookbase`, `madden_tune_rookover`, optional
  `madden_tune_rookvanl`.
- **Reads:** §2.3 and §2.7 of this plan, `docs/reference/MADDEN_PILOT.md`, `TUNING_LEAGUE.md`,
  `data/mod_builds/fatigue_rotation_1/` (restore), `engines/tuning/season_loop.py`, `tools/a7_usage_report.py`
  (U1).
- **Depends on:** U1, U4 merged; builder-240's companion rows if landed (otherwise A7 only, re-read later)
- **Done when:** A1 (`Mu Base`) and A2 (`Mu Tune`) have walked 2026–2027 (and 2028 only if the decision rule
  says material or JR asks); each has a verified pack receipt, per-class and pooled A7 + companion reports in
  its evidence folder, start/end provenance (all shas unchanged, saves restored, scratch DBs kept), and a
  materiality verdict; the conditional A3 arm is run only if JR approved it, with `Mu Tune` restored and
  verified afterwards.
- **Verify:** each arm's `progress.json` shows the completed stops and `decision_compare`/`a7_usage_report`
  outputs exist; `mods.json` shas record the pack (`Mu Base` 18-mod vs `Mu Tune` 19-mod) and launch receipts
  carry `applied_verified: true`; `frozen.json`/`CAREER-MU2026`/`CAREER-MUBASE` shas equal the start values;
  `pc:pc1` released.

### U6: PC lever window and pre-window legality spike (no tracked files)

- **Owns:** nothing tracked; writes git-ignored `data/tuning/seasons/ROOKCHRT/**`, `ROOKROST/**` (conditional)
  and scratch DBs `madden_tune_rookchrt`, `madden_tune_rookrost` (conditional); writes the policy JSON(s) under
  those evidence folders only.
- **Reads:** §2.4–§2.8 of this plan, U1's report, U4's policy loader/wiring, U5's result and pack decision,
  `docs/reference/MADDEN_PILOT.md`, `TUNING_LEAGUE.md`.
- **Depends on:** U5 (pack decision and timing), U1, U4
- **Done when:** the ~30-min legality spike (§2.8) is recorded; `ROOKCHRT` (policy `{"chart_body_cap": 50}`) has
  walked 2026–2028 on the chosen pack with the policy shown in every run summary, with `decision_compare` A7 +
  companion + A6/A4 rows and the `a7_usage_report` decomposition in evidence; `ROOKROST` runs only if chart
  sitting is short of the band or JR asks; start/end provenance recorded and saves restored.
- **Verify:** `league_office_runs.summary.a7_policy` carries the policy for every written stop; the A7 report
  has per-class 2027/2028 and pooled gate verdicts plus companion rows; `roster_integrity` I1–I6 = 0 in the
  writes; the pack applied-tree receipt is for the declared pack; shas unchanged at the end; `pc:pc1` released.

### U7: Committed A7 report

- **Owns:** `docs/reference/A7_ROOKIE_USAGE_PROBE.md` (new), `docs/reference/ROOKIE_USAGE_DIAGNOSIS.md`
- **Reads:** U1's JSON/markdown reports, U5/U6 evidence and provenance, `FATIGUE_ROTATION_PROBE.md` layout,
  `TUNING_ACCEPTANCE_THRESHOLDS.md:387-394`.
- **Depends on:** U5, U6
- **Done when:** the report has the method, the arm/pack table with applied shas, the A7 gate table (unchanged
  bands, real baseline) per class and pooled for every arm, the companion rows clearly labelled report-only,
  the decomposition (position/round/depth band/downs) for the control and lever arms, the fatigue attribution
  verdict with the pre-declared materiality rule, the related-gate checks (A6/A4/roster integrity), the limits
  (single franchise, class sizes, A3 conditional, no gate change), and a clear recommendation to JR (accept
  values under `a7-usage-1`, change the lever value, or keep incumbent).
- **Verify:** every number in the report matches the JSON evidence row for row; `git diff --stat` shows only the
  two docs; no frozen.json change by this unit.

### U8 (conditional, only if JR accepts measured values): ledger version, policy file and declarations

- **Owns:** `data/tuning/a7_policy.json` (new), `data/tuning/frozen.json`,
  `docs/reference/TUNING_LEDGER.md`, `docs/reference/P6_05_FREEZE_DECLARATION.md`,
  `tests/test_tuning_ledger.py`
- **Reads:** U7's report, `TUNING_LEDGER.md:22-134`, `P6_05_FREEZE_DECLARATION.md`, `tools/tuning_ledger.py`,
  U4's declarations.
- **Depends on:** U7 and JR's written acceptance of the measured values (a separate yes from plan approval)
- **Done when:** `a7-usage-1` holds the accepted non-zero (and explicit zero) policy constants with the report
  receipt and run label and is frozen `frozen_by: JR`; `data/tuning/a7_policy.json` carries the accepted values
  in the `Policy` JSON shape; `data/tuning/frozen.json` exports byte-identically from `populate` with the other
  15 versions and their freeze records untouched (2,530 + the accepted rows, 16 declarations); `TUNING_LEDGER.md`
  and `P6_05_FREEZE_DECLARATION.md` carry the new version row and the added-rows table; `p7-01`/`fatrot-1`/
  `p4-final` are byte-identical; tests pass.
- **Verify:** `python3 -m tools.tuning_ledger show --version a7-usage-1` lists the accepted rows;
  `python3 -m tools.tuning_ledger populate --dsn <mu_scratch_*> --from-json data/tuning/frozen.json` then
  `export` is byte-identical; `pytest -m "not integration" tests/test_tuning_ledger.py` green; the sha256 of
  every frozen `p7-01`/`fatrot-1`/`p4-final` row is unchanged.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2, U3 | — | No shared files or dependency: report tool, retention engine lever, chart-sitting lever. |
| 2 | U4 | U1, U2, U3 | Wires U2/U3's keyword arguments and U1's report into `league_office` and declares the ledger constants. |
| 3 | U5 | U1, U4 | Needs the merged policy/report and the current main; PC A/B fatigue arms (one PC block at a time). |
| 4 | U6 | U5, U1, U4 | Uses U5's pack decision; lever window and legality spike. |
| 5 | U7 | U5, U6 | Report needs both evidence sets. |
| 6 (conditional) | U8 | U7 + JR's separate acceptance | Ledger version, policy file and freeze declaration only after acceptance. |

**File ownership check:**

| File | Unit |
|---|---|
| `data/tuning/a7_policy.json` | U8 |
| `data/tuning/frozen.json` | U8 |
| `docs/reference/A7_ROOKIE_USAGE_PROBE.md` | U7 |
| `docs/reference/P6_05_FREEZE_DECLARATION.md` | U8 |
| `docs/reference/ROOKIE_USAGE_DIAGNOSIS.md` | U7 |
| `docs/reference/TUNING_LEDGER.md` | U8 |
| `engines/depth_chart_engine.py` | U3 |
| `engines/roster_usage.py` | U4 |
| `engines/tuning/a7_usage.py` | U1 |
| `engines/tuning/tuning_ledger.py` | U4 |
| `pipeline/league_office.py` | U4 |
| `tests/test_a7_chart_sitting.py` | U3 |
| `tests/test_a7_retention_lever.py` | U2 |
| `tests/test_a7_usage.py` | U1 |
| `tests/test_depth_chart_engine.py` | U3 |
| `tests/test_league_office_a7_policy.py` | U4 |
| `tests/test_roster_usage_policy.py` | U4 |
| `tests/test_transactions_engine.py` | U2 |
| `tests/test_tuning_ledger.py` | U8 |
| `tools/a7_usage_report.py` | U1 |

No path appears twice. `PROJECT_SPEC.md`, this plan and `CLAUDE.md` are orchestrator-owned.

---

## 7. Spec changes when built

- §2.17c Depth Chart Engine: document `staff_depth_chart(..., body_cap=0)` and the chart-sitting rule
  (protected starters/depth-1/specialists, merit-order tail trim, default off).
- §2.17d Transactions Engine: document the retention policy (`cutdown_target`, `active_dress_target`,
  `retain_ps`, direct practice-squad demotion of PS-eligible non-starters) and that `p7-01`'s 65/80 and
  `MAX_ACTIVE` 63 remain the hard ceilings.
- §2.21a League Office: document `policy_for` (live committed policy vs tuning-only `MU_A7_POLICY`), the wiring in
  `step_practice_squad` / `step_cutdown` / `step_coach_charts`, and `league_office_runs.summary.a7_policy`.
- §3.3ab Tuning ledger: the four new declarations; when accepted, version `a7-usage-1` and the updated
  `frozen.json` counts/freezes; the A7 reporting cross-reference (unchanged gate, companion report-only).
- §1.1 Repository Layout: new `engines/roster_usage.py`, `engines/tuning/a7_usage.py`,
  `tools/a7_usage_report.py`, `docs/reference/A7_ROOKIE_USAGE_PROBE.md`, and (conditional)
  `data/tuning/a7_policy.json`; tests listed where the layout lists tests.
- `TUNING_LEDGER.md` / `P6_05_FREEZE_DECLARATION.md` (U8 only): the `a7-usage-1` domain row, added-rows table
  and post-freeze declaration.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | **Acceptance reading.** Keep A7 as-is — the three existing gate rows (`median_games`, `share_8plus`, `share_12plus`) on the 2027 class, 2028 class and pooled cohort — as the acceptance gate, with builder-240's companion rows shown report-only and no gate change? | **Yes.** It is the gate the window failed and the only one with a real 2015–2025 target. The companion metric is diagnostic; any gate redefinition is a separate JR ruling. |
| Q2 | **Lever order.** Run chart sitting first (`chart_body_cap ≈ 50`) and the retention lever only if chart sitting is short of the band, or run both as separate arms? | **Chart sitting first**, then retention if needed. It is the most direct evidence (unlisted 8.8% at 12+ vs backup 76.1%), touches only chart membership, keeps starter merit order and A6 untouched, and avoids changing roster/cap flows unless needed. |
| Q3 | **Fatigue A/B scope and lever pack.** Run `Mu Base` vs `Mu Tune` as the two mandatory arms (2026–2027 first, 2028 only if material) and add the diagnostic vanilla-fatigue arm only if JR approves building/installing `Mu_VanillaFatigue.fbmod`? Run the lever window on `Mu Base` by default? | **Yes** to the two mandatory arms and staging; **no** to the vanilla-fatigue mod unless the overlay is immaterial and JR wants the Sabos-fatigue attribution. Run the lever window on `Mu Base` (no temporary overlay); `Mu Tune` stays as-is and `Mu Base` promotion remains JR's step. |
| Q4 | **`p7-01` limits.** Keep the frozen `p7-01` 65/80 and `MAX_ACTIVE` 63 untouched as ceilings and use new lower policy targets under `a7-usage-1`, or open a new `p7-02` version changing `transactions.roster_limit`/`offseason_roster_limit` themselves? | **Keep `p7-01` untouched.** New lower targets give the same roster effect with a smaller blast radius and no edit to a frozen roster-limit version; a `p7-02` change would also need a wider A4/FA/cap regression check and is not needed first. |
| Q5 | **Acceptance and freeze.** Accept the measured values only after a clean lever window, with the new ledger version `a7-usage-1` frozen by JR and `data/tuning/a7_policy.json` committed — or report and keep incumbent if the bands are not met? | **Accept only on a clean pass** on both classes and pooled with no A6/integrity regression; otherwise report the negative result and keep incumbent. The new version is frozen by JR's word, like `fatrot-1`, and no existing frozen row is edited. |

**Approve as written, or change something?**
