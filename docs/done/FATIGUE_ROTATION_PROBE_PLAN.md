# Project Mu: Supersim Fatigue Rotation Probe Plan

**Status:** **done 2026-12-14** — approved by JR 2026-12-14 (all four §8 recommendations accepted; see the approval note under §8). U1–U3 built under `/execute-plan` (`execute-fatigue-probe`); U4 ran the six-point PC probe (P0–P4 + P7, three repeats each); JR accepted P7 (`HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3) for ledger version `fatrot-1` on 2026-12-14 (M-4911, recorded by `orchestrator-19`); U5 committed `docs/reference/FATIGUE_ROTATION_PROBE.md`; U6 recorded and froze `fatrot-1` by JR (2,528 → 2,530 constants, 14 → 15 freezes), built `Mu_FatigueRotation1.fbmod` (13 ops) and installed/verified it in `Mu Tune` only. `Mu Base` is JR's own step after a short A4/A7 window.
**Builds on:** [`RB_ROTATION_MEASURE.md`](../reference/RB_ROTATION_MEASURE.md) §4–§5 (the gap and the named lever),
[`P4_06_SUPERSIM_TUNE.md`](../reference/P4_06_SUPERSIM_TUNE.md) §3 and §8 (the loop method, the three repeats, the
probe precedent), [`P6_05_FREEZE_DECLARATION.md`](../reference/P6_05_FREEZE_DECLARATION.md) (the freeze),
[`TUNING_LEDGER.md`](../reference/TUNING_LEDGER.md) (the version mechanics), `PROJECT_SPEC.md` §3.3ab.

**Goal:** the shipped sim gives RB1 a normal workload but fields two-back rooms: RB2, RB3+ and the team's RB carry
total are all short of the real NFL (§0 S1). This plan measures whether the two `supersim_fatigue` fields that govern
in-sim back substitution can close that gap without moving RB1 off normal, and leaves a committed report plus, only if
JR accepts a value, a new ledger version and a verified mod. Nothing is changed by this plan: it builds the
measurement machine and runs it.

**Delivers:**
- `tools/rotation_space.py` — builds the probe space (the two levers, with the unsearched one fixed as a base op) from the applied-pack read.
- `engines/tuning/rotation_probe.py` — ingests each repeat's save into a scratch DB, measures the rotation, checks the gate, writes the probe report.
- `engines/tuning/supersim_loop.py` — `--rotation` hook, off by default, so the existing loop records the rotation beside each repeat's score.
- `tools/rotation_measure.py` — RB2 and RB3+ carry columns in every share row, the summary and the markdown.
- `docs/reference/FATIGUE_ROTATION_PROBE.md` — the committed report (the ledger receipt).
- Only if JR accepts a value: ledger version `fatrot-1`, `Mu_FatigueRotation1.fbmod` in `Mu Tune`, and JR's own step into `Mu Base`.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | The gap: sim median RB1 **214.5** carries (real 208), RB2 **78** (93), RB3+ **14.5** (49), team RB **310.5** (360); top two take 94.4% of RB carries against 86.6% (`docs/reference/RB_ROTATION_MEASURE.md:282-290`). | The targets are absolute RB2/RB3+/team carries, not RB1's share. RB1's workload is the invariant. |
| S2 | `supersim_fatigue` is the only asset family that governs in-sim substitution; the two untried fields are `HBSubstitutionFatigueThreshold` (running **0.5**, vanilla 0.6) and `MultiplierRb` (**2.1**, vanilla 1.9). The direction of the threshold is **not established** (`RB_ROTATION_MEASURE.md:306-327`). | Probe each field both ways, one field at a time, and treat 0.6/1.9 as real points, not assumptions. |
| S3 | The applied-pack read `data/p4/read22/sb22_supersim_read.json` gives the asset's **14** Sabos diffs in **49** fields, including both levers at 0.5/2.1 and a case-only `Name` diff. | The asset's whole diff set is smaller than the P4-04 assets; the 13 scalar values are **11 base_ops + 2 tuned = 13 `ebx-set` ops** on the baseline. |
| S4 | `engines/tuning/tuning_ledger.py:238` lists both fields in the `supersim_fatigue` **non-primary** tuple; they were declared, never tuned. | The plan adds them to a space; no ledger declaration is missing. `HBSubstitutionFatigueThreshold` is declared `float`, `MultiplierRb` `float` in `frozen.json`. |
| S5 | Both fields are frozen rows of `p4-final` (`data/tuning/frozen.json`, 13 fatigue constants); all 14 versions are frozen by P6-05 (`docs/reference/P6_05_FREEZE_DECLARATION.md:13-23,91-93`). | An accepted value needs a **new version** with its own receipt; `p4-final` is never edited. |
| S6 | `data/p4/` is git-ignored (`PROJECT_SPEC.md:1024` lists what `data/` commits, and it excludes `data/p4/`); the space and the read are on PC-1 only. | The probe space is rebuilt by a committed generator from the read; the plan table and the generator are the committed record. |
| S7 | Writing one field of an asset replaces the whole asset, so the recipe must carry every other Sabos diff in it; the shipped `mu_supersim_p4_final/recipe.json` carries **13** fatigue ops and excludes `Name` (`MOD_BUILDING.md:296` states the rule and the exclusion). | 11 of those 13 ride as fixed `base_ops`; a missed one silently reverts a Sabos diff. The generator cross-checks against the shipped recipe. |
| S8 | The loop method: one build + 3 fresh clones + 3 complete regular seasons per point, `compare` against `data/tuning/targets_2015_2025.json`, ~23 min a point (`P4_06_SUPERSIM_TUNE.md` §3, §6–§8); launch, freshness and completeness gates void a bad repeat (`engines/tuning/supersim_loop.py:940-1170`). | Reuse it unchanged; add only the rotation measurement. |
| S9 | The score gate is "no stat more than 2 band widths out; overall ≤ baseline" (`TUNING_ACCEPTANCE_THRESHOLDS.md:412`), read by this round against the **0.210** bar D48 names for supersim (`P4_06_SUPERSIM_TUNE.md:161-174,353`). | The gate does not change and is not edited. Rotation metrics are measurements, not a second gate. |
| S10 | `tools/rotation_measure.py` computes shares, group size and 50+ buckets, but has **no** RB2/RB3+ carry columns (`:212-254`, `:503-557`). | Add the three carry columns and their distributions; the ratios already exist. |
| S11 | The HB-chart depth now reads Madden's chart only (`tools/rotation_measure.py:110-116`, `a12d92dd`; builder-227's M-4833 fix). | HBs per roster can be quoted as-is: 3.69 / 3.38 / 2.87 a team-week across 2026–2028. |
| S12 | `mod_builder install` refuses `--pack "Mu Base"`, refuses while MMC is open, and rebuilds `Mu Tune` = `Mu Base` + this mod (`MOD_BUILDING.md:204-212,234`). | The probe installs into `Mu Tune` and verifies there. Mu Base is JR's own step, after acceptance. |
| S13 | The canonical clone base `CAREER-MU2026` sits at **2026 week 2**, so a clone inherits the 16 week-1 games (`P4_05_NOISE_FLOOR.md:181`, `P4_06_SUPERSIM_TUNE.md:75-77`). | Every point carries the same inherited 16 games; state it in the report and never compare a probe season with P4-01's week-1 season. |
| S14 | `season_loop` has no pack management — it clones, ingests and sims a game someone else launched (`engines/tuning/season_loop.py:1-40`); `supersim_loop` owns build, install, launch and the three gates (`:940-1170`). | The rotation measurement belongs in `supersim_loop`, after `sim-season`, where the save and the pack are already proven. |

**Date correction.** The handoff says P6-05 was declared 2026-12-14. The declaration document and `frozen.json`
both say **2026-12-13** (`P6_05_FREEZE_DECLARATION.md:1,11`). The plan follows the documents.

## 1. Scope

**In:**
- The probe space for `supersim_fatigue`: the searched levers at a point's values, plus the asset's other Sabos diffs (11 of them, plus the unsearched lever on a single-field point) as fixed `base_ops`, generated from `data/p4/read22/sb22_supersim_read.json` and cross-checked against the shipped recipe.
- The probe points: the incumbent baseline, both directions for each field, and one combined confirmation when a single field wins.
- A rotation measurement for every repeat: RB1/RB2/RB3+ carries, team RB carries, all-RB carries, HBs per team-week, RB1/RB2/top-2/wr1 shares, and QB/WR carry means as the leak check.
- One committed report, `docs/reference/FATIGUE_ROTATION_PROBE.md`.
- **Only if JR accepts a value:** a new ledger version `fatrot-1`, the overlay mod `Mu_FatigueRotation1.fbmod` built, installed and verified in `Mu Tune`, and JR's own `Mu Base` step.

**Out (non-goals):**
- No change to `TUNING_ACCEPTANCE_THRESHOLDS.md`, no new acceptance gate, no change to `engines/tuning/compare.py`.
- No change to any constant, `data/tuning/frozen.json`, a mod, or a pack before JR accepts a value. The probe session moves nothing but `Mu Tune`.
- No change to the other `supersim_fatigue` fields (WR/TE/QB substitution thresholds, `InsideRunFatigue`, `PlayerTackleFatigue`, …). They ride as `base_ops` and are never searched. A second asset is out of scope.
- No roster-construction, depth-chart or play-time change. If the chart runs out of HBs by 2028, that is a roster problem, not this asset's.
- No A4/A7 (or any decision-gate) re-read. The probe is a `sim-season` walk with no weekly league office and no offseason, so those gates are not even produced; re-reading them needs a P6-04-style window, after acceptance, on JR's word.
- No write to `CAREER-MU2026`, `CAREER-MUBASE`, any `CAREER-*` non-TUNE save, any live database, or any `madden_*` database.
- No `Mu Base` write by any agent. `MOD_BUILDING.md:212` refuses it, and `Mu Base` is JR's.

**Approval gate.** No unit runs until JR approves this plan in his own message; a relayed yes from another agent does
not count. U6 runs only after a second, separate acceptance of a measured value.

## 2. Design

### 2.1 The levers and the probe points

Both are float fields of `football/attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue`.

| Field | Running | Vanilla | Probe range | Step | Why those bounds |
|---|---:|---:|---|---:|---|
| `HBSubstitutionFatigueThreshold` | 0.5 | 0.6 | 0.2 – 1.0 | 0.1 | Below 0.2 the whole room would rotate every drive; above 1.0 nothing substitutes. 0.6 is the vanilla direction. |
| `MultiplierRb` | 2.1 | 1.9 | 1.5 – 3.3 | 0.2 | A ×1.5–3.3 fatigue rate around the running 2.1; 1.9 is the vanilla direction. |

Points, each its own `supersim_loop` run with `--max-iters 1 --repeats 3` (iteration 0 of a one-point space is that
point):

| Point | Run name | Save (letters only) | Threshold | MultiplierRb | Purpose |
|---|---|---|---:|---:|---|
| P0 baseline | `fatigue-base` | `CAREER-TUNE-FATBASE` | 0.5 | 2.1 | The incumbent, measured in this window. |
| P1 | `fatigue-thr-a` | `CAREER-TUNE-FATTHRA` | 0.4 | 2.1 | Threshold down. |
| P2 | `fatigue-thr-b` | `CAREER-TUNE-FATTHRB` | 0.6 | 2.1 | Threshold to vanilla. |
| P3 | `fatigue-mrb-a` | `CAREER-TUNE-FATMRBA` | 0.5 | 1.9 | Multiplier to vanilla. |
| P4 | `fatigue-mrb-b` | `CAREER-TUNE-FATMRBB` | 0.5 | 2.3 | Multiplier up. |
| P5/P6 (conditional) | `fatigue-thr-c`, `fatigue-mrb-c` | `CAREER-TUNE-FATTHRC`, `CAREER-TUNE-FATMRBC` | one more step (0.3 or 0.7) | one more step (1.7 or 2.5) | Only when the first step moved a target beyond the baseline spread. |
| P7 (conditional) | `fatigue-comb` | `CAREER-TUNE-FATCOMB` | best threshold | best multiplier | Only when both fields win; one final 13-op point. |

**Cap: 8 points, about 3 h of PC time**, run in two blocks (P0–P2, then the rest). A field stops after two steps in
one direction that do not move a target (the loop's `STOP_TRIES` 3 is not reached: this is a probe, not a search).
The save names are letters only because a trailing digit OCRs as `I` (`P4_06_SUPERSIM_TUNE.md:117-121`).

### 2.2 The space, and how it is rebuilt

The space is `{"fields": [...], "base_ops": [...]}` read by `engines/tuning/supersim_loop.py:16-20,563-591`.

- **`fields`**: the two levers at a point's values, each with `start`, `step`, `min`, `max`, `vanilla`, `moves`,
  `why`. `moves` names the target (`RB2/RB3+ carries`), `why` cites §5 of the measurement.
- **`base_ops`**: the other **11** Sabos diffs of the asset — `InsideRunFatigue` 0.05, `MultiplierDefensiveCover` 3,
  `MultiplierDefensiveRush` 3.3, `MultiplierWr` 1, `OLSubstitutionFatigueThreshold` 1, `PlayRunFatiguePerYard`
  0.0022, `PlayerTackleFatigue` 0.05, `QBSubstitutionFatigueThreshold` 1, `RunBreakTackleFatigue` 0.04,
  `TESubstitutionFatigueThreshold` 0.04, `WRSubstitutionFatigueThreshold` 0.2. `Name` is excluded (a string; the
  shipped recipe excludes it too).
- A point space is **always 13 ops**: the 11 fixed Sabos diffs, plus the lever not being searched carried as a fixed
  base op at its running value, plus the one or two searched fields. Leaving the second lever out would revert it to
  vanilla (0.6 / 1.9), so every point builds 13 ops. `--dry-run` writes the recipe and reports the count before
  anything builds.

`data/p4/` is git-ignored, so the space is *generated*, not committed:

```
python3 -m tools.rotation_space --out data/p4/fatigue_base_space.json
python3 -m tools.rotation_space --thr 0.4 --out data/p4/fatigue_thr_a_space.json
python3 -m tools.rotation_space --mrb 2.3 --out data/p4/fatigue_mrb_b_space.json
python3 -m tools.rotation_space --thr 0.4 --mrb 2.3 --out data/p4/fatigue_comb_space.json
```

The generator reads `data/p4/read22/sb22_supersim_read.json` (Sabos values + vanilla) and
`data/mod_builds/mu_supersim_p4_final/recipe.json` (the shipped 13 fatigue ops) and **fails closed** when: the asset
is missing from either, the base ops are not the expected set (the 11 Sabos diffs, plus the unsearched lever at its
running value), any base op overlaps a field, any base op equals vanilla, the total is not 13 ops, or the incumbent
values are not 0.5 / 2.1 in all three sources (`read22`, the shipped recipe, `frozen.json`'s `p4-final` rows).

**If the three sources ever disagree, or the applied pack's fatigue payload hash differs from
`data/p4/readback_supersim/`**, the space is rebuilt from the applied pack by the P4-04 flow (about 30 min, PC only):
`data/p4/build.sh` → `AppliedHarness applied-dump` for the 190 assets → `decode_records.py` → `analyse_supersim.py`
→ regenerate the space (`P4_04_SABOS_VALUES.md` §5). The report records which path was used.

### 2.3 Recipe and mod mechanics

- The loop builds `data/mod_builds/mu_tune_<run>/recipe.json` from the point space and installs it into `Mu Tune`
  (`supersim_loop.iteration`). Each point has its own 13-op recipe, a fresh `iter<N>-<sha8>` stamp, and its own
  `Mu Tune` overlay. This is how the whole asset is written without reverting the 11 other Sabos diffs, and — on a
  single-field point — without reverting the other lever: it rides as a base op at its running value.
- **Repack path:** `Mu Tune` first. `tools.mod_builder install` refuses `Mu Base`; when JR accepts a value, the final
  mod is `data/mod_builds/fatigue_rotation_1/` (`Mu_FatigueRotation1.fbmod`, version `fatrot-1`, **13 ops**, with any
  unaccepted lever carried at its running value). It is installed into `Mu Tune` and verified there. **JR adds it to
  `Mu Base` himself**, last after `Mu_MuSupersimP4Final`, with the config backed up first, exactly as in P4-07.
- **Byte and apply verification, three ways:**
  1. `python3 -m tools.mod_builder check fatigue_rotation_1` → `check.json` `"ok": true`, its 13 `ebx` payloads
     (the printed resource count also carries the icon/screenshot records), all `FMENC001`;
  2. `MmcHarness ebx-dump --project` read-back of all 13 fields at their exact values;
  3. applied-pack read-back by the P4-04 method after a launch on `Mu Tune` (capture → decode → parse): **13/13**
     ops at the expected values, including the 11 base ops, recorded beside the run.

### 2.4 Measurement, and the gate

**The score half is the P4-06 method, unchanged.** Per repeat the loop clones a fresh save, launches the point's
`Mu Tune` overlay, proves the apply and the freshness stamp, sims `--to regular-season-end --auto`, reads the save
with `pc_save_reader.mjs`, and scores 398 stats with `engines.tuning.compare` against
`data/tuning/targets_2015_2025.json` (`supersim_loop.py:940-1170`). Three repeats; the mean is the point's score.

**The rotation half is new.** After each repeat's completeness check and score, with `--rotation` on, one helper
(`rotation_probe.ingest_and_measure`, §2.5) runs:
1. `python3 -m pipeline.watch_save <saves>/<clone> --once --dsn madden_tune_<run>_r<k> --auto-init --no-engines
   --no-articles --no-league-office --no-freeze` loads the save into a scratch database. `--no-engines` is deliberate:
   only the loader's rows (games, `player_stats`, `team_stats`, `depth_charts`) are needed, and no league office write
   touches the clone.
2. `rotation_probe.measure(dsn)` reads it read-only and returns:
   - **carries per team-season**: `rb1_rushes`, `rb2_rushes`, `rb3_rushes` (= total − RB1 − RB2), `rb_rushes`;
   - **HBs per roster**: `chart_depth` mean/median and one-HB team-weeks, plus `n_rb_group` from the lines;
   - **shares**: RB1/RB2/top-2 rush and reception share, RB1 downs share, WR1 receiving-yards share;
   - **the leak**: mean QB carries and WR carries per team-season (the doc's §4 says the missing RB carries partly
     went to QBs and receivers).
   All are medians and IQRs over 32 team-seasons per repeat, plus the restored variant. Because the probe loads a
   fresh save after the F1 loader fix, the restore pass should find **nothing**; a non-zero gap is an ingest problem,
   not a rotation finding, and is reported as such.

**Gate (does not move):**
- **A — score:** mean over the three repeats ≤ **0.210** (`TUNING_ACCEPTANCE_THRESHOLDS.md:412`, the D48 bar at
  `P4_06_SUPERSIM_TUNE.md:161-174`).
- **B — tails:** **no stat beyond 2.0 band widths in any repeat** (the documented per-season reading). The per-stat
  median reading is printed beside it, but B is read per season.
- **C — no regression (report-only, JR decides):** a candidate whose mean is above P0's by more than the loop's
  0.03 `NOISE_FLOOR` is a regression even if it passes A and B.

**Rotation is measured, not gated.** The report prints every point's rotation numbers beside P0's and the real
medians. The probe's decision rule (§2.6) uses the baseline's own repeat spread, so no invented rotation threshold
enters `TUNING_ACCEPTANCE_THRESHOLDS.md`.

The scratch DB `madden_tune_<run>_r<k>` is read-only after the ingest and is dropped once that point's rotation JSON
is written and checked. P0's and any accepted point's DBs are kept until the report is committed; the report lists
every DB name and whether it was dropped.

### 2.5 The loop hook

`supersim_loop` gains one opt-in flag:

```
python3 -m engines.tuning.supersim_loop --run fatigue-thr-a --space data/p4/fatigue_thr_a_space.json \
    --max-iters 1 --repeats 3 --save CAREER-TUNE-FATTHRA --rotation
```

- Off by default; a run without it is byte-identical to today's behaviour (no new command, no new log key).
- On, after each repeat's completeness check: `rotation_probe.ingest_and_measure(save, db)`; the returned block is
  appended to the entry as `"rotation": [<repeat 1>, <repeat 2>, <repeat 3>]` and written beside the snapshot as
  `iter_<N>/rotation_<k>.json`. A failing ingest or measure is a `StepFailed` (fail closed, like every other gate);
  a resumed run re-runs the point rather than guessing.
- The DB name is `madden_tune_` + the run name with `-`→`_` + `_r<k>`, refused unless it starts with
  `madden_tune_` (the tuning tools' shared scratch rule).

The probe report is offline: `python3 -m engines.tuning.rotation_probe report --runs <dir> [<dir> ...]` reads each
run's `config.json`, `log.jsonl` and `iter_*/snapshot_*.json`, re-scores every snapshot with `compare` (for the
per-repeat 2-band check), and writes `rotation_report.json` + `rotation_report.md` in the baseline run's folder.

### 2.6 Probe decision rule

For each point, compare its three-repeat medians with P0's:

- **Moved** = the median differs from P0's by more than P0's own per-repeat range (max − min of its three repeat
  medians). That is the only error bar the design has; there is no rotation noise floor yet, and the baseline
  measures one.
- **Worth JR's consideration** when **all** hold:
  1. gate A and gate B pass;
  2. the mean is not above P0's by more than 0.03;
  3. at least one of RB2 or RB3+ carries, and the team RB total, each moved in the real direction beyond the baseline spread;
  4. the RB1 median carries stays **190–230** (208 ± ~10%), and the RB1 median does not fall below 190 even when
     rotation improves — the doc's warning that taking carries off a normal RB1 is not a fix;
  5. the WR1 receiving-yards share does not move (the control).
- If two fields both win, P7 measures them together; a combined point that fails 1–5 is rejected even if each half
  won alone.
- If no point is worth considering, the report says so and P6-05's frozen values stand. A negative result is a
  legitimate outcome and is recorded as one.

### 2.7 Freeze version, report artifact, rollback

- **Version name:** `fatrot-1` (run label `fatigue-rotation-1`). It is a new version, not a `p4-final` edit; `p4-final`
  and the other 14 versions stay frozen and byte-identical.
- **Receipt:** `docs/reference/FATIGUE_ROTATION_PROBE.md` (committed), citing the git-ignored run folders and the
  score/rotation JSON. Whichever constants are accepted are recorded under `fatrot-1` with that report path and run
  label:
  `python3 -m tools.tuning_ledger add --constant supersim_fatigue.<Field> --value <v> --version fatrot-1
  --report docs/reference/FATIGUE_ROTATION_PROBE.md --run fatigue-rotation-1 --dsn <mu_scratch_*>`, then
  `freeze --version fatrot-1`, then `export --dsn <mu_scratch_*> --out data/tuning/frozen.json`.
- **Declaration:** a "post-freeze version `fatrot-1`" section in `docs/reference/P6_05_FREEZE_DECLARATION.md` with
  `diff p4-final fatrot-1` (two rows), JR's word as `frozen_by: JR`, and the new version count (2,528 → 2,530).
  `TUNING_LEDGER.md` gets the matching domain row.
- **Rollback:** declare `fatrot-2` recording the incumbent values (0.5/2.1, or the pre-change value of the one field
  changed) with the rollback reason in its note, export and freeze it; untick `Mu_FatigueRotation1` in `Mu Tune` (or in
  `Mu Base` if JR added it) and restore the `manager_config.backup-*` file with the Mod Manager closed. No frozen row is
  edited, and `p4-final` is untouched either way.

### 2.8 The PC run

The PC is JR's, and this plan never takes it. The probe session asks JR **before each block**, states what will run
and the time (P0–P2 ≈ 1–1.5 h, the rest ≈ 2 h), and only goes on his yes in that conversation. It holds
`CLAIM · Madden PC` first and releases it at each block's end.

Before the first point: no `pipeline.watch_save` daemon (ask JR to stop it; never kill it), MMC closed, Madden closed
or on `CURRENT FRANCHISES`; `clone-save` from `CAREER-MU2026` into the point's letter-only save. **No sim starts while
the watcher runs** — `sim-season` refuses it, a clone keeps the real franchise's LeagueID, and the watcher would ingest
it; the probe waits for JR's confirmation. The `/madden` hard rules hold for every step: no roster card, no
uncatalogued screen confirmed, no save or mod deleted, no online play. Each point is the loop's own sequence, so every
launch is proved by `applied_verified`, `data_path_source: datapath_old`, a modded landing and the freshness stamp; a
void is re-run, never reasoned around. Madden minimizes on focus loss, so JR is told to move Claude aside for the
block; the top-left corner still aborts the driver.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **Sample size.** 96 team-seasons, but only 3 independent seasons of one franchise's 2026. | P0's three per-repeat medians give the spread; every decision uses it. | If P0's spread is as wide as the real gap (RB3+ 34.5 carries), the probe cannot resolve it; report that and stop rather than chase noise. |
| R2 | **The threshold direction is unknown** (0.5 may substitute earlier or later than 0.6). | Both directions are real points (P1/P2). | A flat result in both directions retires the lever, and `MultiplierRb` gets the budget. |
| R3 | **RB1 is already normal.** A change can fix RB2/RB3+ by taking carries off him. | Guard 4 in §2.6 (median 190–230). | The point is rejected regardless of the rotation gain; the report says which guard failed. |
| R4 | **The WR control moves.** `MultiplierWr`/`WRSubstitutionFatigueThreshold` are separate fields, so a WR move means the asset is a general substitution lever. | WR1 receiving-yards share and WR carries per point. | The change is not RB-specific; report and stop, do not ship a general substitution change as a fix for a backfield. |
| R5 | **A4/A7 are not measured.** The probe never runs the weekly league office or an offseason. | By design (sim-season only). | An accepted value still needs a P6-04-style 3-season window before the decision gates are re-read; that is JR's call after a positive probe, not this plan's. |
| R6 | **The whole-asset rewrite.** 11 base ops must ride along or a Sabos diff silently reverts. | The generator's `--check`, the 13-op dry run, the project read-back and the applied 13/13 read-back. | Any mismatch stops the point before a season is simmed. |
| R7 | **Base save at week 2.** Week 1's 16 games are inherited, so absolute levels carry a constant offset. | Recorded in the report; every point gets the same clone shape. | Deltas remain comparable; absolute medians are labelled with the offset and never compared with P4-01's week-1 season. |
| R8 | **A third back may not exist.** HB depth falls to 2.87 a team-week by 2028 and three team-seasons had a one-back room. | `chart_depth` per repeat. | A fatigue change cannot create a back. If the chart is thin, the rotation gain is capped and the next lever is roster construction, out of scope. |
| R9 | **PC safety.** Watcher running, MMC open, wrong pack, a vanilla landing, a killed run. | The watcher/process checks, the launch gate, the freshness gate, the completeness gate. | Every failure is a void and a stop; nothing is scored, and the point is re-run. |
| R10 | **Cost.** 8 points × ~23 min plus builds and ingests ≈ 3 h of PC, plus the WSL vsock flake that has killed pilot steps before (`P4_06_SUPERSIM_TUNE.md:105-115`). | Two blocks, each point its own run folder. | A lost point is re-run; no point is reconstructed from a partial run. |

**Spike first (offline, before wave 1):** `tools.rotation_space --check` must produce 11 base ops and 13 total ops for
the baseline, exactly matching the shipped `mu_supersim_p4_final/recipe.json` on all 13 fatigue values, and
`supersim_loop --dry-run` must validate a 13-op recipe. It answers the whole-asset question (R6) with no PC and no
game.

## 4. Tests (synthetic, no live DB)

- `tests/test_rotation_measure.py` →
  - `rb2_rushes`/`rb3_rushes` equal the sorted carries, `rb3 = total − rb1 − rb2`, never negative, for a hand-built team-season;
  - a two-back room yields `rb3_rushes == 0`, a three-back room yields the third back's carries;
  - `restored_shares` carries the same two keys and adds the restored carries;
  - `summarize` prints the four carry distributions for real and sim, and the markdown's carry table holds rb1/rb2/rb3+/team.
- `tests/test_rotation_space.py` (new) →
  - the base ops are the shipped recipe's 13 fatigue values minus the searched field(s), `Name` excluded (11 base ops + 2 fields = 13 ops, or 12 base ops + 1 field = 13 ops);
  - every base op equals `read22`'s Sabos value and differs from vanilla;
  - 0 overlap between `fields` and `base_ops`; **13 ops in both shapes** — a single-field point carries the other lever as a base op at its running value, a two-field point carries both as fields;
  - a read/recipe disagreement (changed incumbent, a missing asset, a 12th base op, the unsearched lever missing from the base ops) is refused, not emitted;
  - `--thr`/`--mrb` set the two `start` values and leave the rest alone.
- `tests/test_rotation_probe.py` (new) →
  - `gate()` reads 0.210 and 2.0 exactly; a mean of 0.211 fails A, a 2.01 stat fails B, and both 2.00 and 0.210 pass;
  - the RB1 guard rejects a rotation gain that takes the median to 189;
  - `measure()` over a fake DB (the shared fake cursor) returns rb1/rb2/rb3+/team, HBs per team-week, the shares and the QB/WR leak;
  - `report()` assembles points from fake run folders in the given order and writes JSON + markdown, and a point with a missing snapshot is named, not silently dropped.
- `tests/test_tuning_loop.py` (additions) →
  - `--rotation` off runs **no** ingest/measure command (the existing iteration test is unchanged);
  - on, each repeat runs one `pipeline.watch_save … --dsn madden_tune_<run>_r<k> --auto-init --no-engines …` and one measure, in order, and the entry carries three rotation blocks;
  - a failing ingest raises `StepFailed` and appends no scored entry.
- `tests/test_tuning_ledger.py` — the existing round-trip already covers a new version; add a case that `fatrot-1` with a report path and `frozen_by` round-trips through `populate` → `export` beside the frozen 14 (only if U6 runs).

Run with `pytest -m "not integration" tests/test_rotation_measure.py tests/test_rotation_space.py tests/test_rotation_probe.py tests/test_tuning_loop.py`.
No test opens a live database or the PC; the fake cursor and the mocked runner do all of it.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: carry columns in the rotation measure

- **Owns:** `tools/rotation_measure.py`, `tests/test_rotation_measure.py`
- **Reads:** `docs/reference/RB_ROTATION_MEASURE.md` §4, `tools/rotation_measure.py` (`team_season_shares`, `restored_shares`, `summarize`, `markdown`)
- **Depends on:** none (`a12d92dd` is already on `main`)
- **Done when:** every share row carries `rb2_rushes` and `rb3_rushes`; the summary prints rb1/rb2/rb3+/team carry distributions for real and sim; the markdown has a carries table; the new tests pass and the script's restored run still reads RB3+ 16.5 / team 318.5 and its headline RB1 69.1% / top-2 94.4% on `madden_tune_rply`.
- **Verify:** `pytest -m "not integration" tests/test_rotation_measure.py` green; `python3 -m tools.rotation_measure --json /tmp/rm.json` prints the new keys for real and sim (read-only; PC-1 only).

### U2: the probe-space generator

- **Owns:** `tools/rotation_space.py` (new), `tests/test_rotation_space.py` (new)
- **Reads:** `data/p4/read22/sb22_supersim_read.json`, `data/mod_builds/mu_supersim_p4_final/recipe.json`, `data/tuning/frozen.json`, `engines/tuning/supersim_loop.py:563-600`
- **Depends on:** none
- **Done when:** the CLI emits a valid space for `--thr`/`--mrb` (defaults 0.5/2.1), `--check` proves 13 ops in both shapes, the 13 values match the shipped recipe, and a disagreement is refused with a named reason.
- **Verify:** `python3 -m tools.rotation_space --out /tmp/base_space.json --check` prints `13 ops, 0 overlap, matches mu_supersim_p4_final`; `pytest -m "not integration" tests/test_rotation_space.py` green.

### U3: measure, gate, report, and the loop hook

- **Owns:** `engines/tuning/rotation_probe.py` (new), `tests/test_rotation_probe.py` (new), `engines/tuning/supersim_loop.py`, `tests/test_tuning_loop.py`
- **Reads:** U1's new keys, U2's space shape, `engines/tuning/compare.py`, `tools/rotation_measure.py`, `pipeline/watch_save.py:30-70`, `P4_06_SUPERSIM_TUNE.md` §3
- **Depends on:** U1 (the carry keys), U2 (the field names and the point values)
- **Done when:** `rotation_probe.measure(dsn)` returns the rotation block; `gate()` applies 0.210 / 2.0 / 190–230 exactly; `report` writes the matrix; `supersim_loop --rotation` records three rotation blocks per point and the flag off changes nothing.
- **Verify:** `pytest -m "not integration" tests/test_rotation_probe.py tests/test_tuning_loop.py` green; `python3 -m engines.tuning.supersim_loop --run fatigue-dry --space /tmp/base_space.json --dry-run` writes a 13-op recipe and validates it.

### U4: the PC probe run (no tracked files)

- **Owns:** nothing tracked; writes `data/tuning/runs/fatigue-*` and the scratch `madden_tune_fatigue_*` databases (git-ignored)
- **Reads:** §2 of this plan, `docs/reference/MADDEN_PILOT.md`, `.claude/skills/madden/SKILL.md`
- **Depends on:** U3 merged
- **Done when:** P0–P2 are scored, JR has seen the baseline spread, and then the remaining points (P3–P7) are scored or the probe is stopped with a reason; every repeat has a launch receipt that passes all three gates and a complete 272-game season.
- **Verify:** `python3 -m engines.tuning.rotation_probe report --runs data/tuning/runs/fatigue-base …` prints one row per point with scores, gate A/B and the rotation columns; every point's `log.jsonl` entry has `score`, `applied_ok: true`, `data_path_verified: true` and three `rotation` blocks.

### U5: the committed report

- **Owns:** `docs/reference/FATIGUE_ROTATION_PROBE.md` (new), `docs/reference/RB_ROTATION_MEASURE.md`
- **Reads:** U4's JSON, `TUNING_ACCEPTANCE_THRESHOLDS.md:412`, `P4_06_SUPERSIM_TUNE.md`
- **Depends on:** U4
- **Done when:** the report has the method, the point table, the gate result per point, the rotation table (RB1/RB2/RB3+/team/HBs, WR1 control, QB/WR leak) against real, the repeat spread, the limits (R1–R8) and a clear accept/keep recommendation; `RB_ROTATION_MEASURE.md` §5 points at it instead of saying "not probed".
- **Verify:** the report's numbers equal `rotation_report.json` row for row (a reader can re-derive each from the JSON); `git diff --stat` shows only the two docs.

### U6 (conditional, only if JR accepts a value): version, mod, verification

- **Owns:** `data/tuning/frozen.json`, `docs/reference/TUNING_LEDGER.md`, `docs/reference/P6_05_FREEZE_DECLARATION.md`, `tests/test_tuning_ledger.py`; builds `data/mod_builds/fatigue_rotation_1/` (git-ignored)
- **Reads:** U5's report, `TUNING_LEDGER.md:40-113`, `MOD_BUILDING.md:204-234`, `FRANCHISE_REPACK_SPIKE.md`
- **Depends on:** U5 and JR's written acceptance
- **Done when:** `fatrot-1` holds the accepted values with the report receipt and JR's freeze; `frozen.json` round-trips (`populate` → `export`) with 2,530 constants and 15 declarations; `Mu_FatigueRotation1.fbmod` is built (`check` OK with its 13 `ebx` payloads), installed in `Mu Tune`, and read back 13/13 from the project and the applied pack; `Mu Base` is left for JR.
- **Verify:** `python3 -m tools.tuning_ledger diff p4-final fatrot-1` prints exactly the accepted rows; `python3 -m tools.mod_builder check fatigue_rotation_1` prints OK; the applied read-back JSON says `13/13`; `pytest -m "not integration" tests/test_tuning_ledger.py` green.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — | No shared file and no dependency between them. |
| 2 | U3 | U1, U2 | Uses U1's carry keys and U2's space shape. |
| 3 | U4 | U3 | The PC run needs `--rotation`. |
| 4 | U5 | U4 | The report needs the run data. |
| after JR's acceptance | U6 | U5 | Only a value JR accepts gets a version and a mod. |

The build is four waves and one conditional unit; if JR wants the probe only, U6 never runs. U1 and U2 can run in
parallel in one worktree each; U3 is one worktree; U4 is a single PC session holding `CLAIM · Madden PC`.

**File ownership check:**

| File | Unit |
|---|---|
| `tools/rotation_measure.py` | U1 |
| `tests/test_rotation_measure.py` | U1 |
| `tools/rotation_space.py` | U2 |
| `tests/test_rotation_space.py` | U2 |
| `engines/tuning/rotation_probe.py` | U3 |
| `tests/test_rotation_probe.py` | U3 |
| `engines/tuning/supersim_loop.py` | U3 |
| `tests/test_tuning_loop.py` | U3 |
| `docs/reference/FATIGUE_ROTATION_PROBE.md` | U5 |
| `docs/reference/RB_ROTATION_MEASURE.md` | U5 |
| `data/tuning/frozen.json` | U6 |
| `docs/reference/TUNING_LEDGER.md` | U6 |
| `docs/reference/P6_05_FREEZE_DECLARATION.md` | U6 |
| `tests/test_tuning_ledger.py` | U6 |

No path appears twice. `PROJECT_SPEC.md`, this plan and `CLAUDE.md` are not owned.

## 7. Spec changes when built

- §1.1 Repository Layout: add `tools/rotation_space.py`; update the `tools/rotation_measure.py` entry with the carry columns; add `engines/tuning/rotation_probe.py`; extend the `engines/tuning/supersim_loop.py` entry with `--rotation`; add `docs/reference/FATIGUE_ROTATION_PROBE.md`.
- §3.3ab (tuning ledger): after U6, 2,530 constants across 15 versions, `fatrot-1` named with its report.
- §1.1 `data/tuning/` layout line: 2,528 → 2,530 constants and 14 → 15 versions.
- `RB_ROTATION_MEASURE.md` is a reference doc, not spec: U5 changes §5's "not probed" wording to a pointer, and nothing in `PROJECT_SPEC.md` depends on that paragraph.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Do you accept the RB1 guard (median carry 190–230) and the "beyond the baseline spread" rule as the probe's decision rule, with the score gate unchanged at 0.210 / 2 widths? | Yes. It protects the one thing the measurement already gets right (RB1's workload) and invents no new acceptance threshold. |
| Q2 | If a value wins, is `fatrot-1` the right version name, and does a positive probe need a P6-04-style 3-season window before `Mu Base`? | Yes to `fatrot-1`; ship to `Mu Tune` and re-read A4/A7 in a short window before `Mu Base`, unless you rule otherwise. |
| Q3 | How is an accepted value packaged: a 13-op overlay (`Mu_FatigueRotation1.fbmod`, last in `Mu Base`) or a rebuilt self-contained `Mu_MuSupersimP4Final`? | The overlay. It is 13 ops, verifies at 13/13, and leaves the 162-resource final mod alone; a rebuild would re-record 2,184 constants for a two-field change. |
| Q4 | How much PC time now: the 5 core points (P0–P4, ≈2 h) and only the extensions that move a target, or all 8 up front (≈3 h)? | The 5 core points first, then the extensions in a second block only if one moves; that is the smallest run that can answer the question. |

**JR's decision, 2026-12-14 (recorded by `orchestrator-19`, `muse-ember-1.1-free`): the plan is approved and
all four recommendations are accepted.** Q1: the RB1 guard (median carry 190–230) and the "beyond the baseline
spread" rule stand as the probe's decision rule, with the score gate unchanged at 0.210 / 2 band widths. Q2:
`fatrot-1` is the version name, and a winning value goes to `Mu Tune` with a short A4/A7 window before `Mu Base`.
Q3: an accepted value ships as the 13-op overlay `Mu_FatigueRotation1.fbmod`, never a rebuild of the final mod.
Q4: the five core points first (≈2 h of PC time), the extensions only if a target moves.

Approval is not a build order: the four waves wait on JR's go-ahead, the PC waves ask him before every block,
and nothing here changes a constant until a value is accepted and declared.

## 9. Build log

`execute-fatigue-probe` (deepseek-v4.1-flash), `/execute-plan` under HANDOFF M-4848. Scope: waves 1–2 (U1, U2, U3)
only; the session stops before U4 and posts a PC brief instead. `data/tuning/frozen.json` is untouched by U1–U3.

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 carry columns in `tools/rotation_measure.py` | 1 | `exec-fatigue-u1` | `.claude/worktrees/fatigue-u1` | merged | `ce7bc126` |
| U2 the probe-space generator `tools/rotation_space.py` | 1 | `exec-fatigue-u2` | `.claude/worktrees/fatigue-u2` | merged | `3b6815fa` |
| U3 measure/gate/report + the `--rotation` loop hook | 2 | `exec-fatigue-u3` | `.claude/worktrees/fatigue-u3` | merged | `841152c8` |
| U4 the PC probe run | 3 | — | — | complete 2026-12-14 (`orchestrator-19`): six points P0–P4 + P7, 3 repeats each under `--rotation`; runs in `data/tuning/runs/fatigue-*` (git-ignored); JR accepted P7 (M-4911) | `858f403b` (U5/U6 receipt) |
| U5 the committed report | 4 | — | — | complete 2026-12-14 (`builder-231`, M-4912): `docs/reference/FATIGUE_ROTATION_PROBE.md` from `engines.tuning.rotation_probe report`; reporter verdict recorded faithfully (P7 strict guard 3 fail / `redistribution_only`) alongside JR's acceptance; `RB_ROTATION_MEASURE.md` §5 pointer | `858f403b` |
| U6 (conditional) version, mod, verification | after acceptance | — | — | complete 2026-12-14 (`builder-231`, M-4912): `fatrot-1` rows + JR freeze citing M-4911, `data/tuning/frozen.json` 2,530 constants / 15 freezes, other 14 versions identical; `Mu_FatigueRotation1.fbmod` 13 ops built, check OK, project read-back 13/13, installed in `Mu Tune` only | `858f403b` |

**As built (wave 1).**

- **U1** (`c3c1e952`): one shared helper `carry_split(rb_total, carries_sorted)` feeds both `team_season_shares` and
  `restored_shares`, so `rb3+` is always `total − RB1 − RB2` floored at 0 and the two cannot drift; `rb2_rush_share`/
  `top2_rush_share` now divide those same counts (values unchanged). `CARRY_KEYS` distributes all four under
  `summary.real`, `summary.sim` and `summary.sim_restored` (U3's interface), plus a real-vs-sim carries table in the
  markdown. Live read-only check on `madden_tune_rply` on `main`: real 208 / 93 / 49 / 360 carries, sim 214.5 / 78 /
  14.5 / 310.5, restored **RB3+ 16.5, team 318.5**, RB1 69.1% and top-2 94.4% restored — the plan's figures, unchanged.
- **U2** (`9ebfff2c`): CLI semantics fixed as "the lever(s) named are the searched `fields`, an unnamed lever rides as a
  base op at its incumbent" (no flags = both searched), every shape 13 ops. `--check` proves all three shapes, not two,
  and refuses a value outside its §2.1 range. **The §3 spike passed on `main`:** `--check` prints `13 ops, 0 overlap,
  matches mu_supersim_p4_final` (11 base + 2 fields), and `supersim_loop --run fatigue-dry --space … --dry-run` wrote and
  validated a 13-op recipe (`base_ops: 11, tuned_ops: 2`), so R6 (the whole-asset rewrite) is answered with no PC.

**As built (wave 2).**

- **U3** (`6bace93d`): `engines/tuning/rotation_probe.py` — `ingest_and_measure` (the loader command exactly as §2.4
  writes it, through the loop's runner; a failed ingest or read is `StepFailed`, and a database not named
  `madden_tune_*` is refused), `measure` (read-only through `tools/rotation_measure`'s own helpers: carry splits,
  HB depth, shares with the WR1 control, the QB/WR leak, and the restored gap, which is **0** on a fresh save or an
  ingest problem otherwise), `gate` (A ≤ 0.210, B no stat beyond 2.0 widths, C report-only at the loop's 0.03
  `NOISE_FLOOR`), `rb1_guard` (190–230) and `decision` (§2.6 unchanged, every failed guard named). **audit-cp's M-4847
  suggestion is built as a label:** a point whose RB2/RB3+ carries rose while the team RB total stayed flat is marked
  `redistribution_only: true` and counted separately; the approved rule itself is untouched.
- **The loop hook** is one opt-in flag: `supersim_loop --rotation` appends `"rotation": [<r0>, <r1>, <r2>]` to the
  scored entry and writes `iter_<N>/rotation_<k>.json` beside each snapshot; off, the command, the log and every file
  are byte-identical to before (the new tests pin both halves).
- **Verified on `main`:** `tests/test_rotation_probe.py` + `tests/test_tuning_loop.py` 130 passed (172 with the U1/U2
  files), the §3 spike's `supersim_loop --dry-run` still writes and validates a 13-op recipe, and
  `rotation_probe report --runs /tmp/nonexistent-run` exits 2 with a message. No live database, no season, no PC;
  `data/tuning/frozen.json` is byte-untouched (sha unchanged since 2026-12-13).

**Outcome (U4–U6, 2026-12-14).**

- **U4 (PC probe, `orchestrator-19`):** six points, three repeats each, all gates A/B passing: P0 0.5/2.1 score
  **0.1853** (RB1 234.0 / RB2 81.5 / RB3+ 15.5 / team 330.5), P1 0.4/2.1 **0.1817** (216.0 / 94.5 / 27.5 / 329.0),
  P2 0.6/2.1 **0.1730** (241.5 / 71.0 / 13.5 / 333.0), P3 0.5/1.9 **0.1753** (240.5 / 75.5 / 13.5 / 333.5),
  P4 0.5/2.3 **0.1640** (225.5 / 87.5 / 20.0 / 337.5), P7 0.4/2.3 **0.1880** (204.0 / 96.0 / 31.0 / 335.5);
  real 208 / 93 / 49 / 360. WR1 control 42.2% → 42.9% (inside P0's 1.05-point spread); restored gap 0. JR
  accepted P7 on 2026-12-14 (M-4911).
- **U5 (`builder-231`, `858f403b`):** `engines.tuning.rotation_probe report` wrote
  `data/tuning/runs/fatigue-base/rotation_report.json/.md`; `docs/reference/FATIGUE_ROTATION_PROBE.md` carries the
  goal, method, six-point table, gate result per point, shares/control/leak, baseline spread, limits, provenance,
  rollback and the mod/ledger record. **The reporter's strict verdict is recorded faithfully:** P7 passes gates
  A/B/C, the RB1 guard (204 in 190–230) and the WR1 control, but fails guard 3 under the strict `>` rule (team RB
  total +5.0 equals P0's 5.0 spread; RB2 +14.5 inside the 19.0 spread; RB3+ +15.5 beyond 5.5) and is labelled
  `redistribution_only`; the mismatch with M-4911's summary ("meets every clause") is stated on the record for
  `audit-cp`/JR. P4 has the better score (0.1640) but leaves RB1 heavier (225.5) with weaker rotation.
- **U6 (`builder-231`, `858f403b`):** scratch `mu_scratch_fatrot231` migrated, populated (2,528 / 14), two `add`s
  (`supersim_fatigue.HBSubstitutionFatigueThreshold` 0.4, `supersim_fatigue.MultiplierRb` 2.3; unit null, scope
  `supersim`, season 2026, report `docs/reference/FATIGUE_ROTATION_PROBE.md`, run `fatigue-rotation-1`),
  `freeze --set-by JR` citing M-4911, `export` to `data/tuning/frozen.json` (**2,530 constants, 15 freezes**,
  sha256 `a08fda1a0b6d485d81a04c4989e1c41ad1cec4b715bdfdbb48dce30a91ccecf0`; other 14 versions/declarations
  identical), scratch DB dropped. `canonical_entries` carries the two rows so offline `export --canonical` stays
  byte-identical; `tests/test_tuning_ledger.py` green offline (51 passed, 6 skipped) and on a real `mu_scratch_*`
  database (57 passed). `data/mod_builds/fatigue_rotation_1/` built `Mu_FatigueRotation1.fbmod` (13 ops; 1,006
  bytes; sha256 `3dd1ac75107151d95cfad54b6c9500c262a4414cd2d910b5a9c005f5b7386aeb`; `check.json` OK, 6 resources =
  1 ebx payload + 5 embedded; `MmcHarness ebx-dump --project` read-back 13/13) and installed it into `Mu Tune`
  only (19 of 70 mods on, this one last; config backup
  `manager_config.backup-20261214-153653-before-mu-tune.json`); `Mu Base` untouched, no Madden launch, EA
  untouched. On `Mu Tune` the applied-pack 13/13 read-back (P4-04 method) and the A4/A7 window are still JR's
  next step before `Mu Base`.
