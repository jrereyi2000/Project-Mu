# Tuning ledger

The frozen constants, their values, versions and the receipt that justifies each (CLOSE_OUT_CHECKLIST **P6-03**).
Nothing in here is retuned mid-run: a change after 2026 week 1 needs a version bump, a reason and a note that the
live run's history breaks (CLOSE_OUT_CHECKLIST §0).

P6-03 still owns the full ledger. The section below is the first entry, written by the work that changed the value
(**P3-08**, 2026-11-12, re-measured the same night by `p3-08-remeasure` after audit-q3's M-0962); the other
constants are added at P6-03.

## The ledger's machinery (built 2026-11-17, P6-03's table/writer/CLI — the P6 *run* still waits on P5)

The record lives in two tables, not in this file: `tuning_ledger` and `tuning_ledger_freezes`, from
`db/migrations/2027_03_01_tuning_ledger.sql` (mirrored in `db/init_db.sql`). This document stays the human-readable
receipt beside them; the tables are what "every frozen constant, its value, its version and the report/run that set
it" is queried from.

### One row per (constant, version)

- `tuning_ledger(id, constant_name, value, value_type, unit, version, season, scope, report_path, run_label,
  set_by, set_at, note)` has `UNIQUE (constant_name, version)`. That pair **is** the contract: one row records one
  constant's value at one version. Recording the same pair again is refused unless `--replace` overwrites that row
  in place (same `id`, new `set_at`), so a misrecorded entry is corrected rather than duplicated.
- `value_type` is one of `int`, `float`, `bool`, `enum` and comes from the constant's **declaration** in
  `engines/tuning/tuning_ledger.py` (`DECLARED`), not from what the value looks like. A constant that is not
  declared is refused: a value whose type cannot be checked is not a ledger entry. `value` is the canonical text —
  a float is recorded `0.60` → `0.6`, a bool `TRUE` → `true` — so `diff` never reports formatting as a move.
- `report_path` and `run_label` are arguments, never inferred: the ledger records the receipt it was given. `set_by`
  is the argument, else `MU_SET_BY`, else `MU_AGENT_MODEL`, and there is no literal `JR` fallback.
- `tuning_ledger_freezes(version PRIMARY KEY, frozen_by, frozen_at, report_path, run_label, note)` is P6-05's
  declaration. A version is frozen **whole**: once frozen, its rows cannot be replaced and no new constant can be
  added under it. A change after the freeze needs a new version — that is the change-control rule.
- The latest row of each constant is the newest `set_at`, ties broken by `id`, indexed by `tuning_ledger_latest`
  (`constant_name, set_at DESC, id DESC`).

### Commands

Writes go to a `mu_scratch_*` database only (the tuning tools' shared rule) and print the target they wrote to.
Reads run anywhere.

```
python3 -m tools.tuning_ledger add --constant NAME --value V --version V1 \
        [--unit u] [--season N] [--scope s] [--report PATH] [--run LABEL] [--note TEXT] \
        [--replace] [--set-by WHO]
python3 -m tools.tuning_ledger show  [--constant NAME] [--version V1] [--json]
python3 -m tools.tuning_ledger diff  V1 V2 [--json]
python3 -m tools.tuning_ledger freeze --version V [--report PATH] [--run LABEL] [--note TEXT] [--replace]
```

- `add` validates the value against the declaration, refuses a duplicate pair without `--replace`, and prints the
  row and its receipt.
- `show` prints the latest row per constant (default), one constant's latest, or every row of one version.
- `diff` prints what changed, was added or was removed between two versions — the table P6-05's freeze declaration
  cites.
- `freeze` marks a version frozen; a second declaration of the same version needs `--replace`.
- Exit codes: 0 ok, 1 a ledger conflict (duplicate without `--replace`, a frozen version, a version with no rows),
  2 bad input (missing or non-scratch DSN, undeclared constant, a value its type refuses, bad arguments).
- The store (`engines/tuning/tuning_ledger.py`) is caller-owned-transaction and never commits; the CLI owns the
  connection. Tests: `tests/test_tuning_ledger.py` (offline over SQLite through the shared fake cursor, plus a real
  PostgreSQL case when `MU_TUNING_LEDGER_TEST_DSN` names a `mu_scratch_*` database).

### Adding the next frozen constant

1. Declare it once in `engines/tuning/tuning_ledger.py`:
   `declare("NAME", "float" | "int" | "bool" | "enum", unit=..., values=(...) for an enum, description=...)` —
   or add the entry to the `DECLARED` registry written out there.
2. Record it under the version the run produced, with the report and run label that justify it:
   `add --constant NAME --value ... --version <V> --report <path> --run <label>`.
3. Add its human-readable entry to this document (the table below is the shape).
4. At P6-05, `freeze --version <V>` and cite `diff <previous> <V>` in the declaration.

Nothing is frozen for real constants yet: P6-03's run waits on P5, and this machinery records whatever that run
produces.

## Trade flow — `TALK_STALL` (`engines/gm_trade_engine.py`)

| Version | Value | Date | Source | State |
|---|---:|---|---|---|
| v1 | 0.25 | 2026-10-20 | assumed ("share of CPU-to-CPU talks that break down", an estimate) | superseded |
| v2 | 0.64 | 2026-11-12 | P3-08 replay, 2036 weeks 4–8 on one physical layout of a fresh clone of `madden_2036` | superseded; its receipt did not reproduce (M-0962) |
| **v3** | **0.60** | **2026-11-13** | the re-measured replay below (15 STALLED of 25 talks), row-order independent | **current** (JR's call, 2026-11-13) |

**Why v2.** `UNILATERAL_TRADE_ENGINE_PLAN` (§3 R1, §9.1) and `GM_TALK_VOICE_PLAN` changed how CPU talks are played,
so the 0.25 assumption was void. P1-25 had already measured 62.5% (pre-voice) and 65.4% (post-voice) breakdowns but
left the constant alone; P3-08 re-measured on the post-build code, with the agreed deals actually executed, and the
share came out at **64.0%**.

**Why the receipt was replaced (audit-q3, M-0962).** That 64.0% was taken on one clone's physical row order:
`engines/gm_trade_engine.py` loaded `teams`, `gm_profiles` and the rosters without `ORDER BY`, so identical content
in a different physical order gave a different report (52–73%). `builder-12` fixed the loads to identity order
(`teams` by `id`, `gm_profiles` by `team_id`, rosters by `player_id`; `a9ba5a1e`/`d6ce55fd`, M-0976), and the replay
is now **deterministic**: three runs — two content-identical clones and one with all 67 `id` tables physically
relocated — produce a byte-identical report. The number it measures is **60.0%**, not 64.0%.

**JR's call (2026-11-13): v3, 0.60.** The re-measure is what moved the constant: the constant now reads the
measured share, the receipt and the value agree, and `test_talk_stall_is_the_measured_2036_breakdown_share` pins
them together (it failed on the parent at `TALK_STALL is 0.64, not the measured 0.60`). Only the constant, its
comment, the `--talk-stall` default/help and this entry moved — `IN_SEASON_TARGET`, `MAX_NEW_PER_WEEK`,
`SHAPE_MIX` and every other constant are unchanged. `TALK_STALL` is planner-only (`simulate_season` and the CLI
default; the live engine never reads it), so no stored history is invalidated by the move.

### The measurement (P3-08, 2026-11-12; re-measured the same night after M-0962)

- **Database:** `mu_scratch_p3_08_remeasure_plain` (and `_plain2`, `_moved`, `_llm`), fresh `CREATE DATABASE …
  TEMPLATE madden_2036` clones with migrations `2027_01_22`, `2027_02_05`, `2027_02_06`, `2027_02_12`, `2027_02_13`,
  `2027_02_14`; all teams CPU; `--reset` cleared the season's 24 proposals plus its negotiations, turns, leaks and
  sightings.
  `madden_2036`, `madden_mu2026`, `madden_test`, `madden_press_scratch` and every `madden_tune_*` are never a
  destination (the tool refuses a database not named `mu_scratch_*`).
- **Run:** `python3 -m tools.trade_flow_measure --dsn "host=localhost dbname=mu_scratch_p3_08_remeasure_<clone>
  user=postgres password=postgres" --season 2036 --first-week 4 --last-week 8 --reset [--no-llm] --json OUT`
  (the engine's own seeds; the model writer on for the production-shape run). **Executions are fed back:** each
  week's auto-approved CPU deals are executed in Mu's books through `front_office._execute` — the league office's
  DB half after a save write — so the weekly pacing sees them; a refused deal is expired with `could_not_make`
  (none were refused here).
- **Code:** `d6ce55fd` (the row-order fix) on the P3-08 code of `a30a2201`. Fixture:
  `tests/fixtures/trade_flow_2036_weeks4_8.json` is the production-shape run's **raw `--json` output**.

| Week | Talks | AGREED (executed) | STALLED | WALKED_AWAY |
|---|---:|---:|---:|---:|
| 4 | 1 | 1 | 0 | 0 |
| 5 | 2 | 1 | 1 | 0 |
| 6 | 4 | 0 | 4 | 0 |
| 7 | 8 | 5 | 3 | 0 |
| 8 | 10 | 3 | 7 | 0 |
| **Total** | **25** | **10** | **15** | **0** |

| Measure | Production shape (LLM on) | Deterministic corpus (`--no-llm`) | Old receipt (v2) |
|---|---:|---:|---:|
| Talks / AGREED / STALLED / WALKED | **25 / 10 / 15 / 0** | 25 / 10 / 15 / 0 | 25 / 9 / 16 / 0 |
| Breakdown share (`(talks − agreed)/talks`) | **60.0%** | 60.0% | 64.0% |
| Openings | **5 ANCHOR / 20 FIRM** | 5 ANCHOR / 20 FIRM | 5 ANCHOR / 20 FIRM |
| Counters | **11 (0.44 a talk)** | 11 (0.44 a talk) | 13 (0.52 a talk) |
| Leaks (OPENED / CLOSE / STALLED) | **5 (1 / 1 / 3)** | 5 (1 / 1 / 3) | 6 (4 / 1 / 1) |
| Executed in-season trades, weeks 4–8 | **10** | 10 | 9 |
| Executed share (executed/decided) | **40.0%** | 40.0% | 36.0% |
| Turns | **61 (2.44 a talk)** | 61 | 62 |
| Writer lines | **55 LLM / 6 TEMPLATE (9.8% fallback)** | 0 / 61 (100% TEMPLATE) | 57 LLM / 5 TEMPLATE (8.1%) |
| Proposals by shape | **4 RENTAL / 20 SWAP / 1 BLOCKBUSTER** | same | 8 RENTAL / 17 SWAP |
| Executed by shape | **3 RENTAL / 7 SWAP** | same | 4 RENTAL / 5 SWAP |

The two runs differ **only** in `message_lines`: every other field of the two `--json` reports is identical, so the
mechanics are writer-independent and the `--no-llm` corpus is the deterministic one to quote.

### Determinism evidence

- **Same run, two identical clones.** `_plain` and `_plain2` (both `TEMPLATE madden_2036`, same migrations, same
  `--reset --no-llm` command): `--json` reports byte-identical, sha256
  `0524f073543f7ef39d153afd8be35c4213dd9b808ef0e19cc6f365e07479de2c`.
- **Different physical order.** `_moved` is the same clone with `UPDATE … SET id = id` run on all **67** tables
  that have an `id` column (the two non-updatable views are the only exceptions), after a fillfactor-10 rewrite and
  with `teams` and `gm_profiles` updated one row at a time in reverse id order — the audit's own relocation, which
  is what flipped the old receipt. The relocation is verifiable, not nominal: `teams` (the table audit-q3's probe
  moved, 32 rows) and `player_seasons` (the reader builder-12 found) are in a different heap order
  (`string_agg(id, ',' order by ctid)` hashes `a8e9ed6d…` plain vs `c1d5ca4c…` moved for `teams`, `59ae8727…` vs
  `1071f917…` for `player_seasons`). Same sha256 as the plain runs, byte-identical report.
- **Stored pages, not just the summary.** The replay's own rows for season 2036 are identical across all three
  runs — 25 negotiations, 61 turns, 25 proposals, 5 leaks, 69 asset rows — dump sha256
  `72df87b96d3db7e91992f20bf3c858c957523739f05c91a2d192c1d17f33f06e`.
- `tests/test_trade_replay_order.py` (builder-12's integration test) proves the same property on real Postgres
  from the code side.

### What this measures, and what it does not (JR's caveat)

`madden_2036` is the old universe, and **2036 there runs a different progression from the rest of the database**, so
an exact fit to the tuning targets is not expected from this archive. The replay measures the trade-flow **share** —
the shape of talks, agreements, stalls and leaks — **not a season's totals, and not a progression verdict.** Read
the 10 executed trades as the window's count inside a 12-of-15 shape-weight window, not as a forecast for a live
season's inflation or roster churn.

### The band

`TUNING_ACCEPTANCE_THRESHOLDS.md` A4/A5: in-season trades (Week 1 → season end) sit in **5–21** per season, median
13, 3-season mean inside 5–21 and each season inside 3–25. Weeks 4–8 carry 12 of the season's 15 shape-weight units,
so **10 in the window ≈ 12.5 a season** — inside the band, and the 10 itself is inside it too. The `--no-llm` twin
gives the same 25/10/15 mix, so the count is not a writer artefact. Every one of the 15 stalls ends on a REJECT and
every agreement on an ACCEPT (no WALK_AWAY, no run-limit stall); `STALLED` never bars its players, so some re-try a
core an earlier week already stalled, each repeat counts as decided, and the 60.0% includes them.

### Planner agreement

`simulate_season` at the applied 0.60 predicts **11.0** executed for weeks 4–8 (measured 10) and **14.5** for a
full season (inside 5–21); the superseded 0.64 predicted 10.1 and 13.3; the old 0.25 predicted 16.0 for the window.
The constant and the receipt now agree; the planner agrees with the replay to within ±3 in the window. The tests pin the
receipt and the constant (`tests/test_gm_trade_engine.py`,
`test_talk_stall_is_the_measured_2036_breakdown_share`), the window's band at the measured share
(`test_pacing_model_lands_in_the_real_band_at_the_measured_breakdown`), the writer's measured share
(`test_the_measured_writer_fallback_share_is_under_the_plan_target`) and the leak total
(`test_the_measured_leak_draw_includes_the_stalled_stage`).

### Before the REJECT fix (kept: it explains the 25/9/16 → 25/10/15 difference from the *old* receipt)

Re-running the tool with only `engines/gm_talks.py` reverted gives **19 talks, 13 AGREED / 3 STALLED / 3 WALKED_AWAY
and 6 self-accepts** (the self-accepts are six of the 13 agreements), not the "17 talks / 15 executed" first
reported. The fix is what makes the family of replays comparable at all; the audit's 26 talks / 7 AGREED / 73.1%
(M-0962) was the *fixed* code on an unlucky physical layout, and 25/10/15 at 60.0% is the same code on an
order-independent one.

### Model spend of this re-measure

One production-shape replay, 3 min 32 s wall: **61 writer turns** — 55 stored as LLM lines, 6 fell back to the
template (one or two calls each, so 61–67 model calls, `gemini-3.8-flash`). **`llm_usage` rows written: 0.** The
meter writes through `db/llm_usage.DSN`, which defaults to `DATABASE_URL` → `dbname=madden`; that database does not
exist, so `flush()` warned and stored nothing (the same gap `p8-09-presser` hit, M-0989). A run that needs its cost
recorded must set `DATABASE_URL` to the scratch DSN (or the tool should default the meter to its own `--dsn`); the
replay itself, and the numbers above, are unaffected.

### Not retuned (and why)

- `IN_SEASON_TARGET = 20`, `MAX_NEW_PER_WEEK = 4`, `IN_SEASON_MAX_OPEN = 16`: weeks 4–7 sourced exactly what the
  budget asked for (1, 2, 4, 8 talks), so they were budget-bound; only week 8 fell short (14 requested, 10
  sourced). The result is inside the band, so raising the caps would add failed talks without adding trades.
- `SHAPE_MIX` (80 RENTAL / 15 SWAP / 5 BLOCKBUSTER): not retuned on one window. **Residual:** the replay's owned
  deals were **4 RENTAL, 20 SWAP and 1 BLOCKBUSTER** (3 / 7 / 0 executed), so rentals are 16% of proposals and 30%
  of executions against the planner's 80% — the mix is still an assumption, and a full-season replay should
  measure it.
- `TALK_MAX_TURNS`, `MAX_CARRY`, the patience values: unchanged; no talk reached 8 turns or carried in this sample.

## Open follow-ups from this entry

- **`TALK_STALL`'s value.** Settled 2026-11-13: JR moved the constant to the re-measured share, **0.60** (v3). No
  other constant moved with it (`TALK_STALL` is planner-only).
- **Full-season trade-flow proof.** P3-08 replays weeks 4–8 of the archive (12 of the 15 in-season shape units); the
  season figure is the shape projection (~12.5 at 0.60). A full-season replay (weeks 1–8, or a season driven through
  the league office) is still owed, and P3-07's `compare_decisions` is the natural home.
- **RENTAL share.** The measured mix (4 RENTAL / 20 SWAP / 1 BLOCKBUSTER) is far below `SHAPE_MIX`'s 80/15/5.
  Measure a second archive season before changing the mix.
- **Replay-model cost.** The `llm_usage` gap above: a replay run outside the pipeline writes no usage rows unless
  `DATABASE_URL` names a live database.
