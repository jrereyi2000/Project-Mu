# Free-agency resolution diagnosis (M-3318)

**Session:** `fa-resolution`, deepseek-v4.1-flash, 2026-12-02. **Database:** `madden_tune_p5loopd`, opened
`options='-c default_transaction_read_only=on'` for every query and never written. Nothing in this document is
applied: no code change, no schema change, no pack change, no season walk. Where a defect is a clean
`file:line`, the test that would pin it is named; none was written.

**Question set (HANDOFF M-3318):** A) why `contract_offers.utility` is NULL on all 481 rows, why 378 of 481
offers stay `OPEN`, and why a player seemingly never takes another team's money; B) why in-season free agency
does not run at all; plus one metric that would make free agency visible.

---

## 0. Verdict

| # | Handoff claim | Verdict |
|---|---|---|
| A1 | `utility` is NULL on all 481 offers | **CONFIRMED.** The CPU writer never names the column: `engines/transactions_engine.py:1043`. The only writer in the repo is JR's inbox path, `server/franchise_api.py:493`, which no row of this database came through. The value `run_wave` computes is returned in the decision and then thrown away. |
| A2 | 378 of 481 offers are stuck `OPEN` | **CONFIRMED, and now decomposed exactly.** Three mechanisms, all structural: one offer closed per player per wave; a refused `ACCEPT` leaves its offer `OPEN` and is re-bid forever; no sweep exists anywhere. |
| A3 | "Every accepted offer went to the team the player was already on" | **REFUTED — measurement artifact.** That reading comes from joining `player_seasons` on the offer's own season, which after the signing holds the signing team. 36/36 and 63/63 "same team" is that join. Measured properly, 72 of 99 signings (72.7%) went to a **different** team. The real defects are elsewhere (§3). |
| B | In-season free agency does not run | **CONFIRMED.** `free_agency_engine.street_market:746` has no production caller, and two further gates would stop it working even if it were called (§4). |

Season counts, `contract_offers` (all `stage='FREE_AGENCY'`, all `kind='FREE_AGENT'`, all `from_user=false`):

| season | offers | OPEN | ACCEPTED | COUNTERED | REJECTED |
|---|---|---|---|---|---|
| 2026 | 232 | 194 | 36 | 2 | 0 |
| 2027 | 249 | 184 | 63 | 2 | 0 |

`utility` non-null: **0**. `counter` non-null: **0**. `WITHDRAWN`/`EXPIRED`: **0**.

---

## 1. A1 — `utility` is never written, and neither is the counter

Two insert paths, one score.

* **CPU path (all 481 rows).** `transactions_engine.store_offers:1038` inserts
  `(season, stage, wave, kind, player_id, team_id, from_user, years, total_value, bonus, guaranteed, status, seed, week)`
  — `engines/transactions_engine.py:1043-1047`. `utility` is not in the column list and no caller supplies it.
  `plan_offers` has already built everything needed (`engines/transactions_engine.py:629-633`).
* **JR's path.** `franchise_api.insert_offer:493` does write `utility` (`score["utility"]` from `_score`), and
  `engines/inbox/kinds/contract.py:126` passes it through. Zero rows here were made that way, so the column is
  empty because the CPU writer is the only writer that ran — not because scoring failed.

**The score is computed and then discarded one layer up.** `run_wave` returns it per decision
(`engines/free_agency_engine.py:594-604`, `"utility": score["utility"]`), and `step_free_agency`
(`pipeline/league_office.py:2411-2431`) keeps only status and id:

```python
plan.db["offers"].append({"tag": None, "id": o["offer_id"], "status": "REJECTED" if ... else "COUNTERED"})
...
plan.db["offers"].append({"tag": tag, "id": m["offer_id"], "status": "ACCEPTED"})
```

and the write is `UPDATE contract_offers SET status = %s WHERE id = %s` (`pipeline/league_office.py:2965`) — the
only `UPDATE contract_offers` in the repository. So:

* the acceptance comparison runs on `offer_utility(...)` inside `run_wave` and the audit trail shows nothing, exactly as
  the handoff suspected;
* a `COUNTERED` row carries the counter terms nowhere. `acceptance` returns
  `{years, total_value, bonus, guaranteed}` (`engines/free_agency_engine.py:465-466, 569`), `plan.db["offers"]` keeps
  only the status, and the `counter JSONB` column the schema provides
  (`db/migrations/2027_01_14_v2_franchise_os.sql:51`) is NULL on all 481 rows. **A counter is a dead end**: the ask
  is lost, and the next wave re-bids from scratch instead of answering it. Player 884 is the clean case — `COUNTERED`
  in 2027 wave 1, `ACCEPTED` in wave 2 by a fresh offer, the wave-1 counter never stored and never answered.

**Test to pin it:** `tests/test_transactions_engine.py::test_cpu_offers_store_utility` — drive `te.cpu_offers` against
a recording cursor and assert the INSERT names `utility` with the score `run_wave` computes. `store_offers` cannot
do it alone (it never sees a score), so the fix is a shape change: `store_offers` needs the scored decisions, or
`step_free_agency` needs an `UPDATE ... SET utility = %s, counter = %s`.

---

## 2. A2 — why 378 offers stay `OPEN`: three mechanisms, no sweep

There is **no expiry sweep at all.** `grep -rn "UPDATE contract_offers"` returns one line
(`pipeline/league_office.py:2965`, a status set on a decided offer); `EXPIRED`/`WITHDRAWN` exist in the CHECK
constraint (`db/migrations/2027_01_14_v2_franchise_os.sql:49-50`) and in nothing else. `gm_negotiation.expire`
(`engines/gm_negotiation.py:547`) sweeps GM *trade* proposals, not offers. So an offer that nobody closes stays
`OPEN` for the life of the database.

The 378 rows decompose exactly:

| mechanism | rows | where |
|---|---|---|
| **One decision per player.** `run_wave` returns one row per considered player (`engines/free_agency_engine.py:670-694` → `_decide:581-604`: first ACCEPT, else first COUNTER, else REJECT on the best). `step_free_agency` closes **only that offer**. Every other team's offer for the same player stays `OPEN` forever — his wave-N offers are also not revisited in wave N+1, so an offer that loses is never closed by any later path either. | **237** | `pipeline/league_office.py:2415-2430` |
| **A refused or unapplied `ACCEPT` leaves the whole set `OPEN`.** 16 of the 119 decisions (115 ACCEPT + 4 COUNTER) were written as skipped `ACCEPTED` entries: `plan.results` has no `ok` for the tag, so `o["skip"] = True` and the row is never touched (`pipeline/league_office.py:2721-2725`). The player stays a free agent, so he is re-bid next wave — and because not even his winning offer was closed, **all** of his offers for that wave stand: 141 rows over 16 players. | **141** | `pipeline/league_office.py:2721-2725` |
| | **378** | |

Per wave (offers → decisions → offers left `OPEN`, and the players whose whole offer set was left open):

| season, wave | offers | players offered | players decided | ACCEPT written | OPEN | left open by a skipped ACCEPT |
|---|---|---|---|---|---|---|
| 2026, 1 | 113 | 12 | 10 | 8 | 103 | 2 players, 31 offers |
| 2026, 3 | 119 | 34 | 28 | 28 | 91 | 6 players, 47 offers |
| 2027, 1 | 83 | 17 | 17 | 15 | 66 | 0 |
| 2027, 2 | 90 | 29 | 26 | 26 | 64 | 3 players, 32 offers |
| 2027, 3 | 76 | 27 | 22 | 22 | 54 | 5 players, 31 offers |

194 / 184 `OPEN` rows belong to only **26 / 39 distinct players**; 20 / 34 of those players signed somewhere that
same season, so their `OPEN` rows are definitively moot — the table is 78% noise against any read of "how many
offers are live".

