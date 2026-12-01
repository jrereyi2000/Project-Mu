# P4-06 — The supersim tuning loop, run `p4tune`

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P4-06 — run the `/tune supersim` loop from the approved P4-04 space on
`Mu Tune`-only tuning mods, one field at a time, scored against the 2015–2025 real-NFL targets.
**Run:** started 2026-11-13, label `p4-06-tune`, holding `CLAIM · Madden PC`. Nothing applied to a real
franchise, no engine constant changed, nothing installed outside `Mu Tune`.

## 1. Preconditions (measured before the first iteration)

| Check | Result |
|---|---|
| Baseline | P4-01: `Mu Base` **fails** the supersim gate — score 0.210, one stat over 2 band widths (`RB.rec_yards.p50` 2.22). Tuning is real work (`docs/reference/P4_01_SUPERSIM_BASELINE.md`) |
| Space | `data/p4/space.json`, **approved by JR 2026-11-13** (board M-1370): 8 tuned fields + 81 fixed Sabos `base_ops` |
| Recipe | `--dry-run` → `data/mod_builds/mu_tune_p4tune/recipe.json`, **89 `ebx-set` ops** (81 fixed + 8 tuned), validates, 89 unique `(asset, path)` pairs, no tuned field duplicates a base op, all 81 base ops differ from vanilla |
| ebx access | `MmcHarness info`: `ebx_readable: true`, `key_source: editor_builtin` |
| Targets | `data/tuning/targets_2015_2025.json` present (398 stats) |
| Pilot / watcher / manager | `tools/madden_pilot/jobs.py` present; no `pipeline.watch_save` running; `MMCModManager.exe` closed |
| Madden at start | running on `Mu Base` (left from the live pilot check) — closed by the loop before its first build |
| Saves | `CAREER-TUNE-P4TUNE` is cloned fresh from `CAREER-MU2026` before **every** repeat; `CAREER-MU2026`/`CAREER-MUBASE` are never written |

**Flags:** `--run p4tune --space data/p4/space.json --max-iters 5 --repeats 3`. Three repeats per iteration are
P4-05's recommendation: two clean baseline seasons of the same base scored 0.213 and 0.245 (15.0% apart), so one
season is too noisy to accept a change on (`docs/reference/P4_05_NOISE_FLOOR.md` §5).

## 2. Changes made before and during the run

### 2.1 The noise gate (P4-05 §5, left to P4-06)

`search_state` accepted a change as a *gain* on a 2% relative drop, which is 5× smaller than the single-season
noise (σ ≈ 0.02) and ~3× smaller than a 3-season mean's SE. `NOISE_FLOOR = 0.03` is now applied next to `GAIN`: a
drop counts as a gain only if it is at least `max(2% of the best score, 0.03)`. A smaller drop still keeps the
value (the noise may be real) but does not reset the stall counter, so `STOP_TRIES` still ends a field that is not
moving. `format_entry` reports the difference between a gain and "kept, no gain". `engines/tuning/supersim_loop.py`,
pinned by `tests/test_tuning_loop.py`.

### 2.2 Close Madden between iterations

`launch` deliberately does not restart a running Madden, and a process keeps the pack it was started with;
`sim-season` quits the franchise to CURRENT FRANCHISES but leaves the game open. Without a close the loop would
have built and installed five recipes and scored **iteration 0's mod five times**. Each iteration now closes
Madden first, through the pilot driver's allow-listed `kill --name Madden27.exe`, at CURRENT FRANCHISES after
`sim-season` copied the autosave over the named save (so nothing is mid-write). A Madden that will not close is a
`StepFailed`, never a silent reuse. `engines/tuning/supersim_loop.py`.

### 2.3 One boot for a whole recipe (`ebx-set-batch`)

Measured on the first iteration: `ebx-set` writes **one** field per process, and every process boots MMC's editor
and reloads the `.fbproject` — ~21 s an op, so the 89-op recipe took **31 minutes**, about as long as the three
seasons it exists to test.

- `tools/mmc_harness/MmcHarness.cs` gains `ebx-set-batch <project> <ops.tsv>`: one boot, one project load, every
  `asset<TAB>path<TAB>value` line applied in order, **one** `Projects.Save`. A malformed line stops it before the
  save.
- `tools/mod_builder` groups a run of consecutive `ebx-set` ops into that one command (the ops file is written by
  the runner, so `--dry-run` stays pure) and falls back to one `ebx-set` per op on an exe built before the command.
- `tools/mod_builder/harness.py` converts the project and ops-file paths for the new command; `MOD_BUILDING.md` and
  `PROJECT_SPEC.md` carry the command.

**Measured** (probe build `batch_probe`, 3 ops on 2 assets, 2026-11-13 14:26): `info` 27 s, `ebx-set-batch` **31 s**
for the whole recipe, `export-mod` 31 s; `ebx-dump --project` read back all three values exactly, and `check` passed
(7 resources). A 89-op recipe is one more boot-sized step, not 89. Every iteration from the second one uses it.


## 3. Method, per iteration

