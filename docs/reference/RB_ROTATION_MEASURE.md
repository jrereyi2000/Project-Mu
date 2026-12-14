# RB rotation measure — sim vs real, 2015–2025

**Measurement only.** Measured 2026-12-14 by `builder-224` (`deepseek-v4.1-flash`) under board HANDOFF
`M-4809`. It changes no constant, no mod, no recipe and no engine, and `data/tuning/frozen.json` is untouched:
the P6-05 freeze stands. The numbers come from the shipped simulation's own save records and from the
nflverse files `engines/tuning/targets.py` already uses; both are read-only. Reproduce with
`python3 -m tools.rotation_measure` (below).

**Question.** Does the current sim produce running-back rooms (a split backfield) or one-back leagues,
compared with the real NFL? No Mu gate measured within-team snap or carry share before this: the supersim's
substitution behaviour comes from Sabos `supersim_fatigue` values that the P4-06 loop never probed.

## 1. Sources

### 1.1 Sim side — `madden_tune_rply`, the P6-04 RPLY window

The window is the dress rehearsal P6-05 rests on: 2026, 2027 and 2028, save `CAREER-TUNE-RPLY`
(`docs/reference/P6_05_FREEZE_DECLARATION.md` §"P6-04 — the RPLY dress-rehearsal window"). Its seasons were
walked on the **shipped `Mu Base` pack** (`applied_verified: true`, M-4425/M-4426), which has carried
`Mu_MuSupersimP4Final.fbmod` — the final p4-final supersim candidate — as its last enabled mod since
2026-11-30 (`docs/reference/P4_06_SUPERSIM_TUNE.md` §10). 2026 came into `madden_tune_rply` from the
`CAREER-TUNE-P6REH3` template chain, also walked on `Mu Base`. So all three measured seasons are the current
shipped sim, not an older pack.

Each season has the full **272 regular-season games** in the database (`games`, `game_type =
'REGULAR_SEASON'`), and the game lines cover every one of them.

**Why the game lines, not `season_stats`/`season_stat_general`.** The season tables cannot attribute a
team-season. `pipeline/load_save.py:1217-1223` upserts a season row with `team_id` taken from the player's
*current* team in the save being ingested, so a past season's row is rewritten with whatever team the player
was on at the latest weekly re-ingest; and the module docstring (`pipeline/load_save.py:24`) states that a
player traded mid-season is summed across teams into one row. Worked example from this database, 2026:
`season_stats` puts 607 RB carries on HOU and 31 on MIN, while the save's own game lines put HOU at 287 and
MIN at 329 — 257 of those HOU "carries" are Zach Charbonnet's, whose 2026 line is SEA. Therefore the sim side
is built from `player_stats` game lines (the team on each game line is the team that played that game) joined
to `games`, filtered to `REGULAR_SEASON`, plus `game_stat_general.downs_played` for the descriptive downs
column. Both are `SELECT`-only; no scratch database is created.

### 1.2 Real side — nflverse, the same release `targets.py` uses

`data/history/.cache/nflverse_stats_player_reg_<season>.csv` for 2015–2025 (11 seasons × 32 teams = 352
team-seasons), regular season, one row per player-season with `recent_team`, `position`, `carries`,
`receptions` and `receiving_yards`. These are the files `engines/tuning/targets.py` reads through
`engines.history_backfill.sources._get`; nothing was downloaded.

## 2. Metric

Per team-season, regular season:

- **RB group** — players whose most-played position for that team that season is a running-back position:
  `HB`, `FB` in Madden 27; `RB`, `FB`, `HB` in nflverse.
- **RB1 / RB2** — the group's top two by the metric. **Share** is of the team's RB-group total: rush attempts,
  receptions, and (sim only) downs played.
- **WR1** — context row: share of the team's WR receiving yards.
- A team-season counts when the RB group has at least 100 rush attempts. Every sim team-season (238–415) and
  every real team-season clears it.

Percentiles are linear-interpolated (numpy's default, the same helper as
`engines.tuning.targets.percentile`). `n` is team-seasons, not players.

## 3. Results

### 3.1 Real vs sim, all team-seasons

