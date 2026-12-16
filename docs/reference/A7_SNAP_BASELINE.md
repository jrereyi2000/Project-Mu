# A7 Real Snap-Count Baseline — PFR 2015–2025 vs Mu 2027–2028

**Status: REPORT ONLY** (HANDOFF M-5053, `builder-241`, 2026-12-15; `deepseek-v4.1-flash`). No tuning
constant, engine, migration, gate or `frozen.json` change. Offline: nflverse PFR snap-count CSVs downloaded
into the git-ignored history cache (`data/history/.cache/nflverse_snap_counts_2015.csv` … `_2025.csv`), and
read-only SELECTs on the PC-1 Postgres scratch database `madden_tune_fatwindc` (2026–2028 loaded; 2027 and
2028 complete 285-game seasons). No PC, Madden, MMC or EA access. `frozen.json` sha256 remained
`a08fda1a…` (2,530 constants, 15 freezes). `docs/not_started/A7_ROOKIE_USAGE_PLAN.md` is not edited.

> **Update 2026-12-15 — M-5064 (`builder-242`, `deepseek-v4.1-flash`).** The A7 real baseline is now built
> from these cached PFR snap-count games in `engines/tuning/decision_targets.py`: `rookie_usage` reads
> distinct regular-season (REG) games with any snap for the same drafted-skill-rookie cohort (2015–2025,
> linemen excluded), giving **n=2,326, median 13, 8+ 69.1%, 12+ 54.4%**, and both the target's
> `rookie_usage` block and `meta.rookie_usage_source` name the source `pfr_snap_counts`. No other target,
> gate, threshold or `frozen.json` row changed. Read-only re-read on `madden_tune_fatwindc` with the
> corrected targets (`engines.tuning.decision_compare --no-write`): **2027 class n=200** median 13 PASS,
> 8+ 63.5% PASS, 12+ 55.0% PASS; **2028 report (pooled 2027–2028 n=390)** median 13 PASS, 8+ 60.8% PASS,
> 12+ 52.1% PASS — all three A7 gates in band on both runs (overall verdicts unchanged by this baseline fix:
> 2027 FAIL with 3 pass / 1 fail / 4 incomplete / 28 not measured; 2028 FAIL with 15 pass / 16 fail /
> 1 incomplete / 4 not measured). The A7 plan was shelved (not approved; not to be executed): see
> `docs/not_started/A7_ROOKIE_USAGE_PLAN.md`. The tables below are the original M-5053 report and keep
> their historical values; the `decision_targets.json` check line now compares against the snap-count
> target (`source pfr_snap_counts`, matches True).
>
> **Season-set reference (M-5066 F2, still JR's call):** the target stays the full 2015–2025 cohort as
> directed. Reported beside it in `meta.rookie_usage_source.season_sets`, not chosen between: the
> 2021–2025-only cohort (17-game seasons; n=1,054) is median 13, **8+ 71.4%, 12+ 56.5%, 16+ 33.0%**.
>
> **Meaningful-usage correction (M-5066 F1):** Madden's `downs_played` includes special teams, so a
> like-for-like meaningful comparison uses PFR **off+def+ST** snaps: real 8+ 62.3% / 12+ 47.5% against Mu
> 40.5% / 34.6% (pooled) — Mu rookies get **fewer** meaningful snaps, not more. The off+def-only tables
> in the original M-5053 body (starting with its "mostly definitional / meaningful at parity" headline)
> are not like-for-like for that reason and are kept only as the historical report.

**Reproduce**

```bash
.venv/bin/python -m tools.a7_snap_baseline
# plain python3 works too: without psycopg the script falls back to docker exec madden-db psql
# options: --db madden_tune_fatwindc --seasons 2015-2025 --mu-seasons 2027,2028
#          --history-cache data/history/.cache --targets data/tuning/decision_targets.json
#          --refresh (re-download snap files) --no-download --skip-mu --json PATH --md PATH
```

The script downloads `https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_<season>.csv`
into `data/history/.cache/nflverse_snap_counts_<season>.csv` when missing (the same `NFLVERSE` + cache
pattern `engines/tuning/targets.py` / `engines/tuning/decision_targets.py` use), rebuilds the real A7 cohort
and both game definitions, reads Mu read-only with the builder-240 companion definitions, and prints every
table below. The cache files are git-ignored (`data/history/.cache/`).

---

## Headline answer

**The A7 12+ games gap is mostly definitional/baseline, not Mu using backups more.** It does **not** survive
once real appearances and meaningful usage are measured with PFR snap counts:

1. **The existing real A7 baseline undercounts games appeared in.** `decision_targets.json` reads
   `stats_player_reg_<season>.games` (n=2,326: median 9, 8+ 55.8%, 12+ 36.4%). That field is nflfastR's
   stat-week count, not games appeared in: it is **lower than PFR games appeared in for 1,349 of 2,326
   drafted skill rookies (58.0%)**, equal for 976, higher for 1 (excluding K/P: 1,348 lower / 934 equal / 1
   higher of 2,283). By **PFR snap-count games** (distinct regular-season games with any snap) the same
   cohort is **median 13, 8+ 69.1%, 12+ 54.4%, 16+ 28.5%** — against Mu pooled median 13, 8+ 60.8%,
   12+ 52.1%, 16+ 39.0% (Mu 2027 class: 13 / 63.5% / 55.0% / 39.5%). On the A7 statistic, the 12+ gap falls
   from **+15.7 points to −2.3 points** (2027: +0.6 points), and on 8+ Mu is **below** real by 8.4 points.
2. **Meaningful usage closes the gap too.** Real rookies play meaningful games — a game with at least 10
   offensive+defensive snaps — at **8+ 45.8%, 12+ 31.9%, mean 7.10**. Mu's builder-240 companion
   (`downs_played >= 10`) reads 2027 **42.5% / 36.5% / 6.81**, pooled 2027–2028 **40.5% / 34.6% / 6.51**:
   meaningful 8+ is **−5.3 points** against real, meaningful 12+ **+2.7 points** (+4.6 for the 2027 class;
   real team-snap-share ≥15%, ~10 of ~66 side snaps, reads 45.7% / 32.2%). The 10-snap and 10-down
   thresholds sit on the same scale: real per-player-game offense+defense snaps p25/median/p75 = 5/22/43
   (mean 26.2) vs Mu per-game downs 6/18/36 (mean 22.8); team side snaps average 66.3 (offense) / 66.0
   (defense) a team-game, so 10 snaps ≈ 15%.
3. **Token appearances are real too.** Among real 12+ snap-game rookies (n=1,265), **14.8% have under 100
   offensive+defensive snaps all season**; Mu has 12+ games under 100 downs for **16.3%** pooled / **17.3%**
   in 2027. Special teams are separate and substantial: 7.1 ST snaps/game on average, 3,848 ST-only
   player-games across 759 rookies. Both leagues count low-usage and special-teams appearances as "games".
4. **What genuinely remains differs in shape and round mix, not in the headline rate.** Mu still piles up
   at 16–17 games (39.0% vs 28.5% real) and is thin at 8–15 (8–11: 8.7% vs 14.7%; 12–15: 13.1% vs 25.8%).
   The small overall meaningful 12+ gap (+2.7 points) hides a round shift: Mu's R1–2 meaningful 12+ is
   **−19.4 points below real** (48.0% vs 67.4%) while R4–7 is **+12.7 points above real** (28.3% vs 15.6%),
   a +7.8-point weighted day-3 contribution offset by −5.0 points from R1–2. So there is a real residual
   day-3 meaningful-usage excess, but it is not the A7 headline failure, and Mu's early-round rookies play
   fewer meaningful games than real early-rounders.

**Premise check for `A7_ROOKIE_USAGE_PLAN.md`:** the plan's premise that Mu's day-3/defensive rookies play
too many year-1 *games* compared with real is mostly a comparison to the wrong real field (stat-weeks, not
appearances). The plan's base-rate failure on A7 is therefore not a clean Mu defect; the defensible residual
is the round shift in meaningful usage and Mu's 16+ pile-up. No plan edit is made here (per HANDOFF); this
report is the evidence for JR's decision.

---

## Method

**Real cohort (n=2,326).** Same definition as `engines/tuning/decision_targets.py` `rookie_usage` and
`decision_compare` A7: drafted picks from `nflverse_draft_picks.csv` with a linked `gsis_id`, draft season
2015–2025, position group from the pick or `players.csv` (QB, RB, WR, TE, DL, LB, DB, K, P), linemen and
unknown positions excluded, round 1–7 (all skill picks in the window qualify; 7 unlinked rows have no
`gsis_id`, giving the exact n=2,326 baseline). PFR id from `players.csv` (`pfr_id`) or the pick's
`pfr_player_id`; all 2,326 link. Games appeared in come from `nflverse_snap_counts_<season>.csv`, regular
season rows with at least one snap (`offense_snaps + defense_snaps + st_snaps > 0`), counting distinct
`game_id`s. `stats_player_reg_<season>.csv` `games` (max across rows per player) is kept as the existing A7
source and matches `decision_targets.json` exactly (n=2,326, median 9, 8+ 0.558, 12+ 0.364).

**Real snaps.** `offense_snaps + defense_snaps` is the primary usage count; `st_snaps` is reported
separately. Total incl ST is a sensitivity. A **meaningful game** is one with offense+defense snaps ≥ 10
(primary: mirrors the builder-240 Mu companion's `downs_played >= 10`; the per-game distributions above are
on the same scale). Also reported: a share-of-team-side-snaps definition, primary **≥ 15%** (because team
offense/defense snaps per team-game average 66.3/66.0, 15% ≈ 10 snaps), with **≥ 10%** as a looser
sensitivity; snaps ≥ 15; total snap incl ST ≥ 10. `offense_pct + defense_pct` from PFR is the share of the
team's offensive/defensive snaps in that game. Shares of 8+/12+ meaningful games divide by the whole cohort
(zero-game rookies count as 0, matching the companion). Mean snaps/game is over rookies with at least one
snap game.

**Mu side (read-only).** Same cohort as `decision_compare.py`: linked `draft_prospects` picks with a round
1–7 and a Madden skill position (OL excluded) for classes 2027 and 2028; 2027 n=200, 2028 n=190, pooled
n=390. Games = `COALESCE(season_stat_general.games_played, player_stats distinct games, 0)`; downs =
`season_stat_general.downs_played` (fallback per-game sum); meaningful games = completed regular-season
`game_stat_general` rows with `downs_played >= 10`; mean downs/game = season downs / games over rookies with
games. Snapshots reproduce builder-240's M-5047 numbers exactly (2027 42.5% / 36.5% / 6.81; pooled 40.5% /
34.6% / 6.51; 12+ <100 downs 17.3% / 16.3%).