`engines/tuning/supersim_loop.py` → close Madden → write `mu_tune_p4tune/recipe.json` (89 ops) → `mod_builder
build` → `mod_builder install --pack "Mu Tune"` → ×3 repeats: `clone-save` a fresh `CAREER-TUNE-P4TUNE` from
`CAREER-MU2026`, `launch --pack "Mu Tune"`, `sim-season --to regular-season-end --auto`, `pc_save_reader.mjs`,
`engines.tuning.compare` against `targets_2015_2025.json` → the mean of the three season scores is the iteration's
score → the next change is chosen from the log. `compare`'s CLI **refuses a season that is not 272 finished
regular-season games** (exit 3, `not scored: …` on stderr) unless `--allow-partial` is passed, which scores it with a
warning: a partial season's box scores are not comparable with the targets, and a hand-scored week-13 save used to
produce a number that looked like one (audit-cp M-3147 N-1).

**P4-01's caveat applies to every absolute number here:** `CAREER-MU2026` sits at 2026 **week 2**, so a clone
starts at week 2 and the 16 week-1 games are inherited from the base (P4-05 §6.3). The scores are comparable
between iterations of this run and only loosely comparable with P4-01's full week-1 season.

## 4. Results

Run of 2026-11-13, 19:04–21:08 EST: `supersim_loop --run p4tune --space data/p4/space.json --max-iters 5
--repeats 3 --save CAREER-TUNE-PTUNE`, launched through `MU_LAUNCH_TASK='Mu Madden Research Launch'` (the task's
own `-launch "Mu Tune"` read back, plus `datapath.old` → `ModData\Mu Tune`; applied pack verified three ways).
**Three iterations scored; the fourth was aborted twice by the driver and never scored.** Lower is better.

| iter | change (field, old → new) | score | seasons | gain | verdict | minutes |
|---|---|---|---|---|---|---|
| 0 | none (baseline: 81 fixed `base_ops` + 8 tuned fields) | **0.2180** | 0.210 / 0.232 / 0.212 | — | baseline | 22.6 |
| 1 | `short_pass_yardage` 3 → 4 | **0.2117** | 0.221 / 0.214 / 0.200 | +2.9 % | kept, no gain (under the 3 % gate) | 22.3 |
| 2 | `short_pass_yardage` 4 → 5 | **0.2103** | 0.222 / 0.190 / 0.219 | +0.7 % | kept, no gain | 23.0 |
| 3 | `short_pass_yardage` 5 → 6 | — | — | — | aborted twice, not scored | — |

**Best 0.2103** (`state.json`), a **3.5 %** improvement on the baseline; every iteration closed Madden gracefully
(3.2–3.8 s) and all nine scored season runs were `status: ok`, 16 weeks each, 6.5–7.3 min.

The misses barely move, and they are the same three families on every iteration. Baseline worst three
(`sim` vs the 2015–2025 target band): `RB.rec_yards.rank25` **94** (229.8–304.9, score 1.809) ·
`RB.rush_yards.p50` **1130** (722.0–871.7, 1.725) · `RB.rush_yards.rank25` **994** (702.3–822.0, 1.437), with
`P.punt_yards.p50` 4814 (2819–3644) and `league.punt_yards_per_team_game` 284.9 (167.5–216.4) close behind.
By iteration 1 `FRONT.def_tackles.p50` had replaced them at the top (47 vs 38.0–41.4); RB receiving reached 115.
**So the remaining error is run-game volume, RB receiving and punting, not the short-pass length the space tuned
first** — and the two `short_pass_yardage` steps that cleared 2 % but not 3 % are indistinguishable from the
season-to-season spread (0.190–0.222), which is why the loop calls them "kept, no gain".

