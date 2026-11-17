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