---

## Reproduced tables

### Real cohort and snap coverage

Drafted skill picks 2015–2025: **n=2326** (linked pfr ids 2326); PFR snap rows missing for **295** (all with A7 games 0: True); stat games >0 but no snap rows: 0; stat games 0 but snap rows present (special-teams/no-stat games): 70; all-zero snap rows ignored: 9.

Games field vs games appeared in: `stats_player_reg.games` < PFR snap games for **1349**, equal for 976, higher for 1. Excluding K/P (n=2283): lower 1348, equal 934, higher 1.

### Two real game definitions

| cohort | n | median | mean | 0g | 8+ | 12+ | 16+ |
|---|---|---|---|---|---|---|---|
| A7 stats_player_reg games | 2326 | 9 | 8.28 | 365 (15.7%) | 55.8% | 36.4% | 13.0% |
| PFR snap-count games (any snap) | 2326 | 13 | 10.40 | 295 (12.7%) | 69.1% | 54.4% | 28.5% |
| A7 stat games, no K/P | 2283 | 9 | 8.15 | 363 (15.9%) | 55.0% | 35.3% | 11.8% |
| PFR snap games, no K/P | 2283 | 12 | 10.31 | 293 (12.8%) | 68.6% | 53.7% | 27.6% |

`decision_targets.json` rookie_usage check: target n=2326, median=13.0, 8+=69.1%, 12+=54.4% (source pfr_snap_counts) — recomputed A7 pfr_snap_counts baseline matches: **True**.

