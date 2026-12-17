# A4.offseason generation: measurement and diagnosis

*(2026-12-11, builder-208, M-4574; tuning-gated and re-measured by builder-209, M-4632, same day; audited
PARTIAL by audit-cp M-4664 and completed by builder-212, M-4666; empty-return guard and the acceptance widening by
builder-213, M-4680, 2026-12-12; §6a's causation and figures corrected by `builder-220`, M-4761/M-4765,
2026-12-13.)*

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
| `OFFSEASON_LIVE_RANGE` / `OFFSEASON_TUNE_RANGE` | 15 / 20 | **95 / 110** (§5.8; was 55/70) | an internal PACING target, not the observable: 55/70 landed the walk at 39–53 (mean 45.8, 5 of 9 seeds at 45+) because the talk layer stalls about two thirds of its talks and an APPROVED deal stays in `b["open"]` until its stop writes it, so a team opens 17–25 team-stages a season (at most 5 a stage) |
| `OFFSEASON_LIVE_MAX_NEW` / `OFFSEASON_TUNE_MAX_NEW` | 6 | 12 a pass | the in-season 6 also capped the offseason at 30 proposals a season |
| `OFFSEASON_LIVE_MAX_OPEN` / `OFFSEASON_TUNE_MAX_OPEN` | 9 | 24 | same; `MAX_NEW_PER_WEEK`/`MAX_OPEN` stay in-season only (M-3766, test-pinned) |
| `OFFSEASON_PASSES` (`offseason_passes`) | always 1 | **6** (§5.5) | engine runs a stage; the live driver never multiplies passes |
| `draft_room.MAX_DRAFT_DAY_PROPOSALS` / `TUNE_MAX_DRAFT_DAY_PROPOSALS` | 3 | **16** (§5.8; was 10) | the cap is the draft-day lever (§5.4); 16 measured +2 a season in the walk's order |
| `made_this_week` subtraction (`new_proposals`) | kept | dropped | live: a same-stage rerun opens only the budget's remainder (n − made_this_week, the parent's `:2305`); tuning paces per pass and `deal_hash` filters repeats |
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