| metric | real n | real median | real IQR (p25–p75) | sim n | sim median | sim IQR (p25–p75) |
|---|---|---|---|---|---|---|
| RB1 share of team RB rush attempts | 352 | **57.5%** | 48.5% – 68.2% | 96 | **69.1%** | 60.1% – 76.7% |
| RB2 share of team RB rush attempts | 352 | 25.9% | 19.1% – 32.5% | 96 | 24.4% | 18.8% – 30.7% |
| top-2 share of team RB rush attempts | 352 | **86.6%** | 77.8% – 92.7% | 96 | **94.9%** | 88.5% – 99.1% |
| RB1 share of team RB receptions | 352 | **54.2%** | 44.4% – 63.8% | 96 | **67.4%** | 55.5% – 75.4% |
| RB2 share of team RB receptions | 352 | 26.3% | 20.4% – 32.8% | 96 | 25.6% | 17.9% – 31.1% |
| top-2 share of team RB receptions | 352 | 82.2% | 74.0% – 91.2% | 96 | 92.7% | 85.2% – 98.1% |
| WR1 share of team WR receiving yards | 352 | 40.2% | 34.4% – 46.2% | 96 | 41.1% | 37.8% – 44.1% |
| RB1 share of team RB downs played | — | — | — | 96 | 53.6% | 47.3% – 63.5% |
| top-2 share of team RB downs played | — | — | — | 96 | 83.2% | 76.0% – 94.1% |

Real full range: RB1 rush share 22.9% – 90.0%; top-2 rush share 45.5% – 100%. Sim full range: RB1 rush share
31.4% – 100%; top-2 rush share 57.1% – 100%.

**The sim's RB1 share sits above every real season's median.** Real season medians run 52.6% (2021) to 61.8%
(2019); the sim's three seasons read 69.4% / 69.4% / 67.3% (2026 / 2027 / 2028), so the sim's *lowest* season
median is 5.5 points above the real *highest*. RB1 reception share shows the same direction (67.4% vs 54.2%).

**The concentration is at the top of the room, not in RB2.** RB2's rush share is effectively identical
(24.4% sim vs 25.9% real), so the sim is not giving the ball to one back and nobody else: it is running a
**two-back ceiling**. Real teams give roughly 13% of RB carries to their third and later backs; the sim gives
about 5%.

| team-seasons where… | real | sim |
|---|---|---|
| RB1 carried ≥ 80% of RB attempts | 6.3% | 14.6% |
| the top two carried ≥ 95% of RB attempts | 16.8% | **49.0%** |
| only one RB had 50+ carries | 11.1% | **21.9%** |
| three or more RBs had 50+ carries | 29.0% | **11.5%** |

### 3.2 Rotation depth (who is used at all)

| per team-season | real median | real IQR | sim median | sim IQR |
|---|---|---|---|---|
| RB rush attempts (team total) | 360.0 | 331–392 | 310.5 | 289–339 |
| RBs on the roster in the group | 5 | 4–6 | 4 | 3–4 |
| RBs with at least one carry | 5 | 4–5 | 3 | 3–4 |
| RBs with 50+ carries | 2 | 2–3 | 2 | 2–2 |
| RBs with at least one reception | 4 | 4–5 | 3 | 3–4 |

The sim fields fewer backs and uses fewer of them. It also rushes less overall (median 310.5 team RB attempts
against 360.0), so the shares above are shares of a smaller pie; the within-team split is the comparable part.

### 3.3 Per season

Sim (32 team-seasons each):

| season | n | RB1 rush share (median) | top-2 rush share | RB1 reception share | RB1 downs share |
|---|---|---|---|---|---|
| 2026 | 32 | 69.4% | 93.9% | 63.8% | 53.1% |
| 2027 | 32 | 69.4% | 94.5% | 64.2% | 50.8% |
| 2028 | 32 | 67.3% | 96.9% | 68.9% | 57.7% |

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

### 3.4 The lowest-rotation sim team-seasons

The ten sim team-seasons closest to a real split, i.e. the ones that make the sim look best:

| season | team | RB1 | RB1 rushes | team RB rushes | RB1 rush share | top-2 rush share | RB1 rec share |
|---|---|---|---|---|---|---|---|
| 2026 | JAX | N. Harris | 98 | 312 | 31.4% | 57.1% | 31.6% |
| 2028 | PIT | R. Dowdle | 156 | 354 | 44.1% | 78.8% | 54.0% |
| 2027 | LAR | B. Corum | 142 | 318 | 44.7% | 88.4% | 51.4% |
| 2028 | LAR | K. Williams | 150 | 324 | 46.3% | 79.0% | 31.5% |
| 2026 | MIN | A. Jones Sr | 154 | 329 | 46.8% | 90.0% | 58.8% |
| 2026 | BAL | D. Henry | 163 | 326 | 50.0% | 91.4% | 53.1% |
| 2027 | GB | J. Jacobs | 150 | 300 | 50.0% | 100.0% | 63.9% |
| 2027 | NYG | C. Skattebo | 210 | 415 | 50.6% | 79.0% | 45.8% |
| 2026 | TB | B. Irving | 164 | 324 | 50.6% | 75.9% | 47.5% |
| 2026 | NO | T. Etienne Jr | 148 | 291 | 50.9% | 76.3% | 50.0% |