### Real usage metrics (PFR snaps)

Snap-played rookies (n=2031): offense+defense snaps per game mean **24.0**, median **20.8**; special teams mean **7.1**/game; total incl ST mean 31.1/game. Team snaps per team-game: offense mean 66.3 (median 66), defense mean 66.0.
Per player-game snaps (all cohort player-games): offense+defense p25=5, median=22, p75=43, mean=26.2; total incl ST p25=17, median=29, mean=33.6; ST p25=0, median=6.
Season offense+defense snaps: median 179 (all), 241 (snap-played).

| definition | 8+ n | 8+ share | 12+ n | 12+ share | mean meaningful games |
|---|---|---|---|---|---|
| off+def snaps >= 10 (primary, mirrors 10 downs) | 1065 | 45.8% | 743 | 31.9% | 7.10 |
| team side snap share >= 15% (~10 of 66) | 1062 | 45.7% | 750 | 32.2% | 7.11 |
| team side snap share >= 10% (loose) | 1155 | 49.7% | 823 | 35.4% | 7.67 |
| off+def snaps >= 15 | 928 | 39.9% | 633 | 27.2% | 6.26 |
| total snaps incl ST >= 10 | 1448 | 62.3% | 1105 | 47.5% | 9.38 |
| off+def snaps >= 10, no K/P | 1065 | 46.6% | 743 | 32.5% | 7.24 |