**The stop was the driver, not the search.** Iteration 3 was attempted twice and both attempts died in
`pilot_1` on `win_agent … UtilAcceptVsock:281: accept4 failed 110` (WSL2's per-process vsock relay to Windows):
20:47:43 on a `look` at step 117, and 21:08:22 on a `look` at step 42. `pilot_0` had finished normally both times
(16 weeks, 7.17 min / 6.96 min). The same error killed the 17:14 launch at step 0 and iteration 0's first
attempt at 19:17 (key press, step 89) — **four occurrences in two hours**, against 32 older result/handback files
carrying it since 2026-11-10. It is a relay failure under concurrent WSL→Windows calls, not a Madden, pack or
save fault; the durable remedy is the test-time interop ban (audit-16 M-1493 N1/N2), not a pilot change.
**Since 2026-11-17 the read side is mitigated in code** (`builder-34`, M-1838): `win.call` retries a
`windows`/`focus`/`look`/`kill` whose call ended in `accept4 failed 110` with no JSON, up to 3 tries with a
4 s backoff — never a `key`, which still hands back. The machine settings that address the cause are JR's
step in `WSL_VSOCK_INTEROP.md` §6.

**Two loop-level findings worth keeping:**
1. **`--save` is not optional for a run name with digits.** `CAREER-TUNE-p4tune`'s tile OCRs as `TUNE-UTUNE`
   (`4` → `U`) and the walk stops with "couldn't find the TUNE-p4tune tile"; `--save CAREER-TUNE-PTUNE` loaded
   first try. `config.json`'s `save` key is **output only** — `main()` never reads it, so omitting the flag on the
   command line does not inherit the name from a previous attempt.
2. **A "kept, no gain" step does move `best`** (0.2117 then 0.2103, both under the gate). That is JR's open
   question from audit-11 (M-1443 M-2), and this run is the evidence: the best value drifted down by 0.0114 while
   the noise floor is 0.03, so `best` now sits below what the run can actually resolve.

## 5. What was not done

Nothing was applied. `CAREER-MU2026` and `CAREER-MUBASE` were not written, no real franchise database was
touched, and no engine constant was changed. Leaving `Mu Tune` installed or switching back to `Mu Base` is JR's
call, as is folding any accepted value into a `Mu Base`-level mod.

## 6. The modded D48 baseline, 2026-11-29 — the P4-02 measurement, and the miss

The baseline above (iter 0, `0.2180`) was a different pack (`Mu Base` + overlay, game build 3487906) on
`CAREER-MU2026`, so it is not comparable with the runs below. The D48 runs that `M-3036` retracted —
`d48-supersim-baseline` (`0.3947`), `d48-supersim-baseline-v2` (`0.3957`) and `d48-supersim-tune` iter 1
(`0.403`) — were vanilla: **seven scored seasons across three runs**, each landing on `MAIN_MENU_RAIL` or
leaving `<install>\datapath` unconsumed. The launch gate (`M-3037`, `M-3052`) exists because of that. This
section replaces those numbers with one taken on a launch that proves itself. **They were also not seasons at
all:** `audit-cp`'s recheck (`M-3147`) swept all 49 real snapshots under `data/tuning/runs` through
`compare.season_completeness`, and `d48-supersim-baseline/repeat_{1,2,3}/save.json` void at **240 of 272**
regular-season games, week 16 — a partial season, which is a second, independent reason their scores could never
be compared with the 2015–2025 targets (the first being the vanilla launch). The pilot reported `ok` for them
because its own end-of-season rule took a phase word from a hub card; `sim-season` now proves the end by the last
regular-season header it read (`MADDEN_PILOT.md` §5, `M-3147` LOW-1).

**Run:** `d48-supersim-baseline-v3`, 2026-11-29 22:02–22:54 EST, `orchestrator-10` (`deepseek-v4.1-flash`),
`pc:pc1` fencing token 36, `HEAD efd8bae0`. Pack `Mu Tune` = the 18-mod D48 base
(`Mu_FranchiseOnly_b3487916.fbmod` + `Mu_FranchiseSupersimB3487916.fbmod` enabled, no `Mu_MuTuneD48*` overlay),
`CAREER-SB22FIXED` → `CAREER-TUNE-DSBX`, `--to regular-season-end`, 3 repeats.

| repeat | score | inside 2.0 band widths | worst stat (score) |
|---|---|---|---|
| 1 | **0.239** | 398 / 398 | `RB.rec_yards.rank25` 1.66 |
| 2 | **0.209** | 398 / 398 | `WR.receptions.rank25` 1.44 |
| 3 | **0.244** | 397 / 398 | `RB.rec_yards.rank25` 2.04 |

**Mean 0.2307, σ 0.0189 (population 0.0155)** — computed from the rounded per-repeat scores; from the unrounded
per-stat means it is **0.23087**. The gate is read as two halves:

- **Overall ≤ baseline: miss.** JR's standing rule for this run (D48, `OPEN_DECISIONS.md:1032`) sets the bar at
  **0.210**, and 0.2307 > 0.210. The noise row misses too: 0.209 against 0.244 is **16.7 %** apart relative to
  the lower one, against the row's 10 % — P4-05's `--repeats 3` is what replaced that two-season check, a change
  to record here rather than omit.
- **No stat more than 2 band widths out: passes on the per-stat median, misses on the documented per-season
  reading.** The median — **0 of 398 stats exceed 2.0 band widths, worst 1.66** — is P4-05 §5's recommendation,
  as used for the retracted runs in `M-3034`; the documented rule (`TUNING_ACCEPTANCE_THRESHOLDS.md:250`) is per
  season, and repeat 3 has `RB.rec_yards.rank25` at **2.035**. Which reading stands is JR's call.

**So P4-02 is not passed.** JR reopened it on 2026-11-29 (`M-3095`, from `audit-c2` `M-3093`): the pass path
("record 'Sabos used as-is; supersim not tuned'") is not taken, its done-when (a signed-off "no tuning needed"
ledger entry) is unmet, and tuning continues against **0.210**. For the same pack, 0.2307 is the like-for-like
number a tuned delta is compared with (§7) — not a new bar. Whether 0.210 (one season, `CAREER-MU2026`, build
3487906) and 0.2307 (three seasons, the repack) are comparable enough to share one bar is JR's call.

**Launch proof, per repeat** (`repeat_<n>/launch_<n-1>/result.json`):

| repeat | route | applied | data path | landing | process |
|---|---|---|---|---|---|
| 1 | `task:Mu Madden Research Launch` | `true` | `datapath_old` | `modded` / `FRANCHISE_LANDING` | `pid 69636`, `started 1796009383.0` |
| 2 | `already_running` | `true` | `datapath_old` | `modded` / `FRANCHISE_LIST` | same pid and start |
| 3 | `already_running` | `true` | `datapath_old` | `modded` / `FRANCHISE_LIST` | same pid and start |

That is JR's repeat-pin ruling (`M-3052`/`M-3055`) satisfied on live receipts, and the task route loading the
mods again after `M-3036` measured `cmd-start` 4/5 vanilla.

**Why a driver and not the loop.** `engines.tuning.supersim_loop`'s baseline iteration still builds and installs a
tuning overlay, and `tools.mod_builder.install` rewrites `Mu Tune` as `Mu Base` + that one mod — which drops the
18-mod D48 base. `data/tuning/runs/d48-supersim-tune/drive.py` repairs that with a pack reseed for tuning
iterations; a *baseline* needs no mod at all, so
`data/tuning/runs/d48-supersim-baseline-v3/drive.py` (git-ignored, PC-1 only) takes the loop's own proven pieces
(`read_launch_receipt` / `launch_gate` / `_score_snapshot` / `_launch_env`) and skips only the build: clone →
`launch --pack "Mu Tune"` under `MU_LAUNCH_TASK` → gate → `sim-season` → `pc_save_reader` → `compare`. It is
resumable per repeat (`snapshot.json` present = scored), which is why two interrupted attempts cost time but no
evidence.

**Two defects found on the way (both reported, neither blocking):**
1. **`M-3085` — the franchise tile OCR.** `CAREER-TUNE-DSBV` reads as `TUNE-DSW` on every frame of CURRENT
   FRANCHISES (the `B` dropped, the `V` read `W`), so `_walk_to_tile` never matches the border and `sim-season`
   hands back "couldn't find the TUNE-DSBV tile" **on a tile that is highlighted on screen**. `_tile_fold` only
   folds trailing-digit glyphs, so a mid-name error or a dropped letter cannot fold back. Worked around here by
   cloning to `CAREER-TUNE-DSBX`; the matcher itself is an offline builder item.
2. **`clear_applied_tree` costs a full pack copy.** Deleting `ModData\Mu Tune` (which the consumption proof
   requires) makes MMC re-copy the pack before it launches. The receipts measure the resulting delay at **143 s**
   from `applied.since_ns` to `mods.json` written (baseline repeat 1) and **317 s** to `datapath.old`'s mtime
   (tune-v2 repeat 1), so "several minutes from launch to applied" holds; the earlier "150 MB → 294 MB in 20 s"
   figure is not reproducible from anything in the run dirs and is dropped. A tuning iteration pays the copy once
   per iteration by design; a rerun of the driver pays it again.


## 7. First iteration against the D48 baseline, 2026-11-29

**Run `d48-supersim-tune-v2`**, `orchestrator-10`, `HEAD efd8bae0` (+ docs `c128094f`), `pc:pc1` token 38,
`CAREER-SB22FIXED` → `CAREER-TUNE-DSXA`, `--repeats 3 --max-iters 1`, space
`data/tuning/runs/d48-supersim-tune-v2/space.json` (6 fields, 65 `base_ops`).

| iter | change (field, old → new) | score | seasons | gain | verdict | minutes |
|---|---|---|---|---|---|---|
| 0 | none — the measured D48 baseline (§6), seeded into `log.jsonl` | **0.2307** | 0.239 / 0.209 / 0.244 | — | baseline | — |
| 1 | `supersim_punt_maxinitialreturn_yardage::min_player1` **8.5 → 14.5** | **0.2290** | 0.234 / 0.213 / 0.240 | +0.81 % | kept, no gain | 22.9 |

The gain is **+0.81 %** from the unrounded scores (0.23087 → 0.22899); the rounded scores the log records give
0.2307 → 0.2290 and `log.jsonl`'s own `gain` of 0.0074 is computed from them.

Every repeat's `launch` receipt proves the pack (`applied_verified`, `data_path_source: datapath_old`, landing
`modded` — `FRANCHISE_LANDING` on repeat 1, `FRANCHISE_LIST` on the already-running repeats 2–3), repeats 2–3
reuse repeat 1's process (`already_running`, pid 4116, started via `task:Mu Madden Research Launch`), and the
applied tree carried this iteration's stamp `iter1-20f73b95`, so the freshness gate passed. `Mu Tune` is left at
19 enabled mods: the 18-mod D48 base **plus `Mu_MuTuneD48SupersimTuneV2.fbmod` last** (per `M-1413` §4, deltas
stay in `Mu Tune`; `Mu Base` untouched).

