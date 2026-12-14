# RB rotation measure — sim vs real, 2015–2025

**Measurement only.** Measured 2026-12-14 by `builder-224` (`deepseek-v4.1-flash`) under board HANDOFF
`M-4809`; corrected the same day by `builder-225` (`deepseek-v4.1-flash`) for `audit-cp`'s PARTIAL
(`M-4815`, restated in `M-4816`), again by `builder-226` (`deepseek-v4.1-flash`) for the remaining
F2 cap, F4 and §4 findings (`M-4823`, `M-4825`), and again by `builder-227` (`deepseek-v4.1-flash`) for
`N1` (`M-4829`: the §3.2 chart depth now reads Madden's chart alone). No constant, no mod, no recipe, no
engine and no test is changed, and `data/tuning/frozen.json` is byte-identical: the P6-05 freeze stands.
The numbers come from the shipped simulation's own save records and from the nflverse files
`engines/tuning/targets.py` already uses; both are read-only. Reproduce with
`python3 -m tools.rotation_measure` (below).

**What the audit fixes changed in this revision.** `F1` is a loader bug, fixed in `pipeline/load_save.py`
(§6.1); it does not change this measurement's database. `F2` corrects the completeness claim and every
figure the wiped lines touched — the game lines are **not** complete, §1.1, and the corrected headline is
**69.3%** (§3.1). `F3` rewrites the verdict: RB1's workload is normal, the gap is RB2/RB3+ and the team
total, §4. `F4` adds the roster-depth finding, §3.2. `F5` lists the **worst** team-seasons, §3.4.
**This revision** caps each team-season's restored carries at its box-score gap (§1.1), which moves the
exhaustive restored variant to **69.1%** (top-2 94.4%), and replaces §3.2's "six HBs on the chart" claim
with the chart's actual HB counts. The `N1` fix (`M-4829`, `builder-227`) then narrows that depth table
to Madden's own chart alone, which reproduces `audit-cp`'s 3.69 / 3.38 / 2.87.

**Question.** Does the current sim produce running-back rooms (a split backfield) or one-back leagues,
compared with the real NFL? No Mu gate measured within-team snap or carry share before this: the supersim's
substitution behaviour comes from Sabos `supersim_fatigue` values that the P4-06 loop never probed.

## 1. Sources

### 1.1 Sim side — `madden_tune_rply`, the P6-04 RPLY window

The window is the dress rehearsal P6-05 rests on: 2026, 2027 and 2028, save `CAREER-TUNE-RPLY`
(`docs/reference/P6_05_FREEZE_DECLARATION.md` §"P6-04 — the RPLY dress-rehearsal window"). Its seasons were
walked on the **shipped `Mu Base` pack** (`applied_verified: true`, M-4425/M-4426), which has carried
`Mu_MuSupersimP4Final.fbmod` — the final p4-final supersim candidate — as its last enabled mod since
2026-11-30 (`docs/reference/P4_06_SUPERSIM_TUNE.md` §10). 2026 came
into `madden_tune_rply` from the `CAREER-TUNE-P6REH3` template chain, also walked on `Mu Base`. So all three
measured seasons are the current shipped sim, not an older pack.

Each season has the full **272 regular-season games** in the database (`games`, `game_type =
'REGULAR_SEASON'`), and every one of them has at least some player lines. **The lines are not complete**,
which this revision corrects: for every team-game the script compares the stored line carries (all
positions) with the team box score (`team_stats.rushing_attempts`).

| season | team-games | box-score carries | stored line carries | missing | team-games with a gap | team-games with no line at all |
|---|---|---|---|---|---|---|
| 2026 | 544 | 13,385 | 13,297 | **88** | 25 | 0 |
| 2027 | 544 | 13,675 | 13,193 | **482** | 51 | 7 |
| 2028 | 544 | 13,451 | 13,113 | **338** | 51 | 0 |

Two causes, both outside this measurement and neither repaired in the RPLY database:

1. **The loader wipe (`F1`, `audit-cp`).** `pipeline/load_save.py:1106-1107` deleted every player's lines for a
   game the save had lines for, then re-inserted only `LOADED_STATUSES` players, so a reload of an
   already-loaded season erased every retired player's lines. `madden_tune_rply` holds the result: Derrick
   Henry's 2028 CHI line (224 carries, still in `season_stats`) has no game lines at all, and 51 of the 53
   players who retired in 2026–2028 and have season stats have none that season. **The fix lands in
   `pipeline/load_save.py` so no future load loses them; it cannot restore rows the RPLY database already
   lost.** That needs a re-ingest from the save, which was not done here (the audit named it explicitly:
   "state plainly that the RPLY DB's wiped lines cannot be restored by the F1 fix (re-ingest from save
   would be needed; do not do it)"). `madden_mu2026` and `madden_2036` have no such rows today; they would
   have lost lines after their first loaded offseason.
2. **An un-ingested chunk of 2027.** Seven team-games have no lines at all for one side — CIN week 1, GB
   week 2, LV week 3, PIT week 4, KC week 5, IND week 7, CLE week 8, 169 carries between them — and
   D. Henry's 2027 BAL weeks 1–8 (114 carries by his surviving season line) are missing although he did not
   retire until 2028. So the 2027 gap is **not** all wiped retiree lines (`audit-cp` M-4819). Their cause is
   **not traced** (§6); they are carried as explicit caveats, not silently dropped.

**Restoring what is provable, capped at each team's box gap.** Because the season row survives a wiped
game line, a player-season whose `season_stats` carries exceed *all* the game-line carries stored for him
that season lost carries. The script attributes that difference to the only team he has lines for that
season, or to his season row's team when he has no lines at all (a retiree), and never trusts the season
row's `team_id` for a player who does have lines (a re-ingest rewrites it to his latest team). A
team-season's restored carries are then **capped at that team-season's box-score gap**: the box score is
what the team actually ran, so a team missing four carries cannot gain 23 from a player the lines never
place there. Players the stored lines actually place on the team are allocated first, then the larger
restorations; whatever does not fit is reported as unattributed. That turns **43 player-seasons and 785
provable carries** into **26 player-seasons and 610 restored carries**, leaves **199 carries unattributed**
— 24 with no team at all and 175 that would have taken a team-season past its gap (17 team-seasons
overran, 13 of them with a gap of zero; `audit-cp` `M-4823`) — and leaves 19 team-seasons with a residual
gap (§6). Only carries are restored: receptions and downs played are not, so the reception and downs-share
rows stay as measured.

**Why the game lines, not `season_stats`/`season_stat_general`.** The season tables cannot attribute a
team-season. `pipeline/load_save.py:1230-1236` upserts a season row with `team_id` taken from the player's
*current* team in the save being ingested, so a past season's row is rewritten with whatever team the
player was on at the latest weekly re-ingest; and the module docstring (`pipeline/load_save.py:24`) states
that a player traded mid-season is summed across teams into one row. Worked example from this database,
2026: `season_stats` puts 607 RB carries on HOU and 31 on MIN, while the save's own game lines put HOU at
287 and MIN at 329 — 257 of those HOU "carries" are Zach Charbonnet's, whose 2026 line is SEA. Therefore
the sim side is built from `player_stats` game lines (the team on each game line is the team that played
that game) joined to `games`, filtered to `REGULAR_SEASON`, plus `game_stat_general.downs_played` for the
descriptive downs column. The season table is used only for the restore above, keyed on player+season.
All queries are `SELECT`-only; no scratch database is created.

### 1.2 Real side — nflverse, the same release `targets.py` uses

`data/history/.cache/nflverse_stats_player_reg_<season>.csv` for 2015–2025 (11 seasons × 32 teams = 352
team-seasons), regular season, one row per player-season with `recent_team`, `position`, `games`,
`carries`, `receptions` and `receiving_yards`. These are the files `engines/tuning/targets.py` reads
through `engines.history_backfill.sources._get`; nothing was downloaded.

## 2. Metric

Per team-season, regular season:

- **RB group** — players whose most-played position for that team that season is a running-back position:
  `HB`, `FB` in Madden 27; `RB`, `FB`, `HB` in nflverse.
- **RB1 / RB2** — the group's top two by the metric. **Share** is of the team's RB-group total: rush attempts,
  receptions, and (sim only) downs played.
- **WR1** — context row: share of the team's WR receiving yards.
- A team-season counts when the RB group has at least 100 rush attempts. Every sim team-season clears it:
  measured team RB carries run **114–415** (not 238–415, the range the first revision printed), and
  **173–415** after the provable restore.

Percentiles are linear-interpolated (numpy's default, the same helper as
`engines.tuning.targets.percentile`). `n` is team-seasons, not players.

## 3. Results

### 3.1 Real vs sim, all team-seasons

As measured off the stored lines (the table `python3 -m tools.rotation_measure --md` writes):

| metric | real n | real median | real IQR (p25–p75) | sim n | sim median | sim IQR (p25–p75) |
|---|---|---|---|---|---|---|
| RB1 share of team RB rush attempts | 352 | **57.5%** | 48.5% – 68.2% | 96 | **69.1%** | 60.1% – 76.7% |
| RB2 share of team RB rush attempts | 352 | 25.9% | 19.1% – 32.5% | 96 | 24.4% | 18.8% – 30.7% |
| top-2 share of team RB rush attempts | 352 | **86.6%** | 77.8% – 92.7% | 96 | **94.9%** | 88.5% – 99.1% |
| RB1 share of team RB receptions | 352 | **54.2%** | 44.4% – 63.8% | 96 | **67.4%** | 55.5% – 75.4% |
| RB2 share of team RB receptions | 352 | 26.3% | 20.4% – 32.8% | 96 | 25.6% | 17.9% – 31.1% |
| top-2 share of team RB receptions | 352 | 82.2% | 74.0% – 91.2% | 96 | 92.7% | 85.2% – 98.1% |
| WR1 share of team WR receiving yards | 352 | 40.2% | 34.4% – 46.2% | 96 | 41.1% | 37.8% – 44.1% |
| RB1 share of team RB downs played (sim only) | — | — | — | 96 | 53.6% | 47.3% – 63.5% |
| top-2 share of team RB downs played (sim only) | — | — | — | 96 | 83.2% | 76.0% – 94.1% |

Real full range: RB1 rush share 22.9% – 90.0%; top-2 rush share 45.5% – 100%. Sim full range: RB1 rush share
31.4% – 100%; top-2 rush share 57.1% – 100%.

**Corrected accounting.** The three team-seasons the audit showed are wrong, corrected from their surviving
season lines and box scores:

| team-season | measured | corrected |
|---|---|---|
| 2028 CHI | K. Monangai 64 of 114 (56.1%) | **D. Henry 224 of 338 (66.3%)** — Henry's 224 carries are in `season_stats`, his game lines were wiped |
| 2026 HOU | D. Montgomery 270 of 287 (94.1%) | **270 of 351 (76.9%)** — J. Jordan's 64 carries have no lines |
| 2027 BAL | D. Henry 149 of 225 (66.2%) | **263 of 339 (77.6%)** — Henry's 114 missing weeks 1–8 carries |

With those three corrected the RB1 rush-share median is **69.3%** (IQR 60.7% – 76.7%) and top-2 **94.9%**
(IQR 88.2% – 99.1%) — `audit-cp`'s figure, reproduced. With **every** provable wipe restored and capped at
its team-season's box gap (26 player-seasons, 610 carries, above) the RB1 median is **69.1%** (IQR 60.0% –
76.7%), top-2 **94.4%** (IQR 87.9% – 98.6%), RB2 24.2% — the exhaustive variant. The two differ only in
scope (three demonstrated rows against every provable wipe) and both show the same thing: **the headline
barely moves, 69.1% → 69.3% / 69.1%**, and no conclusion below depends on which is used. The script emits
`sim_restored` for the exhaustive variant.