12+ snap-game rookies (n=1265): <100 offense+defense snaps **187 (14.8%)**; <100 including ST 6 (0.5%). 12+ stat-game rookies (n=846): <100 off+def snaps 7.6%.
Special teams: 3848 ST-only player-games (759 players with at least one); 187 12+ snap-game rookies have <100 off+def snaps and 187 of them have ST snaps.

### Real baseline by position group

| group | n (mix) | stat med | snap med | snap 8+ | snap 12+ | mg10 8+ | mg10 12+ | med off+def/g | 12+ & <100 off+def |
|---|---|---|---|---|---|---|---|---|---|
| QB | 126 (5.4%) | 3 | 3 | 33.3% | 23.8% | 29.4% | 21.4% | 55.8 | 0.0% |
| RB | 244 (10.5%) | 10 | 12 | 71.3% | 55.7% | 40.2% | 27.9% | 13.3 | 16.9% |
| WR | 355 (15.3%) | 10 | 13 | 71.5% | 54.4% | 52.4% | 35.8% | 23.8 | 9.3% |
| TE | 160 (6.9%) | 7.5 | 12.5 | 68.1% | 55.6% | 55.6% | 39.4% | 23.2 | 4.5% |
| DL | 496 (21.3%) | 8 | 12 | 66.7% | 50.8% | 55.8% | 41.3% | 20.6 | 2.4% |
| LB | 326 (14.0%) | 9 | 14 | 74.2% | 62.3% | 42.6% | 27.9% | 15.4 | 24.6% |
| DB | 576 (24.8%) | 9 | 13 | 72.0% | 55.9% | 41.5% | 28.1% | 24.2 | 14.3% |
| K | 21 (0.9%) | 16 | 16 | 95.2% | 90.5% | 0.0% | 0.0% | 0 | 100.0% |
| P | 22 (0.9%) | 16 | 16 | 95.5% | 95.5% | 0.0% | 0.0% | 0 | 100.0% |

K/P take only special-teams snaps (`offense_snaps + defense_snaps = 0`), so their meaningful (off+def) count is 0 by construction and their "12+ & <100 off+def" cell is 100.0%. The no-K/P row in the metrics table removes them; Mu's draft classes contain no K/P.

### Real baseline by draft round

| round | n | stat med | stat 12+ | snap med | snap 8+ | snap 12+ | mg10 8+ | mg10 12+ | med off+def/g | 12+ & <100 off+def |
|---|---|---|---|---|---|---|---|---|---|---|
| R1 | 279 | 14 | 71.3% | 15 | 88.5% | 78.5% | 85.7% | 73.1% | 45.9 | 0.0% |
| R2 | 292 | 13 | 62.3% | 15 | 89.0% | 74.3% | 80.8% | 62.0% | 34.2 | 1.4% |
| R3 | 350 | 10.5 | 43.7% | 14 | 80.0% | 64.6% | 57.7% | 39.7% | 24.4 | 8.4% |
| R4 | 339 | 10 | 35.1% | 14 | 74.9% | 60.2% | 48.4% | 29.5% | 18.8 | 15.7% |
| R5 | 359 | 7 | 26.2% | 11 | 66.3% | 48.7% | 31.5% | 19.2% | 13.7 | 24.0% |
| R6 | 367 | 4 | 16.6% | 8 | 52.6% | 36.8% | 20.7% | 8.4% | 8.9 | 41.5% |
| R7 | 340 | 2 | 11.2% | 4.5 | 40.0% | 26.2% | 10.3% | 5.6% | 7.5 | 39.3% |
| R1-2 | 571 | 14 | 66.7% | 15 | 88.8% | 76.4% | 83.2% | 67.4% | 39.8 | 0.7% |
| R3 | 350 | 10.5 | 43.7% | 14 | 80.0% | 64.6% | 57.7% | 39.7% | 24.4 | 8.4% |
| R4-7 | 1405 | 6 | 22.2% | 10 | 58.4% | 42.9% | 27.6% | 15.6% | 12.4 | 27.4% |

