# A4.offseason generation: measurement and diagnosis

*(2026-12-11, builder-208, M-4574; tuning-gated and re-measured by builder-209, M-4632, same day.)*

**Question (HANDOFF M-4574).** A4.offseason counts the trades Mu makes in the offseason (every approved
`gm_trade_proposals` row that is not an in-season week). The real NFL makes **45–84 a season, median 74**
(`data/tuning/decision_targets.json`, `trades.offseason`; `TUNING_ACCEPTANCE_THRESHOLDS.md` §0.1 splits it out:
83% of trades happen in March free agency, the draft and the September cutdown). Mu makes **8 / 9 / 12**. Why, and
how far can constants move it?

Everything here is read-only on `madden_tune_rply` or on scratch clones (`mu_scratch_builder_208_*` and
`madden_tune_b209_*`/`mu_scratch_b209_*`, all dropped at the end). No Madden PC time, no write to a tuning template.

## 1. The baseline, per stage

`gm_trade_proposals`, seasons 2026–2028 (the rule `decision_compare.trade_counts` uses: in-season is a weeks-1–18
row with window `IN_SEASON`; **offseason is every other approved row** — `OFFSEASON` at week 24 and `DRAFT_DAY`):

| season | in-season executed | offseason executed | offseason stalled | expired | offseason proposals |
|---|---:|---:|---:|---:|---:|
| 2026 | 22 | 8 | 8 | 1 | 17 |
| 2027 | 21 | 9 | 12 | 1 | 22 |
| 2028 | 16 | 12 | 11 | 2 | 25 |

Per stage (`stage:<n>` flag on the week-24 rows), executed + stalled:

| season | 1 post-SB | 2 re-sign | 3 free agency | 4 draft | 5 preseason |
|---|---|---|---|---|---|
| 2026 | 1+1 | 1+0 | 1+1 | 2+4 | 3+2 (+1 exp) |
| 2027 | 4+2 | 0+1 | 4+0 | 0+6 | 1+3 (+1 exp) |
| 2028 | 2+4 | 2+2 | 2+1 | 4+2 | 2+2 (+2 exp) |

Two facts fall out: the whole offseason opens only **17–25 proposals** (3–6 a stage), and **0 DRAFT_DAY rows
exist** — the DRAFT_DAY channel (`draft_room.tuning_clock_trades`, M-4474 item 7) landed after the RPLY walk.

## 2. Where the proposals die: the funnel

One run of stage 4 (the draft stage, the busiest) on a scratch clone, with the engine's own functions counted:

| step | count |
|---|---|
| initiators drawn | 29 |
| `buy_deals` calls returning candidates | 27 of 28 (634,984 candidate packages) |
| `evaluate_initiator` returning **any** acceptable + legal candidate | **6 of 29** |
| talks opened | 6 |
| agreed (auto-approved) | 2 |

`check_legality` inside those checks: 560,429 deal-checks, **10,875 legal (1.9%)**; the failures are dominated by
**`cap` 494,318**, **`fairness` 468,114** and **`pick_depth` 223,526** (a deal can fail several). The initiator's
own threshold is *not* the limiter: every team's best package clears `θ_T` by $8.7M–$64.6M.

So a run's yield is ~3–5 proposals and ~1.5–2 executed **because the exhaustive package search rarely produces a
package that is both affordable and fair**, not because the pacing aims low. The pacing constants sit *at* that
yield: 5 stages × 6 = 30 proposals is exactly the ceiling `MAX_NEW_PER_WEEK`/`MAX_OPEN` imposed, and the measured
17–25 was already that ceiling, not the target's 15–20.

## 3. What was changed (constants only) — TUNING-ONLY (JR, 2026-12-11, M-4632 F1)

Audit-cp's recheck of `904ee7a1` found that the tuned constants also changed the live franchise: the same engine
runs on `madden_mu2026` (`pipeline/league_office.py` runs the offseason stage on every write), so the live
offseason target jumped 15–20 → 55–70, the caps 6/9 → 12/24, JR's draft room offered up to 10 draft-day deals
instead of 3, and a same-stage rerun added deals. JR's ruling: **gate the tuned values to tuning databases.** The
live league keeps the parent's behaviour exactly.