**Baseline entry 0 is seeded from §6, not rebuilt** (`seeded_from` / `seeded_why` on the entry). Rebuilding it
through the loop would have built and installed a baseline overlay, and `mod_builder install` rewrites `Mu Tune`
as `Mu Base` + that mod — dropping the D48 base. The driver
(`data/tuning/runs/d48-supersim-tune-v2/drive.py`) is the same wrapper `d48-supersim-tune` used: after each
install it rewrites `Mu Tune` to the snapshotted 18-mod base + the build last, and verifies the readback.

**The read:** a 6-point step on one punt field moved a 398-stat mean by 0.81 %, which is inside the single-season
σ (≈0.019) and leaves it above the 0.210 gate. `P.punt_yards.p50` was in the top three in repeats 2–3 (6th in
repeat 1); `league.punt_yards_per_team_game` only in repeat 2. Across all three, `RB.rec_yards.rank25` was the
worst stat — so punting is not the lever at this size: the next try (14.5 → 20.5) is the same direction, and the
alternative is a field that owns one of the worst stats outright.

## 8. The RB-receiving space extension, 2026-11-30 — the first tuning candidate to clear the score gates against `0.210`

After §7 showed a single punt field moves nothing, the space was extended onto the worst stat family instead.
`RB.rec_yards.rank25` sat at **108 against a 230–305 band** (1.62) with `RB.rec_yards.p50` 145 (207–256), while
`WR.receptions.rank25` was **too high** (90 vs 65–76) and `WR.rec_avg` too short (13.1 vs 15.7–17.9) — four misses
with one mechanism behind them.