### Mu A7 cohort (read-only, madden_tune_fatwindc)

| cohort | n | median games | mean | 0g | 8+ | 12+ | 16+ | med downs | mean mg(>=10) | mg 8+ | mg 12+ | mean downs/g.c | 12+ <100 downs | per-game downs p25/med/p75/mean |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Mu 2027 | 200 | 13 | 10.51 | 17 (8.5%) | 63.5% | 55.0% | 39.5% | 99 | 6.81 | 42.5% | 36.5% | 18.22 | 17.3% | 6/18.5/35/22.8 |
| Mu 2028 | 190 | 11 | 9.64 | 25 (13.2%) | 57.9% | 48.9% | 38.4% | 79 | 6.18 | 38.4% | 32.6% | 18.31 | 15.1% | 6/18/36/22.7 |
| Mu pooled | 390 | 13 | 10.08 | 42 (10.8%) | 60.8% | 52.1% | 39.0% | 94.5 | 6.51 | 40.5% | 34.6% | 18.26 | 16.3% | 6/18/36/22.8 |

### Mu A7 cohort by draft round (pooled)

| round | n | median games | games 8+ | games 12+ | mg10 8+ | mg10 12+ | 12+ <100 downs |
|---|---|---|---|---|---|---|---|
| R1 | 49 | 16 | 85.7% | 77.6% | 65.3% | 53.1% | 15.8% |
| R2 | 51 | 16 | 72.5% | 64.7% | 47.1% | 43.1% | 12.1% |
| R3 | 50 | 13 | 70.0% | 58.0% | 44.0% | 38.0% | 20.7% |
| R4 | 55 | 12 | 58.2% | 50.9% | 38.2% | 32.7% | 17.9% |
| R5 | 54 | 10.5 | 57.4% | 42.6% | 35.2% | 29.6% | 13.0% |
| R6 | 63 | 11 | 54.0% | 47.6% | 39.7% | 31.7% | 13.3% |
| R7 | 68 | 3 | 38.2% | 32.4% | 22.1% | 20.6% | 22.7% |
| R1-2 | 100 | 16 | 79.0% | 71.0% | 56.0% | 48.0% | 14.1% |
| R3 | 50 | 13 | 70.0% | 58.0% | 44.0% | 38.0% | 20.7% |
| R4-7 | 240 | 8 | 51.2% | 42.9% | 33.3% | 28.3% | 16.5% |

### Side by side: does the gap survive?

| metric | Real 2015-2025 | Mu 2027 | Mu 2028 | Mu pooled | Mu pooled - real |
|---|---|---|---|---|---|
| A7 stat games 12+ | 36.4% | 55.0% | 48.9% | 52.1% | +15.7 pts |
| PFR snap games 12+ | 54.4% | 55.0% | 48.9% | 52.1% | -2.3 pts |
| PFR snap games 8+ | 69.1% | 63.5% | 57.9% | 60.8% | -8.4 pts |
| median games (snap vs Mu) | 13 | 13 | 11 | 13 | — |
| PFR snap games 16+ | 28.5% | 39.5% | 38.4% | 39.0% | +10.4 pts |
| meaningful (>=10) 8+ | 45.8% | 42.5% | 38.4% | 40.5% | -5.3 pts |
| meaningful (>=10) 12+ | 31.9% | 36.5% | 32.6% | 34.6% | +2.7 pts |
| mean meaningful games | 7.10 | 6.81 | 6.18 | 6.51 | — |
| share >=15% meaningful 8+/12+ | 45.7% / 32.2% | — | — | — | — |
| mean snaps/downs per game | 24.00 | 18.22 | 18.31 | 18.26 | — |
| 12+ games, <100 snaps/downs | 14.8% | 17.3% | 15.1% | 16.3% | +1.5 pts |

### Round-band decomposition of the meaningful (>=10) 12+ gap