At the other end three sim team-seasons carried the ball with **one** back at all (ATL 2027, DET 2027, TB
2028; 100% RB1 share), and 2026 HOU gave D. Montgomery 270 of 287 RB carries (94.1%).

## 4. Verdict

**The sim produces RB rooms, but a two-back room with a heavier bell cow — not the real NFL's three-deep
rotation, and not a one-back league.** On the headline number the sim's RB1 takes 69.1% of team RB rush
attempts (IQR 60.1–76.7%) against 57.5% real (IQR 48.5–68.2%), and the sim's second back takes the same share
as a real second back (24.4% vs 25.9%). The difference is the third back: the sim's top two absorb 94.9% of
RB carries (49.0% of team-seasons at 95% or more) where real roommates absorb 86.6% (16.8% at 95% or more),
and the sim uses 3 backs a season to the real NFL's 5. Reception share tells the same story (RB1 67.4% vs
54.2%; top two 92.7% vs 82.2%). The wide-receiver control is normal (WR1 41.1% vs 40.2%), so the concentration
is specific to the running-back room, not a general play-distribution artifact.

The descriptive downs column adds a useful shape: the sim's RB1 is on the field for **53.6%** of the team's RB
downs but takes **69.1%** of RB carries, so he is not simply playing every snap — the snap split is closer to
real than the carry split, and the load is concentrated on the carries he does get.

This is a measurement, not an acceptance gate: no threshold exists for it in
`docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md`, and none was added.

## 5. The lever to probe next (not probed)

`supersim_fatigue` is the only asset family that governs in-sim substitution, and two of its fields are the
natural candidates:

| field | running value (Mu Base) | vanilla | in the P4-06 search space? |
|---|---|---|---|
| `supersim_fatigue.HBSubstitutionFatigueThreshold` | 0.5 | 0.6 | no — declared, never tuned |
| `supersim_fatigue.MultiplierRb` | 2.1 | 1.9 | no — declared, never tuned |

Both are in `engines/tuning/tuning_ledger.py`'s `_P4_RECIPE_DECLARED` `supersim_fatigue` non-primary list
(nine fields of that 13-field asset are declared but were left out of `data/p4/space.json`), and the running
values are the Sabos read in `data/p4/read22/sb22_supersim_read.json`. **Neither was probed here.** The
direction of the threshold is not established — whether 0.5 substitutes earlier or later than 0.6 is a
hypothesis until a probe measures it — so a probe should move each field both ways, one field at a time, and
re-score with this script plus `engines.tuning.compare`. Post-freeze that requires a new ledger version and
JR's declaration first, exactly as M-4809 says.

## 6. Limits

- **Season aggregates, not within-game rotation.** The metric is a full-season share; a back who is spelled for
  a quarter looks the same as one who is spelled for a half. It cannot distinguish a 60/40 committee from an
  injury-driven split.
- **Sim side is the save's game lines.** They are complete for all 272 regular-season games in each season, but
  they are Madden's own line records: a player with no recorded line in a game is invisible there, exactly as
  he is to `compare.py`.
- **Real side is nflverse's season aggregate.** A player traded mid-season carries his whole season to
  `recent_team`, so the real shares are attributed slightly more coarsely than the sim's per-game lines. This
  affects a handful of team-seasons a year and spreads both ways.
- **Three sim seasons (96 team-seasons)** against 11 real ones (352). The sim result is stable across its three
  seasons (67.3–69.4%), but it is one franchise's history, not a league-wide sample.
- **The sim rushes less** (310.5 team RB attempts median vs 360.0), so shares are within a smaller pie. The
  within-team split is comparable; the absolute carry counts are not.
- **Position is the player's most-played position for the team-season**, so a mid-season position switch is
  folded into whichever side he played most.

## 7. Reproduce

```
python3 -m tools.rotation_measure [--db madden_tune_rply] [--json PATH] [--md PATH]
```

Reads `data/history/.cache/nflverse_stats_player_reg_<season>.csv` (2015–2025) and issues read-only
`SELECT`s against `madden_tune_rply` (through `psycopg` when present, else `docker exec madden-db psql`).
Prints the JSON summary; `--md` writes the section 3.1 table; `--json` writes the summary plus every
team-season row. The report's other tables are the same summary's `by_season`, depth keys, and
`worst_rb1` list.