**The refusal reason is lost.** `sign_player` (`pipeline/league_office.py:680-702`) can refuse an ACCEPT at four
gates — `pgid not in the save`, `no team`, `roster_status not in ("FreeAgent","Draft")`, `needs a contract`, or a
lost `_claim` — and each writes `plan.results[tag] = (False, reason)`. Nothing persists that dict for offers, so a
refused signing leaves no trace anywhere: `franchise_pending_moves.reason` covers JR's moves only. The same 11 players
carry it every wave (below), which means the refusal is stable and player-specific, and **which gate they hit cannot
be recovered from the database**. That is the defect to fix first: `step_free_agency` should record
`plan.results[tag]` on the offer row (a `reason`/`status` pair, or its own small table), otherwise the next session
diagnoses this again from scratch.

The 11 players whose offers are never closed, by never being decided at all:

| season | wave | player | offers | decided |
|---|---|---|---|---|
| 2026 | 1 | H. Smith (FS 87, age 38) | 17 | never |
| 2026 | 1 | K. Zeitler (RG 85, age 37) | 14 | never |
| 2026 | 3 | K. Zeitler | 15 | never |
| 2026 | 3 | H. Smith | 10 | never |
| 2026 | 3 | J. Rice (WR 96, age 52) | 10 | once, elsewhere |
| 2026 | 3 | J. Elway (QB 79, age 55) | 9 | never |
| 2026 | 3 | C. Lucas III (LT 71) | 2 | never |
| 2026 | 3 | J. Jenkins (DT 75) | 1 | never |
| 2027 | 2 | J. Rice | 13 | once, wave 1 |
| 2027 | 2 | J. Elway | 11 | never |
| 2027 | 2 | M. Prater (K 76, age 43) | 8 | never |
| 2027 | 3 | J. Rice | 13 | — |
| 2027 | 3 | J. Elway | 9 | — |
| 2027 | 3 | M. Prater | 7 | — |
| 2027 | 3 | G. Fant, C. Manhertz | 1 + 1 | — |

Ages 35–55 and OVR up to 96: these are players the database holds as free agents and the save will not accept a
signing for. Whatever the gate is, the engine keeps paying to bid for them every wave, and the DB's view of them
(FA, 93 OVR) never changes.

**Tests to pin it:** (a) `test_free_agency_closes_every_offer` — a wave where three teams bid for one player must leave
exactly one non-`OPEN` row for him and two `WITHDRAWN`/`EXPIRED`; (b) `test_refused_signing_marks_its_offer` — a
`plan.results` miss must not leave the offer `OPEN`; (c) `test_offer_sweep_expires_last_wave` — a wave-2 run expires
the wave-1 rows of every player it decides.

---

## 3. A3 — the cross-team question: the premise was a measurement artifact, the real gaps are elsewhere

**What the handoff measured.** Joining an accepted offer to `player_seasons` on the offer's own season gives 36/36
(2026) and 63/63 (2027) "same team". That join is self-fulfilling: `player_seasons.team_id` is overwritten on every
load and by then holds the team he signed with, so `ps.team_id = o.team_id` is true by construction. I reproduced the
artifact exactly.

**What is actually true** (`relationship_roster_observations`, `distinct on (player_id) … tick < 26` — the last
observation before the free-agency tick, which is the only per-week team record, `PROJECT_SPEC.md` §`relationship_roster_observations`):

| season | ACCEPTED | same team as his last team | different team | he had no team |
|---|---|---|---|---|
| 2026 | 36 | 1 | 23 | 12 |
| 2027 | 63 | 3 | 49 | 11 |

72 of the 99 signings that had a prior team went to a **different** team. Cross-team offers do win. So the
stay-vs-cross-team comparison **is** made, and the stay option is not structurally better.

**What is real, and much worse:**