`gm_trade_engine.is_tuning_cur(cur)` is the gate: it reads `cur.connection.info.dbname` and accepts
`madden_tune_*` (the same prefix `pipeline.watch_save.is_tuning_db` uses) and fails closed, so a test double, a
closing connection or an unreadable name is the live path. `offseason_caps(tuning)`, `offseason_passes(tuning)`,
`offseason_target(season, tuning)` and `draft_room.draft_day_cap(cur)` read it; `run_budget` resolves it once per
run and records `budget["tuning"]` and `budget["caps"]`.

| constant | live (parent) | tuning | why |
|---|---|---|---|
| `OFFSEASON_LIVE_RANGE` / `OFFSEASON_TUNE_RANGE` | 15 / 20 | 55 / 70 | the real band 45–84, median 74; the pacing should aim at the band |
| `OFFSEASON_LIVE_MAX_NEW` / `OFFSEASON_TUNE_MAX_NEW` | 6 | 12 a pass | the in-season 6 also capped the offseason at 30 proposals a season |
| `OFFSEASON_LIVE_MAX_OPEN` / `OFFSEASON_TUNE_MAX_OPEN` | 9 | 24 | same; `MAX_NEW_PER_WEEK`/`MAX_OPEN` stay in-season only (M-3766, test-pinned) |
| `OFFSEASON_PASSES` (`offseason_passes`) | always 1 | **6** (§5.5) | engine runs a stage; the live driver never multiplies passes |
| `draft_room.MAX_DRAFT_DAY_PROPOSALS` / `TUNE_MAX_DRAFT_DAY_PROPOSALS` | 3 | 10 | the cap is the draft-day lever (§5.4) |
| `made_this_week` subtraction (`new_proposals`) | kept | dropped | live: a same-stage rerun adds nothing (the parent's `:2305`); tuning paces per pass and `deal_hash` filters repeats |
| draft-day trade-up chance (`draft_day_p`) | below the 0.5 cap | reaches `DRAFT_DAY_MAX_P` 0.5 | it follows the gated target |

`offseason_budget` divides the stage's expectation over its passes (`e_w` stays the stage's whole expectation,
`pass_e` is the per-pass share), and the pass's new count is `Poisson(pass_e / p_exec)` capped by the offseason
caps. **F4 (M-4632) is fixed here too:** `passes` used to default to `OFFSEASON_PASSES` *bound at import*, and
`run_week` never passed it, so a six-pass run gave every pass the whole stage budget and the 1/passes split was
never exercised. `run_budget` now passes `passes=offseason_passes(tuning)` from the call site, `offseason_budget`'s
default is `None` (read the gate), and a test changes `OFFSEASON_PASSES` and sees the split move without a reload.
In season, `weekly_budget`, the seed string, the `made_this_week` subtraction and `MAX_OPEN` are untouched — a
week's engine run is byte-for-byte the old behaviour.

## 4. Measured after (fresh 2029 clones of `madden_tune_rply`, audit-cp's protocol, 2026-12-11, builder-209)

Three fresh clones of the same template, each at 2029 week 1 with its real rosters and the whole offseason ahead:
the parent code (`627565e3`) on a tuning-named clone, this change on a tuning-named clone (`madden_tune_b209_*`,
so the gate is ON), and this change on a clone whose name is not `madden_tune_*` (the gate OFF - the live path).
Each stage's auto-approved CPU deals are counted as executed (the league office writes them at the stop; no roster
movement is applied between passes offline, so this is generation volume - an upper bound).

| stage | parent generated / accepted / executed | tuned generated / accepted / executed |
|---|---|---|
| 1 post-Super Bowl | 4 / 1 / 1 | 6 / 2 / 2 |
| 2 re-signing | 3 / 2 / 2 | 6 / 3 / 3 |
| 3 free agency | 5 / 3 / 3 | 4 / 1 / 1 |
| 4 draft | 3 / 1 / 1 | 4 / 1 / 1 |
| 5 preseason | 4 / 2 / 2 | 5 / 2 / 2 |
| **season** | **19 / 9 / 9** | **25 / 9 / 9** |

