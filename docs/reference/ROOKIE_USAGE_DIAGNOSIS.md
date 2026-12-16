# A7 Rookie Usage Diagnosis — 2026–2028 FATWINDOW window

**Status: REPORT ONLY** (HANDOFF M-5033, `builder-239`, 2026-12-15; `deepseek-v4.1-flash`). No tuning
constant, engine, migration or `frozen.json` change. Offline: read-only queries on the PC-1 Postgres
scratch database `madden_tune_fatwindc` (2026–2028 loaded; 2027 and 2028 complete 285-game seasons), no PC,
Madden, MMC or EA access. `frozen.json` sha256 remained `a08fda1a…` (2,530 constants, 15 freezes).

> **Update 2026-12-15 (M-5064):** the A7 real baseline has been corrected to PFR snap-count games appeared
> in — n=2,326, median 13, 8+ 69.1%, 12+ 54.4% (`docs/reference/A7_SNAP_BASELINE.md`). The 9 / 55.8% /
> 36.4% baseline from `stats_player_reg.games` quoted in this report is the superseded stat-week count, so
> the +15.7-point 12+ gap is definitional; this report is kept as the historical M-5033 diagnosis.

**Reproduce**

```bash
.venv/bin/python -m tools.rookie_usage_diagnosis
# plain python3 works too: without psycopg the script falls back to docker exec madden-db psql
# options: --db madden_tune_fatwindc --seasons 2027,2028 --targets data/tuning/decision_targets.json
#          --history-cache data/history/.cache --json PATH --md PATH
```

The script reproduces the A7 numbers exactly as `engines/tuning/decision_compare.py` reads them
(`read_draft_rows` + `rookie_usage`), rebuilds the real 2015–2025 baseline from the cached nflverse CSVs
that `engines/tuning/decision_targets.py` uses, and prints every table below. It opens the DB read-only
(`default_transaction_read_only=on`; SELECT-only on the docker fallback) and writes nothing to it.

**Headline.** A7 fails because Mu's day-3, defensive and tight-end rookies are kept on the active roster and
play nearly every week as **backups/deep chart bodies** (`games_played` counts any appearance, including
special-teams/rotational snaps), not because rookies are seated too high or depth charts rotate. The gate's
named suspects are dead ends here: `development_opportunity` is **off** in this database and
`depth_chart_engine` has no `close_score_window`. The +15.7-point `12+` gap is 81% a day-3 problem
(R4–7 contributes +12.7 points: Mu 42.9% vs real 22.2% playing 12+ games), and only 29/390 rookies (7.4%)
start 8+ weeks. A backup-band rookie has a median **16 games** (76.1% play 12+) on only **15.6 downs/game**.

## 1. Reproduce A7

| class | n | median | mean | 0g | 8+ | 12+ | 16+ | med downs |
|---|---|---|---|---|---|---|---|---|
| 2027 | 200 | 13 | 10.51 | 17 (8.5%) | 63.5% (127) | 55.0% (110) | 39.5% | 99 |
| 2028 | 190 | 11 | 9.64 | 25 (13.2%) | 57.9% (110) | 48.9% (93) | 38.4% | 79 |
| pooled | 390 | 13 | 10.09 | 42 (10.8%) | 60.8% (237) | 52.1% (203) | 39.0% | 94.5 |
| Real 2015–2025 | 2326 | 9 | 8.28 | 15.7% | 55.8% | 36.4% | 13.0% | — |

Real baseline recomputed from `data/history/.cache`: n=2326, median 9, 8+ 55.8%, 12+ 36.4%; it matches
`data/tuning/decision_targets.json` exactly. Mu cohort: 489 drafted picks with a round/actual pick 1–7, 390
skill players after excluding OL/unknown positions. All 348 positive-game rows come from
`season_stat_general.games_played` (no `player_stats` fallback used); 42 skill rookies score 0.

### Games distribution