1. **A deal generator that builds inside the gates — implemented 2026-12-11 (builder-211, M-4658), gated to
   tuning databases and corrected 2026-12-12 (builder-212, M-4664 F1/M-4666 Q1).**
   `engines/gm_trade_engine.py` now has `constructed_packages(b, valuer, initiator, counterpart, core, trigger,
   rank_tid=None)` and `buy_deals`/`sell_deals` call it **only in the OFFSEASON window on a tuning database**
   (`books["tuning"]`, from `is_tuning_cur`): the live franchise keeps the parent's `packages()` search byte for
   byte (Q1's conservative default, pending JR's ratification; flipping it later is the one-line gate plus a
   re-measure). The in-season and DRAFT_DAY paths still enumerate with `packages()` (digest test:
   `d87312a48489d4b7` buy / `6adde9b2422567d3` sell, identical on `4a4698f6`, on `93fa0fd2` and on this change).
   It uses the same `package_assets` pools and unilateral contract: the payer's return players ranked by outgoing
   salary (`CONSTRUCT_SALARY_POOL` 10) and league value (`CONSTRUCT_VALUE_POOL` 6; a sale ranks them by the
   seller's valuation via `rank_tid` on that six-slot value pool only: the ten-slot salary pool stays salary-ordered,
   the pick by league-value gap and the final keep-4 by league-value gap — M-4675 R3), at most `CONSTRUCT_COMBOS` 3
   players, the single own pick (or one
   counterpart asset) that best closes the league-value gap, kept only when the post-deal cap both sides (the
   `check_legality` margins), the fairness band (`FAIRNESS_SHARE` 0.25 / `FAIRNESS_FLOOR` $4M), the roster
   ceiling/floor with the one-over-release clause, the `MIN_SLOT_GROUPS` QB/K/P minimums and the own-pick depth
   (`MAX_PICKS_OUT` 2 a draft, `MAX_PICKS_OUT_SEASON` 4, strong-contender exemption) already hold — the best
   `PER_CORE_KEEP` 4 by fairness gap. **A sale constructs from the buyer's side** and relabels a/b afterwards, so
   the buyer is the payer and the seller initiates (M-4664 F1: the original call passed the seller as initiator,
   so the seller added his own players and pick to the veteran he sent and the buyer paid nothing — 44 real-clone
   packages, all 132 assets from the seller, 4 stored STALLED). Downstream is untouched: `evaluate_initiator` (θ_T
   and the full `check_legality` again), `choose_opening`, `gm_talks` counters, stalls and expiries. None of the
   four scalars is declared in `engines/tuning/tuning_ledger.py`'s `DECLARED` (checked 2026-12-11), so no frozen
   version and no ledger row moved.

   **Measured on fresh filled 2029 clones of `madden_tune_rply`** (builder-211's funnel, 2026-12-12: `--fill` 718
   `actual_pick`, then `run_week` per stage the way the tuning walk runs it, its own auto-approved CPU deals counted
   as executed after each pass, no roster movement between passes — generation volume, the same protocol as §4):

   | configuration | packages | legality checks | legal | legal % | initiators w/ a package | talks | agreed | executed | search time |
   |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
   | lottery, 1 pass a stage | 3,286,976 | 1,671,058 | 39,651 | **2.37%** | 30/149 | 31 | 13 | **13** | 3 m 39 s |
   | **construction, 1 pass** | **567** | **249** | **249** | **100%** | 35/134 | 36 | 12 | **12** | **5.1 s** |
   | construction, 3 passes | 1,261 | 615 | 615 | 100% | 85/328 | 88 | 24 | **24** | — |
   | construction, 6 passes | 2,169 | 971 | 971 | 100% | 118/518 | 136 | 25 | **25** | — |
   | lottery, 6 passes a stage | 12,827,744 | 6,181,287 | 90,828 | 1.47% | 121/617 | 137 | 25 | **25** | — |

   Failure reasons on the lottery are the ones §2 named (1 pass: cap 1,553,048; fairness 908,136; pick_depth
   236,775; division 26,876); the construction failed none in this run — **measured, not guaranteed**: its
   pre-filter (`_construction_gap`) skips the division, no-trade and tradeable checks, and the full
   `check_legality` re-runs downstream and refuses those if they apply (M-4664 N1).

   **Read honestly.** The generator works: 2.4% → 100% legal, the search cost falls **43×** (3 m 39 s → 5.1 s a
   season at one pass), every initiator with any legal package finds it (35/134 vs 30/149) and stalls still occur,
   so the "everything executes" defect does not occur. But **executed does not rise from the generator itself**:
   13 → 12 at one pass and 25 → 25 at six in this first run. The ≥30 bar in the handoff came from the prototype's
   pass curve 12/21/31, measured at `244fe369` where `offseason_budget`'s `passes` default was bound at import as
   `OFFSEASON_PASSES` **1** — so each of the prototype's six "runs" received a whole stage's budget. Under
   `4a4698f6`'s corrected 1/passes split the curve was **12 / 24 / 25** (1 / 3 / 6 passes) before the sale fix and
   the guard; **every figure in this paragraph and in the table above is pre-guard and superseded** by §5.7
   and §5.8. `OFFSEASON_PASSES` stays at **6**; the volume lever proved to be the acceptance layer (§5.7), not more
   passes.

   **After the sale fix (builder-212, M-4666 F1, 2026-12-12).** The same funnel on fresh filled 2029 clones of the
   same template, before (`93fa0fd2`) and after (this change), one run each:

   | configuration | packages | legal | talks | agreed | executed | stalled | SELL packages without a buyer asset | search time |
   |---|---:|---:|---:|---:|---:|---:|---:|---:|
   | before, 1 pass | 567 | 249/249 | 36 | 12 | 12 | 23 | **24 of 24** | 4.1 s |
   | **after, 1 pass** | 617 | 231/231 | 41 | 19 | **19** | 21 | **0 of 86** | 4.2 s |
   | before, 6 passes | 2,169 | 971/971 | 136 | 25 | 25 | 93 | **44 of 44** | 14.1 s |
   | **after, 6 passes** | 2,075 | 985/985 | 144 | 26 | **26** | 98 | **0 of 237** | 14.2 s |

   The before rows reproduce builder-211's receipts exactly (567/249/36/12, digest `5b8e4fae`, at one pass;
   2,169/971/136/25, digest `c1853ab1`, at six), so the comparison is like for like. Every after-run package is
   still legal (231/231 and 985/985), the sale channel now pays the seller (0 SELL packages without a buyer asset,
   against 24/24 and 44/44 before), and executed rises **12 → 19** at one pass and **25 → 26** at six: no regress,
   while the ≥30 bar remains the pacing/acceptance question above. A dedicated six-pass sell probe on a fresh clone
   made **288 SELL packages, 0 without a buyer asset** (850 assets), and the five stored SELL rows all carry one —
   the audit's proposal-220 shape (23 → 22 for nothing) now has the buyer paying. In-season (2028 week 7) and
   DRAFT_DAY are byte-identical: digest `ce10360fca7dbecf` and 10 APPROVED (`2af32d13c6fbc7dd`) on both trees.

   **After the empty-return guard (builder-213, M-4680 F1-R1, 2026-12-12).** The construction still started its
   return loop at n = 0, so an empty return was a candidate, and the $4M fairness floor passed it in both
   `_construction_gap` and `check_legality`; one such deal **executed** on a real clone (`b32c4a0e`, proposal 240,
   PHI → AZ for nothing). A candidate whose payer sends nothing (`sentv` empty) is now dropped **before** the
   PER_CORE_KEEP cut — the loop still starts at n = 0, so a pick-only payment (core plus one pick, no player back)
   survives. Measured on fresh filled 2029 clones of `madden_tune_rply`, stages 1–5, one run per row:

   | configuration | packages | legal | talks | agreed = executed | stalled talks | STALLED rows | one-sided stored | search |
   |---|---:|---:|---:|---:|---:|---:|---:|---:|
   | parent `b32c4a0e`, 1 pass | 617 | 231/231 | 41 | 19 | 21 | 17 | **1 EXECUTED** (proposal 240) | 4.2 s |
   | **guard, 1 pass** | **640** (530 BUY + 110 SELL) | **232/232** | 42 | **21** | 21 | 17 | **0** | 4.4 s |
   | parent `b32c4a0e`, 6 passes | 2,075 | 985/985 | 144 | 26 | 98 | 72 | 0 | 14.2 s |
   | **guard, 6 passes** | **2,009** (1,724 + 285) | **878/878** | 131 | **27** | 92 | 69 | **0** | 17.6 s |

   Zero-return packages and chosen zero-return packages are **0/0** at both pass counts (9/15 packages and 2/3
   chosen on the parent at 1/6 passes), and no OFFSEASON proposal or opening turn has assets from one team only.
   The guard frees SELL keep-4 slots (86 → 110 packages), so packages and legal checks move even where executed
   does not. These rows are the ones M-4681 predicted for "exactly that guard" (640 / 21 and 2,009 / 27).

