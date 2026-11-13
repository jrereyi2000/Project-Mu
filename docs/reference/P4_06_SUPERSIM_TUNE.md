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
score → the next change is chosen from the log.

**P4-01's caveat applies to every absolute number here:** `CAREER-MU2026` sits at 2026 **week 2**, so a clone
starts at week 2 and the 16 week-1 games are inherited from the base (P4-05 §6.3). The scores are comparable
between iterations of this run and only loosely comparable with P4-01's full week-1 season.

## 4. Results

_(filled in as the iterations land)_

## 5. What was not done

Nothing was applied. `CAREER-MU2026` and `CAREER-MUBASE` were not written, no real franchise database was
touched, and no engine constant was changed. Leaving `Mu Tune` installed or switching back to `Mu Base` is JR's
call, as is folding any accepted value into a `Mu Base`-level mod.