**The sim's RB1 share sits above every real season's median.** Real season medians run 52.6% (2021) to 61.8%
(2019); the sim's three seasons read 69.4% / 69.4% / 67.3% (2026 / 2027 / 2028), so the sim's *lowest* season
median is 5.5 points above the real *highest*. RB1 reception share shows the same direction (67.4% vs 54.2%).

**The concentration is a top-two ceiling, not an extraordinary RB1.** RB2's rush share is effectively
identical (24.4% sim vs 25.9% real), and RB1's absolute workload is normal (§4): the sim's RB1 takes a
larger *share* because the third back gets almost nothing, not because the first back carries an unusual
load. Real teams give roughly 13% of RB carries to their third and later backs; the sim gives about 5%.

| team-seasons where… | real | sim (measured) | sim (restored) |
|---|---|---|---|
| RB1 carried ≥ 80% of RB attempts | 6.3% | 14.6% | 13.5% |
| the top two carried ≥ 95% of RB attempts | 16.8% | **49.0%** | **46.9%** |
| only one RB had 50+ carries | 11.1% | **21.9%** | 19.8% |
| three or more RBs had 50+ carries | 29.0% | **11.5%** | 11.5% |

### 3.2 Rotation depth (who is used at all)

| per team-season | real median | real IQR | sim median | sim IQR |
|---|---|---|---|---|
| RB rush attempts (team total) | 360.0 | 331–392 | 310.5 | 289–339 |
| RBs on the roster in the group | 5 | 4–6 | 4 | 3–4 |
| RBs with at least one carry | 5 | 4–5 | 3 (4 restored) | 3–4 |
| RBs with 50+ carries | 2 | 2–3 | 2 | 2–2 |
| RBs with at least one reception | 4 | 4–5 | 3 | 3–4 |