2. **The `acquired` no-flip rule and cap/roster headroom** bound a season's trades: each executed deal takes 2–4
   players out of the pool and room from both teams. Six passes a stage reach 36 executed with the construction and
   the widened bar (§5.7) while the talk layer still walks away from 65 of 140 talks. The 45–84 band is **not** met
   by 36 + a separate clone's 10 draft-day = 46: in the walk's real order that sum was never the season total
   (§5.7, M-4690 W1) and the 46 figure is withdrawn. The gate's floor is reached only by the §5.8 volume set (nine
   seeds at 45+), and the residual is a talk-layer/patience question. (Rosters average 68.8 against the
   80-player offseason limit, so headroom is not the FA constraint either — §6.)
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

   So on the tuning walk the draft-day cap is worth about **+7 offseason trades a season** at the then-shipped
   cap of 10 (3 → 10; the shipped tuning cap is now 16, M-4695, which adds 2 more in the walk's order), and the live
   Draft Room still offers JR at most 3. Without the `actual_pick` fill the channel contributes nothing, whatever
   the cap.

5. **Passes: six a stage on the tuning gate, one live** (measured 2026-12-11, M-4632 F4; re-measured with the
   construction, M-4658, and once more with the empty-return guard and the widened bar, M-4680). The 1/passes split
   is exercised (`run_budget` passes the real count; before the fix `offseason_budget` bound `OFFSEASON_PASSES` at
   import and a six-pass run each ran the whole stage budget). On fresh filled 2029 clones of the same template,
   **shipping behaviour** (construction + guard + §5.7 bar):

   | passes a stage | talks | agreed | executed | STALLED rows | legality |
   |---:|---:|---:|---:|---:|---|
   | 1 | 39 | 18 | 18 | 14 | 100% |
   | 3 | 78 | 28 | 28 | 37 | 100% |
   | 6 | 140 | 36 | 36 | 64 | 100% |

   The pre-guard table (36/12/12, 88/24/24, 136/25/25) is superseded, and the widened bar makes the six-pass figure
   36 against three passes' 28 and one pass's 18: six now buys **eight** trades for twice the three-pass search.
   Each pass explores a different seeded order and the stage's expectation is shared, so the marginal passes still
   mostly break down (80 stalled talks of 140 at six; 65 WALKED_AWAY among the outcomes), which is why six is kept
   as measured-best and not pushed higher. The earlier receipts are superseded, not extra data points for the
   shipping behaviour: the pacing-only season (19/9 → 25/9 executed at one pass) and the 25 proposals → 104 at six
   passes (M-4632) both predate the construction, and the prototype's 12/21/31 in builder-210's design was measured
   before F4's split. `OFFSEASON_PASSES` stays **6 on the tuning gate only** — about 1 s a pass against the lottery's
   ~44 s a stage (§5.6) — with the live path always one pass.

6. **Cost.** A lottery run is one full search (~44 s and ~3.3M packages a stage at one pass); the construction
   builds 640 packages and runs in **4–7 s a season** at one pass (14–22 s at six), so the search is no longer the
   cost. The live stage always one pass.

7. **Offseason acceptance widening (JR's lever, M-4679/M-4680; builder-213, 2026-12-12).** The lever on the executed
   count is **θ_T**, which is both the initiator's bar in `evaluate_initiator` and the base of the receiving GM's
   floor (`gm_negotiation.gm_floor` = θ_T + a hidden reserve, with `gm_talks.CPU_FLOOR_SLACK` 2.5M as a fallback
   when the receiver can find no counter). On a **tuning database, in the OFFSEASON window only**, θ_T is multiplied
   by `OFFSEASON_TUNE_THETA_SCALE` (shipped **0.0**); a live database and the in-season and DRAFT_DAY windows read
   1.0, so they are byte-identical. The scale leaves the urgent-need overpay rule (`−$2M × risk_appetite`) alone.

   Grid on fresh filled 2029 clones, stages 1–5, six passes a stage (a deterministic rerun, same digest). The last
   column is the funnel protocol's own sum, which counts approved deals as executed after every pass; it is **not**
   the walk's season total (see the next paragraph).

   | θ scale | talks | agreed | executed (stages) | stalled talks | STALLED rows | funnel sum + DRAFT_DAY 10 |
   |---:|---:|---:|---:|---:|---:|---:|
   | 1.0 (parent bar) | 131 | 27 | 27 | 92 | 69 | 37 |
   | 0.75 | 131 | 28 | 28 | 90 | 63 | 38 |
   | 0.5 | 132 | 29 | 29 | 94 | 68 | 39 |
   | 0.25 | 133 | 31 | 31 | 87 | 64 | 41 |
   | **0.0 (shipped)** | **140** | **36** | **36** | **80** | **64** | **46** |

   **That 46 was never the season total (M-4690 W1, HIGH; measured again by builder-214, M-4695).** The 46 added a
   DRAFT_DAY count measured on a separate clone to a stage count measured on another. In the tuning walk both live
   on one database and in one order (`watch_save.lock_tuning_draft_order` stores the draft-day deals APPROVED, then
   the same DRAFT ingest runs stage 4, whose `recheck_open` re-priced them without the on-the-clock premium), so all
   ten expired and the walk read **34** (0 draft-day; 8 as no longer accepted, 2 on pick depth). Measured on fresh
   clones of `madden_tune_audit_dd7a11a_base` through `realpipe.py`, scale 0.0: parent (`1453a2a6`) **34 executed**
   (its run ended with 10 EXPIRED rows); with W1 alone **41 stage + 8 draft-day = 49** (2 draft-day still fail pick
   depth); with the W7 slack re-check **40 + 8 = 48**. With the shipped constants (target 95–110, dd cap 16,
   builder-215) the same realpipe run gives **45 stage + 9 draft-day = 54**, the 4 expiries all draft-day pick
   depth. Nine seeds in the same real order (`season.py`) land at 39–53 by the
   mark stand-in and 45–55 by the moved method with W1/W7 (§5.8); the DRAFT_DAY-only digest is unchanged
   (`03259d9892a819c3`). The A4.offseason gate needs **three seasons each ≥ 45** (mean 45–84); the moved method
   clears it on this league, and the chosen volume set widens the margin (§5.8).

   This is not rubber-stamping: the bar still refuses a negative initiator surplus, talks still break down — 37
   AGREED, 19 STALLED, **65 WALKED_AWAY** at six passes, and 64 stored STALLED rows — and the surpluses are reported
   **signed**, as they should be: mean **$3.52M / $2.51M** at 0.0 against $4.65M / $3.97M at 1.0. One executed deal
   (proposal 300) has the receiver at **−$1.63M** (its floor was +$0.47M): the receiver took it through
   `gm_talks.CPU_FLOOR_SLACK` after finding no counter above its floor, 7 of 344 executed deals at 0.0 against 1 of
   265 at 1.0. JR ruled that legitimate (2026-12-12, M-4692 ruling 2), so "both sides' surpluses stay positive"
   is withdrawn; the funnel's earlier $2.60M averaged absolute values and hid the loss. On numbers, the one-pass
   drop from 21 to 18 is **noise, not the guard**: none of the 21 was one-sided, and over nine seeds one pass
   averages **15.7 at 1.0 and 18.6 at 0.0**, because the lower bar lets different packages through and the seeded
   chooser opens different talks. The six-pass grid above is still a real move.

   Measured identity of the untouched paths on the same template: in-season 2028 week 7 gives budget n 12 /
   e_w 7.333 / p_exec 0.407, the same proposals and the same row digest on the fixed and parent trees
   (`27f813559580a87b`, builder-214); the 2030 DRAFT_DAY class after `lock_order` gives 10 APPROVED and the same row
   digest on both (`03259d9892a819c3`, builder-214); the live path (a non-`madden_tune_*` clone, filled 2029, stages
   1–5, one pass) is the parent exactly: 24 talks, 11 executed, 21 stored rows, digest `29b03a1ef22c946e`, builder
   formula `828180ee934f8e7c` on the fixed tree — the same digest audit-cp measured for `b32c4a0e` (ART-0005) —
   because the gate passes `books["tuning"]`, which is `False` on a live database.

   Two corrections in the same fix (builder-214, M-4695): `recheck_open` now honours the $2.5M slack on a tuning
   offseason (W7: a receiver that agreed inside the slack is not expired by the next pass; a deal fallen more than
   $2.5M below still expires, and live/in-season keep the full bar), and the two expiry texts name the right side
   (W6: `threshold` gets `b["tuning"]`). JR's third ruling (a counter-executed deal outside the fairness band is
   legitimate) is pinned by `test_a_counter_executed_deal_need_not_pass_the_fairness_band`: the re-check never
   tests fairness (it passes no valuer to `check_legality`), and only the search gate does.

8. **Trade volume (JR ruling 1, 2026-12-12, M-4692; builder-214, M-4695; moved method M-4705 F5).** JR: *more
   trade volume, do not tolerate low seasons; the A4.offseason gate stands at each season ≥ 45, tune
   generation/pacing to reach it.* Measured on fresh filled 2029 clones in the **walk's own order** (`season.py`:
   DRAFT_DAY between stages 3 and 4, approved deals written at each stop, no LLM), nine seeds on one league per
   config (the shipped seed plus salts a–h). **The published figures are the moved method** (`mark=stop, exec=1`:
   each approved deal runs `front_office._execute`, so players, picks and cap move). The earlier grid marked deals
   EXECUTED without moving them, and that stand-in lets one owner sell the same pick twice — 91 resold picks over
   these nine seeds (80 on the baseline), so the mark totals stay here only as the historical record they are:

   | config | method | totals (nine seeds) | mean | ≥45 | min–max |
   |---|---|---|---:|---:|---|
   | shipped + W1/W7 (passes 6, target 55–70, dd cap 10) | mark | 48 39 47 40 47 44 42 52 53 | 45.8 | 5/9 | 39–53 |
   | **shipped + W1/W7 (passes 6, target 55–70, dd cap 10)** | **moved** | **51 46 46 45 52 55 54 49 55** | **50.3** | **9/9** | **45–55** |
   | `OFFSEASON_PASSES` 10 (three seeds) | mark | 49 42 49 | 46.7 | 2/3 | 42–49 |
   | tuned caps 16/32 (three seeds) | mark | 48 39 44 | 43.7 | 1/3 | 39–48 |
   | DRAFT_DAY cap 16 only (three seeds) | mark | 50 41 47 | 46.0 | 1/3 | 41–50 |
   | target 80–95 + dd cap 16 (three seeds) | mark | 50 44 57 | 50.3 | 2/3 | 44–57 |
   | target 95–110 + dd cap 16 (chosen, nine seeds) | mark | 54 52 53 49 48 52 56 49 62 | 52.8 | 9/9 | 48–62 |
   | **target 95–110 + dd cap 16 (chosen, nine seeds)** | **moved** | **66 67 61 57 58 57 55 55 59** | **59.4** | **9/9** | **55–67** |

   The chosen set is the **smallest** that reaches the band on every seed: the pacing target and the draft-day cap.
   Under the moved method the baseline already clears the 45 floor on 9 of 9 (45–55, mean 50.3), and the chosen set
   lands 55–67 (mean 59.4); one-sided packages stay 0 and no player is traded twice. A real walk adds save-write
   refusals the stand-ins do not model (an estimate of about 10 of 19 stage-5 deals lost in earlier walks), which is
   why the target sits well above 45 rather than at it.

   **What did not work, and why.** `OFFSEASON_PASSES` beyond 6 only re-splits the stage's own expectation
   (`n ~ Poisson(e/(p_exec × passes))` per pass), so ten passes moved the budget 160 → 213 and agreed 40 → 40. The
   tuned caps **do** bind: 119 of 270 passes hit them (96 on the new cap, 23 on the open cap). What bounds the
   observable is the **team-availability ceiling**: an APPROVED deal stays in `b["open"]` until its stop writes it
   and the books are re-read only after a write, so a team opens a deal at most once per pass — 17–25 team-stages a
   season, at most 5 a stage (`used` resets every pass) — and 5 stages × 32 teams sets the scale of it: the nine-seed
   tuning baseline measures **55–67** by the moved method (mean 59.4, the table above), and the first-offseason and
   later-season walks measure **66–88** (§5.9). (The earlier "budget ≤ 32 a stage" was wrong: a season's budget is
   216–259 proposals.) The widened bar
   already removed the acceptance limit, so the remaining constraint is the **talk layer's walk-aways**: about two
   thirds of talks agree nothing. The raised target compensates for that internal loss, not the observable — the
   gate still reads the executed count, and the target is a pacing control that never appears in the gate. The
   draft-day cap adds 2–4 because the round-1 channel can propose more than sixteen trade-ups; 16 is still below the
   32 picks. All changes sit behind `is_tuning_cur`: live keeps target 15–20, caps 6/9, one pass and a 3-proposal
   draft-day cap, and the live/in-season digests are unchanged (§5.7).

   With 9 of 9 seasons at 45+ in-sample (55–67 by the moved method), the gate's three-in-a-row requirement is met
   on this league. The next constraint to revisit is the one-deal-per-team-per-stage rule (it needs books re-read
   after each write, which is a walk change, not a tuning constant) if the band needs headroom above the current
   55–67.