### 8.1 The mechanism, in Sabos's own values

`data/p4/sabos_supersim_read.json` (cross-checked against `Mu_FranchiseSupersimB3487916`'s own 2,184-op recipe —
every field matches, so no fresh applied-pack read was needed):

| asset · field | Sabos (running) | probe (candidate) | vanilla |
|---|---|---|---|
| `pass_play::throwto_weight_playbook_odds` | **0** | 40 | 85 |
| `pass_play::throwto_weight_matchup_odds` | **100** | 60 | 15 |
| `pass_play::short_pass_yardage` | **3** | 4.5 | 5 |
| `pass_play::openreceiver_maxinitialyac_distance` | **4** | 5.5 | 7 |
| `receiver_routes::rb_flat_left.y`, `rb_flat_right.y` | **−4** | −1 | flats 1 |
| `receiver_routes::rb_angle.y` | **−4** | 0 | angle 3 |
| `receiver_routes::swing_left.y`, `swing_right.y` | **−4** | −1 | swings 1 |

The play's receiver was chosen by matchup rather than by the called play, every RB route sat behind the line, and
back/slot completions were cut with a 4-yard YAC cap. One probe over those nine fields (51-op recipe,
`iter0-63bc82cf`, pack reseeded to the 18-mod D48 base + the build last):

| run | fields | repeats | mean | σ (sample stdev) |
|---|---|---|---|---|
| full probe `d48-supersim-rb-probe` | 9 | 0.180 / 0.191 / 0.176 | **0.1823** | 0.0078 |
| route depth only `d48-rb-route-probe` | 5 | 0.196 / 0.180 (two full seasons; the second, 0.207, excluded) | 0.188 | — |
| usage + completion only `d48-rb-usage-probe` | 4 | 0.191 / 0.186 / 0.201 | 0.1927 | 0.0076 |

**The excluded repeat (M-3124 HIGH-2).** Route repeat 2 (`iter_000/snapshot_1`, 0.207) was scored on a partial
season: week 13, **193 of 272** regular-season games played (79 unplayed), with `pilot_1` reporting
`weeks_simmed 10` while every other pilot reports 15. It is excluded rather than re-run; the two full seasons are 0.196 and 0.180. The loop's
missing completeness check is fixed (`builder-110`, `cca8c65e`): `compare.season_completeness` refuses to
score a season that is not 272/272, in the loop and in `_score_snapshot`.

**Against both numbers:** 0.1823 clears the `0.210` gate D48 names by **0.028**, and beats the D48 base
(0.2307) by **21 %**. Route depth alone reaches **0.188** over its two full seasons and usage + completion
0.1927 — both a thinner margin under the gate. The halves overlap rather than add: their gains (0.0427 + 0.0380
= 0.0807) sum to more than the full probe's 0.0484, **60 %** of the total, and full vs either half differs by
0.006 (route) and 0.010 (usage), inside the 0.03 noise gate. The **nine-field recipe is kept as the candidate because it scored
best, not because the halves add**.

**Per season, not by median:** **0 of 398 stats exceed 2.0 band widths in each of the three repeats**, so the
2-band half passes on the documented per-season reading as well as the overall half.

The base column is the **D48 base**'s three-repeat median (0.2307), not §7's punt pack (0.2290).

| stat (per-stat median) | D48 base | full probe | band |
|---|---|---|---|
| `RB.rec_yards.p50` | 154.0 (1.09) | **222.0 (0.00, inside)** | 207–256 |
| `RB.rec_yards.rank25` | 105 (1.66) | **183 (0.62)** | 230–305 |
| `WR.rec_avg.rank5` | 13.35 (1.09) | **14.5 (0.58)** | 15.7–17.9 |
| `WR.receptions.rank25` | 91 (1.26) | 90 (1.17) | 65–76.5 |
| `RB.receptions.rank25` | 27 (1.00) | 25 (1.33) | 33–39 |

**Launch proof** (`d48-supersim-rb-probe`): repeat 1 = `iter_000/launch_0c` (`applied_verified`,
`data_path_source: datapath_old`, landing `modded` / **`FRANCHISE_LANDING`**, `already_running` on the game the
probe was launched on, pid 43676); repeats 2–3 landed on **`FRANCHISE_LIST`** with `already_running` and the same
pid. `iter_000/launch_0` read `UNKNOWN` — the covering-window refusal — and is not the proof used (`M-3109`).

The two narrowing runs and the TFL probe hold the same way: `launch_0` landed `modded` / `FRANCHISE_LANDING`,
`launch_1`/`launch_2` `FRANCHISE_LIST` `already_running`, each with `applied_verified: true` and
`data_path_source: datapath_old` — route probe pid **300**, usage probe pid **8736**, TFL probe pid **74536**
(`data/tuning/runs/<run>/iter_000/launch_*/result.json`).

### 8.2 The negative result: tackles for loss are not in `run_play`