1. **The market barely exists.** At the free-agency tick there were 519 (2026) / 574 (2027) players with no team. Distinct
   players who received any CPU offer: **42 / 68** — 8.1% / 11.8% of the market. `plan_offers` makes at most
   `OFFERS_PER_WAVE = 4` offers per team per wave (`engines/transactions_engine.py:80`) and one per need group, so
   32 teams are structurally limited to ~128 offers a wave against ~550 free agents.
2. **The player's own team almost never bids.** Of the 32 signed players who had a 2026 team, only **5** received an
   offer from that team during 2027 free agency. Retention is the RESIGN path (`resign_decisions`), not the wave —
   so a player who is not re-signed before the wave has, in practice, one team in five of a chance of staying.
3. **Free agency never says no.** 115 ACCEPT and 4 COUNTER out of 119 decisions; **0 REJECTS in 481 offers**. The bar
   (`accept_bar`, `engines/free_agency_engine.py:444`, 0.55–0.80) is effectively never binding for a player's
   top-ranked offer, because ranking and acceptance use the same utility: the best of up to 4 offers clears it. The
   player's *choice* is therefore mechanical, and the only thing that produces an unsigned player is having no offer.
4. **2 signings per team per season.** 36 (2026) and 63 (2027) signings over 32 teams. A5 for 2026→2027 is 3.97%
   of 882 eligible established players moving (real 24.9%), and the A5 tiers say the deficit is in the middle and
   bench, not the top: top 6.4%, middle 5.2%, bench 0.75% (`engines/tuning/decision_compare.py` A5).

So the answer to "why does real money not move a player" is: **it does move him, 2.4 times per team per season, and
the bar is not what stops him.** What stops the rest is that nobody offers (8–12% of the pool gets a bid) and that a
player whose bid is refused is not a free agent anyone resolves but an `OPEN` row forever.

---

## 4. B — in-season free agency: dead code, and two gates behind it

`free_agency_engine.street_market:746` has no production caller. The only references are the module docstring, the
`market_needs` docstring (`engines/transactions_engine.py:640`), a test, and `step_udfa`'s sibling call
(`pipeline/league_office.py:2399`). Confirmed on the data: 481 offers, every one `stage='FREE_AGENCY'`, none in season.