- **The live path is the parent, byte for byte.** The gate-OFF clone reproduces the parent's per-stage counts and
  the parent's full-season digest (`8306cea10ec9916c`), so a live DB keeps the target 15-20, the 6/9 caps, one
  pass, the `made_this_week` subtraction and the parent's sub-0.5 draft-day chance.
- **The tuned path reproduces `904ee7a1` at its one-pass setting**: with `OFFSEASON_PASSES=1` it gives 25
  proposals, 9 executed, digest `3fddd55b6f7c53df`, and the pacing change adds **6 stalled proposals and 0 trades** -
  audit-cp's finding (M-4632 F2) confirmed exactly; the builder's original 17 -> 25 / 8 -> 9 moved because its
  baseline clone had already run 2028. With the shipped six tuning passes the same clone gives **104 proposals /
  18 executed** (§5.5).
- In-season behaviour is unchanged: a 2028 week-7 engine run on identically fresh clones produces the same six
  proposals and the same digest (`ce10360fca7dbecf`, budget `n 12, e_w 7.333, p_exec 0.407`) on the parent and on
  this change.

## 5. What the target still needs (structural, not constants)

1. **A deal generator that builds inside the gates.** 98% of the search's packages are refused by `cap`,
   `fairness` or `pick_depth`, and of the ~6 initiators a run finds a legal package for, only ~2 clear the
   responder. Generating deals that fit the cap and the fairness band by construction (salary-matched one-for-ones,
   picks on the ladder) and scoring both sides before the talk is what raises volume; pacing and extra passes are
   spent.
2. **The `acquired` no-flip rule and cap/roster headroom** bound a season's trades: each executed deal takes 2–4
   players out of the pool and room from both teams. Six passes a stage reach 18 executed (§5.5) while the search
   still refuses 98% of packages, so the 45–84 band needs the generator, not more pacing. (Rosters average 68.8
   against the 80-player offseason limit, so headroom is not the FA constraint either — §6.)
3. **Rounds 2–7 (`run_draft_round`, `ROUND_TRADE_TARGET` 5 a round)** run only when JR presses Start Round in the
   Draft Room; the tuning walk never calls `start_round`, so ~30 a draft of pick trades is structurally absent.
4. **The DRAFT_DAY channel is no longer data-blocked — the cap is its lever** (measured 2026-12-11, builder-209).
   `db2b0b90`'s `pipeline.draft_results.load_from_draft_plan` now writes `draft_prospects.actual_pick` from the
   league office's DRAFT plan, so `trade_value.fit_pick_curve` is non-flat (a fresh 2029 clone: 718 picks filled).
   With the fill and the channel run over Round 1 (`draft_room.tuning_clock_trades`):

   | run | cap | stored | `trade_counts.offseason` |
   |---|---:|---:|---:|
   | live-named clone (gate OFF) | 3 | 3 APPROVED | 3 |
   | tuning clone (gate ON) | 10 | 10 APPROVED | 10 |
   | tuning clone, no fill (control) | 10 | 0 | 0 |

   So on the tuning walk the draft-day cap is worth about **+7 offseason trades a season** (3 → 10), far more than
   the pacing changes add (§4), and the live Draft Room still offers JR at most 3. Without the `actual_pick` fill
   the channel contributes nothing, whatever the cap.

5. **Passes: six a stage on the tuning gate, one live** (measured 2026-12-11, M-4632 F4). The 1/passes split is
   now exercised (`run_budget` passes the real count; before the fix `offseason_budget` bound `OFFSEASON_PASSES` at
   import and a six-pass run each ran the whole stage budget). On fresh 2029 clones of the same template:

   | run | proposals | accepted | executed | digest |
   |---|---:|---:|---:|---|
   | 1 pass a stage | 25 | 9 | 9 | `3fddd55b6f7c53df` |
   | 6 passes a stage | 104 | 18 | 18 | `21ecbd73a4f1d47e` |

   Each extra pass explores a different seeded order and finds different legal, accepted deals; the marginal
   proposals mostly stall (86 of 104), but executed **doubles, 9 -> 18**, which is the largest constant-driven move
   toward the 45-84 band measured so far. `OFFSEASON_PASSES` therefore ships at **6 on the tuning gate only**;
   the live path always runs one pass, and the cost is six searches a stage for a tuning run.