| games | Mu pooled n (%) | Real n (%) |
|---|---|---|
| 0 | 42 (10.8%) | 365 (15.7%) |
| 1–7 | 111 (28.5%) | 664 (28.5%) |
| 8–11 | 34 (8.7%) | 451 (19.4%) |
| 12–15 | 51 (13.1%) | 543 (23.3%) |
| 16–17 | 152 (39.0%) | 303 (13.0%) |

The shape is not a shift of the real distribution: Mu piles up at **16–17 games** (39.0% vs 13.0% real)
and is thin at 8–15. Conditional on playing at least one game, R1–2 median is 16 (real 14), R3 15.5 (11),
R4–7 11 (8).

## 2. Decomposition

### By position group

| group | Mu n (mix) | Mu med | Mu 8+ | Mu 12+ | Mu med downs | Real n (mix) | Real med | Real 8+ | Real 12+ |
|---|---|---|---|---|---|---|---|---|---|
| QB | 33 (8.5%) | 4 | 42.4% | 27.3% | 10 | 126 (5.4%) | 3 | 31.7% | 23.8% |
| RB | 45 (11.5%) | 4 | 37.8% | 31.1% | 31 | 244 (10.5%) | 10 | 62.3% | 45.5% |
| WR | 78 (20.0%) | 5.5 | 42.3% | 37.2% | 16.5 | 355 (15.3%) | 10 | 62.5% | 43.9% |
| TE | 23 (5.9%) | 17 | 82.6% | 78.3% | 533 | 160 (6.9%) | 7.5 | 50.0% | 33.1% |
| DL | 94 (24.1%) | 14 | 69.1% | 56.4% | 91.5 | 496 (21.3%) | 8 | 52.4% | 32.9% |
| LB | 51 (13.1%) | 16 | 76.5% | 74.5% | 411 | 326 (14.0%) | 9 | 55.8% | 33.4% |
| DB | 66 (16.9%) | 15.5 | 75.8% | 63.6% | 249.5 | 576 (24.8%) | 9 | 55.6% | 31.9% |
| K | 0 | — | — | — | — | 21 (0.9%) | 16 | 95.2% | 90.5% |
| P | 0 | — | — | — | — | 22 (0.9%) | 16 | 95.5% | 95.5% |

Mu's drafted classes contain no K or P. Real no-K/P sensitivity: n=2283, median 9, 8+ 55.0%, 12+ 35.3%.
The pooled Mu-vs-real gap is not uniform across positions: TE/LB/DB/DL rookies play far more than real
(medians 17/16/15.5/14 vs 7.5/9/9/8), while Mu WR/RB/QB play fewer games than real (medians 5.5/4/4 vs
10/10/3). Real 12+ rates are 32–46% across groups; Mu's are 56–78% for the defensive/TE groups.

### By draft round

| round | Mu n | Mu med | Mu 8+ | Mu 12+ | Mu 16+ | Mu med downs | Mu med OVR | Real n | Real med | Real 8+ | Real 12+ | Real 16+ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| R1 | 49 | 16 | 85.7% | 77.6% | 59.2% | 227 | 75 | 279 | 14 | 87.5% | 71.3% | 34.8% |
| R2 | 51 | 16 | 72.5% | 64.7% | 51.0% | 152 | 72 | 292 | 13 | 81.5% | 62.3% | 20.5% |
| R3 | 50 | 13 | 70.0% | 58.0% | 44.0% | 95.5 | 70 | 350 | 10.5 | 66.9% | 43.7% | 12.6% |
| R4 | 55 | 12 | 58.2% | 50.9% | 30.9% | 69 | 68 | 339 | 10 | 62.2% | 35.1% | 13.6% |
| R5 | 54 | 10.5 | 57.4% | 42.6% | 35.2% | 88 | 67 | 359 | 7 | 47.9% | 26.2% | 6.1% |
| R6 | 63 | 11 | 54.0% | 47.6% | 39.7% | 81 | 67 | 367 | 4 | 32.7% | 16.6% | 4.9% |
| R7 | 68 | 3 | 38.2% | 32.4% | 20.6% | 40.5 | 65 | 340 | 2 | 22.9% | 11.2% | 4.7% |
| R1–2 | 100 | 16 | 79.0% | 71.0% | 55.0% | 200 | 73 | 571 | 14 | 84.4% | 66.7% | 27.5% |
| R3 | 50 | 13 | 70.0% | 58.0% | 44.0% | 95.5 | 70 | 350 | 10.5 | 66.9% | 43.7% | 12.6% |
| R4–7 | 240 | 8 | 51.2% | 42.9% | 31.2% | 64 | 67 | 1405 | 6 | 41.4% | 22.2% | 7.3% |