**Where it belongs.** The weekly path is `pipeline/weekly_capture.run_weekly_engines` (`pipeline/weekly_capture.py:809`),
which for `mode in ("weekly","playoff")` runs Step 7b `step_gm` (the GM agents' in-season trade proposals) and the
front-office inbox. Step 7b is the right neighbour: the street market answers the same question the GM stage does
(the roster is short and the deadline is not). A `step_street_fa(season, week)` there would own it. But the
league-office write path — not `weekly_capture` — is where the *save* is written, and the in-season branch of
`run_league_office` (`pipeline/league_office.py:2628-2650`) already has the pieces:

```python
if stage in IN_SEASON:
    plan.step("previous injuries", ...)
    plan.step("injuries", step_injuries, plan, prev, seed)
    released = plan.step("last run's releases", deps.released_last_run, cur) or []
    rel_pids = [...]
    if rel_pids and mirror is None:
        plan.step("waivers", ...)          # the ONLY acquisition path in season
```

There is no signing step. A team with an injury has a release/IR/waiver path and no street-signing path. The step
belongs immediately after `step_injuries` and beside `waivers`, calling
`deps.market_needs(cur, season, target)` → `deps.street_market(pool, needs, seed)` → `plan.sign_player(...)` with a
`street:<player_id>` tag, exactly as `step_udfa` does (`pipeline/league_office.py:2386-2408`).

**Two things must exist first — both would stop a wired-in market from doing anything:**

1. **`market_needs`' roster-spot gate is an offseason gate.** `roster_spots = max(0, ROSTER_LIMIT - roster_count)`
   (`engines/transactions_engine.py:647`) with `ROSTER_LIMIT = 65`. Measured in 2028: 31 of 32 teams have
   `65 - active_contracts` **≤ 0** (−3…0), one team has 5. `_market` (`engines/free_agency_engine.py:722-743`) skips
   any team with `spots <= 0`, so even a correct call would have offered a league minimum deal to nobody. In season
   the gate has to be the active list (Madden's 53–63), or an injury-driven need, not the 65-man contract count.
2. **Mu never records a release, so there is nothing to observe.** `player_seasons.released_week` is set on **0 rows**.
   The only writer is `pipeline/load_transactions.py:356` (`release {player, week}`) — the real-NFL mirror loader,
   which a tuning league does not run — and every load clears it again (`pipeline/load_capture.py:198`,
   `DO UPDATE SET … released_week = NULL`). So Mu's own cut-down and waivers are invisible as releases: a released
   player simply has no team, with no week and no reason. `newsroom` and `db_tools` already read `released_week`
   as the "since when is he gone" clock (`newsroom/db_tools.py:188`), so this is a shared assumption, not a local one.

3. **Neither street nor UDFA signings are stored as offers.** `_market` builds its offers inline and returns
   `offer_index: None` (`engines/free_agency_engine.py:739`); `step_udfa` signs directly
   (`pipeline/league_office.py:2399-2408`) and `contract_offers` holds no `UDFA` row at all. So wiring the street market
   in without storing its offers would reproduce exactly the A1/A2 problem — a signing path with no audit trail — and
   it is why no in-season number exists to look at today.

---

## 5. The one metric: FA-1, free-agency resolution, tiered on the A5 shape

Nothing measures free agency today. `engines/tuning/feature_readers_office.py:409` reports
`"stored contract offers" — status mix` and nothing reads it as a gate; A5 measures only the *outcome* two seasons
later. The proposal is one gate with three rows, in `engines/tuning/decision_compare.py` beside A5, reading
`contract_offers` + `player_seasons` + `relationship_roster_observations`.

**Hard rule for every row: read only decided offers (`status <> 'OPEN'`), or the 378-row backlog is 78% of the
denominator.** Until the sweep in §2 exists, `OPEN` is not a state, it is an absence.

| row | what it measures | source | target |
|---|---|---|---|
| **FA-1a cross-team acceptance** | of the offers a player chose, the share that came from a team other than his last team at the free-agency tick | `contract_offers` (ACCEPTED) ⨝ `relationship_roster_observations` `distinct on (player_id) … tick = 25` | **REPORT ONLY** — no real offer log exists in nflverse; Mu today 72.7% |
| **FA-1b signings by tier** | movers per tier, as a **share of that tier's eligible cohort**, real vs Mu | the A5 tier shape (`movement_tier_table`, M-3319): equal-mass OVR thirds among drafted eligible players, role as the second axis | real-side wAV thirds from the same `decision_targets` rows — the existing A5 real table, split the same way |
| **FA-1c in-season signings per team-game** | signings made between Week 1 and the end of the postseason, per team-game | `contract_offers` rows with `stage in ('REGULAR_WEEK','PLAYOFF_WEEK')` | **REPORT ONLY** until a transaction source is chosen (nflverse has none; PFR transaction logs are the only candidate — **JR's call**) |

Why this shape and not a new scale: A5's tier function is already built and reviewed (M-3319), the real side already
produces wAV thirds, and a second tiering would make the two numbers incomparable. FA-1b is the leading indicator of
the same quantity A5 measures late — if the tier shares of *signings* are right, the tier shares of *movers* two
seasons later cannot be 6× low for long.

**Two data gaps the proposal must survive:**

* `player_seasons.role` is NULL on **all** 9,878 rows (2026–2028; `dev_trait` is populated on all of them), so A5's
  role axis currently reports one class, `unrecorded`, covering 100% of the cohort. FA-1b must therefore report the
  role axis as `unmeasured`, not as a one-class pass, and the role column needs a writer before either gate can use it.
* The Mu side of FA-1b needs the mover's team change, which A5 already reads from `player_seasons.team_id` — fine for
  outcomes, **wrong for signings** (the same self-fulfilling join as §3). Signings must come from `contract_offers`
  and the signing team, with the prior team from the observation table.

Report-only rows still get a verdict — `REPORT ONLY`, exactly as A1.inflow and A4.midseason do — so an unmeasured
row never renders as a pass.

---

## 6. Ordered fix list (items 1–4 applied in `league_office` / `transactions_engine`; item 5 FA-1 in `engines/tuning/`)

1. `step_free_agency` writes `utility` (from the decision) and `counter` (from `d["counter"]`) on the closed offer —
   `pipeline/league_office.py:2411-2431`, `engines/transactions_engine.py:1038`. Cheap, and without it no metric can
   explain a bid.
2. An offer sweep: at the end of each wave, `OPEN` → `EXPIRED` for every offer of every season/wave already decided,
   and for offers whose player was resolved by any path. `EXPIRED` is already in the CHECK constraint.
3. Persist the refusal: a refused ACCEPT must not leave `OPEN` and must record its reason.
4. The in-season street step (§4), after the roster-spot gate is fixed to the active list and `released_week` has a
   writer for Mu's own releases.
5. FA-1 (§5), after 1–3, because 2 and 3 are what make its denominator honest.

**Not fixed here and not proposed:** the acceptance bar and the weights. 96.6% acceptance is a *symptom* of a market
that produces one bid per player, not the cause; loosening a threshold would move the number without moving the
economy, which is exactly what the handoff told me not to do.

---

## 7. Evidence

Every count above comes from a read-only session on `madden_tune_p5loopd`. The load-bearing queries:

```sql
-- A1: no writer ever ran for utility / counter
SELECT season, stage, kind, status, count(*), count(utility), count(counter)
  FROM contract_offers GROUP BY 1,2,3,4 ORDER BY 1,2,3,4;

-- A2: one decision per player, the rest abandoned
SELECT o.season, o.wave, count(*) open_rows,
       count(*) FILTER (WHERE EXISTS (
         SELECT 1 FROM contract_offers x
          WHERE x.season = o.season AND x.player_id = o.player_id
            AND x.wave = o.wave AND x.status <> 'OPEN')) same_wave_decision
  FROM contract_offers o WHERE o.status = 'OPEN' GROUP BY 1,2 ORDER BY 1,2;

-- A3: the correct prior-team join (not the self-fulfilling one)
WITH prior AS (SELECT DISTINCT ON (player_id) player_id, team_id
                 FROM relationship_roster_observations
                WHERE season = 2027 AND tick < 26 ORDER BY player_id, tick DESC)
SELECT count(*) FILTER (WHERE prior.team_id = o.team_id) same,
       count(*) FILTER (WHERE prior.team_id <> o.team_id) other,
       count(*) FILTER (WHERE prior.team_id IS NULL) had_no_team
  FROM contract_offers o LEFT JOIN prior ON prior.player_id = o.player_id
 WHERE o.season = 2027 AND o.status = 'ACCEPTED';

-- A3: the artifact this document refutes
SELECT count(*) FILTER (WHERE ps.team_id = o.team_id) AS "same team", count(*)
  FROM contract_offers o JOIN player_seasons ps ON ps.player_id = o.player_id AND ps.season = o.season
 WHERE o.status = 'ACCEPTED';                       -- 36/36 and 63/63: by construction

-- B: the in-season roster gate
SELECT 65 - count(*) AS spots, count(*) AS teams FROM player_contracts
 WHERE season = 2028 AND status = 'ACTIVE' GROUP BY team_id;
```

`engines.tuning.decision_compare --dsn … --season 2027 --no-write --json` on the same database reports
`A5 4.0% (2026→2027), FAIL` against `mean within ±20% of 24.9%`, and `movement_tiers.roles` as a single
`unrecorded` class over all 882 eligible players.
