# Decision comparison: season 2026

- Real-NFL targets: 2015–2025 (`engines/tuning/decision_targets.py`). Gates: `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md` §1–§2.
- **Verdict: INCOMPLETE** — 0 pass, 0 fail, 2 incomplete, 32 not measured.
- INCOMPLETE is not a pass: a gate with no data in Mu's output is a failure of coverage (`TUNING_ACCEPTANCE_THRESHOLDS.md` §1, no silent pass). The reasons are below.

## Gates (§2, decided)

| gate | observed | real target | verdict |
|---|---|---|---|
| A1.QB · Career length, QB (seasons) | 16.0 (n=8) | 6 ± 1.5 | — NOT MEASURED |
| A1.RB · Career length, RB (seasons) | 10.0 (n=4) | 5 ± 1 | — NOT MEASURED |
| A1.WR · Career length, WR (seasons) | — | 5 ± 1 | — NOT MEASURED |
| A1.TE · Career length, TE (seasons) | 11.0 (n=2) | 6 ± 1 | — NOT MEASURED |
| A1.OL · Career length, OL (seasons) | 15.0 (n=3) | 6 ± 1 | — NOT MEASURED |
| A1.DL · Career length, DL (seasons) | 16.0 (n=5) | 6 ± 1 | — NOT MEASURED |
| A1.LB · Career length, LB (seasons) | 11.0 (n=2) | 5 ± 1 | — NOT MEASURED |
| A1.DB · Career length, DB (seasons) | 9.0 (n=2) | 5 ± 1 | — NOT MEASURED |
| A1.K · Career length, K (seasons) | — | 6 ± 1.5 | — NOT MEASURED |
| A1.P · Career length, P (seasons) | — | 6 ± 1.5 | — NOT MEASURED |
| A2.QB · Retirement age, QB | 38.0 (n=8) | 29.12 ± 1.5 | — NOT MEASURED |
| A2.RB · Retirement age, RB | 31.0 (n=4) | 27.14 ± 1.5 | — NOT MEASURED |
| A2.WR · Retirement age, WR | — | 27.22 ± 1.5 | — NOT MEASURED |
| A2.TE · Retirement age, TE | 33.0 (n=2) | 28.79 ± 1.5 | — NOT MEASURED |
| A2.OL · Retirement age, OL | 37.0 (n=3) | 29.06 ± 1.5 | — NOT MEASURED |
| A2.DL · Retirement age, DL | 37.0 (n=5) | 28.53 ± 1.5 | — NOT MEASURED |
| A2.LB · Retirement age, LB | 32.0 (n=2) | 27.73 ± 1.5 | — NOT MEASURED |
| A2.DB · Retirement age, DB | 32.0 (n=2) | 28.06 ± 1.5 | — NOT MEASURED |
| A2.K · Retirement age, K | — | 30.8 ± 1.5 | — NOT MEASURED |
| A2.P · Retirement age, P | — | 29.67 ± 1.5 | — NOT MEASURED |
| A1.inflow · Players entering the league (report only) | 2695 (seed season) | — (report only) | · REPORT ONLY |
| A3.between_seasons · HC changes between seasons | 6 (1 of 3 seasons) | 4–10 each season and on the 3-season mean | ◐ INCOMPLETE |
| A3.midseason · Teams with a mid-season HC change | 3 (1 of 3 seasons) | 0–3 (report only) | · REPORT ONLY |
| A4.in_season · In-season trades (Week 1 → season end) | 16 (1 of 3 seasons) | 3–25 each season; mean 5–21 | ◐ INCOMPLETE |
| A4.offseason · Offseason trades (reference) | 10 | 45–84 | · REPORT ONLY |
| A5 · Established players changing teams | — | mean ±20% of 24.9%; each season 17.9%–26.5% | — NOT MEASURED |
| A5.shape · Established players changing teams, by quality tier (report only) | — | the real side's share of ranked movers in each tier ±10 points | · REPORT ONLY |
| FA-1a · FA cross-team acceptance (report only) | 97.1% (99/102; 2026 97.1%) | — (report only; no real offer log) | · REPORT ONLY |
| FA-1b · FA signings by quality tier (report only) | top third 87% of ranked movers vs the real median 33% over 1 season(s) | the real side's share of ranked movers in each tier ±10 points (report only) | · REPORT ONLY |
| FA-1c · In-season signings per team-game (report only) | 0.1316 (1 of 3 seasons) | — (report only; PFR transactions not cached) | · REPORT ONLY |
| A6.round1 · Draft round 1: 2+ started seasons | — | 85% ± 10% | — NOT MEASURED |
| A6.round2 · Draft round 2: 2+ started seasons | — | 65% ± 10% | — NOT MEASURED |
| A6.round3 · Draft round 3: 2+ started seasons | — | 48% ± 10% | — NOT MEASURED |
| A6.round4 · Draft round 4: 2+ started seasons | — | 34% ± 10% | — NOT MEASURED |
| A6.round5 · Draft round 5: 2+ started seasons | — | 31% ± 10% | — NOT MEASURED |
| A6.round6 · Draft round 6: 2+ started seasons | — | 15% ± 10% | — NOT MEASURED |
| A6.round7 · Draft round 7: 2+ started seasons | — | 11% ± 10% | — NOT MEASURED |
| A6.monotonic · Draft rounds decline monotonically | — | non-increasing | — NOT MEASURED |
| A7.median_games · Rookie games (median) | — | 9.0 ± 2 | — NOT MEASURED |
| A7.share_8plus · Rookies with 8+ games | — | 56% ± 10% | — NOT MEASURED |
| A7.share_12plus · Rookies with 12+ games | — | 36% ± 10% | — NOT MEASURED |