The R1–2 8+/12+ rates are close to real (8+ actually lower on Mu because 10 R1–2 players are off-chart;
12+ 71.0% vs 66.7%). The tail diverges from R3 down, and especially in R4–6 (medians 10.5–12 vs 4–10).
UDFAs are **not** in the A7 cohort; an undrafted first-year look (not the gate) has n=204, median 2.5 games,
34.3% zero games, so UDFAs are not the excess.

### Decomposition of the 12+ gap

| round band | Mu weight | Mu 12+ rate | Real 12+ rate | weighted contribution | share of total gap |
|---|---|---|---|---|---|
| R1–2 | 25.6% | 71.0% | 66.7% | +1.1 pts | 7.0% |
| R3 | 12.8% | 58.0% | 43.7% | +1.8 pts | 11.7% |
| R4–7 | 61.5% | 42.9% | 22.2% | +12.7 pts | 81.3% |

Total 12+ gap: Mu 52.1% − real 36.4% = **+15.7 points**, with 81% of it from rounds 4–7.

Standardisation (apply real rates to Mu's own cohort mix):

| standardisation | expected Mu 12+ |
|---|---|
| real group 12+ rates, Mu group mix | 35.7% |
| real round-band 12+ rates, Mu round-band mix | 36.4% |
| real group × round-band rates, Mu mix | 34.9% |
| Mu actual 12+ | 52.1% |
| Real actual 12+ | 36.4% |

The cohort/position mix explains almost none of the gap; the same position/round plays 12+ far more often
in Mu.

### By OVR (Mu only; real nflverse has no OVR)

| OVR band | n | median games | 8+ | 12+ | med downs | med games started |
|---|---|---|---|---|---|---|
| <65 | 54 | 3 | 33.3% | 25.9% | 25.5 | 0 |
| 65–69 | 178 | 6 | 47.8% | 36.0% | 31 | 0 |
| 70–74 | 97 | 16 | 77.3% | 70.1% | 153 | 0 |
| 75–79 | 51 | 17 | 96.1% | 92.2% | 614 | 1 |
| 80+ | 10 | 17 | 100.0% | 100.0% | 732.5 | 8.5 |

Spearman rank correlation across Mu skill rookies: OVR vs games **0.50**, OVR vs downs **0.49**. OVR is the
strongest within-Mu predictor of usage (not age/experience, which the depth chart does not read).

### By depth-chart slot (MU_COACH charts, regular-season weeks 1–18)

Band uses the player's own-position base slot and that slot's starter count (WR 3, CB 2, DT 2 in a 4-3 /
1 in a 3-4, MLB 1 in a 4-3 / 2 in a 3-4; default 4-3 when no DC scheme matched). No JR chart rows exist;
all 32 teams have MU_COACH charts each week.

| band | n | share | med games | mean | 8+ | 12+ | 16+ | med downs | downs/game med | med starts | med starter wks |
|---|---|---|---|---|---|---|---|---|---|---|---|
| starter | 29 | 7.4% | 17 | 16.2 | 100.0% | 100.0% | 75.9% | 766 | 45.1 | 14 | 17 |
| backup | 159 | 40.8% | 16 | 13.3 | 82.4% | 76.1% | 58.5% | 239 | 15.6 | 0 | 0 |
| deep | 111 | 28.5% | 9 | 9.2 | 59.5% | 40.5% | 27.9% | 47 | 5.1 | 0 | 0 |
| unlisted | 91 | 23.3% | 3 | 3.5 | 12.1% | 8.8% | 6.6% | 10 | 3.9 | 0 | 0 |

- Only **29/390 (7.4%)** rookies start 8+ weeks at their own slot; 43/390 start 8+ weeks in any base slot.
  **208/237 (87.8%)** of rookies with 8+ games did **not** start 8 weeks at their own slot.
- The backup band is the engine of the failure: 40.8% of the class, median 16 games, 76.1% play 12+, but
  only 15.6 downs/game (median). Deep-band bodies play 9 games / 5.1 downs per game.
- By group × band (median games/downs): the same backup band is heavy on defense and TE — TE 12 backups
  at 17 games / 675 downs, LB 30 backups at 17 / 418, DB 22 backups at 17 / 624, DL 49 backups at 16 / 185
  — while WR backups (14) play 15 / 220 and many WR deep/unlisted are 1–7 games.

**Seated too high?** Rookie OVR versus the week-1 depth-1 chart leader at the same slot:

| band | n | median OVR | median OVR gap to depth-1 leader | share above leader |
|---|---|---|---|---|
| starter | 29 | 77 | 0 | 3.4% |
| backup | 159 | 70 | −11 | 2.5% |
| deep | 111 | 68 | −14 | 0.0% |
| unlisted | 91 | 66 | −20 | 0.0% |

Rookies are seated by merit, behind higher-OVR veterans; they are not pushed above incumbents.

**Situational slots** (depth-1 in 3DRB/PWHB/GAD/SLWR/NT/RLE/RRE/RDT/SUBLB/SLCB/KOS/KR/PR):

| group | n | median games | 8+ | 12+ | med downs |
|---|---|---|---|---|---|
| nonstarter with a situational-starter week | 18 | 17 | 94.4% | 77.8% | 215 |
| nonstarter with no situational-starter week | 343 | 10 | 55.7% | 46.6% | 66 |

Situational depth-1 slot-weeks: PR=240, KR=187, GAD=83, NT=20, PWHB=8, SUBLB=7, RDT=3. The 18 return/role
specialists are mostly returners (KR/PR/GAD); the other 343 nonstarters still show the same 10-game
median and 46.6% at 12+, so returns explain only a small corner of the excess.

**Depth-chart rotation.** Base-slot starter sets changed in 981/23,936 team-slot-week transitions
(**4.1%**); average distinct starters per team-slot-season **1.59**; rookie own-depth changes
274/6,160 player-week transitions (**4.4%**). Charts are essentially static week to week. Charted vs
dressed per team-week: median **63 charted** players vs **50** with a `game_stat_general` row (mean 62.3 vs
49.5 across 1,088 team-weeks) — every healthy charted body dresses/rotates in over the season.

### Availability vs snaps

| games band | n | median downs | median downs/game | median starts |
|---|---|---|---|---|
| 0 | 42 | 0 | 0 | 0 |
| 1–7 | 111 | 11 | 3.2 | 0 |
| 8–11 | 34 | 48.5 | 5.1 | 0 |
| 12–15 | 51 | 106 | 7.6 | 0 |
| 16–17 | 152 | 443 | 26.4 | 0 |

Every regular-season `game_stat_general` row has >0 downs: 0 zero-down weeks of 53,877 player-weeks.
`games_played` is therefore an **appearance count** (any snap, including special teams/rotation), not a
snap or starter count. Among the 203 rookies with 12+ games, 33 (16.3%) have **under 100 downs all
season**. Across all skill rookies the down distribution is median 94.5, p75 637, max 1,200.

Two source caveats: 41 skill rookies with 1–3 `games_played` have no regular-season `game_stat_general`
row (likely preseason/roster-bubble appearances or per-game-table gaps; flagged for verification, they are
all below 8 games and do not drive the 8+/12+ gates), and 9 rookies with 8+ games differ by one week from
the per-game table (e.g. 15 vs 14). These affect the 0-game share more than the gate.

### Injuries

| cohort | n | median games | 8+ | 12+ | med downs |
|---|---|---|---|---|---|
| with an injury-report row | 33 | 14 | 75.8% | 69.7% | 236 |
| no injury-report row | 357 | 12 | 59.4% | 50.4% | 87 |

Of 187 skill rookies with fewer than 12 games, only 10 have any injury-report row; of the 33 injured skill
rookies, 9 played 16+ games. Injuries attach to players who were already playing (selection), not to the
missing-game rookies, and are not what lifts the cohort.

## 3. Named suspects

- **`depth_chart_engine.close_score_window` does not exist.** `engines/depth_chart_engine.py` has no
  `close_score_window` symbol (grep: false); `close_score_window` lives only in
  `engines/personality_coaching.py` (`CoachingConfig`, the `development_opportunity` feature, also read by
  `agent_loops/coach.py`, `league_office_personality.py`, `tuning_ledger.py`). `staff_depth_chart` is a
  pure best-first OVR/archetype/scheme-fit ranking with `COACH_TRUST_SCALE = 0` and no age/experience or
  rotation logic.
- **`development_opportunity` is off in `madden_tune_fatwindc`.** `personality_feature_modes` has 0 rows,
  as do `personality_feature_mode_changes`, `personality_feature_clearances` and
  `personality_shadow_summaries`; `league_office_runs` has 0 rows with a `personality` summary; JR
  depth-chart rows are 0. `pipeline/league_office.py` `Deps.chart_adjustments` returns `None`, and
  `step_coach_charts` passes score adjustments only when the personality seam is active; with the feature
  off, no opportunity adjustments reach `staff_depth_chart`. `frozen.json` does carry six
  `development_opportunity.*` constants (`close_score_window=5`, `max_depth_score_shift=2`,
  `max_scheme_score_shift=2`, weights `scheme_tendency=0.2`, `team_vision=0.3`, `youth_developer=0.5`) under
  `protorunc-1`, but they are inactive clearance records in this database, not a live producer.
- **Rookies are not seated too high** (OVR gap table above: backups sit −11 OVR below the slot leader, deep
  −14; only 7.4% start 8+ weeks).
- **Charts do not rotate** (4.1% weekly starter-set churn; 1.59 distinct starters per team-slot-season;
  4.4% rookie depth changes).
- **Injuries do not explain it** (33/390 injured; injured play more games, selection; 10/187 sub-12-game
  rookies have an injury row).

## 4. Likely cause, ranked

1. **Backup/deep rookies accrue appearances every week (primary; explains the gate).** Mu charts almost
   every healthy body (`staff_depth_chart` fills depth 6 across 35 slots and puts every healthy eligible
   body on a base slot before repeating), keeps drafted day-3 rookies on the active roster (R4–7 zero-game
   share 13.3% vs real 22.4%), and Madden gives even deep charted bodies a few snaps or special-teams downs
   every week. The result: 39.0% of Mu rookies play 16–17 games vs 13.0% real; the backup band (40.8% of
   the class) has median 16 games / 15.6 downs per game, and 76.1% of it plays 12+. This is an availability
   / roster-usage pattern, not excessive starter snaps: 88% of 8+ game rookies never started 8 weeks.
   Day-3 explains 81% of the 12+ share gap.
2. **Position-specific snap allocation (pattern of cause 1).** Defensive and TE backups are the biggest
   contributors: Mu TE med 17 games/533 downs vs real 7.5; LB 16/411 vs 9; DB 15.5/249.5 vs 9; DL 14/91.5
   vs 8. Mu WR/RB/QB are lower or similar to real (5.5/4/4 vs 10/10/3), so this is not a uniform inflation
   across the class; it is how Madden uses backup DB/LB/DL/TE bodies and special teams on the full chart,
   versus backups at WR/RB/QB who mostly sit unlisted.
3. **Measurement definition and gate ambiguity (contributing; must be settled before tuning).**
   `season_stat_general.games_played` counts any appearance (all 53,877 per-game rows have >0 downs; 16.3%
   of 12+ game rookies have <100 downs all season; 33/203 have <100 downs). If A7 is meant to measure
   "rookies who play a meaningful role", games-played alone counts token/special-teams appearances. If it
   is meant literally as "games appeared in" (matching nflverse games), then cause 1 is the real gap.
4. **Ruled out:** `development_opportunity` / `close_score_window` (off / absent in depth_chart_engine);
   rookies seated too high (OVR gaps −11 to −20, 7.4% starters); depth-chart rotation (4.1%); injuries;
   UDFAs (not in A7; median 2.5 games); draft-class position/round mix (standardised 12+ expected
   ~35–36% vs Mu actual 52.1%).

**Unmeasured modifier for a proposal (not proven here).** The A4/A7 window ran under `Mu Tune` with
`Mu_FatigueRotation1` + `Mu_MuSupersimP4Final`; there is no no-overlay control in this database.
`fatrot-1` only moves `HBSubstitutionFatigueThreshold` (0.4) and `MultiplierRb` (2.3), and Mu RB usage is
below real (median 4 vs 10), so the HB overlay does not explain the defensive/TE excess; the P4-final
supersim assets do carry Sabos fatigue values for TE/WR/defense and could affect substitution frequency.
The P7-01 roster limits (pre-80/cut-65) may also keep more day-3 bodies active than a 53-man real roster.
Both are hypotheses for a controlled experiment, not findings of this database read.

## 5. Recommended next step

No constant or engine change now (report-only). For a follow-up proposal JR would need to choose one of
two directions:

1. **Clarify A7's definition first (cheapest, no engine change):** decide whether A7 should stay
   "games appeared in" (then causes 1–2 are the target) or be complemented by a **meaningful-usage** metric
   in `decision_compare` (for example games with a downs threshold, `games_started`/starter-weeks, or a
   starter-role share) so a deep backup's 5-down special-teams appearance does not score as a full game.
   The current A7 report should also label the `games_played` source caveat (41 sub-4-game skill rookies
   with no regular per-game row).
2. **If the gate stays as-is and JR wants fewer year-1 appearances for day-3/defensive/TE rookies:** a
   plan/proposal should target active-roster retention and playing-time allocation, not
   `development_opportunity`. Candidate levers to test in a plan (all require JR approval and, where a
   frozen constant moves, a new ledger version):
   - a controlled A/B season (one pack with/without `Mu_FatigueRotation1`, and if possible P4-final
     fatigue assets) to see how much of the backup-downs allocation comes from supersim fatigue
     substitution vs base Madden behavior;
   - review of in-season roster/practice-squad retention (`transactions_engine` cutdown/PS decisions and
     the p7-01 65/63 roster limits) so day-3 rookies are inactive/PS more often, as in the real baseline;
   - only after that, consider depth-chart charting/usage changes (e.g. intentional sitting of deep
     bodies), keeping `staff_depth_chart`'s merit order for starters.

## 6. Companion metric in `decision_compare` (M-5047, REPORT ONLY)

Added 2026-12-15 by `builder-240` (`deepseek-v4.1-flash`) as a **REPORT ONLY / Mu-side reference-only**
companion to A7. No gate, threshold, engine, tuning constant or `frozen.json` change; A7's existing
`median_games`, `share_8plus` and `share_12plus` rows and verdicts are byte-identical and the overall
verdict is unchanged. `frozen.json` sha256 remains `a08fda1a…`.

**Real baseline check: none exists in the cached history.** `data/history/.cache` (the CSVs
`decision_targets.py` uses) carries season box stats in `nflverse_stats_player_reg_*.csv` (`games` and
stat columns, no snaps or games started), weekly roster snapshots in `nflverse_roster_*.csv` (roster
status/week, no snaps or starts), and `nflverse_draft_picks.csv` (a career `seasons_started` count, not
per-rookie-season starts or snap counts). There are no snap-count files in `data/history/`. So the
companion is Mu-side only: **no target band and no verdict**, never scored as PASS/FAIL.

**Definition (`engines/tuning/decision_compare.py`).** Same cohort as A7 (linked actual picks, rounds
1–7, drafted skill positions, linemen excluded), read read-only from `season_stat_general` and per-game
`game_stat_general` joined to completed `REGULAR_SEASON` games:

- `A7.meaningful_games`: a meaningful game is one with `downs_played >= 10`. The threshold is set from
  this data: per-game downs have p25 = 6 and median = 18 across the cohort's games, the diagnosis' deep
  band averages 5.1 downs/game and its backup band 15.6, so 10 sits above token/special-teams
  appearances and below the backup band. Reports 8+ and 12+ shares (divide by the whole cohort) and the
  mean number of meaningful games (zero-game rookies count as 0). This is the row that separates a
  5-down special-teams appearance from a real game: the same cohort that scores 60.8% at 8+ games and
  52.1% at 12+ by `games_played` has 40.5% at 8+ meaningful games and 34.6% at 12+.
- `A7.games_started`: `season_stat_general.games_started` (Madden's `GAMESSTARTED`), mean over the whole
  cohort including zero-game rookies, plus share with at least one start and share with 8+ starts.
- `A7.mean_downs_per_game`: mean of `season_stat_general.downs_played / games_played` over rookies with
  at least one game (zero-game rookies excluded).
- `A7.share_12plus_under_100_downs`: share of A7's 12+ game rookies whose regular-season
  `season_stat_general.downs_played` is under 100.

**Reproduced read-only on `madden_tune_fatwindc`** (decision_compare's own `extract` + `compare_decisions`
for report seasons 2027 and 2028; 2028's A7 cohort pools 2027–2028 because `read_draft_rows` reads every
draft class `<= season`):

| report season (cohort) | n | meaningful 8+ | meaningful 12+ | mean meaningful games | games started mean | started ≥1 | 8+ starts | mean downs/game | 12+ games, <100 downs | per-game rows missing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2027 (2027 class) | 200 | 42.5% (85) | 36.5% (73) | 6.81 | 1.52 | 23.0% (46) | 7.0% (14) | 18.22 (n=183) | 17.3% (19/110) | 14 |
| 2028 (pooled 2027–2028) | 390 | 40.5% (158) | 34.6% (135) | 6.51 | 1.62 | 21.3% (83) | 8.7% (34) | 18.26 (n=348) | 16.3% (33/203) | 41 |

The standalone 2028 class (n=190) reads 38.4% (73) at 8+ meaningful games, 32.6% (62) at 12+, mean 6.18
meaningful games, mean 1.73 games started (37 started ≥1, 20 started 8+), mean 18.31 downs/game, and
15.1% (14/93) of 12+ game rookies under 100 downs; 27 of its rookies with games have no per-game row.
A7's own rows are unchanged (`2027`: median 13, 8+ 63.5%, 12+ 55.0%; `2027–2028 pooled`: median 13,
8+ 60.8%, 12+ 52.1%), and the overall verdict stays FAIL on the same gates. Per-game rows are missing
for short-appearance rookies (14 in 2027, 41 pooled), so those read as zero meaningful games; games
started uses Madden's season `games_started`, not chart starter-weeks.

**Tests:** `tests/test_decision_compare.py` adds three tests pinning the companion metrics on a synthetic
cohort, the REPORT ONLY rows on a synthetic DB, and that existing gates/verdicts stay byte-identical;
the full file is 96 passed, 30 skipped.

**Provenance:** builder-239 (`deepseek-v4.1-flash`), 2026-12-15; read-only queries on
`madden_tune_fatwindc`; script `tools/rookie_usage_diagnosis.py`; `frozen.json` untouched
(`a08fda1a…`); no PC, Madden, MMC or EA; no tuning/engine change. §6 companion added by builder-240
(`deepseek-v4.1-flash`), M-5047, same DB read-only, `frozen.json` untouched (`a08fda1a…`).