9. **A league's first offseason: the stored prior pick curve (M-4705 F1, HIGH; builder-215, 2026-12-12).** A league's
   first offseason has no draft class with `actual_pick` yet, and `read_fit_rows` takes only classes that have one,
   so `fit_pick_curve` learned nothing: on a fresh p5loop 2026 clone (cap $341.2M) every pick was valued at
   **$0.0M**, stage packages therefore undervalued picks, `tuning_clock_trades` stored **0** DRAFT_DAY rows, and the
   moved-method first offseason read **44 42 40 42** (0 of 4 seeds at 45+).

   Fix: `trade_value.prior_pick_curve(market, cap)` — the **stored prior class**, with no database access — is the
   2029 class of `madden_tune_audit_dd7a11a_base` (232 picks with `actual_pick`) run through the product's own
   `fit_pick_curve`: `PRIOR_PICK_OVR` holds its OVR as segments by overall pick and `PRIOR_PICK_HIT_SHARE` its
   year-1 rookie hits as a **share of that season's cap**, so a smaller-cap league scales them (2026's cap is
   ≈0.85× 2029's). `fits_from_db(cur, season, prior=None)` uses it whenever the fit has **no eligible class with
   actual picks** (`read_fit_rows` takes only the latest class with `draft_season <= season` and `actual_pick` set,
   so `draft_rows` is empty); a full or a partial class fits exactly as before. **T-32 / JR decision 2026-12-16:**
   the prior curve is no longer tuning-only — a **live/fresh database** also uses it when the fit has no eligible
   actual-pick class, so the fresh canonical franchise's first live offseason does not repeat the 40–44 vs 45–84
   collapse. The scope is the fitted classes, not any class in the database (M-5364 F1): the class drafted in
   offseason S has `draft_season` S+1, so after its draft-plan load writes it, the rest of offseason S — stage 4
   after the load, stage 5, and the in-window `gm_talks`/`front_office`/`gm_negotiation` trades — still has empty
   `draft_rows` and stays on the prior curve, exactly as tuning already did. Tuning databases keep their previous
   rule unchanged (identical to live: prior whenever no fitted class has actual picks); once a class with
   `draft_season <= season` has actual picks, live and tuning both fit the actual class as before.
   `build_fits(..., prior=..., cap=...)` exposes the same switch to tests. `tests/test_trade_value.py` pins
   live-fresh prior use, post-draft-load prior use in offseason S (fails on `26fa26e1`), fitted-actual use once an
   eligible class has actuals, tuning unchanged, no zero/distorted pick pricing (every slot > 0, ordered p1 > p32 >
   p64 > p128 > p256), and a real-PG scratch DB check that an empty `draft_prospects` gives 1/32/256 =
   $9.31M / $8.99M / $0.82M and inserting the 2027 class row still leaves `fits_from_db(cur, 2026)` on that curve.

   | fresh p5loop 2026 clone, no actual picks | pick 1 | 32 | 64 | 128 | 256 |
   |---|---:|---:|---:|---:|---:|
   | before (parent, live and tuning alike) | $0.00M | $0.00M | $0.00M | $0.00M | $0.00M |
   | **tuning clone, after (builder-215)** | **$13.10M** | **$12.28M** | **$7.03M** | **$3.85M** | **$0.80M** |
   | live-named clone, before T-32 (old gate holds) | $0.00M | $0.00M | $0.00M | $0.00M | $0.00M |
   | **live/fresh no actual_pick, after T-32** | same prior curve (unit-tested; same `prior_pick_curve` shape) | | | | |

   (OVR after: 75.1 / 73.0 / 69.8 / 67.1 / 61.0 at those slots.) Moved-method season totals on one clone, the walk's
   own order, four seeds (shipped/a/b/c):

   | league, season | before | after | ≥45 | DRAFT_DAY stored (executed) |
   |---|---|---|---:|---|
   | p5loop 2026 (first offseason) | 44 42 40 42 | **77 75 80 77** (mean 77.3) | **4/4** | 10 / 11 / 6 / 10 (1 / 9 / 3 / 4) |
   | protorunc 2027 (has actual picks) | 88 87 85 83 | 88 87 85 83 (unchanged, as designed) | 4/4 | as before |
   | wndw 2028 (has actual picks) | 71 78 66 67 | 71 78 66 67 (unchanged, as designed) | 4/4 | as before |

   The audit's borrowed-curve prototype lifted the same p5loop seeds to 75/74/77/76; the stored prior curve
   reproduces it (the values above are within a few per cent pick by pick). One-sided deals stay 0 in every seed. The
   walk's real order on the filled base (`realpipe.py`, shipped constants) gives **45 stage + 9 draft-day = 54**, the
   four expiries all draft-day pick depth, and decision_compare's own reading on the clone counts 54 for 2029. Live
   databases **with actual_pick history** and in-season are untouched by T-32: live offseason digest
   `29b03a1ef22c946e` / builder formula `828180ee934f8e7c` (21 rows, 24 talks, 11 executed) and 2028 week 7
   `27f813559580a87b` with 0 constructed-package calls come from leagues with draft history; live draft-day cap 3 is
   unchanged. (A live/fresh league with no actual_pick rows intentionally changes from the zero curve to the prior
   curve, which is the T-32 fix.) **F4 staged cap reservation** landed on main in `c7f89d5e` (reserve approved
   unwritten deals within a stage, tuning offseason/draft-day only) and `ad3a4c9e` (release each expired reservation
   inside `recheck_open`, close test gaps); audit-cp's recheck of `ad3a4c9e` is **CLOSED** (M-4744), nothing left
   open from M-4705/M-4718/M-4735. **Negative-value pick dumps** were rechecked for T-32: `constructed_packages`
   still does not try a token late pick as the only return for a negative-value veteran (`variants` adds the
   single-pick return only when `gap_to_core > 0`, and an empty `sentv` is dropped by the F1-R1 guard; a probe of
   negative-value veterans returned 0 such packages). That remains out of scope per JR's ruling recorded in
   M-4679 (widen the acceptance bars ahead of a token late pick) — no code change; reported as a remaining gap.
   Tests (`tests/test_trade_value.py`): no class gives a non-zero, non-increasing curve; a full class and a partial
   one keep exactly their curve; `fits_from_db` uses the prior curve on a live-fresh and tuning database with no
   eligible actual-pick class, stays on it for live after the S+1 draft class loads in offseason S (fails on
   `26fa26e1`), fits actual once an eligible class (`draft_season <= season`) has actual picks, and tuning
   behavior is unchanged; a real-PG scratch check confirms empty and post-2027-load prior values 1/32/256 =
   $9.31M / $8.99M / $0.82M at 2026.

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

