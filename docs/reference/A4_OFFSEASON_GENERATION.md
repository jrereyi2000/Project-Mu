# A4.offseason generation: measurement and diagnosis (2026-12-11, builder-208, M-4574)

**Question (HANDOFF M-4574).** A4.offseason counts the trades Mu makes in the offseason (every approved
`gm_trade_proposals` row that is not an in-season week). The real NFL makes **45–84 a season, median 74**
(`data/tuning/decision_targets.json`, `trades.offseason`; `TUNING_ACCEPTANCE_THRESHOLDS.md` §0.1 splits it out:
83% of trades happen in March free agency, the draft and the September cutdown). Mu makes **8 / 9 / 12**. Why, and
how far can constants move it?

Everything here is read-only on `madden_tune_rply` or on scratch clones (`mu_scratch_builder_208_*`, dropped at the
end). No Madden PC time, no write to a tuning template.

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

## 3. What was changed (constants only, offseason-scoped)

| constant | before | after | why |
|---|---|---|---|
| `OFFSEASON_TARGET_LO` / `_HI` (drawn `OFFSEASON_RANGE`) | 15 / 20 | **55 / 70** | the real band 45–84, median 74; the pacing should aim at the band, not a fifth of it |
| `OFFSEASON_MAX_NEW` | shared `MAX_NEW_PER_WEEK` 6 | **12 a pass** | the in-season 6 also capped the offseason at 30 proposals a season |
| `OFFSEASON_MAX_OPEN` | shared `MAX_OPEN` 9 | **24** | same; `MAX_NEW_PER_WEEK`/`MAX_OPEN` stay in-season only (M-3766, test-pinned) |
| `OFFSEASON_PASSES` | 1 run a stage | **1** (mechanism added, default unchanged) | tested at 3 runs a stage: proposals 17→52, executed 8→8; the marginal deals only stall, so the extra cost buys nothing (landed at 1, digest-identical to the parent) |
| `draft_room.MAX_DRAFT_DAY_PROPOSALS` | 3 a draft | **10** | a real draft weekend makes several trades a round; the tuning walk runs the channel for picks 1–32. Data-blocked today (`actual_pick IS NULL`, §5.4) |

`offseason_budget` divides the stage's expectation over its passes (`e_w` stays the stage's whole expectation,
`pass_e` is the per-pass share), and the pass's new count is `Poisson(pass_e / p_exec)` capped by the offseason
caps. In season, `weekly_budget`, the seed string, the `made_this_week` subtraction and `MAX_OPEN` are untouched —
a week's engine run is byte-for-byte the old behaviour. With the passes default, an offseason stage with the old
constants reproduces the parent's exact proposals and talks.

## 4. Measured after (scratch clone of `madden_tune_rply`, 2029 offseason, same starting state)

The 2029 offseason is the cleanest offline season: the clone is at 2029 week 1 with its real rosters and the whole
offseason ahead. Each stage's auto-approved CPU deals are counted as executed (the league office writes them at
the stop; no roster movement is applied between passes offline, so this is generation volume — an upper bound).

| stage | proposals | agreed → executed | budget asked |
|---|---:|---:|---:|
| 1 post-Super Bowl | 6 | 2 | 10 |
| 2 re-signing | 6 | 3 | 12 |
| 3 free agency | 4 | 1 | 12 |
| 4 draft | 4 | 1 | 12 |
| 5 preseason | 5 | 2 | 12 |
| **season** | **25** | **9** | 58 |

The same clone, same reset, **one run a stage with the old constants: 8 executed of 17 proposals** (the live
8/9/12 range). So the shipped constants cost nothing and gain one trade: **8 → 9**. The budget asks for 58 and the
search delivers 25 — the pacing is no longer the constraint, and the last two rows show what happens when the
search is asked for more:

| configuration (same clone, same reset) | proposals | executed |
|---|---:|---:|
| old constants, 1 run a stage | 17 | 8 |
| **new constants, 1 run a stage (shipped)** | **25** | **9** |
| new constants, 3 runs a stage (new seeds) | 52 | 8 |
| new constants, 3 runs a stage, with `front_office._execute` applying each stage's deals | 52 | 6 |

