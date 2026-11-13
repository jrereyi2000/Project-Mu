# P4-05 — The supersim noise floor (two baseline seasons on the same base)

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P4-05 — "Two baseline seasons on the same clone; compare scores.
Decide `--repeats 2|3`." **Run:** 2026-11-13, label `p4-05-noise-floor-2`, holding `CLAIM · Madden PC`
(M-1322). Nothing tuned, nothing installed, no pack reordered.

**Verdict: the noise floor is wide — two baseline seasons on the same base score 0.213 and 0.245, 15.0%
apart, and 74 of 398 stats change sides of the band between them. Use `--repeats 3`, and with it a noise
gate on the loop's 2% acceptance rule** (the rule is 5× smaller than the single-season noise and cannot be
detected at any affordable repeat count; see §5).

## 1. Method

Both seasons are independent seasons of the same starting point: `CAREER-MU2026` cloned twice (the clone is
byte-identical: sha256 `346910d9…` both), each clone simmed once from 2026 week 2 to the Wild Card stop, read
with `pc_save_reader` and scored with `engines.tuning.compare` against `data/tuning/targets_2015_2025.json`
— P4-01's method.

| Step | Command | What it did |
|---|---|---|
| Base read | `node pipeline/save_reader/pc_save_reader.mjs CAREER-MU2026 --out base_mu2026.json` | 3,238 players, 320 games, **2026 RegularSeason, week index 1 = week 2** (week 1 already played; §6.3) |
| Clones | `python3 -m tools.madden_pilot clone-save --from CAREER-MU2026 --to CAREER-TUNE-NFA` (and `…-NFB`) | 5,662,392 B each, capacity prune `1 tables, 596736 bytes freed` on both; identical hashes |
| Pack | `python3 -m tools.madden_pilot launch --pack "Mu Base"` | pack applied and verified: `Mu Base`, 67 entries, 47 enabled, fingerprint `0b198c30…` — the P4-01 baseline pack. Found on arrival `HudFranchiseNative` v0.43/v0.41, so Madden was closed and relaunched on `Mu Base` (§6.2) |
| Season A | `python3 -m tools.madden_pilot sim-season --save CAREER-TUNE-NFA --to regular-season-end --auto` | start week 2 → end phase WILDCARD, 17 weeks, 7.3 min, `saved: autosave (copied to the named save)` |
| Season B | `python3 -m tools.madden_pilot sim-season --save CAREER-TUNE-NFB --to regular-season-end --auto` | 4 weeks to a `UtilAcceptVsock` interop flake, resumed in place (`--franchise TUNE-NFB`) for the other 13: 2.4 + 5.5 min, same end stop, same `saved` |
| Read + score | `node … pc_save_reader.mjs <save> --out <snap>.json`; `python3 -m engines.tuning.compare <snap>.json --targets … --out <report>.md` | 326 games in each snapshot; the scored season is the 272-game regular season (17.0 games per team, 1,921 / 1,918 players with lines) |

Two fresh clones are the only way to get two seasons of one starting point: a second season on the *same*
clone would begin at the Wild Card stop, not at week 2. The clones differ in nothing but name.

## 2. Result

| | Season A (`NFA`) | Season B (`NFB`) | Difference |
|---|---:|---:|---:|
| **Score** (mean over 398 stats) | **0.213** | **0.245** | 0.032 (**15.0%** of the lower) |
| Stats inside the 2015–2025 band | 227 (57.0%) | 217 (54.5%) | 10 stats |
| Worst stat (band widths out) | 1.435 | 1.909 | 0.474 |
| Stats more than 2 band widths out | 0 | 0 | — |
| Players with stat lines | 1,921 | 1,918 | 3 |

That is the **noise floor**: two seasons of the same baseline, same pack, same targets, no tuning between
them, differ by more than the whole distance P4-01 called a fail (its gate is one stat beyond 2 widths; here
the *worst stat itself* moves 0.47 widths and the aggregate moves 15%).