**§6a (2026-12-13, builder-219, M-4753; causation corrected the same day by `builder-220`, M-4761/M-4765) says
where the A5 drop is and is not.** The counts above are right; the 95 → 64 fall belongs to the 2028 run's own
offseason (the 2028 → 2029 pair), not the 2027 → 2028 A5 drop. The **FA waves are flat** (76 → 74 movers); what
fell is the size of the established players' expiring-contract cohort, and the move rate *inside* each
contract-status group barely changed (§6a). The CUTDOWN practice-squad channel fell as a consequence of full
rosters, not as the cause.

- **Headroom at 80 is not the constraint.** Roster counts at the FA stop (`player_seasons`, team rows): mean
  60.5 / 71.3 / 68.8, max 68 / 82 / 74. In 2028 no team is above 74, so every team has at least 6 spots while
  `plan_offers` offers at most `OFFERS_PER_WAVE` 4 a wave — spots bind nothing in 2028. (2027 is the only season
  headroom bound anything: 3 teams under 4 spots, one over 80.)
- **The acceptance bar is not the drop either.** Offered players accepted in 94% (2028) / 95% (2027) / 96% (2026)
  of cases; accepted offers average utility 0.816 / 0.838 / 0.825 against a bar of 0.68 at 75 OVR
  (`accept_bar` = 0.68 + 0.005(ovr − 75), clamped 0.55–0.80). Counters are negligible (2 / 1 / 2 rows a season), so
  the counter ladder is not where volume goes.