Extra invocations add **proposals that only stall**: passes 2–3 of every stage open new deals (52 in all) and
agree **none** beyond the first pass's. Emulating the league office's write-back (the real pipeline applies each
stop's deals to the rosters) does not rescue them either — it lowers the count, because an executed trade bars its
players from moving again this season (`acquired`, no flipping) and each deal consumes the cap room and roster
headroom the next one needs. `OFFSEASON_PASSES` therefore ships at **1** (today's behaviour, digest-identical to
the parent: an offseason stage with the old constants reproduces `069a1010fb4f0c69`), and the knob exists for the
next attempt rather than as a shipped multiplier.

In-season behaviour is unchanged: a 2028 week-7 engine run on the parent and on this change produced the same six
proposals and six talks (digest `d028001f490e88ef`, budget `n 11, e_w 6.0, p_exec 0.385`).

## 5. What the target still needs (structural, not constants)

1. **A deal generator that builds inside the gates.** 98% of the search's packages are refused by `cap`,
   `fairness` or `pick_depth`, and of the ~6 initiators a run finds a legal package for, only ~2 clear the
   responder. Generating deals that fit the cap and the fairness band by construction (salary-matched one-for-ones,
   picks on the ladder) and scoring both sides before the talk is what raises volume; pacing and extra passes are
   spent.
2. **The `acquired` no-flip rule and cap/roster headroom** bound a season's trades: each executed deal takes 2–4
   players out of the pool and room from both teams, so ~25 proposals a season is near the reachable ceiling at
   today's balance sheet (rosters average 68.8 against `ROSTER_LIMIT` 65, §6).
3. **Rounds 2–7 (`run_draft_round`, `ROUND_TRADE_TARGET` 5 a round)** run only when JR presses Start Round in the
   Draft Room; the tuning walk never calls `start_round`, so ~30 a draft of pick trades is structurally absent.
4. **The DRAFT_DAY channel is data-blocked, not code-blocked.** `MAX_DRAFT_DAY_PROPOSALS` was 3 a draft and is now
   10, but on `madden_tune_rply` **all 1,556 `draft_prospects` rows have `actual_pick IS NULL`**, so
   `trade_value.fit_pick_curve` values every pick flat and every pick package fails acceptance (audit-cp M-4514 F2,
   reproduced). Writing `actual_pick` for a played tuning draft is the prerequisite for that channel to contribute.
5. **Cost.** A run is one full search (~55 s here, ~635k packages), so the shipped one-run-a-stage costs one search
   per stop; three passes cost three.

## 6. Free agency and the "other" churn (A5's side of the handoff)

`contract_offers`, accepted, by stage:

| season | FREE_AGENCY accepted | of which a **new** team | of which **established** (≥8 games, a new team) | UDFA accepted |
|---|---:|---:|---:|---:|
| 2026 | 94 | 94 | n/a (no 2025 roster) | 152 |
| 2027 | 95 | 94 | 12 | 149 |
| 2028 | 64 | 62 | 12 | 162 |

- The 2027/2028 drop is volume, not a bar: offers offered stay flat (206/257/206), but acceptance falls
  46% → 37% → 31%, wave 1 worst (3 accepted of 41 in 2028 against 6 of 52 in 2027).
- **Rosters average 68.8 players a team in 2028 against `ROSTER_LIMIT` 65**, so `transactions_engine.plan_offers`
  starts nearly every team without headroom — the M-3299/M-3302 structural finding still stands.
- Only **12 established players a season** reach a new team through free agency (the A5-relevant channel); the
  rest of the accepted offers are backups and practice-squad-level players.
- The bulk of "other" movement is the **CUTDOWN** stop: its 2028 write made **219 releases** in one ingest
  (`transactions_engine.cutdown`); PRESEASON made 1, waivers 0. The trade engine is a small part of A5's movers.

## 7. Ledger

None of the constants changed here is declared in `engines/tuning/tuning_ledger.py` or
`data/tuning/frozen.json` (`OFFSEASON_RANGE`, the offseason caps, `OFFSEASON_PASSES` and
`MAX_DRAFT_DAY_PROPOSALS` are not in `DECLARED`), so no frozen version was edited and no new ledger row was
required. They are candidates for the P6-03/P6-05 batch: the values above, the receipt path of this report, and
`builder-208` as the recorder.