| round band | Mu weight | Mu mg10 12+ | Real mg10 12+ | weighted contribution | share of total gap |
|---|---|---|---|---|---|
| R1-2 | 25.6% | 48.0% | 67.4% | -5.0 pts | -186.4% |
| R3 | 12.8% | 38.0% | 39.7% | -0.2 pts | -8.2% |
| R4-7 | 61.5% | 28.3% | 15.6% | +7.8 pts | 293.5% |
Total meaningful 12+ gap: Mu 34.6% - real 31.9% = +2.7 pts (old A7 12+ gap: +15.7 pts).

---

## Caveats and interpretation

- **What `stats_player_reg.games` is.** It matches the existing `decision_targets.json` baseline (n=2,326,
  median 9, 8+ 55.8%, 12+ 36.4%) exactly, so this is the field A7 has always been scored against. It is
  nflfastR's count of weeks with a player-stat row, not every game a player took a snap: e.g. DeVante Parker
  2015 has 10 weekly rows in nflverse `stats_player_week_2015.csv` and `stats_player_reg_2015.csv` `games=10`,
  while PFR snap counts show 14 games; Trae Waynes 2015 is 10 vs 15, Arik Armstead 10 vs 16. Across the
  cohort it is lower than PFR snap games for 58% of rookies and never higher except one player. The game
  the player was on the field but recorded no stat (and special-teams snaps) is missing from the A7
  baseline's definition. PFR snap games (any snap) is the like-for-like "games appeared in" definition.
- **What Madden `downs_played` counts vs PFR snaps.** Madden 27's `game_stat_general.downs_played` has no
  public field definition; the builder-239/240 evidence is that every regular-season per-game row has >0
  downs, backup-band rookies have median 15.6 downs/game, and its per-game distribution (p25/median/p75 =
  6/18/36, mean 22.8) is close to PFR offense+defense snaps (5/22/43, mean 26.2), so `downs_played` is on
  the offensive/defensive snap scale. It may include special-teams downs; if so, comparing Mu's `>=10`
  downs with PFR offense+defense `>=10` is the conservative choice: including real special teams
  (`total snaps >= 10`) raises real meaningful 8+/12+ to 62.3% / 47.5% and makes Mu look lower, not higher.
  Conversely PFR's `offense_pct + defense_pct` share has no Mu analogue because Madden stores no team
  side-snap denominator; the share-of-team-snaps baseline is real-only.
- **Coverage.** All 11 PFR snap-count files for 2015–2025 are present in the cache (regular-season rows
  only; `game_type == REG`). Of 2,326 drafted skill rookies, 2,031 have snap rows; all 295 without rows
  have A7 `stats_player_reg` games = 0, and there are no players with stat games >0 and no snap rows. 70
  rookies with stat games 0 have snap rows (special-teams-only/no-stat appearances); 9 all-zero snap rows
  were ignored. PFR snap counts start in 2012, so 2015–2025 is fully covered. The 2025 file is the latest
  available and has the same regular-season row volume as 2024 (25,396 REG rows).
- **Token/special-teams appearances.** 12+ snap-game rookies with <100 offense+defense snaps are 14.8% in
  real and 16.3% in Mu (12+ games under 100 season downs); with special teams included only 0.5% of real
  12+ game rookies are under 100 total snaps. Special teams average 7.1 snaps/game; 3,848 ST-only
  player-games exist across 759 rookies. Counting any appearance as a game is therefore not peculiar to
  Mu, and the meaningful-game view is the one that separates token roles in both.
- **Sample and scope.** One real window (2015–2025, n=2,326) and one Mu franchise (CAREER-TUNE-FATWINDC
  2026–2028, drafted skill classes 2027 n=200 and 2028 n=190, pooled n=390); no no-overlay control and no
  independent Mu window. Real K/P are excluded from meaningful rates (no offensive/defensive snaps) and
  shown separately; no-K/P sensitivity is in the tables. This is a baseline/report only: no gate
  definition, threshold, engine, tuning constant or `frozen.json` row changed.

**Provenance:** builder-241 (`deepseek-v4.1-flash`), 2026-12-15, HANDOFF M-5053. Script
`tools/a7_snap_baseline.py`; cached data `data/history/.cache/nflverse_snap_counts_2015..2025.csv`
(git-ignored); read-only database `madden_tune_fatwindc`; `frozen.json` untouched (`a08fda1a…`); no PC,
Madden, MMC or EA; `docs/not_started/A7_ROOKIE_USAGE_PLAN.md` not edited.