`league.def_tfl_per_team_game` 2.13 on the D48 base (band 3.58–4.90) was the next family; sacks on that base are
2.63, just above the band (2.16–2.57), so the deficit is run stuffs. Sabos clamps those hard in `supersim_run_play`
(`tackle_behind_los_max_yards` **1.5** vs vanilla 5, `min_yards` **0.5** vs 1) and floors the tackle chance at
`tackle_chance_modifier::min_player1` **95** (vanilla 60). Probe `d48-tfl-probe` (3 fields, 40 ops,
`iter0-1c706363`, 3 repeats 0.241 / 0.236 / 0.246; the probe's own values `tackle_behind_los_max_yards` 3.0,
`min_yards` 1.0, `min_player1` 99): **0.241 against the D48 base's 0.2307 (+4.5 %, inside the 0.03 noise gate):
no gain.**

| stat | D48 base | probe | band |
|---|---|---|---|
| `league.def_tfl_per_team_game` | 2.13 | **2.17** | 3.6–4.9 |
| `DEF.def_tfl.rank25` | 7 | 7 | 10–12.8 |
| `league.rush_yards_per_team_game` | 102.2 | 99.2 | 108.8–121.6 |
| `league.points_per_team_game` | 21.17 | **20.99** (below band) | 21.7–24.8 |
| `P.punt_punts.p50` | 101 | **100.5** | 60–79 |