## FA-1: Free-agency resolution

FA-1a/FA-1b read decided offseason offers only (`status <> 'OPEN'`), joining against each player's last `relationship_roster_observations` row at `tick < 26`; FA-1c counts in-season active-roster pickups (`NULL`/absent to active Roster plus cross-team PracticeSquad poaches; PracticeSquad additions and same-team promotions excluded) across consecutive `relationship_roster_observations` ticks 1–23.

### FA-1a Cross-team acceptance

| season | decided | accepted | cross-team | same-team | had no team | OPEN excluded | cross-team share | prior-team cross share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026 | 340 | 102 | 99 | 3 | 0 | 0 | 97% | 97% |

### FA-1b Signings by quality tier (report only)

| season | tier | OVR range | eligible | moved | rate | share of cohort | share of movers |
|---|---|---:|---:|---:|---:|---:|---:|
| 2026 | top | 76–99 | 671 | 71 | 11% | 33% | 87% |
| 2026 | middle | 70–76 | 671 | 10 | 1% | 33% | 12% |
| 2026 | bench | 51–70 | 671 | 1 | 0% | 33% | 1% |
| 2026 | unrated | no draft round or no rating | 834 | 17 | 2% | 29% | 17% |

*Note: equal-mass thirds split tied OVR values deterministically by player id, so adjacent tier OVR ranges can overlap at a cut boundary.*

Reading, season by season (FA-1b top third against the real A5 shape median):

- **2026**: star-heavy (the top third moves more than the real league) — top third supplied 71/82 ranked movers (87%) vs real median 33%

#### FA-1b roster role axis

role axis: unmeasured (`player_seasons.role` is NULL across these seasons).

### FA-1c In-season signings per team-game

Counts players whose `team_id` goes from NULL or absent to an active Roster spot, cross-team PracticeSquad-to-active-Roster poaches, and within-tick active-roster waiver claims (PracticeSquad additions, same-team promotions, game-day elevations, and trades excluded) between consecutive `relationship_roster_observations` ticks 1–23 (both Mu-driven and Madden-driven active-roster pickups).

| season | signings | obs ticks | completed games | team-games | per team-game |
|---|---:|---:|---:|---:|---:|
| 2026 | 75 | 23 | 285 | 570 | 0.1316 |

*Real-NFL PFR transaction baseline not cached on disk; FA-1c stays REPORT ONLY.*

## Not measured, and why