### Worst 10, side by side

| stat (the union of both worst-10s, by A's order) | A | B |
|---|---:|---:|
| `P.punt_yards.p50` | **1.435** | 1.684 |
| `RB.rush_yards.p50` | **1.358** | 1.498 |
| `league.punt_yards_per_team_game` | **1.328** | 1.645 |
| `FRONT.def_tackles.p50` | **1.327** | 1.909 |
| `DEF.def_tackles.p75` | **1.281** | 0.915 |
| `team.turnovers.p50` | **1.239** | 1.014 |
| `P.punt_yards.p75` | **1.191** | 1.498 |
| `P.punt_punts.p50` | **1.166** | 1.454 |
| `RB.rec_yards.rank25` | **1.143** | 1.463 |
| `RB.rush_yards.rank25` | **1.136** | 1.002 |
| `DEF.def_tackles.p50` | 0.937 | **1.787** |
| `P.punt_yards.p90` | 0.899 | **1.481** |
| `P.punt_punts.rank1` | 0.562 | **1.346** |

**7 of the 10 worst stats appear on both lists; the union is 13.** Three of A's worst ten are not in B's, and
three of B's are not in A's — the gate's own evidence list turns over by 30% between two clean runs.

### By section (stats, inside, mean score)

| section | stats | A inside | A mean | B inside | B mean | Δ mean |
|---|---:|---:|---:|---:|---:|---:|
| P | 28 | 6 | 0.630 | 6 | 0.759 | **0.129** |
| QB | 70 | 46 | 0.085 | 45 | 0.183 | **0.098** |
| FRONT | 28 | 19 | 0.271 | 16 | 0.333 | 0.063 |
| team | 35 | 18 | 0.182 | 18 | 0.135 | 0.047 |
| K | 35 | 31 | 0.022 | 26 | 0.067 | 0.045 |
| league | 41 | 25 | 0.188 | 23 | 0.227 | 0.040 |
| WR | 28 | 12 | 0.335 | 10 | 0.297 | 0.038 |
| TE | 28 | 17 | 0.080 | 21 | 0.047 | 0.033 |
| RB | 42 | 17 | 0.298 | 17 | 0.321 | 0.023 |
| DB | 21 | 11 | 0.210 | 11 | 0.188 | 0.022 |
| DEF | 42 | 25 | 0.246 | 24 | 0.252 | 0.006 |

Punting (0.63 → 0.76) and quarterback play (0.085 → 0.18) are the sections where the two seasons disagree
most; the section whose gate P4-01 watched (RB) moves least. Every section's mean moves by less than the
aggregate — the aggregate's 15% is spread, not concentrated.

## 3. What the per-stat noise is

Over the 398 stats, |score A − score B|:

| measure | value |
|---|---:|
| mean | 0.109 |
| median | 0.000 |
| p90 | 0.319 |
| max | 1.000 |
| stats moving > 0.10 | 140 |
| stats moving > 0.25 | 62 |
| stats moving > 0.50 | 19 |
| stats moving a full band width | 2 |
| stats that flipped inside ↔ outside the band | **74 (18.6%)** |

The largest movers are mostly *counting* stats whose band is one unit wide, where one player's one catch or
one deflection moves the whole score:

| stat | A | B | Δ |
|---|---:|---:|---:|
| `DEF.def_deflections.p50` | 2 (1.00) | 3 (0.00) | 1.00 |
| `WR.rec_tds.p75`, `WR.rec_tds.rank25` | 5 (1.00) | 6 (0.00) | 1.00 |
| `team.points.min` | 188 (0.94) | 267 (0.00) | 0.94 |
| `DEF.def_tackles.p50` | 49 (0.94) | 52 (1.79) | 0.85 |
| `P.punt_punts.rank1` | 117 (0.56) | 132 (1.35) | 0.78 |
| `QB.pass_ypa.p50` | 7.124 (0.00) | 6.787 (0.65) | 0.65 |
| `QB.pass_rating.rank5` | 99.8 (0.12) | 96.2 (0.72) | 0.60 |

**The counting stats are the noisiest and the least safe to gate on.** `compare.resolution` already floors
their band width at one unit, so a one-unit sample difference is a full band width by construction.

## 4. Season-to-season σ

The two runs are two draws from the same distribution, so their 0.032 gap estimates √2·σ:

- **σ ≈ 0.023 per season** (≈ 10.6% of the 0.213 score).
- P4-01's own season (0.210, 235 inside, worst 2.22) is a third sample of the same baseline: with 0.213 and
  0.245 the three have mean 0.223 and **sd 0.019**, so σ ≈ 0.02 is corroborated. P4-01's worst stat (2.22)
  versus today's 1.44 and 1.91 is the same story in one number: a single season can put the baseline on
  either side of the 2-width gate.
- Mean of *n* seasons has SE σ/√n: **0.016 at n=2 (7.5%)**, **0.013 at n=3 (6.2%)**, **0.010 at n=5**.

## 5. Recommendation: `--repeats 3`, plus a noise gate

**Use `--repeats 3`** for P4-06's baseline and every iteration (`engines/tuning/supersim_loop.py`'s
`--repeats` already averages the repeats' scores, so no code is needed to get the average).

Why 3 and not 2:

1. The two-season spread is **15.0%**, outside the ≤10% band P4-01's §3 table sets as the noise gate. A
   two-season mean halves that spread to 7.5% only if the seasons are independent draws of the same
   distribution — with a p90 per-stat swing of 0.32 and 74 stats flipping sides, two draws are not enough to
   keep the *worst-10 gate* stable, which is the criterion P4 actually fails on.
2. The loop's **acceptance rule is 2%** (`GAIN = 0.02`, an absolute 0.0043 at this score). That is **5×
   smaller than σ and 3× smaller than the 3-season SE** (0.013). Detecting a 2% change at 2σ would need
   **≈ 114 seasons per arm** — not a repeat count, a different experiment.
3. Three seasons cost **≈ 22 min** (7–8 min a season) plus clone and launch, so an iteration stays inside
   the checklist's "20–30 min of PC time".

**The noise gate is as important as the repeat count.** With `accepted = score < best` (the current rule),
the loop ratchets down on the noise itself: a 3-season mean has SE 0.013≈ 6% of the score, so half of the
"improvements" under 6% are noise, and `search_state` steps in the direction of a coin flip. So:

- Keep a change only when the 3-season mean improves by **≥ 0.03** (≈ 2.3 SE of a 3-season mean, ≈ 1.3σ of a
  single season). Keep the value on a smaller improvement but do not count it as a gain, so `STOP_TRIES`
  still ends a field that is not moving. That means a `NOISE_FLOOR = 0.03` next to `GAIN` in
  `supersim_loop.search_state`; **not changed here** — P4-05 measures, and the loop's rule is P4-06's
  decision.
- Judge the **worst-10 gate on the median score per stat across the repeats**, not on one season: the
  iteration currently keeps only the *last* repeat's `worst` list, and one season's worst-10 turns over by 3
  of 10.
- Give the one-unit counting stats (`def_deflections`, `rec_tds`, `def_ints`, `punt_punts.rank1`,
  `team.points.min`) a tolerance or keep them out of a pass/fail gate: a single deflection is a full band
  width.

If JR wants the loop cheaper instead: **`--repeats 2` with the same 0.03 gate** is defensible (SE 7.5%, the
gate still 2σ at n=2), but the worst-10 gate stays a coin flip on the counting stats, and P4-01's one-season
result (2.22) is exactly the draw that would have looked like a fail.

## 6. Obstacles hit (report only — no pilot code changed)

1. **A franchise tile whose name ends in `1` cannot be loaded.** `CAREER-TUNE-NF1`'s tile OCRs as
   `TUNE-NFI` (letter I), so `_walk_to_tile`'s `frame.find(tile)` never matches and the run handed back
   `Stuck: couldn't find the TUNE-NF1 tile in CURRENT FRANCHISES` at 1.6 min (run
   `data/pilot_runs/2026-11-13_104556_sim-season`, step 36; the screenshot shows the tile drawing
   `TUNE-NF1` while OCR reads `TUNE-NFI`). This is P4-01 §5.4's class of finding (`TUNE-P4A` read
   `TUNE-UA`) — a digit/letter confusion in a tile name, not a lost key. **Worked around** by renaming the
   two clones to letters-only `CAREER-TUNE-NFA`/`-NFB` (`mv` in the saves folder; nothing deleted, hashes
   unchanged), which the rest of this document uses. `TUNE-NF2` read correctly, so the defect is the `1`/`I`
   pair. Recorded in `MADDEN_PILOT.md` §5.