The sim fields fewer backs and uses fewer of them. It also rushes less overall (median 310.5 team RB
attempts against 360.0; 318.5 restored), so the shares above are shares of a smaller pie; the within-team
split is the comparable part.

**Roster depth does not explain the gap (`F4`).** `audit-cp` measured the HBs actually on Madden's HB
chart (weeks 1–18) at **3.69 → 3.38 → 2.87** a team-week across 2026–2028, with one-HB team-weeks at
1 / 68 / 106. The chart normally lists six players a team-week at the HB slot, not six running backs:
the slots are padded with receivers. The script measures that itself (`summary.depth`, and the `--md`
block) and, since the `N1` fix (`M-4829`), reproduces `audit-cp`'s figures exactly:

| season | HBs a team-week (mean) | median | one-HB team-weeks | chart entries that are not HBs |
|---|---|---|---|---|
| 2026 | 3.69 | 4 | 1 | 1,121 of 3,244 (35%) |
| 2027 | 3.38 | 3 | 68 | 1,395 of 3,343 (42%) |
| 2028 | 2.87 | 3 | 106 | 1,679 of 3,332 (50%) |

(`position_slot = 'HB'`, distinct players, weeks 1–18, each player classified by his season position in
`player_seasons`, and **Madden's own chart only**: `depth_charts.source = 'MADDEN'`. Before the `N1` fix
the query had no source filter and merged in Project Mu's own chart (`source = 'MU_COACH'`), which is not
the save's chart; that is a different chart source, not the same chart counted two ways, and it inflated
the table to 3.76 / 3.45 / 2.95 with 0 / 68 / 103 one-HB team-weeks, `audit-cp` `M-4829` N1.) The three
one-back team-seasons (ATL 2027, DET 2027, TB 2028) each had a **one-back room**, not a rotation: exactly
one HB on the roster with carries, at 100% of the team's RB carries. But depth is not the mechanism of the
overall gap — `audit-cp`'s point, recorded here: teams with 4+ HBs still give the top two **94.0%**
(n = 25), so the two-back ceiling is not a shortage of bodies. That 4+ HB bucket is `audit-cp`'s
measurement, quoted as such; the script's own RB-group mean from the game lines runs 4.06 / 3.53 / 3.34.