- **A1.QB** Career length, QB (seasons): cohort n=8 is below the 15 minimum
- **A1.RB** Career length, RB (seasons): cohort n=4 is below the 15 minimum
- **A1.WR** Career length, WR (seasons): no drafted career has ended in this database (cohort n=2256)
- **A1.TE** Career length, TE (seasons): cohort n=2 is below the 15 minimum
- **A1.OL** Career length, OL (seasons): cohort n=3 is below the 15 minimum
- **A1.DL** Career length, DL (seasons): cohort n=5 is below the 15 minimum
- **A1.LB** Career length, LB (seasons): cohort n=2 is below the 15 minimum
- **A1.DB** Career length, DB (seasons): cohort n=2 is below the 15 minimum
- **A1.K** Career length, K (seasons): no drafted career has ended in this database (cohort n=2256)
- **A1.P** Career length, P (seasons): no drafted career has ended in this database (cohort n=2256)
- **A2.QB** Retirement age, QB: cohort n=8 is below the 15 minimum
- **A2.RB** Retirement age, RB: cohort n=4 is below the 15 minimum
- **A2.WR** Retirement age, WR: no drafted career has ended in this database (cohort n=2256)
- **A2.TE** Retirement age, TE: cohort n=2 is below the 15 minimum
- **A2.OL** Retirement age, OL: cohort n=3 is below the 15 minimum
- **A2.DL** Retirement age, DL: cohort n=5 is below the 15 minimum
- **A2.LB** Retirement age, LB: cohort n=2 is below the 15 minimum
- **A2.DB** Retirement age, DB: cohort n=2 is below the 15 minimum
- **A2.K** Retirement age, K: no drafted career has ended in this database (cohort n=2256)
- **A2.P** Retirement age, P: no drafted career has ended in this database (cohort n=2256)
- **A3.between_seasons** HC changes between seasons: 1 of 3 seasons; the gate needs three consecutive simulated seasons
- **A4.in_season** In-season trades (Week 1 → season end): 1 of 3 seasons; the gate needs three consecutive simulated seasons
- **A5** Established players changing teams: no consecutive simulated seasons with >= 8 games on both sides (last in-season week team from depth_charts / player_stats, fallback player_seasons)
- **A6.round1** Draft round 1: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round2** Draft round 2: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round3** Draft round 3: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round4** Draft round 4: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round5** Draft round 5: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round6** Draft round 6: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.round7** Draft round 7: 2+ started seasons: no linked drafted class with 2+ seasons in this database (a started season is 8+ games started at the player's own position, in a week his team played)
- **A6.monotonic** Draft rounds decline monotonically: fewer than two measured rounds
- **A7.median_games** Rookie games (median): no linked drafted skill rookies in this database
- **A7.share_8plus** Rookies with 8+ games: no linked drafted skill rookies in this database
- **A7.share_12plus** Rookies with 12+ games: no linked drafted skill rookies in this database

## Player inflow (P3-06a, report only)

Season 2026 is the league's **initial load** (2695 players signed or played), not an inflow season; the measurement starts with the next season's class.

## Reference, not gated (all-players cohort)

The decided career-length and retirement-age gates use the **drafted** cohort. The all-players column is the published floor (`TUNING_ACCEPTANCE_THRESHOLDS.md` §0.2).

| group | career length (median, n) | retirement age (median, n) |
|---|---:|---:|
| QB | 13.0 (11) | 34.0 (11) |
| RB | 9.0 (10) | 30.0 (10) |
| WR | 10.0 (2) | 32.0 (2) |
| TE | 12.0 (3) | 34.0 (3) |
| OL | 13.0 (7) | 36.0 (7) |
| DL | 16.0 (6) | 37.0 (6) |
| LB | 11.0 (6) | 32.0 (6) |
| DB | 10.0 (4) | 33.0 (4) |

## What the run held

| item | count |
|---|---:|
| completed games in the season | 285 |
| regular-season weeks the league office ran | 18 |
| player_seasons rows for the season | 3,236 |
| retirements up to the season | 54 |
| player_season_transitions rows for the next season | 0 |
| gm_trade_proposals rows for the season | 67 |
| coming-draft picks with an overall number | 240 |
| draft prospects linked to a player | 0 |

## Not yet computable (`TUNING_ACCEPTANCE_THRESHOLDS.md` §4)

Listed, not faked:

| decision | why it matters | how to get it |
|---|---|---|
| GM changes per season | owner_hiring / GM hot seat | no open dataset; curate, or use HC changes as proxy |
| Coordinator changes per season | owner_hiring, coaching_tree_hiring | no open dataset; same route |
| Blockbuster trade rate | MAX_BLOCKBUSTERS | join trades.csv pfr_id to draft_picks.w_av or Pro Bowl honours |
| Holdouts / public trade requests | trade_requests, player leaks | reported events only; a curated table |
| Contract extensions per season | contracts_engine | nflverse contract data, not in the current cache |

## Reported, not gated (§5)

These look like targets but cannot tell you which engine to fix; they are reported only.

| quantity | why it is not a gate |
|---|---|
| Win-loss records, playoff seeds, award winners | outputs of every engine at once, and noisy; the league-shape and per-stat gates cover them |
| Free-agent dollars per season | derived from cap growth, market curves and structure; the team-movement rate covers the market |
| Retirement announcement timing | Mu decides retirements at one offseason stage by design; retirement age and career length cover it |