2. **`cmd.exe` was not on this WSL session's `PATH`**, so `launch` died `FileNotFoundError: cmd.exe` before
   starting the manager (interop itself is fine: `/mnt/c/Windows/System32/cmd.exe` runs). Every live job
   here ran with `PATH=/mnt/c/Windows/System32:/mnt/c/Windows:$PATH`. Worth fixing in the launcher rather
   than in each caller.
3. **The canonical base is at week 2, not week 1.** `CAREER-MU2026` reads 2026 week index 1 (week 2), so both
   clones played weeks 2–18 and **inherit week 1's 16 results** — those 16 games are byte-identical in the
   two snapshots while all 16 games of every other week differ. 256 of 272 scored games (94.1%) are
   independently simmed, so the measured spread is a slight **under**-estimate of fully independent seasons.
   More importantly for P4-06: `supersim_loop` and `season_loop` both document "a fresh **week-1** copy" of
   the base, and no clone made from `CAREER-MU2026` today is a week-1 copy. P4-01's 0.210 was a full
   week-1→Wild Card season; 0.213 here is a week-2→Wild Card season (16 of its games inherited). They are
   close and both inside the same noise, but the absolute numbers are not strictly like-for-like.
4. **One WSL interop flake mid-season** (`UtilAcceptVsock:281: accept4 failed 110`) stopped season B at week
   6 after 4 weeks. Resumed in place with `sim-season --save CAREER-TUNE-NFB --franchise TUNE-NFB --auto`,
   which does not reload the tile; the season finished on the same save. Same failure class as P4-01 §5.5.