### 3.3 Per season

Sim (32 team-seasons each):

| season | n | RB1 rush share (median) | top-2 rush share | RB1 reception share | RB1 downs share |
|---|---|---|---|---|---|
| 2026 | 32 | 69.4% | 93.9% | 63.8% | 53.1% |
| 2027 | 32 | 69.4% | 94.5% | 64.2% | 50.8% |
| 2028 | 32 | 67.3% | 96.9% | 68.9% | 57.7% |

The RB1 season medians are unchanged by the restore (69.4% / 69.4% / 67.3%); it moves individual
team-seasons, and the 2027 and 2028 top-2 medians by 0.7 and 1.4 points (93.8% and 95.5% restored).

Real (32 team-seasons each):

| season | n | RB1 rush share (median) | top-2 rush share | RB1 reception share |
|---|---|---|---|---|
| 2015 | 32 | 55.1% | 81.7% | 50.6% |
| 2016 | 32 | 61.7% | 86.0% | 52.8% |
| 2017 | 32 | 58.1% | 86.7% | 52.6% |
| 2018 | 32 | 55.2% | 85.9% | 57.1% |
| 2019 | 32 | 61.8% | 87.0% | 54.8% |
| 2020 | 32 | 53.4% | 82.0% | 51.6% |
| 2021 | 32 | 52.6% | 83.0% | 49.1% |
| 2022 | 32 | 60.0% | 87.3% | 53.0% |
| 2023 | 32 | 60.6% | 87.8% | 54.0% |
| 2024 | 32 | 61.2% | 89.3% | 58.5% |
| 2025 | 32 | 60.6% | 87.9% | 56.8% |