6. **Cost.** A run is one full search (~55 s here, ~635k packages); a tuning stage runs `OFFSEASON_PASSES` (6) of
   them, the live stage always one.

## 6. Free agency and the "other" churn (A5's side of the handoff)

**Corrected 2026-12-11 (builder-209, M-4632 F6).** The first version of this section blamed roster headroom
against `ROSTER_LIMIT` 65. That was wrong: `plan_offers` caps offers at `roster_limit(FREE_AGENCY)`, which is **80**
in every offseason stage before the cut-down (`transactions_engine.roster_limit` / `OFFSEASON_ROSTER_LIMIT` 80,
M-3307), not 65. Re-diagnosed on `madden_tune_rply` (read-only) with that limit.

`contract_offers`, FREE_AGENCY only:

| | 2026 | 2027 | 2028 |
|---|---:|---:|---:|
| offer rows | 365 | 257 | 206 |
| distinct players offered | 98 | 100 | **68** |
| distinct teams bidding | 31 | 29 | 28 |
| **accepted offers** | **94** | **95** | **64** |
| offered players who accepted | 96% | 95% | 94% |
| COUNTERED rows | 2 | 1 | 2 |
| accepted AAV / mean years | $11.1M / 3.2 | $10.8M / 3.1 | $10.5M / 3.5 |

- **Headroom at 80 is not the constraint.** Roster counts at the FA stop (`player_seasons`, team rows): mean
  60.5 / 71.3 / 68.8, max 68 / 82 / 74. In 2028 no team is above 74, so every team has at least 6 spots while
  `plan_offers` offers at most `OFFERS_PER_WAVE` 4 a wave — spots bind nothing in 2028. (2027 is the only season
  headroom bound anything: 3 teams under 4 spots, one over 80.)
- **The acceptance bar is not the drop either.** Offered players accepted in 94% (2028) / 95% (2027) / 96% (2026)
  of cases; accepted offers average utility 0.816 / 0.838 / 0.825 against a bar of 0.68 at 75 OVR
  (`accept_bar` = 0.68 + 0.005(ovr − 75), clamped 0.55–0.80). Counters are negligible (2 / 1 / 2 rows a season), so
  the counter ladder is not where volume goes.
- **Corrected cause: fewer qualifying free agents, and one offer a group to the best of them.** `plan_offers` gives
  a team one offer per need group, to the single best free agent who would start or hold a role (`depth ≤ 2` in a
  need group, else `≤ 1`) at a cap hit that fits its room. The accepted count is therefore the number of
  (team, group) pairs that found such a player, not the acceptance rate: 206 offers were aimed at 68 distinct
  players in 2028 against 257 at 100 in 2027 (3.0 offers a player against 2.6), and the collapse is broad — IOL
  offers 27 → 29 but accepted 15 → 6, S 29 → 19 / 13 → 7, CB 24 → 13 / 11 → 2, while QB (23 → 26, 1 accepted) and
  WR offers held (44 → 24).
- **What is not measured here:** the free-agent pool is not archived per stage, so "the class itself is thinner"
  (Mu signs ~95 players a season to 3+ year deals) and "the role/price filter refuses more of it" cannot be
  separated from stored data. A pool census at the FREE_AGENCY stop is the structural follow-up, and it is where
  the FA constants would be tuned. **No FA constant was retuned in this batch.**

The rest of the section stands: only **12 established players a season** reach a new team through free agency (the
A5-relevant channel) and the bulk of "other" movement is the **CUTDOWN** stop — its 2028 write made **219
releases** in one ingest (`transactions_engine.cutdown`, confirmed); PRESEASON made 1, waivers 0. 2028's UDFA
channel accepted 162 (2026: 152, 2027: 149).

## 7. Ledger

None of the constants changed here is declared in `engines/tuning/tuning_ledger.py` or
`data/tuning/frozen.json` (`OFFSEASON_RANGE`, the offseason caps, `OFFSEASON_PASSES` and
`MAX_DRAFT_DAY_PROPOSALS` are not in `DECLARED`), so no frozen version was edited and no new ledger row was
required. They are candidates for the P6-03/P6-05 batch: the values above, the receipt path of this report, and
`builder-208` as the recorder.