## 7. Artifacts

- Saves: `CAREER-TUNE-NFA`, `CAREER-TUNE-NFB` (+ `-AUTOSAVE` each) in `MADDEN_SAVES_DIR`, both at the Wild
  Card stop; `CAREER-MU2026` and `CAREER-MUBASE` untouched.
- Snapshots: `data/tuning/seasons/p4n/{base_mu2026,nfa_season,nfb_season}.json` (3,238 / 3,238 / 3,238
  players; 320 / 326 / 326 games).
- Compare reports (all 398 stats): `data/tuning/seasons/p4n/P4-05_{NFA,NFB}_compare.md`.
- Pilot runs: `2026-11-13_104419_clone-save`, `…_104424_clone-save` (NF1 → renamed), `…_104438_launch`,
  `…_104556_sim-season` (the tile hand-back), `…_104809_sim-season` (season A),
  `…_105602_sim-season` (season B, weeks 2–5), `…_105833_sim-season` (season B, weeks 6–18).
- Pack state after the run: `Mu Base` applied and verified, Madden left open on CURRENT FRANCHISES.

## 8. Not done

No tuning, no mod built or installed, no pack reordered, nothing written to `CAREER-MU2026` or
`CAREER-MUBASE`, no database written. P4-06's loop, the acceptance-rule change proposed in §5, and the
`CLOSE_OUT_CHECKLIST.md` P4-05 row (orchestrator-2's to tick) are outside this check.