### 3.4 The most concentrated sim team-seasons (the worst)

`M-4809` asked for the worst: the ten sim team-seasons where the ball went most to one back
(`highest_rb1` / `sim_restored.highest_rb1` in the script's JSON).

| season | team | RB1 | RB1 rushes | team RB rushes | RB1 rush share | top-2 rush share |
|---|---|---|---|---|---|---|
| 2027 | ATL | B. Robinson | 249 | 249 | 100.0% | 100.0% |
| 2027 | DET | J. Gibbs | 230 | 230 | 100.0% | 100.0% |
| 2028 | TB | B. Irving | 237 | 237 | 100.0% | 100.0% |
| 2027 | CIN | T. Brooks | 255 | 257 | 99.2% | 100.0% |
| 2028 | AZ | J. Love | 263 | 275 | 95.6% | 98.5% |
| 2028 | MIA | D. Achane | 245 | 260 | 94.2% | 100.0% |
| 2026 | HOU | D. Montgomery | 270 | 287 | 94.1% | 99.7% |
| 2028 | CLE | D. Sampson | 215 | 245 | 87.8% | 100.0% |
| 2026 | NYJ | B. Hall | 255 | 300 | 85.0% | 97.7% |
| 2026 | CLE | Q. Judkins | 239 | 294 | 81.3% | 96.9% |

The other end — the ten team-seasons closest to a real split, which make the sim look best
(`worst_rb1`, where RB1's share is lowest) — is secondary:

| season | team | RB1 | RB1 rushes | team RB rushes | RB1 rush share | top-2 rush share |
|---|---|---|---|---|---|---|
| 2026 | JAX | N. Harris | 98 | 312 | 31.4% | 57.1% |
| 2028 | PIT | R. Dowdle | 156 | 354 | 44.1% | 78.8% |
| 2027 | LAR | B. Corum | 142 | 318 | 44.7% | 88.4% |
| 2028 | LAR | K. Williams | 150 | 324 | 46.3% | 79.0% |
| 2026 | MIN | A. Jones Sr | 154 | 329 | 46.8% | 90.0% |
| 2026 | BAL | D. Henry | 163 | 326 | 50.0% | 91.4% |
| 2027 | GB | J. Jacobs | 150 | 300 | 50.0% | 100.0% |
| 2027 | NYG | C. Skattebo | 210 | 415 | 50.6% | 79.0% |
| 2026 | TB | B. Irving | 164 | 324 | 50.6% | 75.9% |
| 2026 | NO | T. Etienne Jr | 148 | 291 | 50.9% | 76.3% |

## 4. Verdict

**The sim does not overwork its RB1; it under-feeds RB2 and RB3+.** RB1's own workload is normal: a median
of **214.5 carries** (215.5 restored) against **208** real, and **13.9–14.0 carries a game** against 14.0
(the sim's RB1 plays all 16 games against a real median of 15, so the per-game rate is the comparable part).
What is missing is everything below him and the pie itself, per team-season:

| median per team-season | real | sim (measured) | sim (restored) |
|---|---|---|---|
| RB1 carries | 208 | 214.5 | 215.5 |
| RB2 carries | 93 | **78** | 78 |
| RB3+ carries | 49 | **14.5** | **16.5** |
| team RB carries | 360 | **310.5** | **318.5** |
| QB carries (mean) | 61.8 | **77.7** | 77.7 |
| WR carries (mean) | 12.4 | **15.9 / 26.5 / 28.6** (2026/27/28) | — |

So the missing ~50 RB carries a team-season are nearly all RB2/RB3+, and part of them went to quarterbacks
and receivers, who run more than real ones (and the WR figure grows every season of the window). The shape
is a **two-back ceiling**: the top two absorb 94.9% of RB carries (94.4% after the restore) against 86.6%
real, 49.0% of team-seasons (46.9% restored) sit at 95% or more against 16.8%, and the sim uses 3 backs a
season (4 restored) to the real NFL's 5. That 46.9% is the share of team-seasons whose top two carry at
least 95% of the team's RB attempts, not a share of carries. Reception share tells the same story (RB1
67.4% vs 54.2%; top two 92.7% vs 82.2%). The wide-receiver control is normal (WR1 receiving-yards share
41.1% vs 40.2%), so the concentration is specific to the running-back room, not a general
play-distribution artifact.

The descriptive downs column adds a useful shape: the sim's RB1 is on the field for **53.6%** of the team's
RB downs but takes **69.1%** of RB carries (69.3% with the three audit rows corrected; downs are not
restored), so he is not simply playing every snap — the snap split is closer to real than the carry split,
and the load is concentrated on the carries he does get.

This is a measurement, not an acceptance gate: no threshold exists for it in
`docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md`, and none was added.

## 5. The lever probed next

**Probed 2026-12-14 — see [`FATIGUE_ROTATION_PROBE.md`](FATIGUE_ROTATION_PROBE.md).** The two fields named here
were measured in the six-point supersim fatigue rotation probe (3 repeats/point, the P4-06 loop, 32 team-seasons
per repeat): JR accepted P7 (`HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3) as ledger version
`fatrot-1`, shipped as the 13-op overlay `Mu_FatigueRotation1.fbmod` in `Mu Tune`; the report carries the
six-point table, the reporter's decision-rule verdict (including P7's strict guard-3 failure / `redistribution_only`
label), limits and rollback. The original measurement below is unchanged and is kept as the baseline.

`supersim_fatigue` is the only asset family that governs in-sim substitution, and two of its fields are the
natural candidates:

| field | running value (Mu Base) | vanilla | in the P4-06 search space? |
|---|---|---|---|
| `supersim_fatigue.HBSubstitutionFatigueThreshold` | 0.5 | 0.6 | no — declared, never tuned |
| `supersim_fatigue.MultiplierRb` | 2.1 | 1.9 | no — declared, never tuned |

Both are in `engines/tuning/tuning_ledger.py`'s `_P4_RECIPE_DECLARED` `supersim_fatigue` non-primary list
(nine fields of that 13-field asset are declared but were left out of `data/p4/space.json`), and the running
values are the Sabos read in `data/p4/read22/sb22_supersim_read.json`. **Neither was probed in this measurement;
both were probed in `FATIGUE_ROTATION_PROBE.md` (2026-12-14).**

**What a probe must target (`F3`).** Not RB1's share on its own. Because RB1's workload is already normal,
any change that only takes carries off RB1 pushes a normal back below real. The targets are **RB2 carries
(78 vs 93), RB3+ carries (14.5 vs 49; 16.5 restored) and team RB carries (310.5 vs 360; 318.5 restored)**,
with RB1's 214.5 and 14 carries a game held as an invariant, and the QB/WR increase watched as the leak the
extra carries are going to. The direction of the threshold is not established — whether 0.5 substitutes
earlier or later than 0.6 is a hypothesis until a probe measures it — so a probe should move each field both
ways, one field at a time, and re-score with `tools.rotation_measure` (its restored distributions and the
RB2/RB3+/team-total medians above) plus `engines.tuning.compare`. It should also check the roster side: a
three-back rotation needs a third back on the roster, and the chart's actual HB count falls to 2.87 a
team-week by 2028 (§3.2). Post-freeze a probe requires a new ledger version and JR's declaration first,
exactly as `M-4809` says.

## 6. Limits

- **Season aggregates, not within-game rotation.** The metric is a full-season share; a back who is spelled for
  a quarter looks the same as one who is spelled for a half. It cannot distinguish a 60/40 committee from an
  injury-driven split.
- **The sim side is the save's stored game lines, and they are incomplete** (§1.1): 88 / 482 / 338 carries
  missing in 2026 / 2027 / 2028, of which 785 are provable and 610 restored after the per-team-season cap.
  A player with no recorded line in a game is invisible to the raw measurement, exactly as he is to
  `compare.py`. The restored figures are a lower bound on what the save played: 199 carries have no place to
  go (24 with no team, 175 beyond a team-season's box-score gap) and 19 team-seasons keep a residual gap.
- **Real side is nflverse's season aggregate.** A player traded mid-season carries his whole season to
  `recent_team`, so the real shares are attributed slightly more coarsely than the sim's per-game lines. This
  affects a handful of team-seasons a year and spreads both ways.
- **Three sim seasons (96 team-seasons)** against 11 real ones (352). The sim result is stable across its three
  seasons (67.3–69.4%), but it is one franchise's history, not a league-wide sample.
- **The sim rushes less** (310.5 team RB attempts median vs 360.0; 318.5 restored), so shares are within a
  smaller pie. The within-team split is comparable; the absolute carry counts are not.
- **Position is the player's most-played position for the team-season**, so a mid-season position switch is
  folded into whichever side he played most.
- **Untraced and carried openly (`M-4815`, `M-4823`):** the seven 2027 team-games with no lines for one side
  (CIN W1, GB W2, LV W3, PIT W4, KC W5, IND W7, CLE W8) and D. Henry's 2027 BAL weeks 1–8; the 199
  unattributed carries (24 with no team, 175 capped off at a team-season's box gap); the 19 team-seasons
  with a residual gap after the restore (largest 2027 NYJ 65, 2027 BAL 64, 2027 IND 45, 2028 JAX 22); and
  receptions/downs, which the restore does not cover. None of these is silently dropped.

### 6.1 The loader fix that belongs to this finding

`audit-cp` found the wipe while auditing this measurement. `pipeline/load_save.py` now deletes, for a game the
save has lines for, only the rows of the players the save still lists as live (`LOADED_STATUSES`) plus
name-only legacy rows (`player_id IS NULL`, which must go so the insert cannot collide on
`(game_id, player_name, position, team_id)`); a retired or purged player's stored lines are left in place. A
real-Postgres test (`tests/test_load_save.py::LoadTinySnapshotTest::
test_reload_after_a_retirement_keeps_the_retirees_game_lines`) loads a season, retires a player with game
lines, reloads, and proves the retiree's lines survive while a live player's corrected line is replaced; it
fails on `6e665cbc` and passes with the fix. The RPLY database's already-lost rows are **not** repaired (see
§1.1).

## 7. Reproduce

```
python3 -m tools.rotation_measure [--db madden_tune_rply] [--json PATH] [--md PATH] [--no-restore]
```

Reads `data/history/.cache/nflverse_stats_player_reg_<season>.csv` (2015–2025) and issues read-only
`SELECT`s against `madden_tune_rply` (through `psycopg` when present, else `docker exec madden-db psql`).
Prints the JSON summary; `--md` writes the §3.1 table, the line-completeness table and the §3.2 HB-chart
depth table; `--json` writes the summary plus every team-season row. `summary.completeness` carries the
box-vs-line gaps by season, every incomplete team-season and the unattributed carries (with the reason each
one could not be placed); `summary.sim_restored` carries the corrected distributions and the
worst/most-concentrated lists of §3.4; `summary.depth` carries the HB-chart depth of §3.2. `--no-restore`
skips the completeness pass and prints only the raw measurement. The 69.3% three-row figure is arithmetic
on the three corrected rows in §3.1 (not a script output); the script's capped exhaustive restore prints
69.1%.