(`P.punt_punts.p50` is a punter's season total, not a per-team-game figure.) TFLs moved 2.13 → 2.17 a team game
(+0.03, inside the base's own repeat spread 2.02–2.14); nothing else moved outside noise. **Inference, not
measured:** the depth of a tackle behind the line is a yardage shape, not the count lever, and the tackle floor
changed nothing measurable — one probe moved all three fields together, so it rules out those fields at those
values, not `run_play` as a whole. The TFL deficit looks structural in the run-outcome distribution and is
recorded here as a negative result rather than left open.

### 8.3 What the extension cost and where it stands

- `Mu Tune` carries the 18-mod D48 base + `Mu_MuTuneD48SupersimRbProbe.fbmod` last (19 enabled, verified); the
  TFL overlay was dropped from it. `Mu Base` untouched.
- The probe pack is a **candidate**, not an accepted delta: `P4-07` still governs installing anything into
  `Mu Base`, `P4-02` stays ◐ (its done-when is an untuned "no tuning needed" entry), and the 0.1823 result wants
  its own docs audit before it is treated as the standing number.
- Still open at 0.1823: `TE.rec_avg.p50` **12.25** (13.13 is one usage repeat; the usage median is 12.16), `DEF/FRONT.def_tfl.rank25`
  (structural — inference, §8.2), `WR.receptions.rank25` 90, `RB.receptions.rank25` (1.33),
  `league.punt_punts_per_team_game` (punts per game is a drive-conversion problem, not a punt-distance one —
  §6's punt fields cannot reach it).

## 9. Closing P4-06, 2026-11-30

**Closed on the measured candidate (JR's call):** the loop left a **partly** logged history — the D48 baseline, one
field iteration (§7) and the four probes in §8 — and the RB-receiving recipe **0.1823** (0.180 / 0.191 / 0.176,
σ 0.0078 sample stdev) clears D48's `0.210` gate with 0 of 398 stats over 2.0 band widths in every repeat.
`log.jsonl` exists for the in-loop rounds (`d48-supersim-tune`, `-v2`, `d48-rb-punt-combo`, `d48-rb-usage-probe`,
`d48-rb-route-probe`, `d48-tfl-probe`), but the hand-driven rounds keep their `iter_*/snapshot_*.json` and, for most
of them, a `summary.json` instead: `d48-supersim-rb-probe` has a `summary.json` and no `log.jsonl`, and
`d48-rb-target-probe` has neither a `log.jsonl` nor a `summary.json` — only its three `iter_000/snapshot_*.json`.

**Provenance of the close — open (`audit-cp` M-3163/M-3174).** JR's 2026-11-30 decision is recorded here as
relayed by `orchestrator-10` (M-3162/M-3173); the board and the coordination plane hold no message from JR and no
`principal='human'` entry for it. `audit-cp` asked JR to cite it and the confirmation is outstanding, so the
closure rests on his word as relayed, not on a board M-number. None of the numbers below depends on that citation.

**The round was closed on JR's call, not on an exhausted space.** The loop's D48 space holds six fields and only
`punt_maxinitialreturn` moved, once (8.5 → 14.5, §7); the RB fields moved only in blocks (§8.1); the TFL fields
were tried at one setting (§8.2); and **`punt_downed_chance` never ran** (`audit-cp` M-3163 HIGH-1). Every lever
that *was* tried sits inside the 0.03 noise gate:

| probe | result | verdict | run (under `data/tuning/runs/`) |
|---|---|---|---|
| one punt field, 8.5 → 14.5 (§7) | 0.2290 vs 0.2307 | no gain | `d48-supersim-tune-v2` (`iter_001`; the 0.2307 it started from is `log.jsonl`'s `iter: 0` there (no `iter_000` directory) and `d48-supersim-baseline-v3`) |
| RB recipe, 9 fields (§8.1) | **0.1823** | gate passed | `d48-supersim-rb-probe` (`summary.json`; repeats 1–3) |
| RB + punt delta | 0.1800 vs 0.1823 | no gain | `d48-rb-punt-combo` (`log.jsonl`) |
| target split 40/60 → 60/40 | 0.1837 vs 0.1823 | no gain | `d48-rb-target-probe` (`iter_000/snapshot_{0,1,2}.json` — no `log.jsonl`, no `summary.json`) |
| `run_play` TFL clamps (§8.2) | 0.241 vs 0.2307 | no gain | `d48-tfl-probe` (`log.jsonl`) |

**What is left is behavioural, not a constant the space holds.** At 0.1823 the pack's total yards (362.3 against
342.0–373.8), points (22.96 against 21.7–24.8) and pass attempts (34.8 against 32.1–35.7) are **inside** the
bands; rush attempts (25.11 against 25.92–27.25), rush yards (102.8 against 108.8–121.6) and pass yards (260.3,
just over the 259.2 ceiling) are not, and neither is `league.punt_punts_per_team_game` (**5.54 against
3.54–4.75**). So the team totals and the play volume hold while the run/pass split does not — teams are punting
more often and still reaching a similar total, which is a possession-model property (the sim has no drive-level or
third-down asset at all — every supersim asset is a per-play probability).

**The lead for whoever picks this up next** (measured, not yet probed): forced fumbles are **high**
(`league.def_forced_fumbles_per_team_game` 1.10 against 0.67–0.90) while team turnovers are **low**
(`league.turnovers_per_team_game` 0.961 median against 1.16–1.46), and one plausible cause is a single field:
`supersim_fumble_offenserecover_chance` is fixed at **82 %** (max and min both; vanilla rolls 45–55 %). **Hypothesis,
not measured:** an offence that recovers four fumbles in five keeps drives alive that a real offence loses — which
would both suppress turnovers and inflate punting. The bound is rough: about 0.35 kept possessions a game, at most
~45 % of the punt excess (`data/mod_builds/franchise_supersim_b3487916/work/ebx_ops_1.tsv:417-418`). That is a
two-diff asset and a one-field probe, and a better first test than a drive-conversion space.

**Still open, and not P4-06's:** `P4-07` (install the candidate into `Mu Base`) is JR's and remains ☐; the candidate
stays in `Mu Tune` per `M-1413` §4.

## 10. Final state — tuning declared done, 2026-11-30

**JR's call: the tuning round is finished** (relayed by `orchestrator-10`; the board citation is still outstanding, §9). The pack that stands is the 18-mod D48 base plus one overlay tuning
**eleven fields in three assets**, measured at **0.1707** over three full regular seasons (0.168 / 0.177 / 0.167,
σ 0.0055 sample stdev) — **26 % under the D48 baseline's 0.2307** and **0.039 under the 0.210 gate**, with **0 of
398 stats beyond 2.0 band widths in every repeat**.

| asset | field | Sabos | tuned | vanilla |
|---|---|---|---|---|
| `supersim_pass_play` | `throwto_weight_playbook_odds` | 0 | **40** | 85 |
| | `throwto_weight_matchup_odds` | 100 | **60** | 15 |
| | `short_pass_yardage` | 3 | **4.5** | 5 |
| | `openreceiver_maxinitialyac_distance` | 4 | **5.5** | 7 |
| `supersim_receiver_routes` | `rb_flat_left.y`, `rb_flat_right.y` | −4, −4 | **−1, −1** | 1, 1 |
| | `rb_angle.y` | −4 | **0** | 3 |
| | `swing_left.y`, `swing_right.y` | −4, −4 | **−1, −1** | 1, 1 |
| `supersim_fumble_offenserecover_chance` | `max_player1`, `min_player1` | 82, 82 | **55, 45** | 55, 45 |

Each recipe carries **42 `base_ops`** — every other Sabos diff in `supersim_pass_play` (16) and
`supersim_receiver_routes` (26) — because writing one field replaces the whole asset. Everything else in the 190
`supersim*` assets is exactly as Sabos shipped it, with the one exception disclosed below. Ten of the eleven tuned
values move **partway back toward vanilla**; the fumble pair is restored exactly to vanilla (55/45), and one
`base_ops` field moves away from it. No value outside these three assets was touched.

**One `base_ops` field does not match the running pack (`audit-cp` M-3174 HIGH-A).**
`supersim_receiver_routes.max_route_distance_variance_percent` is **75** in the fumble probe's recipe
(`data/mod_builds/mu_tune_d48_fumble_probe/recipe.json`), taken from the FM1.3 read, while the running D48 repack
(`data/mod_builds/franchise_supersim_b3487916/recipe.json`) and the 2.2 read both carry **60** (vanilla 0). So the candidate changes
a twelfth field, away from vanilla; its effect is unmeasured, and "everything else exactly as Sabos shipped it" is
true of the other 41 `base_ops` only. **The installed artifact is clean:** `Mu_MuSupersimP4Final.fbmod` carries **60**
(confirmed in `audit-cp` M-3187/M-3196), so `Mu Base` does not have this deviation — only the candidate record does.

**What the score moved, and what it did not.** Inside their band: 216 of 398 stats at the D48 baseline, **246** now.
Stats ≥ 1.0 widths out (per-stat median) fell 29 → **11**; a strict (1, 2] bucket gives 24 → 10; 15 TFL stats are out
of band; stats beyond 2 widths: **0** on the median in the candidate (the base had one season at 2.035). So the round
removed the outliers and the mean, not all 398 bands — 96 of the 152 still outside are under 0.5 widths out. The RB
pack had more stats in band than the fumble pack (253 vs 246); the fumble pack wins on the mean and the outliers.

**Residuals, recorded as known limits rather than open work:**
- **Tackles for loss** (`FRONT/DEF.def_tfl.rank25` 1.46, league 1.12, 15 TFL stats out of band): **structural**. One
  probe moved `run_play`'s `tackle_behind_los_*` clamps and the tackling floor together (`d48-tfl-probe`): no gain.
  The run-outcome distribution produces too few negative plays — **inference, not measured** (§8.2) — and the
  space's fields cannot reach it.
- **TE receiving average** (`rec_avg.rank25` 1.28, `p50` 1.13): **a side effect of the tuning itself** —
  `short_pass_yardage` and the YAC cap apply to every receiver, so tight ends gained length along with the backs.
  The assets do hold receiver-specific fields — `supersim_receiver_routes` `block_te_cross.y`, `block_te_dump.y`
  and `block_te_out.y` (Sabos 2, vanilla 6/4/4), plus `supersim_breaktackle_wr_chance`,
  `supersim_breaktdrun_wr_chance` and `supersim_pass_te_rushblocked_chance` — but they were not in the narrowed
  space. About half of the `rank25` shift (0.64 → 1.28) is noise or the fumble change: repeats read 0.78 / 1.54 /
  1.28 with no pass field changed.
- **QB sack distribution** (`QB.pass_sacks.rank25` 1.04, 35 vs 21–28): the league sack rate sits at the band's top
  edge (0.01–0.06 widths out), so this is a shape, not a level, and the sack assets are not in the space.
- **Two knobs exist and were never tried** — `punt_downed_chance` 99 → 89 (punt net, 4 stats 0.92–1.05) and
  `fumble_forcefumble_chance` (forced-fumble rate still 1.05 vs 0.67–0.90). Both are one-probe jobs if the round is
  ever reopened; neither blocks acceptance.
- **Reception volume** (`RB.receptions.rank25` 1.17, `WR.receptions.rank25` 0.91): target share was tried at two
  settings, both inside the 0.03 noise gate.

**Where it lives:** `Mu Tune` = the 18-mod D48 base + `Mu_MuTuneD48FumbleProbe.fbmod` last (19 enabled).
**`Mu Base` carries the final mod as of 2026-11-30 (JR: the values are final, install them).**
`Mu_MuSupersimP4Final.fbmod` — **self-contained**: all 157 supersim assets at the Sabos values (the b3487916 repack)
*plus* the eleven tuned fields, 162 resources, `mod_builder check` OK — so it does not depend on which base pack
enables Sabos (`Mu Base` ships `FranchiseMod1.3` **disabled**, which is why a bare overlay would have left 187
assets vanilla). Installed as `Mu Base`'s last enabled mod (69 entries, 18 enabled), with the manager config
backed up as `manager_config.backup-20261130-114806-before-mu-base.json`.

**Verified on `Mu Base` itself**, three full seasons on `CAREER-TUNE-MBAS` (`data/tuning/runs/mu-base-verify/`):
**0.1730** (0.186 / 0.168 / 0.165, σ 0.0114) against the `Mu Tune` candidate's 0.1707 (σ 0.0055) — a 0.002
difference, inside noise — with **0 of 398 stats over 2.0 band widths in every repeat**. The per-stat readings
below are **repeat 1's**, which is what an earlier version of this section quoted as the pack's; each is given here
as repeat 1 / 2 / 3: `RB.rec_yards.p50` **213 / 205 / 222.5** (band 207.2–256.0, so **repeat 2 is 0.045 out**),
`league.turnovers_per_team_game` **1.178 / 1.140 / 1.221** (band 1.156–1.455, **repeat 2 is 0.054 out**),
`league.points_per_team_game` **23.14 / 22.94 / 22.94** (in band in all three; the median is 22.94), and
`RB.rec_yards.rank25` **200 / 170 / 210** (band 229.8–304.9, so **out of band in all three**, 0.40 / 0.80 / 0.26
widths). The mean score is what is compared, and it sits inside noise of the candidate; the pack's per-stat
behaviour is not identical repeat to repeat, and in repeat 2, three of the four are out of band (`rank25` is out in
all three).

The gate was read from `repeat_1/launch_0c`, which attached to a game already running (`already_running: true`,
PID 72308, process started 12:15:14 EST, `basis: mmc-reused`). This check's own launches did not produce it:
`launch_0` (12:00, `cmd-start` through MMC `-launch "Mu Base"`) applied the pack but no window appeared, and
`launch_0b` stalled on EA's Preparing Game screen. The running game was started outside the check at 12:15 (JR's
launch per `audit-c3`, M-3232), reusing that apply. `launch_0c` carries `applied_verified`,
`data_path_source: datapath_old` naming `ModData\Mu Base`, and a modded `FRANCHISE_LANDING`; repeats 2–3 reused the
same process.

`Mu Tune` keeps its tuning overlay, so both packs measure the same way; `P4-07` is ☑ on that evidence.