- **The seasons in the table are the RUN season, not the pair.** An offseason run fixes its offers' `season` to
  the league state's own season (`store_offers` gets `plan.season`): the offers that move a player from his 2027
  team to his 2028 team are the **2027** rows, written by the 2027 offseason (the `stop_02`–`stop_04` series in
  `data/tuning/seasons/RPLY/`). The 2028 column is the *next* offseason (2028 → 2029), so the fall 95 → 64 is not
  the 2027 → 2028 A5 drop; it belongs to a pair the window cannot score yet.
- **Corrected cause at the offer layer: one offer a group to the best of them, and the class is picked over before
  Mu bids.** `plan_offers` gives a team one offer per need group to the single best free agent who would start or
  hold a role (`depth ≤ 2` in a need group, else `≤ 1`) at a cap hit that fits its room. The accepted count is the
  number of (team, group) pairs that found such a player, not the acceptance rate: 206 offers were aimed at 68
  distinct players in the 2028 offseason against 257 at 100 in 2027. The offer volume is also saturated well
  below its nominal cap: on the FA-stop shapes, raising `OFFERS_PER_WAVE` from 4 to 16, relaxing the depth rule
  from 2/1 to 4/3 and dropping the 2% cap buffer moves a wave's offers 58 → 123 but its accepted cross-team
  established signings only 7 → 12, because the marginal players were going to move anyway (see §6a).
- **What is not measured here:** which of Madden's own CPU signings Mu could pre-empt by bidding earlier in the
  offseason. The pool is not archived per stage, and the save's CPU fills rosters between Mu's stages; a pool
  census at every stop is the structural follow-up. **No FA constant was retuned in this batch.**

The rest of the section stands: the bulk of "other" movement is roster churn, and the **CUTDOWN** stop's own
practice-squad pass is Mu's largest signing channel; its promotion-to-playing-time is what fell with the roster
squeeze named in §6a (a consequence, not the cause); 2028's write made **219 releases** in one ingest
(`transactions_engine.cutdown`, confirmed). 2028's UDFA channel accepted 162 (2026: 152, 2027: 149).

### 6a. The 2027 → 2028 A5 pair decomposed (2026-12-13, builder-219, M-4753; causation and figures corrected from audit-cp's recount, M-4761/M-4765)

A5 counts a player once per pair when he has a team and ≥ 8 games in both seasons (M-3321's last in-season team).
Decomposing each pair's movers by the Mu record that explains the move (`madden_tune_rply`, read-only), a Mu
signing being a `sign` edit in `league_office_runs` that puts the player on his new team (written in the pair's
run season or earlier), a Mu trade being a `TRADED` transaction inside the pair's two league years, among movers
not signed to their new team, and the rest Madden's own CPU movement. The query is committed and prints this table
(the F4 fix): `python3 tests/a5_mover_table.py --db madden_tune_rply`.

| pair | eligible | movers | rate | Mu signing → new team | Mu trade | Madden / no record |
|---|---:|---:|---:|---:|---:|---:|
| 2026 → 2027 | 1,172 | 255 | 21.8% | 163 | 37 | 55 |
| 2027 → 2028 | 1,232 | 174 | 14.1% | 109 | 26 | 39 |

- **The cause is the size of the expiring-contract cohort, not a move rate** (M-4761 F1, measured 2026-12-13 by
  audit-cp at the RE-SIGN stop). Splitting the eligible players by contract status when the RE-SIGN stage begins:

  | | 2026 → 2027 | 2027 → 2028 |
  |---|---:|---:|
  | established players still expiring | 619 | 338 |
  | movers who were expiring, of eligible | 225 of 236 | 137 of 146 |
  | movers who were signed, of eligible | 30 of 936 | 37 of 1,086 |

  The expiring group loses 88 movers (225 → 137) and the signed group gains 7 (30 → 37), which is the whole
  −81 net drop: the move rate inside each group barely changed (expiring 95.3% → 93.8%, signed 3.2% → 3.4%).
  The 2028 offseason starts with 369 established expiring players, close to the 338 of 2027, so the first pair
  (619) looks like the outlier; that this comes from the starting save's contracts is an **inference, not
  measured**. Splitting by contract status is the explanation to carry, not a PS-promotion change (JR, M-4764:
  no standalone PS-promotion change on this diagnosis).
- **Only the FA waves are flat; all Mu signings are not** (M-4761 F2). The FA waves moved 76 → 74 players, so
  the 94 → 95 → 64 accepted-offer history is not the cause of this pair. But the all-Mu-signings row in the
  table above is 163 → 109 — a fall of 54, most of the net −81 — and must not be called "flat". The remaining
  −27 is the smaller trade channel (37 → 26, **mostly in-season** — in-season trade movers 25 → 15, offseason
  11 → 10, M-4769) and Madden's own CPU movement (55 → 39).
- **CUTDOWN practice-squad promotion is a consequence of full rosters, not the largest cause** (M-4761 F1/F3).
  At the 2026 cutdown Mu signed 149 players to practice squads (130 stayed on that team; **57 played 8+ games**,
  of whom **49 were movers**); at the 2027 cutdown it signed 112 (83 stayed; **10 played 8+**, of whom **6 were
  movers**). The 57 → 10 and 49 → 6 pairs are the 8+-games count and the mover count — the mover figure is
  **49 → 6**, and it is not "57 → 10 movers". Promotions to playing time collapsed because there was no room:
  mean active roster at PRESEASON_3 was 61.7 in 2027 and 64.9 in 2028, and Week-1 promotions were **58 and 1**.
  PS promotion priority is therefore a consequence to watch, not the lever to pull first.
- **The trade channel is real and already fixed on main, and both projections are upper-side** (M-4761 F5). The
  table's trade column counts a `TRADED` transaction in either league year of the pair, offseason and in-season,
  so it is wider than the offseason deals alone: the 2027 offseason stored 9 executed offseason deals (17 player
  legs in the database), the 2026 offseason 8 (18 player legs). Replaying
  the 2027 offseason in the walk's own function order on a scratch clone at its STAFF snapshot
  (`madden_tune_builder_219_trade`, current main) executes **48 deals / 104 player legs**, 43 of them established
  in both seasons and **39 not already movers**: the pair projects 174 + 39 = **213 / 1,232 = 17.3%**. That figure
  adds traded players and removes nobody, so it is an upper-side number (audit-cp's per-stage reload gives 17.4 /
  17.4 / 18.4%). The same replay on the 2026 offseason shape (`madden_tune_builder_219_trade06`) gives 17 deals /
  28 legs / 13 new movers → **268 / 1,172 = 22.9%** on the frozen-roster replay; with per-stage rosters it is
  **24.7–24.9%**, also upper-side. Both bases are stated so neither number is read as a measurement of the real
  walk. This is the already-landed A4.offseason tuning (`OFFSEASON_TUNE_RANGE` 95–110, M-4695/M-4705), measured
  on this pair rather than assumed; the third pair (2028 → 2029) cannot be scored until 2029's games are played,
  and the 3-season mean needs it.
- **What a constant cannot do.** The FA generation A/B on the same FA-stop shapes (offers/wave 4 → 16, depth 2/1
  → 4/3 or 3/2, cap buffer 2% → 0) moves 185 offers to 291 and 68 accepted to 79, but the **net-new A5 movers
  only 4 → 5** — nearly every extra signing is a player who moves anyway (Madden would sign him elsewhere), so
  the pair rate stays 14.4–14.5% before the trade channel. A FA constant would be a number moving without the
  save moving, which the A5 gate would read as noise.
- **Ledger:** none of `OFFERS_PER_WAVE`, the depth cap, `CAP_BUFFER_SHARE`, `BASE_BAR` or `OFFER_NEED_PREMIUM` is
  in `tuning_ledger.DECLARED` or `data/tuning/frozen.json` (checked 2026-12-13), and **none was changed**; no
  frozen version was edited and no new row was required.
- **Reproduction.** The mover table above is `tests/a5_mover_table.py` (committed, F4). Builder-219's other evidence
  scripts — the FA-generation A/B and the trade replay — are in `data/audit_reports/churn-diagnosis/b219/` with a
  README (git-ignored, M-4758); they need a scratch clone of `madden_tune_rply`, while `a5_mover_table.py` reads
  the evidence database directly.

## 7. Ledger

**Updated 2026-12-13 (`builder-221`, M-4773/M-4772 F3):** the gm_trade_engine constants on this list — `OFFSEASON_TUNE_RANGE` (`[0]` 95, `[1]` 110), `OFFSEASON_TUNE_MAX_NEW` 12, `OFFSEASON_TUNE_MAX_OPEN` 24, `OFFSEASON_PASSES` 6, `OFFSEASON_TUNE_THETA_SCALE` 0.0 — and both draft-day caps (`draft_room.MAX_DRAFT_DAY_PROPOSALS` 3, `draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS` 16) are now declared in `engines/tuning/tuning_ledger.py` and recorded in `data/tuning/frozen.json` under version **`genscale-1`** (8 rows, receipt this report, run label `M-4773`), frozen by JR's follow-up declaration on 2026-12-13 (M-4786) with the values unchanged. The paragraph below is the pre-record finding and is kept as written; the pick-curve priors and the construction pools are still undeclared.

None of the constants changed here is declared in `engines/tuning/tuning_ledger.py` or
`data/tuning/frozen.json` (`OFFSEASON_TUNE_RANGE`, the offseason caps, `OFFSEASON_PASSES`,
`MAX_DRAFT_DAY_PROPOSALS` / `TUNE_MAX_DRAFT_DAY_PROPOSALS` 16, the pick curve's prior class
(`trade_value.PRIOR_PICK_OVR`, `PRIOR_PICK_HIT_SHARE`, M-4705 F1) and the construction's `CONSTRUCT_SALARY_POOL`
10, `CONSTRUCT_VALUE_POOL` 6, `CONSTRUCT_COMBOS` 3, `PER_CORE_KEEP` 4 and the acceptance widening's
`OFFSEASON_TUNE_THETA_SCALE` 0.0 are not in `DECLARED`, checked 2026-12-12), so no frozen version was edited and
no new ledger row was required. They are candidates for the P6-03/P6-05 batch: the values above, the receipt path
of this report, and `builder-208`/`builder-209`/`builder-211`/`builder-212`/`builder-213`/`builder-215` as the
recorders.
